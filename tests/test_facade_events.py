"""T19 (night run, #80): the ``EvidenceBound`` facade and its event-sink contract.

These tests pin what ``EvidenceBound.checkpoint`` / ``verify`` / ``invalidate`` and
``run_guarded`` do when the event sink raises at each emit point, when ``verify`` gets a
foreign ``Checkpoint`` that reuses a registered ID, when ``invalidate`` gets an unknown ID,
and when a sink mutates ``Event.attributes``. They also pin the exact event sequence for
ALLOW, BLOCK and integrity-failed runs.

Semantics are unchanged. Observations that need an owner decision are G1-G3 in
``docs/findings/2026-12-16-facade-events.md`` and in ``docs/findings/README.md``.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from evidencebound import (
    ActionDecision,
    Checkpoint,
    EvidenceBound,
    EvidenceRecord,
    InvalidationReason,
    ListEventSink,
    PolicyBinding,
    ProvenanceRecord,
    VerificationResult,
    verify_verification_receipt,
)
from evidencebound.adapters.plain import run_guarded
from evidencebound.events import Event
from evidencebound.graph import GraphError

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


class SinkError(RuntimeError):
    """Raised by a deliberately failing sink."""


class RaisingSink:
    """Records every event, then raises on the first event named ``fail_on``."""

    def __init__(self, fail_on: str | None) -> None:
        self.fail_on = fail_on
        self.events: list[Event] = []

    def emit(self, event: Event) -> None:
        self.events.append(event)
        if event.name == self.fail_on:
            self.fail_on = None  # raise once, so a retry can be observed
            raise SinkError(event.name)


class MutatingSink:
    """Clears and poisons every attribute dict and every list value it receives."""

    def __init__(self) -> None:
        self.seen: list[tuple[str, dict[str, Any]]] = []

    def emit(self, event: Event) -> None:
        self.seen.append((event.name, {k: _copy(v) for k, v in event.attributes.items()}))
        for value in event.attributes.values():
            if isinstance(value, list):
                value.clear()
                value.append("poison")
        event.attributes.clear()
        event.attributes["checkpoint_id"] = "poison"


def _copy(value: Any) -> Any:
    return list(value) if isinstance(value, list) else value


def prov() -> ProvenanceRecord:
    return ProvenanceRecord("source", "urn:test")


def ev(value: int = 1, evidence_id: str = "e1") -> EvidenceRecord:
    return EvidenceRecord(evidence_id, {"value": value}, prov())


def no_prov(value: int = 1) -> EvidenceRecord:
    return EvidenceRecord("e1", {"value": value}, None)


POLICY = PolicyBinding("p", "1")


def facade(sink: Any = None) -> EvidenceBound:
    return EvidenceBound(policy=POLICY, event_sink=sink)


def names(events: list[Event]) -> list[str]:
    return [event.name for event in events]


def chain(eb: EvidenceBound) -> tuple[Checkpoint, Checkpoint, Checkpoint]:
    """root -> mid -> leaf, plus each verified ALLOW."""
    root = eb.checkpoint(agent="a", evidence=[ev(1)], output={"n": "root"}, checkpoint_id="root")
    mid = eb.checkpoint(
        agent="a", evidence=[ev(2)], output={"n": "mid"}, depends_on=["root"], checkpoint_id="mid"
    )
    side = eb.checkpoint(agent="a", evidence=[ev(3)], output={"n": "side"}, checkpoint_id="side")
    for cp in (root, mid, side):
        assert eb.verify(cp).action is ActionDecision.ALLOW
    return root, mid, side


# ---------------------------------------------------------------------------
# Exact event sequences (what holds)
# ---------------------------------------------------------------------------


def test_allow_run_emits_exactly_created_then_completed() -> None:
    sink = ListEventSink()
    eb = facade(sink)
    cp = eb.checkpoint(agent="a", evidence=[ev()], output={"x": 1}, checkpoint_id="c")
    result = eb.verify(cp)
    assert result.action is ActionDecision.ALLOW
    assert [(e.name, e.attributes) for e in sink.events] == [
        ("checkpoint_created", {"checkpoint_id": "c", "agent": "a"}),
        (
            "verification_completed",
            {"checkpoint_id": "c", "action": "ALLOW", "applicability": "VERIFIED"},
        ),
    ]


def test_block_run_emits_action_blocked_after_completed() -> None:
    sink = ListEventSink()
    eb = facade(sink)
    cp = eb.checkpoint(agent="a", evidence=[no_prov()], output={"x": 1}, checkpoint_id="c")
    result = eb.verify(cp)
    assert result.action is ActionDecision.BLOCK
    assert [(e.name, e.attributes) for e in sink.events] == [
        ("checkpoint_created", {"checkpoint_id": "c", "agent": "a"}),
        (
            "verification_completed",
            {"checkpoint_id": "c", "action": "BLOCK", "applicability": "BLOCKED"},
        ),
        ("action_blocked", {"checkpoint_id": "c", "decision": "BLOCK"}),
    ]


def test_review_required_run_emits_action_blocked_with_review_decision() -> None:
    sink = ListEventSink()
    eb = facade(sink)
    cp = eb.checkpoint(agent="a", evidence=[ev(1)], output={"x": 1}, checkpoint_id="c")
    result = eb.verify(cp, current_evidence={"e1": ev(2)})
    assert result.action is ActionDecision.REVIEW_REQUIRED
    assert names(sink.events) == ["checkpoint_created", "verification_completed", "action_blocked"]
    assert sink.events[-1].attributes == {"checkpoint_id": "c", "decision": "REVIEW_REQUIRED"}


def test_integrity_failed_run_emits_integrity_failed_then_action_blocked() -> None:
    sink = ListEventSink()
    eb = facade(sink)
    other = eb.checkpoint(agent="a", evidence=[ev(9)], output={"x": 9}, checkpoint_id="other")
    other_receipt = eb.verify(other).receipt
    cp = eb.checkpoint(agent="a", evidence=[ev()], output={"x": 1}, checkpoint_id="c")
    sink.events.clear()
    result = eb.verify(cp, prior_receipt=other_receipt)
    assert result.integrity.value == "FAILED"
    assert result.action is ActionDecision.BLOCK
    assert [(e.name, e.attributes) for e in sink.events] == [
        (
            "verification_completed",
            {"checkpoint_id": "c", "action": "BLOCK", "applicability": "BLOCKED"},
        ),
        ("integrity_failed", {"checkpoint_id": "c"}),
        ("action_blocked", {"checkpoint_id": "c", "decision": "BLOCK"}),
    ]


def test_invalidate_emits_started_radius_planned_with_plan_contents() -> None:
    sink = ListEventSink()
    eb = facade(sink)
    chain(eb)
    sink.events.clear()
    plan = eb.invalidate(
        checkpoint_id="root", reason=InvalidationReason.EVIDENCE_CHANGED, consequential={"mid"}
    )
    assert [(e.name, e.attributes) for e in sink.events] == [
        ("invalidation_started", {"checkpoint_id": "root", "reason": "evidence_changed"}),
        ("blast_radius_computed", {"checkpoint_id": "root", "affected": ["root", "mid"]}),
        (
            "recovery_planned",
            {
                "recompute": ["root", "mid"],
                "reusable": ["side"],
                "requires_verification": [],
                "blocked": ["mid"],
            },
        ),
    ]
    assert plan.recompute == ("root", "mid")
    assert plan.reusable == ("side",)


def test_run_guarded_emits_the_same_sequence_as_checkpoint_then_verify() -> None:
    sink = ListEventSink()
    eb = facade(sink)
    run = run_guarded(eb, agent="a", evidence=[ev()], worker=lambda: {"x": 1})
    assert run.verification.action is ActionDecision.ALLOW
    assert names(sink.events) == ["checkpoint_created", "verification_completed"]
    assert sink.events[0].attributes["checkpoint_id"] == run.checkpoint.checkpoint_id


def test_mutating_sink_cannot_change_results_plans_or_later_events() -> None:
    reference_sink = ListEventSink()
    reference = facade(reference_sink)
    chain(reference)
    ref_plan = reference.invalidate(
        checkpoint_id="root", reason=InvalidationReason.EVIDENCE_CHANGED
    )

    sink = MutatingSink()
    eb = facade(sink)
    root, mid, side = chain(eb)
    plan = eb.invalidate(checkpoint_id="root", reason=InvalidationReason.EVIDENCE_CHANGED)

    assert plan == ref_plan
    assert [(name, attrs) for name, attrs in sink.seen] == [
        (e.name, e.attributes) for e in reference_sink.events
    ]
    assert eb.graph().checkpoint_ids == ("mid", "root", "side")
    for cp in (root, mid, side):
        assert eb.graph().get(cp.checkpoint_id) is cp


# ---------------------------------------------------------------------------
# Sink raising at each emit point: what was already committed
# ---------------------------------------------------------------------------


def test_sink_raising_on_checkpoint_created_leaves_checkpoint_registered() -> None:
    sink = RaisingSink("checkpoint_created")
    eb = facade(sink)
    with pytest.raises(SinkError):
        eb.checkpoint(agent="a", evidence=[ev()], output={"x": 1})
    (registered,) = eb.graph().checkpoint_ids
    # Retrying the same call computes the same id and is now refused.
    with pytest.raises(ValueError, match="duplicate checkpoint id"):
        eb.checkpoint(agent="a", evidence=[ev()], output={"x": 1})
    # No verification was stored, so the orphan is never reusable.
    other = eb.checkpoint(agent="a", evidence=[ev(2)], output={"x": 2}, checkpoint_id="other")
    eb.verify(other)
    plan = eb.invalidate(checkpoint_id="other", reason=InvalidationReason.EVIDENCE_CHANGED)
    assert plan.reusable == ()
    assert plan.requires_verification == (registered,)
    assert plan.reasons[registered] == "verification_missing"
    # The caller can still reach the checkpoint through the graph and verify it.
    assert eb.verify(eb.graph().get(registered)).action is ActionDecision.ALLOW


@pytest.mark.parametrize("fail_on", ["verification_completed", "action_blocked"])
def test_sink_raising_in_verify_of_block_keeps_stored_block(fail_on: str) -> None:
    sink = RaisingSink(fail_on)
    eb = facade(sink)
    cp = eb.checkpoint(agent="a", evidence=[no_prov()], output={"x": 1}, checkpoint_id="c")
    eb.checkpoint(agent="a", evidence=[ev(2)], output={"x": 2}, checkpoint_id="other")
    with pytest.raises(SinkError):
        eb.verify(cp)
    after = names(sink.events)
    # A sink error on verification_completed means observers never see action_blocked.
    assert ("action_blocked" in after) is (fail_on == "action_blocked")
    plan = eb.invalidate(checkpoint_id="other", reason=InvalidationReason.EVIDENCE_CHANGED)
    assert plan.reusable == ()
    assert plan.reasons["c"] == "verification_block"


def test_sink_raising_on_integrity_failed_suppresses_action_blocked() -> None:
    sink = RaisingSink(None)
    eb = facade(sink)
    other = eb.checkpoint(agent="a", evidence=[ev(9)], output={"x": 9}, checkpoint_id="other")
    other_receipt = eb.verify(other).receipt
    cp = eb.checkpoint(agent="a", evidence=[ev()], output={"x": 1}, checkpoint_id="c")
    sink.events.clear()
    sink.fail_on = "integrity_failed"
    with pytest.raises(SinkError):
        eb.verify(cp, prior_receipt=other_receipt)
    assert names(sink.events) == ["verification_completed", "integrity_failed"]


def test_finding_g1_allow_stored_although_verify_raised() -> None:
    """G1: a sink error after the store means the caller sees an exception, yet the
    stored ALLOW is used for reuse by a later ``invalidate``."""
    sink = RaisingSink(None)
    eb = facade(sink)
    eb.checkpoint(agent="a", evidence=[ev(1)], output={"n": 1}, checkpoint_id="x")
    eb.checkpoint(agent="a", evidence=[ev(2)], output={"n": 2}, checkpoint_id="y")
    eb.verify(eb.graph().get("y"))
    sink.fail_on = "verification_completed"
    with pytest.raises(SinkError):
        eb.verify(eb.graph().get("x"))
    plan = eb.invalidate(checkpoint_id="y", reason=InvalidationReason.EVIDENCE_CHANGED)
    assert plan.reusable == ("x",)
    assert plan.recompute == ("y",)


def test_finding_g1_run_guarded_worker_ran_and_retry_is_refused() -> None:
    calls: list[int] = []

    def worker() -> dict[str, int]:
        calls.append(1)
        return {"x": 1}

    for fail_on in ("checkpoint_created", "verification_completed"):
        sink = RaisingSink(fail_on)
        eb = facade(sink)
        calls.clear()
        with pytest.raises(SinkError):
            run_guarded(eb, agent="a", evidence=[ev()], worker=worker)
        assert calls == [1]
        assert len(eb.graph().checkpoint_ids) == 1
        with pytest.raises(ValueError, match="duplicate checkpoint id"):
            run_guarded(eb, agent="a", evidence=[ev()], worker=worker)
        assert calls == [1, 1]  # the worker ran again before the refusal


@pytest.mark.parametrize(
    "fail_on", ["invalidation_started", "blast_radius_computed", "recovery_planned"]
)
def test_sink_raising_in_invalidate_changes_no_state(fail_on: str) -> None:
    sink = RaisingSink(None)
    eb = facade(sink)
    chain(eb)
    reference = eb.invalidate(checkpoint_id="root", reason=InvalidationReason.EVIDENCE_CHANGED)
    sink.fail_on = fail_on
    with pytest.raises(SinkError):
        eb.invalidate(checkpoint_id="root", reason=InvalidationReason.EVIDENCE_CHANGED)
    # invalidate keeps no state of its own; a retry returns the same plan.
    retry = eb.invalidate(checkpoint_id="root", reason=InvalidationReason.EVIDENCE_CHANGED)
    assert retry == reference


# ---------------------------------------------------------------------------
# invalidate with an unknown id
# ---------------------------------------------------------------------------


def test_finding_g3_unknown_invalidation_id_raises_after_started_event() -> None:
    sink = ListEventSink()
    eb = facade(sink)
    chain(eb)
    sink.events.clear()
    with pytest.raises(GraphError, match="unknown checkpoint: nope"):
        eb.invalidate(checkpoint_id="nope", reason=InvalidationReason.EVIDENCE_CHANGED)
    assert issubclass(GraphError, ValueError)
    assert [(e.name, e.attributes) for e in sink.events] == [
        ("invalidation_started", {"checkpoint_id": "nope", "reason": "evidence_changed"}),
    ]


def test_unknown_invalidation_id_on_empty_facade_raises() -> None:
    eb = facade()
    with pytest.raises(GraphError):
        eb.invalidate(checkpoint_id="nope", reason=InvalidationReason.WORKER_FAILED)


# ---------------------------------------------------------------------------
# verify with a foreign Checkpoint that reuses a registered id
# ---------------------------------------------------------------------------


def foreign_of(registered: Checkpoint) -> Checkpoint:
    return replace(registered, output={"n": "forged"})


def test_finding_g2_foreign_same_id_allow_replaces_stored_result_but_never_binds() -> None:
    """G2: the hypothesis that a foreign same-ID checkpoint replaces the stored
    verification is confirmed. It does not fail open: the plan re-checks the
    receipt against the registered checkpoint, so the honest ALLOW is lost
    (a downgrade) and the forged one is not reused."""
    sink = ListEventSink()
    eb = facade(sink)
    root, mid, side = chain(eb)
    honest = eb._verification["side"]  # noqa: SLF001 - pinning internal state
    foreign = foreign_of(side)
    assert foreign != side and foreign.checkpoint_id == "side"

    sink.events.clear()
    forged_result = eb.verify(foreign)
    assert forged_result.action is ActionDecision.ALLOW
    # The event reports ALLOW under the registered id.
    assert sink.events[0].attributes == {
        "checkpoint_id": "side",
        "action": "ALLOW",
        "applicability": "VERIFIED",
    }
    stored = eb._verification["side"]  # noqa: SLF001
    assert stored is forged_result and stored is not honest
    assert not verify_verification_receipt(stored, eb.graph().get("side"))
    assert eb.graph().get("side") is side  # the graph itself is untouched

    plan = eb.invalidate(checkpoint_id="root", reason=InvalidationReason.EVIDENCE_CHANGED)
    assert "side" not in plan.reusable
    assert plan.requires_verification == ("side",)
    assert plan.reasons["side"] == "verification_binding_invalid"

    # Re-verifying the registered checkpoint restores reuse.
    eb.verify(side)
    plan = eb.invalidate(checkpoint_id="root", reason=InvalidationReason.EVIDENCE_CHANGED)
    assert plan.reusable == ("side",)


def test_foreign_same_id_checkpoint_cannot_make_a_blocked_checkpoint_reusable() -> None:
    eb = facade()
    registered = eb.checkpoint(
        agent="a", evidence=[no_prov()], output={"x": 1}, checkpoint_id="c"
    )
    eb.checkpoint(agent="a", evidence=[ev(2)], output={"x": 2}, checkpoint_id="other")
    assert eb.verify(registered).action is ActionDecision.BLOCK
    foreign = replace(registered, evidence=(ev(),))
    assert eb.verify(foreign).action is ActionDecision.ALLOW
    plan = eb.invalidate(checkpoint_id="other", reason=InvalidationReason.EVIDENCE_CHANGED)
    assert plan.reusable == ()
    assert plan.reasons["c"] == "verification_binding_invalid"


def test_foreign_checkpoint_with_unregistered_id_is_stored_but_ignored_by_plans() -> None:
    eb = facade()
    root, mid, side = chain(eb)
    stray = replace(side, checkpoint_id="stray")
    assert eb.verify(stray).action is ActionDecision.ALLOW
    assert "stray" not in eb.graph().checkpoint_ids
    plan = eb.invalidate(checkpoint_id="root", reason=InvalidationReason.EVIDENCE_CHANGED)
    assert "stray" not in plan.reusable + plan.requires_verification + plan.recompute
    assert plan.reusable == ("side",)


def test_hand_built_allow_result_in_store_is_not_reused() -> None:
    eb = facade()
    root, mid, side = chain(eb)
    honest: VerificationResult = eb._verification["side"]  # noqa: SLF001
    forged = replace(honest, reasons=("forged",))
    eb._verification["side"] = forged  # noqa: SLF001
    plan = eb.invalidate(checkpoint_id="root", reason=InvalidationReason.EVIDENCE_CHANGED)
    assert plan.reusable == ()
    assert plan.reasons["side"] == "verification_binding_invalid"
