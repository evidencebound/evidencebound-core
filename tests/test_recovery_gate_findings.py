"""Pinned observations for finding ``docs/findings/2026-12-16-recovery-gate.md``.

These tests record the CURRENT behaviour of ``action_after_recovery`` and
``plan_recovery``. They do not assert that the behaviour is desirable. Trust
semantics stay unchanged until the repository owner picks a remediation option
in the finding; whoever implements that option must update the tests marked
``PINNED`` in the same change.

F1  Fixed by owner decision F1-C (#82): ``action_after_recovery`` takes a
    mandatory ``checkpoints`` mapping (the rebuilt checkpoints) and requires every
    required re-verification result to pass ``verify_verification_receipt``
    against it. The F1 tests below are regression tests for that gate.
F2  Fixed by owner decision F2-B (#82): reuse is transitive. A checkpoint is
    ``reusable`` only if it and every ancestor are; otherwise it goes to
    ``requires_verification`` (reason ``ancestor_not_reusable:<ids>`` when its
    own result is a bound ALLOW) and gets path requirements. The F2 tests below
    are regression tests for that rule.
F3  Open (register row F3, pinned): the binding check does not show that a result was
    produced after the invalidation, so replayed pre-invalidation results pass.
O1  Open (register row O1, pinned): ``action_after_recovery`` trusts the
    ``RecoveryPlan`` it is given and never checks it against a graph. The
    ``test_pinned_o1_*`` tests flip if the owner picks O1-B.
"""
from __future__ import annotations

import dataclasses

import pytest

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
    verify_verification_receipt,
)

P = PolicyBinding("p", "1")
E = (EvidenceRecord("e", {"v": 1}, ProvenanceRecord("s", "u")),)


def cp(name: str, deps: tuple[str, ...] = (), payload: str = "orig") -> Checkpoint:
    return Checkpoint(name, "agent", E, {"n": name, "p": payload}, P, deps)


# --- F1: the post-recovery gate does not check receipt binding -----------------------------


@pytest.fixture
def chain() -> tuple[DependencyGraph, dict[str, VerificationResult]]:
    """source -> analysis -> decision, all verified ALLOW and bound."""
    graph = DependencyGraph(
        [cp("source"), cp("analysis", ("source",)), cp("decision", ("analysis",))]
    )
    verification = {node: verify_checkpoint(graph.get(node)) for node in graph.topological_order()}
    return graph, verification


def _plan_after_invalidating_analysis(
    graph: DependencyGraph, verification: dict[str, VerificationResult]
):
    plan = plan_recovery(
        graph,
        {"analysis": InvalidationReason.EVIDENCE_CHANGED},
        verification=verification,
        consequential={"decision"},
    )
    assert plan.recompute == ("analysis", "decision")
    assert plan.blocked == ("decision",)
    assert plan.reverification_requirements["decision"] == ("analysis", "decision")
    return plan


def _rebuilt(graph: DependencyGraph) -> DependencyGraph:
    """``analysis`` and ``decision`` recomputed under the same IDs with new payloads."""
    return DependencyGraph(
        [
            graph.get("source"),
            cp("analysis", ("source",), payload="recomputed"),
            cp("decision", ("analysis",), payload="recomputed"),
        ]
    )


def _checkpoints(graph: DependencyGraph) -> dict[str, Checkpoint]:
    return {node: graph.get(node) for node in graph.topological_order()}


def test_f1_control_gate_blocks_without_reverification(chain):
    graph, verification = chain
    plan = _plan_after_invalidating_analysis(graph, verification)
    assert (
        action_after_recovery("decision", plan, reverified={}, checkpoints=_checkpoints(graph))
        is ActionDecision.BLOCK
    )


