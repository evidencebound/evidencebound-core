"""Pinned observations for finding ``docs/findings/2026-12-16-recovery-gate.md``.

These tests record the CURRENT behaviour of ``action_after_recovery`` and
``plan_recovery``. They do not assert that the behaviour is desirable. Trust
semantics stay unchanged until the repository owner picks a remediation option
in the finding; whoever implements that option must update the tests marked
``PINNED`` in the same change.

F1  ``action_after_recovery`` accepts any re-verification result whose
    ``checkpoint_id`` matches and whose ``action`` is ``ALLOW``. It never checks
    the result's receipt binding, so an unbound or hand-built result passes.
F2  ``plan_recovery`` can mark a checkpoint ``reusable`` (gate: ALLOW, not
    blocked) while an ancestor on its dependency path is in
    ``requires_verification``, including an ancestor whose own verification
    result is ``BLOCK``.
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


def test_f1_control_gate_blocks_without_reverification(chain):
    graph, verification = chain
    plan = _plan_after_invalidating_analysis(graph, verification)
    assert action_after_recovery("decision", plan, reverified={}) is ActionDecision.BLOCK


def test_f1_pinned_unbound_same_id_allow_result_opens_gate(chain):
    """PINNED: ALLOW results for checkpoints with the right IDs but unrelated payloads pass."""
    graph, verification = chain
    plan = _plan_after_invalidating_analysis(graph, verification)
    unrelated = {
        "analysis": verify_checkpoint(cp("analysis", ("source",), payload="unrelated")),
        "decision": verify_checkpoint(cp("decision", ("analysis",), payload="unrelated")),
    }
    # Neither result binds the checkpoint that the plan was computed from ...
    for node, result in unrelated.items():
        assert verify_verification_receipt(result, graph.get(node)) is False
    # ... yet the gate opens, because it checks only checkpoint_id and action.
    assert action_after_recovery("decision", plan, reverified=unrelated) is ActionDecision.ALLOW


def test_f1_pinned_hand_built_allow_result_opens_gate(chain):
    """PINNED: a REVIEW/BLOCK result with its action field rewritten to ALLOW passes."""
    graph, verification = chain
    plan = _plan_after_invalidating_analysis(graph, verification)
    forged: dict[str, VerificationResult] = {}
    for node in ("analysis", "decision"):
        honest = verify_checkpoint(graph.get(node), current_evidence={})
        assert honest.action is ActionDecision.BLOCK
        forged[node] = dataclasses.replace(honest, action=ActionDecision.ALLOW)
        # The rewritten result no longer matches its own receipt's verification digest.
        assert verify_verification_receipt(forged[node], graph.get(node)) is False
    assert action_after_recovery("decision", plan, reverified=forged) is ActionDecision.ALLOW


def test_f1_control_honest_non_allow_and_wrong_id_results_still_block(chain):
    graph, verification = chain
    plan = _plan_after_invalidating_analysis(graph, verification)
    honest_block = {
        node: verify_checkpoint(graph.get(node), current_evidence={})
        for node in ("analysis", "decision")
    }
    assert action_after_recovery("decision", plan, reverified=honest_block) is ActionDecision.BLOCK
    wrong_id = {
        "analysis": verify_checkpoint(cp("other")),
        "decision": verify_checkpoint(cp("decision", ("analysis",))),
    }
    assert action_after_recovery("decision", plan, reverified=wrong_id) is ActionDecision.BLOCK


def test_f1_context_rebuilt_checkpoint_results_do_not_bind_the_planned_graph(chain):
    """Why a naive fix is not enough: a correctly rebuilt checkpoint is a new payload.

    After ``analysis`` is recomputed under the same ID, its honest re-verification
    result binds the NEW checkpoint, not the one in the graph the plan came from.
    A binding check against the planning graph would therefore also reject the
    legitimate path. Any remediation has to say which checkpoint the result must
    bind (see the finding, options B and C).
    """
    graph, verification = chain
    plan = _plan_after_invalidating_analysis(graph, verification)
    rebuilt = DependencyGraph(
        [
            graph.get("source"),
            cp("analysis", ("source",), payload="recomputed"),
            cp("decision", ("analysis",), payload="recomputed"),
        ]
    )
    honest = {node: verify_checkpoint(rebuilt.get(node)) for node in ("analysis", "decision")}
    for node, result in honest.items():
        assert verify_verification_receipt(result, rebuilt.get(node)) is True
        assert verify_verification_receipt(result, graph.get(node)) is False
    assert action_after_recovery("decision", plan, reverified=honest) is ActionDecision.ALLOW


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
def test_f2_pinned_reusable_descendant_of_non_reusable_ancestor(ancestor_state, expected_reason):
    """PINNED: ``report`` is reusable and its gate opens although ``source`` is not reusable."""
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

    assert plan.requires_verification == ("source",)
    assert plan.reasons["source"] == expected_reason
    assert plan.reusable == ("report",)
    assert plan.blocked == ()
    assert "report" not in plan.reverification_requirements
    assert action_after_recovery("report", plan, reverified={}) is ActionDecision.ALLOW
    assert action_after_recovery("source", plan, reverified={}) is ActionDecision.BLOCK


def test_f2_pinned_also_holds_next_to_an_unrelated_invalidation():
    """PINNED: an invalidation elsewhere does not change F2 for an unaffected branch."""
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
    assert plan.requires_verification == ("source",)
    assert plan.reusable == ("report",)
    assert plan.blocked == ("other_child",)
    assert action_after_recovery("report", plan, reverified={}) is ActionDecision.ALLOW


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
