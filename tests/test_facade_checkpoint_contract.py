"""Pin the ``EvidenceBound.checkpoint`` contract of the facade (cloud night 2026-12-18).

No test asserted how the facade derives a checkpoint id, what a refused ``checkpoint()``
leaves behind, whether it copies caller data, or how it picks the event sink. These tests pin
what the current code does. Semantics are unchanged.

* The derived id is the first 24 hex characters of the ``checkpoint-id`` domain digest of
  agent, evidence (in order), output, ``depends_on``, the facade policy and ``operation_id``.
  It is the same on every facade with the same policy, so an identical step on one facade is
  refused unless its ``operation_id`` (or explicit id) differs.
* A refused ``checkpoint()`` raises ``ValueError`` before anything is registered or emitted.
  The duplicate-id check runs first.
* The evidence sequence is copied into a tuple, but ``output`` and evidence payloads are not
  copied. Mutating them after ``checkpoint()`` changes the stored checkpoint; a receipt issued
  before the mutation then fails integrity (``BLOCK``), so the change is caught only when the
  caller passes ``prior_receipt``.
* **Candidate finding (not in the register):** the sink is chosen with
  ``event_sink or NullEventSink()``. A sink object that is falsy (for example an empty
  ``list`` subclass with an ``emit`` method) is silently replaced, and its events are lost.
"""
from __future__ import annotations

from typing import Any

import pytest

from evidencebound import (
    ActionDecision,
    EvidenceBound,
    EvidenceRecord,
    IntegrityStatus,
    ListEventSink,
    NullEventSink,
    PolicyBinding,
    ProvenanceRecord,
)
from evidencebound.canonical import digest
from evidencebound.events import Event

POLICY = PolicyBinding("policy", "1")


def _ev(evidence_id: str = "e1", value: Any = 1) -> EvidenceRecord:
    provenance = ProvenanceRecord("src", f"urn:{evidence_id}")
    return EvidenceRecord(evidence_id, {"value": value}, provenance)


def _eb(sink: Any = None, policy: PolicyBinding = POLICY) -> EvidenceBound:
    return EvidenceBound(policy=policy, event_sink=sink)


# ---------------------------------------------------------------------------
# Derived checkpoint ids
# ---------------------------------------------------------------------------


def test_derived_id_is_the_truncated_checkpoint_id_domain_digest() -> None:
    evidence = [_ev("e1"), _ev("e2")]
    checkpoint = _eb().checkpoint(
        agent="a", evidence=evidence, output={"x": 1}, operation_id="op-1"
    )
    expected = digest(
        {
            "agent": "a",
            "evidence": [record.to_dict() for record in evidence],
            "output": {"x": 1},
            "depends_on": [],
            "policy": POLICY.to_dict(),
            "operation_id": "op-1",
        },
        domain="checkpoint-id",
    )[:24]
    assert checkpoint.checkpoint_id == expected
    assert len(checkpoint.checkpoint_id) == 24
    assert set(checkpoint.checkpoint_id) <= set("0123456789abcdef")


def test_derived_id_is_the_same_on_another_facade_with_the_same_policy() -> None:
    first = _eb().checkpoint(agent="a", evidence=[_ev()], output={"x": 1})
    second = _eb().checkpoint(agent="a", evidence=[_ev()], output={"x": 1})
    assert first.checkpoint_id == second.checkpoint_id


@pytest.mark.parametrize(
    "variant",
    [
        {"agent": "b"},
        {"output": {"x": 2}},
        {"evidence": [_ev(value=2)]},
        {"operation_id": "op-2"},
        {"policy": PolicyBinding("policy", "2")},
        {"policy": PolicyBinding("policy", "1", require_provenance=False)},
        {"policy": PolicyBinding("policy", "1", consequential=False)},
    ],
    ids=lambda variant: next(iter(variant)),
)
def test_every_derived_id_input_changes_the_id(variant: dict[str, Any]) -> None:
    base: dict[str, Any] = {"agent": "a", "evidence": [_ev()], "output": {"x": 1}}
    policy = variant.pop("policy", POLICY)
    reference = _eb().checkpoint(**base).checkpoint_id
    assert _eb(policy=policy).checkpoint(**{**base, **variant}).checkpoint_id != reference


def test_depends_on_changes_the_derived_id() -> None:
    eb = _eb()
    parent = eb.checkpoint(agent="p", evidence=[_ev()], output=0)
    without = _eb().checkpoint(agent="a", evidence=[_ev()], output=1).checkpoint_id
    with_parent = eb.checkpoint(
        agent="a", evidence=[_ev()], output=1, depends_on=[parent.checkpoint_id]
    ).checkpoint_id
    assert with_parent != without


def test_evidence_order_changes_the_derived_id() -> None:
    forward = _eb().checkpoint(agent="a", evidence=[_ev("e1"), _ev("e2")], output=1)
    backward = _eb().checkpoint(agent="a", evidence=[_ev("e2"), _ev("e1")], output=1)
    assert forward.checkpoint_id != backward.checkpoint_id