def test_f1_unbound_same_id_allow_result_keeps_gate_blocked(chain):
    """F1-C: ALLOW results for checkpoints with the right IDs but other payloads block."""
    graph, verification = chain
    plan = _plan_after_invalidating_analysis(graph, verification)
    rebuilt = _rebuilt(graph)
    unrelated = {
        "analysis": verify_checkpoint(cp("analysis", ("source",), payload="unrelated")),
        "decision": verify_checkpoint(cp("decision", ("analysis",), payload="unrelated")),
    }
    for node, result in unrelated.items():
        assert result.action is ActionDecision.ALLOW
        assert verify_verification_receipt(result, rebuilt.get(node)) is False
    for checkpoints in (_checkpoints(graph), _checkpoints(rebuilt)):
        assert (
            action_after_recovery("decision", plan, reverified=unrelated, checkpoints=checkpoints)
            is ActionDecision.BLOCK
        )


def test_f1_hand_built_allow_result_keeps_gate_blocked(chain):
    """F1-C: a BLOCK result with its action field rewritten to ALLOW blocks."""
    graph, verification = chain
    plan = _plan_after_invalidating_analysis(graph, verification)
    forged: dict[str, VerificationResult] = {}
    for node in ("analysis", "decision"):
        honest = verify_checkpoint(graph.get(node), current_evidence={})
        assert honest.action is ActionDecision.BLOCK
        forged[node] = dataclasses.replace(honest, action=ActionDecision.ALLOW)
        assert verify_verification_receipt(forged[node], graph.get(node)) is False
    assert (
        action_after_recovery("decision", plan, reverified=forged, checkpoints=_checkpoints(graph))
        is ActionDecision.BLOCK
    )


def test_f1_one_unbound_result_on_the_path_keeps_gate_blocked(chain):
    """F1-C: every required result is checked, not only the target's own."""
    graph, verification = chain
    plan = _plan_after_invalidating_analysis(graph, verification)
    rebuilt = _rebuilt(graph)
    honest = {node: verify_checkpoint(rebuilt.get(node)) for node in ("analysis", "decision")}
    for node in ("analysis", "decision"):
        mixed = dict(honest)
        mixed[node] = verify_checkpoint(cp(node, graph.get(node).depends_on, payload="other"))
        assert (
            action_after_recovery(
                "decision", plan, reverified=mixed, checkpoints=_checkpoints(rebuilt)
            )
            is ActionDecision.BLOCK
        )


def test_f1_missing_or_foreign_checkpoint_keeps_gate_blocked(chain):
    """F1-C: a required ID without a checkpoint, or with a checkpoint for another ID, blocks."""
    graph, verification = chain
    plan = _plan_after_invalidating_analysis(graph, verification)
    rebuilt = _rebuilt(graph)
    honest = {node: verify_checkpoint(rebuilt.get(node)) for node in ("analysis", "decision")}
    for node in ("analysis", "decision"):
        missing = _checkpoints(rebuilt)
        del missing[node]
        assert (
            action_after_recovery("decision", plan, reverified=honest, checkpoints=missing)
            is ActionDecision.BLOCK
        )
    foreign = _checkpoints(rebuilt)
    foreign["analysis"] = rebuilt.get("decision")
    assert (
        action_after_recovery("decision", plan, reverified=honest, checkpoints=foreign)
        is ActionDecision.BLOCK
    )
    assert (
        action_after_recovery("decision", plan, reverified=honest, checkpoints={})
        is ActionDecision.BLOCK
    )


def test_f1_checkpoints_argument_is_mandatory(chain):
    """F1-C: the binding check cannot be skipped by leaving ``checkpoints`` out."""
    graph, verification = chain
    plan = _plan_after_invalidating_analysis(graph, verification)
    with pytest.raises(TypeError):
        action_after_recovery("decision", plan, reverified={})  # type: ignore[call-arg]


