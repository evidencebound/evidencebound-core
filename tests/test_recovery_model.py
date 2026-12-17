"""Equivalence of ``plan_recovery`` / ``action_after_recovery`` with the SPEC 6-7 model.

Exhaustive part: every DAG on up to 4 nodes (edges i -> j with i < j, under two
name assignments so lexicographic and structural order disagree), every
invalidation subset, and every verification-state assignment to the unaffected
nodes (all six states up to 3 nodes; absent / bound ALLOW / forged ALLOW on 4).
Gate part: exhaustive on up to 3 nodes over every re-verification state of every
required node. Stateful part: a Hypothesis ``RuleBasedStateMachine`` on
larger graphs that interleaves invalidate / verify / reverify and re-checks the
full plan and the gate for every node after each step.
"""
from __future__ import annotations

import itertools
from collections.abc import Iterator, Mapping
from functools import cache

import pytest
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, rule
from model.recovery_model import (
    Graph,
    ModelPlan,
    VState,
    model_action,
    model_plan,
)
from model.recovery_model import order as model_order

from evidencebound import (
    ActionDecision,
    Checkpoint,
    DependencyGraph,
    EvidenceRecord,
    InvalidationReason,
    PolicyBinding,
    ProvenanceRecord,
    RecoveryPlan,
    VerificationResult,
    action_after_recovery,
    plan_recovery,
    verify_checkpoint,
)

P = PolicyBinding("p", "1")
E = (EvidenceRecord("e", {"v": 1}, ProvenanceRecord("s", "u")),)
REASONS = tuple(InvalidationReason)
PLAN_STATES = tuple(VState)
# Every verification state is swept exhaustively on graphs of <= 3 nodes. On 4-node graphs
# each real receipt-binding check costs ~1 ms, so the sweep uses the states that decide the
# reusable/non-reusable split (absent, bound ALLOW, forged same-ID ALLOW). The other states
# differ only in their reason string, which the <= 3 node sweep and the machine cover.
PLAN_STATES_N4 = (VState.ABSENT, VState.ALLOW_BOUND, VState.ALLOW_UNBOUND)
NAME_SCHEMES = (("a", "b", "c", "d"), ("d", "c", "b", "a"))


def _checkpoint(node: str, deps: frozenset[str], payload: str = "orig") -> Checkpoint:
    return Checkpoint(node, "agent", E, {"n": node, "p": payload}, P, tuple(sorted(deps)))


@cache
def _results(node: str, deps: frozenset[str]) -> dict[VState, VerificationResult]:
    cp = _checkpoint(node, deps)
    return {
        VState.ALLOW_BOUND: verify_checkpoint(cp),
        VState.ALLOW_UNBOUND: verify_checkpoint(_checkpoint(node, deps, payload="other")),
        VState.ALLOW_WRONG_ID: verify_checkpoint(_checkpoint("zz-" + node, frozenset())),
        VState.REVIEW: verify_checkpoint(cp, expected_policy=PolicyBinding("p", "2")),
        VState.BLOCK: verify_checkpoint(cp, current_evidence={}),
    }


def _concrete(graph: Graph, states: Mapping[str, VState]) -> dict[str, VerificationResult]:
    return {
        node: _results(node, graph[node])[state]
        for node, state in states.items()
        if state is not VState.ABSENT
    }


def _dependency_graph(graph: Graph) -> DependencyGraph:
    return DependencyGraph([_checkpoint(node, deps) for node, deps in graph.items()])


def _as_model(plan: RecoveryPlan) -> ModelPlan:
    return ModelPlan(**plan.to_dict())


def _dags(max_nodes: int) -> Iterator[Graph]:
    for n in range(1, max_nodes + 1):
        pairs = [(i, j) for i in range(n) for j in range(i + 1, n)]
        for mask in range(1 << len(pairs)):
            edges = [pairs[k] for k in range(len(pairs)) if mask >> k & 1]
            for scheme in NAME_SCHEMES:
                names = scheme[:n] if scheme[0] == "a" else scheme[4 - n :]
                yield {
                    names[j]: frozenset(names[i] for i, jj in edges if jj == j)
                    for j in range(n)
                }


def _subsets(nodes: tuple[str, ...]) -> Iterator[tuple[str, ...]]:
    for size in range(len(nodes) + 1):
        yield from itertools.combinations(nodes, size)