def test_identical_step_is_refused_on_one_facade_unless_operation_id_differs() -> None:
    eb = _eb()
    eb.checkpoint(agent="a", evidence=[_ev()], output=1)
    with pytest.raises(ValueError, match="duplicate checkpoint id"):
        eb.checkpoint(agent="a", evidence=[_ev()], output=1)
    retried = eb.checkpoint(agent="a", evidence=[_ev()], output=1, operation_id="retry-1")
    assert retried.operation_id == "retry-1"
    assert len(eb.graph().checkpoint_ids) == 2


def test_explicit_checkpoint_id_is_used_verbatim() -> None:
    checkpoint = _eb().checkpoint(
        agent="a", evidence=[_ev()], output=1, checkpoint_id="Not Hex / any text"
    )
    assert checkpoint.checkpoint_id == "Not Hex / any text"


# ---------------------------------------------------------------------------
# A refused checkpoint() has no side effects
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        # duplicate id is checked first, even when the evidence ids are duplicated too
        ({"checkpoint_id": "cp-1", "evidence": [_ev(), _ev()]}, "duplicate checkpoint id"),
        ({"checkpoint_id": "cp-2", "evidence": [_ev(), _ev()]}, "duplicate evidence ids"),
        # duplicate evidence ids are checked before unknown dependencies
        ({"checkpoint_id": "cp-2", "evidence": [_ev(), _ev()], "depends_on": ["nope"]},
         "duplicate evidence ids"),
        ({"checkpoint_id": "cp-2", "evidence": [_ev()], "depends_on": ["cp-1", "nope"]},
         r"unknown dependencies: \['nope'\]"),
    ],
)
def test_refused_checkpoint_registers_and_emits_nothing(
    kwargs: dict[str, Any], message: str
) -> None:
    sink = ListEventSink()
    eb = _eb(sink)
    eb.checkpoint(agent="a", evidence=[_ev()], output=0, checkpoint_id="cp-1")
    events_before = list(sink.events)
    with pytest.raises(ValueError, match=message):
        eb.checkpoint(agent="a", output=1, **kwargs)
    assert sink.events == events_before
    assert eb.graph().checkpoint_ids == ("cp-1",)


# ---------------------------------------------------------------------------
# Caller data: the evidence sequence is copied, payloads and output are not
# ---------------------------------------------------------------------------


def test_evidence_list_is_copied_into_a_tuple() -> None:
    evidence = [_ev()]
    checkpoint = _eb().checkpoint(agent="a", evidence=evidence, output=1)
    evidence.append(_ev("e2"))
    assert checkpoint.evidence == (_ev(),)


@pytest.mark.parametrize("target", ["output", "payload"])
def test_mutating_caller_data_after_checkpoint_is_caught_only_with_a_prior_receipt(
    target: str,
) -> None:
    eb = _eb()
    output: dict[str, Any] = {"x": 1}
    payload: dict[str, Any] = {"value": 1}
    record = EvidenceRecord("e1", payload, ProvenanceRecord("src", "urn:e1"))  # type: ignore[arg-type]
    checkpoint = eb.checkpoint(agent="a", evidence=[record], output=output)
    first = eb.verify(checkpoint)
    assert first.action is ActionDecision.ALLOW

    # The stored checkpoint shares the caller's objects.
    if target == "output":
        output["x"] = 2
        assert checkpoint.output == {"x": 2}
    else:
        payload["value"] = 2
        assert checkpoint.evidence[0].payload == {"value": 2}

    unbound = eb.verify(checkpoint)
    assert unbound.action is ActionDecision.ALLOW
    assert unbound.receipt.checkpoint_digest != first.receipt.checkpoint_digest

    bound = eb.verify(checkpoint, prior_receipt=first.receipt)
    assert bound.integrity is IntegrityStatus.FAILED
    assert bound.action is ActionDecision.BLOCK


# ---------------------------------------------------------------------------
# Event sink selection
# ---------------------------------------------------------------------------


def test_default_sink_is_a_null_sink_that_accepts_every_event() -> None:
    eb = _eb()
    assert isinstance(eb.events, NullEventSink)
    checkpoint = eb.checkpoint(agent="a", evidence=[], output=1)
    assert eb.verify(checkpoint).action is ActionDecision.BLOCK  # no evidence
    assert NullEventSink().emit(Event("anything", {})) is None


def test_truthy_custom_sink_is_kept_by_identity() -> None:
    sink = ListEventSink()
    assert _eb(sink).events is sink


class _ListSink(list):  # type: ignore[type-arg]
    """A sink that is also a list: falsy while it holds no event."""

    def emit(self, event: Event) -> None:
        self.append(event)


def test_pinned_falsy_custom_sink_is_replaced_and_its_events_are_lost() -> None:
    sink = _ListSink()
    eb = _eb(sink)
    assert eb.events is not sink
    assert isinstance(eb.events, NullEventSink)
    eb.verify(eb.checkpoint(agent="a", evidence=[_ev()], output=1))
    assert sink == []
    # The same sink is kept once it is truthy.
    sink.append(Event("seed", {}))
    assert _eb(sink).events is sink