def test_f1_control_honest_non_allow_and_wrong_id_results_still_block(chain):
    graph, verification = chain
    plan = _plan_after_invalidating_analysis(graph, verification)
    checkpoints = _checkpoints(graph)
    honest_block = {
        node: verify_checkpoint(graph.get(node), current_evidence={})
        for node in ("analysis", "decision")
    }
    assert (
        action_after_recovery("decision", plan, reverified=honest_block, checkpoints=checkpoints)
        is ActionDecision.BLOCK
    )
    wrong_id = {
        "analysis": verify_checkpoint(cp("other")),
        "decision": verify_checkpoint(cp("decision", ("analysis",))),
    }
    assert (
        action_after_recovery("decision", plan, reverified=wrong_id, checkpoints=checkpoints)
        is ActionDecision.BLOCK
    )


def test_f1_rebuilt_checkpoint_results_open_gate_only_with_the_rebuilt_checkpoints(chain):
    """The legitimate path: results bind the REBUILT checkpoints, which the caller supplies.

    After ``analysis`` is recomputed under the same ID, its honest re-verification
    result binds the new checkpoint, not the one in the graph the plan came from.
    So ``checkpoints`` holds the rebuilt checkpoints. Passing the planning graph's
    checkpoints instead fails closed.
    """
    graph, verification = chain
    plan = _plan_after_invalidating_analysis(graph, verification)
    rebuilt = _rebuilt(graph)
    honest = {node: verify_checkpoint(rebuilt.get(node)) for node in ("analysis", "decision")}
    for node, result in honest.items():
        assert verify_verification_receipt(result, rebuilt.get(node)) is True
        assert verify_verification_receipt(result, graph.get(node)) is False
    assert (
        action_after_recovery(
            "decision", plan, reverified=honest, checkpoints=_checkpoints(rebuilt)
        )
        is ActionDecision.ALLOW
    )
    assert (
        action_after_recovery("decision", plan, reverified=honest, checkpoints=_checkpoints(graph))
        is ActionDecision.BLOCK
    )


# --- F3: replayed pre-invalidation results (register row F3, open) -------------------------


@pytest.mark.parametrize("reason", list(InvalidationReason))
def test_pinned_f3_replayed_pre_invalidation_results_open_the_gate(chain, reason):
    """PINNED: old ALLOW results with the old checkpoints satisfy the F1-C gate.

    Nothing was recomputed or re-verified. The results are bound to the checkpoints
    supplied with them, and neither the plan nor a result says when it was produced.
    """
    graph, before = chain
    plan = plan_recovery(
        graph, {"analysis": reason}, verification=before, consequential={"decision"}
    )
    assert plan.blocked == ("decision",)
    assert (
        action_after_recovery(
            "decision", plan, reverified=before, checkpoints=_checkpoints(graph)
        )
        is ActionDecision.ALLOW
    )


def test_f3_honest_reverification_of_an_unchanged_checkpoint_equals_the_old_result(chain):
    """Why the gate cannot tell: the honest result is identical to the replayed one."""
    graph, before = chain
    assert verify_checkpoint(graph.get("analysis")) == before["analysis"]


# --- F2: reusable descendant of a non-reusable ancestor ------------------------------------


@pytest.mark.parametrize(
    ("ancestor_state", "expected_reason"),
    [
        ("absent", "verification_missing"),
        ("block", "verification_block"),
        ("review", "verification_review_required"),
        ("unbound", "verification_binding_invalid"),
    ],
)
def test_f2_descendant_of_non_reusable_ancestor_is_not_reusable(ancestor_state, expected_reason):
    """F2-B: ``report`` has its own bound ALLOW, but ``source`` is not reusable, so nor is it."""
    graph = DependencyGraph([cp("source"), cp("report", ("source",))])
    verification = {"report": verify_checkpoint(graph.get("report"))}
    if ancestor_state == "block":
        verification["source"] = verify_checkpoint(graph.get("source"), current_evidence={})
    elif ancestor_state == "review":
        verification["source"] = verify_checkpoint(
            graph.get("source"), expected_policy=PolicyBinding("p", "2")
        )
    elif ancestor_state == "unbound":
        verification["source"] = verify_checkpoint(cp("source", payload="other"))

    plan = plan_recovery(graph, {}, verification=verification, consequential={"report"})

    assert plan.requires_verification == ("source", "report")
    assert plan.reasons["source"] == expected_reason
    assert plan.reasons["report"] == "ancestor_not_reusable:source"
    assert plan.reusable == ()
    assert plan.recompute == ()
    assert plan.blocked == ("report",)
    assert plan.reverification_requirements["report"] == ("source", "report")
    checkpoints = _checkpoints(graph)
    assert (
        action_after_recovery("report", plan, reverified={}, checkpoints=checkpoints)
        is ActionDecision.BLOCK
    )
    # The report's own ALLOW is not enough: the ancestor must be re-verified too.
    own_only = {"report": verification["report"]}
    assert (
        action_after_recovery("report", plan, reverified=own_only, checkpoints=checkpoints)
        is ActionDecision.BLOCK
    )
    both = {node: verify_checkpoint(graph.get(node)) for node in ("source", "report")}
    assert (
        action_after_recovery("report", plan, reverified=both, checkpoints=checkpoints)
        is ActionDecision.ALLOW
    )


