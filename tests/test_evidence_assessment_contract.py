"""Pin the evidence-assessment contract of ``verification.py`` (cloud night 2026-12-18).

``evidence_digest`` is exported but no test named it, and ``assess_evidence`` was only
reached through ``verify_checkpoint`` with one state at a time. These tests pin what the
current code does. Semantics are unchanged.

* ``evidence_digest`` covers the payload only, under the ``evidence`` domain. The evidence
  id, provenance, ``observed_at``, ``valid_until`` and ``explicitly_refuted`` are not part of
  it, so changing only them in the current record still assesses ``UNCHANGED``.
* State precedence in ``assess_evidence``: ``MISSING`` (no current record, other id, or
  ``payload is None``) before ``REFUTED`` before ``STALE`` before ``UNCHANGED``/``CHANGED``.
  ``STALE`` needs an explicit ``now``.
* With ``current_evidence`` supplied, only the *current* record's ``valid_until`` counts; the
  snapshot's own expiry is not consulted.
* ``NEW`` assessments come after the snapshot assessments, sorted by id, with no snapshot
  digest.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone

import pytest

from evidencebound import (
    ActionDecision,
    Checkpoint,
    EvidenceRecord,
    EvidenceState,
    PolicyBinding,
    ProvenanceRecord,
    evidence_digest,
    verify_checkpoint,
)
from evidencebound.canonical import digest
from evidencebound.verification import assess_evidence

NOW = datetime(2030, 1, 1, tzinfo=timezone.utc)
PAST = "2029-12-31T23:59:59+00:00"
FUTURE = "2031-01-01T00:00:00+00:00"


def _prov(source: str = "src", locator: str = "urn:src:1") -> ProvenanceRecord:
    return ProvenanceRecord(source, locator)


def _ev(evidence_id: str = "e1", payload: object = None, **kw: object) -> EvidenceRecord:
    if payload is None:
        payload = {"value": evidence_id}
    return EvidenceRecord(evidence_id, payload, kw.pop("provenance", _prov()), **kw)  # type: ignore[arg-type]


def _checkpoint(*evidence: EvidenceRecord) -> Checkpoint:
    return Checkpoint(
        checkpoint_id="cp-1",
        agent="agent",
        evidence=evidence or (_ev(),),
        output={"answer": 1},
        policy=PolicyBinding("policy", "1"),
    )


# ---------------------------------------------------------------------------
# evidence_digest
# ---------------------------------------------------------------------------


def test_evidence_digest_is_none_only_for_a_none_payload() -> None:
    assert evidence_digest(EvidenceRecord("e1", None, _prov())) is None
    for payload in (False, 0, "", [], {}):
        value = evidence_digest(EvidenceRecord("e1", payload, _prov()))
        assert value is not None and len(value) == 64


def test_evidence_digest_is_the_evidence_domain_digest_of_the_payload() -> None:
    payload = {"b": [1, "x", None], "a": {"nested": True}}
    record = EvidenceRecord("e1", payload, _prov())
    assert evidence_digest(record) == digest(payload, domain="evidence")
    # Domain separation: the same value under another domain gives another digest.
    assert evidence_digest(record) != digest(payload, domain="checkpoint")
    # Key order does not matter (EBCJ-1 sorts keys).
    reordered = EvidenceRecord("e1", {"a": {"nested": True}, "b": [1, "x", None]}, _prov())
    assert evidence_digest(reordered) == evidence_digest(record)


@pytest.mark.parametrize(
    "change",
    [
        {"evidence_id": "other-id"},
        {"provenance": None},
        {"provenance": ProvenanceRecord("another-source", "urn:other", "2020-01-01T00:00:00Z")},
        {"observed_at": "2020-01-01T00:00:00Z"},
        {"valid_until": PAST},
        {"explicitly_refuted": True},
    ],
    ids=lambda change: next(iter(change)),
)
def test_evidence_digest_ignores_everything_but_the_payload(change: dict[str, object]) -> None:
    record = _ev()
    assert evidence_digest(replace(record, **change)) == evidence_digest(record)  # type: ignore[arg-type]


def test_any_payload_change_changes_the_digest() -> None:
    base = evidence_digest(_ev(payload={"value": 1}))
    for payload in ({"value": 2}, {"value": "1"}, {"value": True}, {"value": [1]}, [1]):
        assert evidence_digest(_ev(payload=payload)) != base


# ---------------------------------------------------------------------------
# assess_evidence: state precedence
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("current", "now", "state", "reason"),
    [
        (None, NOW, EvidenceState.MISSING, "current evidence is missing"),
        (
            _ev("other"),
            NOW,
            EvidenceState.MISSING,
            "current evidence identity does not match the protected snapshot",
        ),
        # payload None is MISSING even when the record also says refuted or expired.
        (
            EvidenceRecord("e1", None, _prov(), valid_until=PAST, explicitly_refuted=True),
            NOW,
            EvidenceState.MISSING,
            "current evidence is missing",
        ),
        # REFUTED beats STALE and CHANGED.
        (
            _ev(payload={"value": "changed"}, valid_until=PAST, explicitly_refuted=True),
            NOW,
            EvidenceState.REFUTED,
            "current evidence explicitly refutes the snapshot",
        ),
        # REFUTED even when the payload is identical.
        (_ev(explicitly_refuted=True), NOW, EvidenceState.REFUTED, None),
        # STALE beats CHANGED.
        (
            _ev(payload={"value": "changed"}, valid_until=PAST),
            NOW,
            EvidenceState.STALE,
            "current evidence is past valid_until",
        ),
        # Without now, nothing is STALE: the payload decides.
        (_ev(payload={"value": "changed"}, valid_until=PAST), None, EvidenceState.CHANGED, None),
        (_ev(valid_until=PAST), None, EvidenceState.UNCHANGED, None),
        (_ev(valid_until=FUTURE), NOW, EvidenceState.UNCHANGED, None),
        (
            _ev(payload={"value": "changed"}),
            NOW,
            EvidenceState.CHANGED,
            "current evidence digest differs from the protected snapshot",
        ),
    ],
)
def test_assess_evidence_state_precedence(
    current: EvidenceRecord | None,
    now: datetime | None,
    state: EvidenceState,
    reason: str | None,
) -> None:
    snapshot = _ev()
    assessment = assess_evidence(snapshot, current, now=now)
    assert assessment.evidence_id == "e1"
    assert assessment.state is state
    assert assessment.snapshot_digest == evidence_digest(snapshot)
    if state is EvidenceState.MISSING:
        assert assessment.current_digest is None
    else:
        assert current is not None
        assert assessment.current_digest == evidence_digest(current)
    if reason is not None:
        assert assessment.reason == reason


def test_snapshot_without_payload_and_current_without_payload_is_missing() -> None:
    snapshot = EvidenceRecord("e1", None, _prov())
    assessment = assess_evidence(snapshot, snapshot, now=None)
    assert assessment.state is EvidenceState.MISSING
    assert assessment.snapshot_digest is None
    assert assessment.current_digest is None


def test_snapshot_without_payload_and_current_with_payload_is_changed() -> None:
    assessment = assess_evidence(EvidenceRecord("e1", None, _prov()), _ev(), now=None)
    assert assessment.state is EvidenceState.CHANGED
    assert assessment.snapshot_digest is None


# ---------------------------------------------------------------------------
# verify_checkpoint: what the assessment contract means for the decision
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "change",
    [
        {"provenance": ProvenanceRecord("another-source", "urn:other:2")},
        {"observed_at": "2031-06-01T00:00:00Z"},
        {"valid_until": FUTURE},
    ],
    ids=lambda change: next(iter(change)),
)
def test_metadata_only_change_in_current_evidence_still_allows(change: dict[str, object]) -> None:
    snapshot = _ev()
    current = replace(snapshot, **change)  # type: ignore[arg-type]
    result = verify_checkpoint(_checkpoint(snapshot), current_evidence={"e1": current}, now=NOW)
    assert result.action is ActionDecision.ALLOW
    assert [item.state for item in result.evidence] == [EvidenceState.UNCHANGED]


def test_only_the_current_records_valid_until_counts_when_current_evidence_is_given() -> None:
    expired_snapshot = _ev(valid_until=PAST)
    cp = _checkpoint(expired_snapshot)
    # The snapshot itself is checked when no current evidence is given ...
    assert verify_checkpoint(cp, now=NOW).evidence[0].state is EvidenceState.STALE
    # ... but a current record without valid_until (or a future one) is not stale.
    for current in (_ev(), _ev(valid_until=FUTURE)):
        result = verify_checkpoint(cp, current_evidence={"e1": current}, now=NOW)
        assert result.evidence[0].state is EvidenceState.UNCHANGED
        assert result.action is ActionDecision.ALLOW


def test_new_evidence_is_appended_sorted_without_a_snapshot_digest() -> None:
    snapshot = _ev("m")
    current = {
        "m": snapshot,
        "z": _ev("z"),
        "a": _ev("a"),
        "k": EvidenceRecord("k", None, _prov()),
    }
    result = verify_checkpoint(_checkpoint(snapshot), current_evidence=current, now=NOW)
    assert [(item.evidence_id, item.state) for item in result.evidence] == [
        ("m", EvidenceState.UNCHANGED),
        ("a", EvidenceState.NEW),
        ("k", EvidenceState.NEW),
        ("z", EvidenceState.NEW),
    ]
    new = [item for item in result.evidence if item.state is EvidenceState.NEW]
    assert all(item.snapshot_digest is None for item in new)
    assert [item.current_digest for item in new] == [
        evidence_digest(current["a"]),
        None,
        evidence_digest(current["z"]),
    ]
    # NEW asks for review; it never allows and never blocks by itself.
    assert result.action is ActionDecision.REVIEW_REQUIRED


def test_assessment_is_deterministic_and_bound_into_the_receipt() -> None:
    snapshot = _ev()
    changed = _ev(payload={"value": "changed"})
    first = verify_checkpoint(_checkpoint(snapshot), current_evidence={"e1": changed}, now=NOW)
    second = verify_checkpoint(_checkpoint(snapshot), current_evidence={"e1": changed}, now=NOW)
    assert first == second
    assert first.receipt.verification_digest == second.receipt.verification_digest
    unchanged = verify_checkpoint(_checkpoint(snapshot), current_evidence={"e1": snapshot}, now=NOW)
    assert unchanged.receipt.checkpoint_digest == first.receipt.checkpoint_digest
    assert unchanged.receipt.verification_digest != first.receipt.verification_digest