def _check_plan(
    graph: Graph,
    dep_graph: DependencyGraph,
    invalidations: Mapping[str, InvalidationReason],
    states: Mapping[str, VState],
    consequential: set[str],
) -> RecoveryPlan:
    plan = plan_recovery(
        dep_graph,
        invalidations,
        verification=_concrete(graph, states),
        consequential=consequential,
    )
    expected = model_plan(
        graph,
        {node: reason.value for node, reason in invalidations.items()},
        states,
        consequential,
    )
    assert _as_model(plan) == expected, (graph, invalidations, states)
    return plan


def test_concrete_results_have_the_modelled_shape() -> None:
    graph: Graph = {"a": frozenset(), "b": frozenset({"a"})}
    dep_graph = _dependency_graph(graph)
    results = _results("b", graph["b"])
    assert results[VState.ALLOW_BOUND].action is ActionDecision.ALLOW
    assert results[VState.ALLOW_UNBOUND].action is ActionDecision.ALLOW
    assert results[VState.ALLOW_UNBOUND].checkpoint_id == "b"
    assert results[VState.ALLOW_WRONG_ID].action is ActionDecision.ALLOW
    assert results[VState.ALLOW_WRONG_ID].checkpoint_id != "b"
    assert results[VState.REVIEW].action is ActionDecision.REVIEW_REQUIRED
    assert results[VState.BLOCK].action is ActionDecision.BLOCK
    # Only ALLOW_BOUND yields reusable when unaffected (with a reusable parent, F2-B).
    for state in PLAN_STATES:
        plan = plan_recovery(
            dep_graph,
            {},
            verification=_concrete(graph, {"a": VState.ALLOW_BOUND, "b": state}),
        )
        assert ("b" in plan.reusable) is (state is VState.ALLOW_BOUND)
    # F2-B: with the parent absent, b is never reusable.
    for state in PLAN_STATES:
        plan = plan_recovery(dep_graph, {}, verification=_concrete(graph, {"b": state}))
        assert "b" not in plan.reusable


def test_model_order_matches_implementation_on_all_small_dags() -> None:
    count = 0
    for graph in _dags(4):
        dep_graph = _dependency_graph(graph)
        assert dep_graph.topological_order() == model_order(graph)
        count += 1
    assert count == 2 * (1 + 2 + 8 + 64)


def test_plan_equals_model_exhaustively_up_to_four_nodes() -> None:
    cases = 0
    for graph in _dags(4):
        dep_graph = _dependency_graph(graph)
        nodes = tuple(sorted(graph))
        states_pool = PLAN_STATES if len(nodes) <= 3 else PLAN_STATES_N4
        for k, roots in enumerate(_subsets(nodes)):
            invalidations = {
                root: REASONS[(k + i) % len(REASONS)] for i, root in enumerate(roots)
            }
            affected = set(roots)
            for root in roots:
                affected |= set(dep_graph.descendants(root))
            free = [n for n in nodes if n not in affected]
            # Consequential set rotates with the case so every node is sometimes gated.
            for m, combo in enumerate(itertools.product(states_pool, repeat=len(free))):
                states = dict(zip(free, combo, strict=True))
                consequential = {n for i, n in enumerate(nodes) if (m + i) % 2 == 0}
                _check_plan(graph, dep_graph, invalidations, states, consequential)
                cases += 1
    assert cases > 10_000


def test_verification_of_affected_nodes_never_changes_the_plan() -> None:
    for graph in _dags(4):
        dep_graph = _dependency_graph(graph)
        nodes = tuple(sorted(graph))
        for roots in _subsets(nodes):
            if not roots:
                continue
            invalidations = {root: InvalidationReason.WORKER_FAILED for root in roots}
            bare = plan_recovery(dep_graph, invalidations)
            every_allow = plan_recovery(
                dep_graph,
                invalidations,
                verification=_concrete(graph, dict.fromkeys(nodes, VState.ALLOW_BOUND)),
            )
            assert set(bare.recompute) == set(every_allow.recompute)
            assert not set(every_allow.reusable) & set(every_allow.recompute)
            _check_plan(graph, dep_graph, invalidations, {}, set())


REVERIFY_STATES = (
    VState.ABSENT,
    VState.ALLOW_BOUND,
    VState.ALLOW_UNBOUND,
    VState.ALLOW_WRONG_ID,
    VState.REVIEW,
    VState.BLOCK,
)