def test_f2_reuse_is_transitive_over_a_longer_path():
    """F2-B: a non-reusable root makes every unaffected descendant non-reusable."""
    graph = DependencyGraph(
        [cp("source"), cp("analysis", ("source",)), cp("decision", ("analysis",)), cp("free")]
    )
    verification = {node: verify_checkpoint(graph.get(node)) for node in graph.topological_order()}
    verification["source"] = verify_checkpoint(graph.get("source"), current_evidence={})
    plan = plan_recovery(graph, {}, verification=verification, consequential={"decision", "free"})
    assert plan.reusable == ("free",)
    assert plan.requires_verification == ("source", "analysis", "decision")
    assert plan.reasons["analysis"] == "ancestor_not_reusable:source"
    assert plan.reasons["decision"] == "ancestor_not_reusable:analysis,source"
    assert plan.blocked == ("decision",)
    assert plan.reverification_requirements["decision"] == ("source", "analysis", "decision")
    checkpoints = _checkpoints(graph)
    assert (
        action_after_recovery("free", plan, reverified={}, checkpoints=checkpoints)
        is ActionDecision.ALLOW
    )
    assert (
        action_after_recovery("decision", plan, reverified={}, checkpoints=checkpoints)
        is ActionDecision.BLOCK
    )


def test_f2_own_reason_wins_over_ancestor_reason():
    """F2-B: a node that fails on its own keeps its own reason, not ``ancestor_not_reusable``."""
    graph = DependencyGraph([cp("source"), cp("report", ("source",))])
    plan = plan_recovery(graph, {}, verification={}, consequential={"report"})
    assert plan.requires_verification == ("source", "report")
    assert plan.reasons == {"source": "verification_missing", "report": "verification_missing"}


def test_f2_also_holds_next_to_an_unrelated_invalidation():
    """F2-B: an invalidation elsewhere does not hide a non-reusable ancestor."""
    graph = DependencyGraph(
        [cp("source"), cp("report", ("source",)), cp("other"), cp("other_child", ("other",))]
    )
    verification = {
        "source": verify_checkpoint(graph.get("source"), current_evidence={}),
        "report": verify_checkpoint(graph.get("report")),
        "other": verify_checkpoint(graph.get("other")),
        "other_child": verify_checkpoint(graph.get("other_child")),
    }
    plan = plan_recovery(
        graph,
        {"other": InvalidationReason.POLICY_CHANGED},
        verification=verification,
        consequential={"report", "other_child"},
    )
    assert plan.recompute == ("other", "other_child")
    assert plan.requires_verification == ("source", "report")
    assert plan.reasons["report"] == "ancestor_not_reusable:source"
    assert plan.reusable == ()
    assert set(plan.blocked) == {"report", "other_child"}
    assert (
        action_after_recovery("report", plan, reverified={}, checkpoints=_checkpoints(graph))
        is ActionDecision.BLOCK
    )


def test_f2_control_non_reusable_ancestor_is_required_for_an_affected_descendant():
    """Path requirements do include a non-reusable ancestor once the descendant is affected."""
    graph = DependencyGraph(
        [cp("source"), cp("analysis", ("source",)), cp("decision", ("analysis",))]
    )
    verification = {
        "analysis": verify_checkpoint(graph.get("analysis")),
        "decision": verify_checkpoint(graph.get("decision")),
    }
    plan = plan_recovery(
        graph,
        {"analysis": InvalidationReason.EVIDENCE_CHANGED},
        verification=verification,
        consequential={"decision"},
    )
    assert plan.requires_verification == ("source",)
    assert plan.reverification_requirements["decision"] == ("source", "analysis", "decision")


# --- O1: the gate trusts the RecoveryPlan it is given (register row O1, open) --------------
#
# PINNED current behaviour, semantics unchanged pending an owner decision (O1-A document the
# plan as caller-trusted input; O1-B check the plan against a graph in the gate).
# ``action_after_recovery`` reads ``plan.reusable`` and ``plan.reverification_requirements``
# and nothing else; it never re-derives them from a graph. Only plans returned by
# ``plan_recovery`` give the invariant-7 guarantee.


def test_pinned_o1_hand_built_plan_allows_an_id_absent_from_any_graph():
    plan = RecoveryPlan(
        invalidated=(),
        recompute=(),
        reusable=("x",),
        requires_verification=(),
        blocked=(),
        reasons={},
        reverification_requirements={},
    )
    assert action_after_recovery("x", plan, reverified={}, checkpoints={}) is ActionDecision.ALLOW


def test_pinned_o1_edited_plan_allows_a_blocked_target_without_reverification(chain):
    graph, verification = chain
    honest = _plan_after_invalidating_analysis(graph, verification)
    assert (
        action_after_recovery("decision", honest, reverified={}, checkpoints=_checkpoints(graph))
        is ActionDecision.BLOCK
    )
    # The same plan with the blocked, invalidated target also listed as reusable: the gate
    # ignores ``blocked``, ``recompute`` and ``reasons`` and allows.
    edited = dataclasses.replace(honest, reusable=(*honest.reusable, "decision"))
    assert "decision" in edited.blocked and "decision" in edited.recompute
    assert (
        action_after_recovery("decision", edited, reverified={}, checkpoints={})
        is ActionDecision.ALLOW
    )


def test_pinned_o1_empty_requirement_list_allows_without_any_result(chain):
    graph, verification = chain
    honest = _plan_after_invalidating_analysis(graph, verification)
    requirements = dict(honest.reverification_requirements)
    requirements["decision"] = ()
    edited = dataclasses.replace(honest, reverification_requirements=requirements)
    assert "decision" not in edited.reusable
    assert (
        action_after_recovery("decision", edited, reverified={}, checkpoints={})
        is ActionDecision.ALLOW
    )


def test_pinned_o1_shortened_requirement_list_skips_the_dropped_prerequisite(chain):
    graph, verification = chain
    honest = _plan_after_invalidating_analysis(graph, verification)
    rebuilt = _checkpoints(_rebuilt(graph))
    # Only ``decision`` is re-verified; the honest plan also requires ``analysis``.
    only_decision = {"decision": verify_checkpoint(rebuilt["decision"])}
    assert (
        action_after_recovery("decision", honest, reverified=only_decision, checkpoints=rebuilt)
        is ActionDecision.BLOCK
    )
    requirements = dict(honest.reverification_requirements)
    requirements["decision"] = ("decision",)
    edited = dataclasses.replace(honest, reverification_requirements=requirements)
    assert (
        action_after_recovery("decision", edited, reverified=only_decision, checkpoints=rebuilt)
        is ActionDecision.ALLOW
    )


def test_o1_control_plan_recovery_never_lists_the_invalidated_target_as_reusable(chain):
    graph, verification = chain
    honest = _plan_after_invalidating_analysis(graph, verification)
    assert "decision" not in honest.reusable
    assert honest.reverification_requirements["decision"] == ("analysis", "decision")