def test_gate_equals_model_exhaustively_up_to_three_nodes() -> None:
    cases = 0
    for graph in _dags(3):
        dep_graph = _dependency_graph(graph)
        nodes = tuple(sorted(graph))
        for roots in _subsets(nodes):
            invalidations = {root: InvalidationReason.EVIDENCE_CHANGED for root in roots}
            plan = plan_recovery(dep_graph, invalidations, consequential=set(nodes))
            mplan = _as_model(plan)
            checkpoints = {node: dep_graph.get(node) for node in nodes}
            for target in (*nodes, "unknown"):
                required = plan.reverification_requirements.get(target, ())
                for combo in itertools.product(REVERIFY_STATES, repeat=len(required)):
                    states = dict(zip(required, combo, strict=True))
                    got = action_after_recovery(
                        target,
                        plan,
                        reverified=_concrete(graph, states),
                        checkpoints=checkpoints,
                    )
                    assert got in (ActionDecision.ALLOW, ActionDecision.BLOCK)
                    want = model_action(target, mplan, states)
                    assert (got is ActionDecision.ALLOW) is want, (graph, roots, target, states)
                    cases += 1
    assert cases > 1_000


# ---- stateful property test on larger graphs ---------------------------------------

NODE_NAMES = ("m", "c", "x", "a", "q", "f", "k")


class RecoveryMachine(RuleBasedStateMachine):
    """Interleave invalidation, verification and re-verification; compare each plan."""

    graph: Graph
    dep_graph: DependencyGraph

    def __init__(self) -> None:
        super().__init__()
        self.invalidations: dict[str, InvalidationReason] = {}
        self.verification: dict[str, VState] = {}
        self.reverified: dict[str, VState] = {}
        self.consequential: set[str] = set()

    @initialize(data=st.data())
    def build_graph(self, data: st.DataObject) -> None:
        n = data.draw(st.integers(min_value=1, max_value=len(NODE_NAMES)), label="n")
        names = data.draw(st.permutations(NODE_NAMES), label="names")[:n]
        graph: dict[str, frozenset[str]] = {}
        for j, name in enumerate(names):
            deps = data.draw(st.sets(st.sampled_from(names[:j])) if j else st.just(set()))
            graph[name] = frozenset(deps)
        self.graph = graph
        self.dep_graph = _dependency_graph(graph)

    @rule(data=st.data(), reason=st.sampled_from(REASONS))
    def invalidate(self, data: st.DataObject, reason: InvalidationReason) -> None:
        node = data.draw(st.sampled_from(sorted(self.graph)))
        self.invalidations[node] = reason

    @rule(data=st.data(), state=st.sampled_from(PLAN_STATES))
    def supply_verification(self, data: st.DataObject, state: VState) -> None:
        node = data.draw(st.sampled_from(sorted(self.graph)))
        self.verification[node] = state

    @rule(data=st.data(), state=st.sampled_from(REVERIFY_STATES))
    def reverify(self, data: st.DataObject, state: VState) -> None:
        node = data.draw(st.sampled_from(sorted(self.graph)))
        self.reverified[node] = state

    @rule(data=st.data())
    def toggle_consequential(self, data: st.DataObject) -> None:
        node = data.draw(st.sampled_from(sorted(self.graph)))
        self.consequential ^= {node}

    @rule()
    def clear_invalidations(self) -> None:
        self.invalidations.clear()

    @invariant()
    def plan_and_gate_match_model(self) -> None:
        plan = _check_plan(
            self.graph,
            self.dep_graph,
            self.invalidations,
            self.verification,
            self.consequential,
        )
        mplan = _as_model(plan)
        concrete = _concrete(self.graph, self.reverified)
        checkpoints = {node: self.dep_graph.get(node) for node in self.graph}
        for target in (*sorted(self.graph), "unknown"):
            got = action_after_recovery(
                target, plan, reverified=concrete, checkpoints=checkpoints
            )
            assert (got is ActionDecision.ALLOW) is model_action(
                target, mplan, self.reverified
            )


TestRecoveryMachine = RecoveryMachine.TestCase
TestRecoveryMachine.settings = settings(
    max_examples=150, stateful_step_count=20, deadline=None, derandomize=True
)


@pytest.mark.parametrize("bad", ["", "zz"])
def test_model_and_implementation_agree_on_unknown_gate_target(bad: str) -> None:
    graph: Graph = {"a": frozenset()}
    plan = plan_recovery(_dependency_graph(graph), {"a": InvalidationReason.WORKER_FAILED})
    assert action_after_recovery(bad, plan, reverified={}, checkpoints={}) is ActionDecision.BLOCK
    assert model_action(bad, _as_model(plan), {}) is False
