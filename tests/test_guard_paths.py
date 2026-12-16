"""T23 (night run, #80): drive the core library's fail-closed guards that no test reached.

A stdlib ``sys.monitoring`` census of the full suite (EXTEND session after T22) showed
these lines / branch directions in ``src/evidencebound`` were never executed:

* ``api.py``: facade ``checkpoint`` with an unknown ``depends_on``; facade ``verify`` with an
  explicit ``expected_policy``;
* ``graph.py``: ``descendants`` / ``ancestors`` / ``get`` with an unknown ID;
* ``models.py``: ``ProvenanceRecord.to_dict``;
* ``signing.py``: a legacy unsigned ``ProofReceipt`` whose binding is invalid; a signature
  string that decodes to empty bytes;
* ``verification.py``: ``provenance is None`` on snapshot / current evidence;
  ``receipt_version != "1"``; ``verify_verification_receipt`` with a mismatched
  ``checkpoint_id``.

Each test pins the current fail-closed behaviour. Semantics are unchanged.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from typing import Any

import pytest

from evidencebound import (
    ActionDecision,
    ApplicabilityStatus,
    Checkpoint,
    EvidenceBound,
    EvidenceRecord,
    GraphError,
    ListEventSink,
    PolicyBinding,
    ProofReceipt,
    ProvenanceRecord,
    SignatureCheck,
    SignatureCheckStatus,
    SignedProofReceipt,
    SignedReceiptStatus,
    VerificationResult,
    verify_checkpoint,
    verify_receipt,
    verify_signed_receipt,
    verify_verification_receipt,
)
from evidencebound.graph import DependencyGraph

POLICY = PolicyBinding("policy.guard", "1")


def _prov(source: str = "src") -> ProvenanceRecord:
    return ProvenanceRecord(source=source, locator=f"{source}#1")


def _ev(
    evidence_id: str = "e1", payload: Any = None, *, provenance: Any = "default"
) -> EvidenceRecord:
    return EvidenceRecord(
        evidence_id,
        {"v": evidence_id} if payload is None else payload,
        _prov() if provenance == "default" else provenance,
    )


def _checkpoint(
    checkpoint_id: str = "cp1",
    *,
    evidence: tuple[EvidenceRecord, ...] | None = None,
    policy: PolicyBinding = POLICY,
    depends_on: tuple[str, ...] = (),
) -> Checkpoint:
    return Checkpoint(
        checkpoint_id,
        "agent",
        (_ev(),) if evidence is None else evidence,
        {"out": checkpoint_id},
        policy,
        depends_on,
    )


class MustNotBeCalledVerifier:
    """A ``ReceiptVerifier`` that fails the test if the code path consults it."""

    def __init__(self) -> None:
        self.calls = 0

    def verify(
        self, *, algorithm: str, key_id: str, message: bytes, signature: bytes
    ) -> SignatureCheck:
        self.calls += 1
        return SignatureCheck(SignatureCheckStatus.VERIFIED, None, "must not be reached")


# ---------------------------------------------------------------------------
# api.py: facade checkpoint with unknown depends_on
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("depends_on", [("ghost",), ("known", "ghost"), ("ghost", "zzz")])
def test_facade_checkpoint_with_unknown_dependency_raises_and_registers_nothing(
    depends_on: tuple[str, ...],
) -> None:
    sink = ListEventSink()
    eb = EvidenceBound(policy=POLICY, event_sink=sink)
    eb.checkpoint(agent="a", evidence=[_ev()], output="x", checkpoint_id="known")
    events_before = list(sink.events)

    with pytest.raises(ValueError, match="unknown dependencies"):
        eb.checkpoint(
            agent="a", evidence=[_ev()], output="y", depends_on=depends_on, checkpoint_id="child"
        )

    assert eb.graph().checkpoint_ids == ("known",)
    assert sink.events == events_before  # no checkpoint_created for the rejected call
    # Nothing was registered, so the same ID is free for a valid retry.
    retried = eb.checkpoint(
        agent="a", evidence=[_ev()], output="y", depends_on=("known",), checkpoint_id="child"
    )
    assert retried.depends_on == ("known",)
    assert eb.graph().checkpoint_ids == ("child", "known")


def test_facade_unknown_dependency_message_lists_only_missing_ids_sorted() -> None:
    eb = EvidenceBound(policy=POLICY)
    eb.checkpoint(agent="a", evidence=[_ev()], output="x", checkpoint_id="known")
    with pytest.raises(ValueError) as info:
        eb.checkpoint(agent="a", evidence=[_ev()], output="y", depends_on=["z", "known", "b"])
    assert str(info.value) == "unknown dependencies: ['b', 'z']"


# ---------------------------------------------------------------------------
# api.py: facade verify with an explicit expected_policy
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "expected",
    [
        PolicyBinding("policy.other", "1"),
        PolicyBinding("policy.guard", "2"),
        PolicyBinding("policy.other", "9"),
    ],
)
def test_facade_verify_with_a_different_expected_policy_requires_review(
    expected: PolicyBinding,
) -> None:
    sink = ListEventSink()
    eb = EvidenceBound(policy=POLICY, event_sink=sink)
    cp = eb.checkpoint(agent="a", evidence=[_ev()], output="x", checkpoint_id="cp")

    result = eb.verify(cp, expected_policy=expected)

    assert result.policy_compatible is False
    assert result.action is ActionDecision.REVIEW_REQUIRED
    assert result.applicability is ApplicabilityStatus.REVIEW_REQUIRED
    assert "checkpoint policy binding does not match expected policy" in result.reasons
    assert [e.name for e in sink.events][-1] == "action_blocked"
    # The facade did not silently substitute its own policy: the default call still allows.
    assert eb.verify(cp).action is ActionDecision.ALLOW


@pytest.mark.parametrize(
    "expected",
    [
        PolicyBinding("policy.guard", "1"),
        # Only policy_id and version are compared; the flags are not part of compatibility.
        PolicyBinding("policy.guard", "1", require_provenance=False, consequential=False),
    ],
)
def test_facade_verify_with_an_equal_expected_policy_allows(expected: PolicyBinding) -> None:
    eb = EvidenceBound(policy=POLICY)
    cp = eb.checkpoint(agent="a", evidence=[_ev()], output="x", checkpoint_id="cp")
    result = eb.verify(cp, expected_policy=expected)
    assert result.policy_compatible is True
    assert result.action is ActionDecision.ALLOW


def test_facade_explicit_expected_policy_overrides_the_facade_policy() -> None:
    """A checkpoint built under another policy is ALLOWed when the caller expects that policy."""
    other = PolicyBinding("policy.other", "1")
    eb = EvidenceBound(policy=POLICY)
    foreign = _checkpoint("foreign", policy=other)
    assert eb.verify(foreign).action is ActionDecision.REVIEW_REQUIRED
    assert eb.verify(foreign, expected_policy=other).action is ActionDecision.ALLOW


# ---------------------------------------------------------------------------
# graph.py: unknown IDs
# ---------------------------------------------------------------------------


def _graph() -> DependencyGraph:
    return DependencyGraph(
        [_checkpoint("root"), _checkpoint("leaf", depends_on=("root",))]
    )


@pytest.mark.parametrize("method", ["descendants", "ancestors", "get"])
@pytest.mark.parametrize("unknown", ["ghost", "", "ROOT", "root "])
def test_graph_lookup_with_unknown_id_raises_graph_error(method: str, unknown: str) -> None:
    graph = _graph()
    with pytest.raises(GraphError, match="unknown checkpoint"):
        getattr(graph, method)(unknown)


def test_graph_get_unknown_id_error_is_not_a_bare_key_error() -> None:
    with pytest.raises(GraphError) as info:
        _graph().get("ghost")
    assert isinstance(info.value, ValueError)
    assert isinstance(info.value.__cause__, KeyError)


def test_graph_known_ids_still_resolve() -> None:
    graph = _graph()
    assert graph.descendants("root") == ("leaf",)
    assert graph.ancestors("leaf") == ("root",)
    assert graph.get("leaf").depends_on == ("root",)


def test_facade_graph_rejects_unknown_ids_the_same_way() -> None:
    eb = EvidenceBound(policy=POLICY)
    eb.checkpoint(agent="a", evidence=[_ev()], output="x", checkpoint_id="only")
    graph = eb.graph()
    for method in ("descendants", "ancestors", "get"):
        with pytest.raises(GraphError):
            getattr(graph, method)("ghost")


# ---------------------------------------------------------------------------
# models.py: ProvenanceRecord.to_dict
# ---------------------------------------------------------------------------


def test_provenance_record_to_dict_round_trips_and_matches_the_evidence_form() -> None:
    record = ProvenanceRecord(
        source="s",
        locator="s#1",
        retrieved_at="2026-12-16T00:00:00+00:00",
        content_type="application/json",
        metadata={"k": [1, {"n": None}], "flag": True},
    )
    data = record.to_dict()
    assert data == {
        "source": "s",
        "locator": "s#1",
        "retrieved_at": "2026-12-16T00:00:00+00:00",
        "content_type": "application/json",
        "metadata": {"k": [1, {"n": None}], "flag": True},
    }
    assert ProvenanceRecord(**data) == record
    assert EvidenceRecord("e", 1, record).to_dict()["provenance"] == data


def test_provenance_record_to_dict_is_a_copy() -> None:
    record = ProvenanceRecord(source="s", metadata={"k": [1]})
    data = record.to_dict()
    data["metadata"]["k"].append(2)
    data["source"] = "changed"
    assert record.metadata == {"k": [1]}
    assert record.source == "s"


def test_provenance_record_defaults_to_dict() -> None:
    assert ProvenanceRecord(source=None).to_dict() == {
        "source": None,
        "locator": None,
        "retrieved_at": None,
        "content_type": None,
        "metadata": {},
    }


# ---------------------------------------------------------------------------
# signing.py: legacy unsigned ProofReceipt with invalid binding
# ---------------------------------------------------------------------------


def _verified(checkpoint: Checkpoint) -> VerificationResult:
    result = verify_checkpoint(checkpoint)
    assert result.action is ActionDecision.ALLOW
    return result


def test_legacy_receipt_for_another_checkpoint_is_invalid_binding() -> None:
    cp_a, cp_b = _checkpoint("a"), _checkpoint("b")
    receipt_a = _verified(cp_a).receipt
    verifier = MustNotBeCalledVerifier()

    outcome = verify_signed_receipt(receipt_a, cp_b, verifier)

    assert outcome.status is SignedReceiptStatus.INVALID_BINDING
    assert (outcome.verified, outcome.signature_valid, outcome.binding_valid) == (
        False,
        False,
        False,
    )
    assert outcome.key_state is None
    assert "does not bind" in outcome.reason
    assert verifier.calls == 0


@pytest.mark.parametrize(
    "field,value",
    [
        ("checkpoint_digest", "0" * 64),
        ("verification_digest", "not-hex"),
        ("policy_id", "policy.other"),
        ("policy_version", "2"),
        ("canonicalization_version", "EBCJ-0"),
        ("receipt_version", "2"),
    ],
)
def test_legacy_receipt_with_one_mutated_field_is_invalid_binding(field: str, value: str) -> None:
    cp = _checkpoint()
    receipt = replace(_verified(cp).receipt, **{field: value})
    outcome = verify_signed_receipt(receipt, cp, MustNotBeCalledVerifier())
    assert outcome.status is SignedReceiptStatus.INVALID_BINDING
    assert outcome.verified is False and outcome.binding_valid is False


def test_legacy_receipt_with_a_result_that_carries_another_receipt_is_invalid_binding() -> None:
    cp = _checkpoint()
    result = _verified(cp)
    other_receipt = _verified(_checkpoint("other")).receipt
    outcome = verify_signed_receipt(
        result.receipt, cp, MustNotBeCalledVerifier(),
        verification_result=replace(result, receipt=other_receipt),
    )
    assert outcome.status is SignedReceiptStatus.INVALID_BINDING
    assert outcome.binding_valid is False


@pytest.mark.parametrize(
    "change",
    [
        {"action": ActionDecision.BLOCK},
        {"applicability": ApplicabilityStatus.BLOCKED},
        {"provenance_complete": False},
        {"policy_compatible": False},
        {"reasons": ("forged",)},
        {"evidence": ()},
    ],
)
def test_legacy_receipt_with_a_rewritten_result_is_invalid_binding(change: dict[str, Any]) -> None:
    """The receipt matches the result's receipt, but the result's body no longer matches it."""
    cp = _checkpoint()
    result = _verified(cp)
    outcome = verify_signed_receipt(
        result.receipt, cp, MustNotBeCalledVerifier(),
        verification_result=replace(result, **change),
    )
    assert outcome.status is SignedReceiptStatus.INVALID_BINDING
    assert outcome.status not in {SignedReceiptStatus.UNSIGNED, SignedReceiptStatus.VERIFIED}


def test_legacy_receipt_with_valid_binding_stays_unsigned_not_verified() -> None:
    """Control: the honest legacy case is UNSIGNED, which is still not verified."""
    cp = _checkpoint()
    result = _verified(cp)
    for kwargs in ({}, {"verification_result": result}):
        outcome = verify_signed_receipt(result.receipt, cp, MustNotBeCalledVerifier(), **kwargs)
        assert outcome.status is SignedReceiptStatus.UNSIGNED
        assert outcome.binding_valid is True and outcome.verified is False


# ---------------------------------------------------------------------------
# signing.py: signature that decodes to empty bytes
# ---------------------------------------------------------------------------


def test_signature_that_decodes_to_empty_bytes_is_rejected_before_the_verifier() -> None:
    cp = _checkpoint()
    result = _verified(cp)
    envelope = SignedProofReceipt(result.receipt, "ed25519", "key-1", signature="")
    verifier = MustNotBeCalledVerifier()

    outcome = verify_signed_receipt(envelope, cp, verifier, verification_result=result)

    assert outcome.status is SignedReceiptStatus.INVALID_SIGNATURE
    assert (outcome.verified, outcome.signature_valid, outcome.binding_valid) == (
        False,
        False,
        False,
    )
    assert outcome.reason == "signature encoding is malformed or empty"
    assert verifier.calls == 0


@pytest.mark.parametrize("signature", ["=", "==", "===", "===="])
def test_padding_only_signatures_are_rejected_before_the_verifier(signature: str) -> None:
    cp = _checkpoint()
    envelope = SignedProofReceipt(_verified(cp).receipt, "ed25519", "key-1", signature=signature)
    verifier = MustNotBeCalledVerifier()
    outcome = verify_signed_receipt(envelope, cp, verifier)
    assert outcome.status is SignedReceiptStatus.INVALID_SIGNATURE
    assert verifier.calls == 0


# T24 census: the ``except (UnicodeEncodeError, ValueError, binascii.Error)`` in
# ``_decode_signature`` does not always match. A non-``str`` signature has no
# ``.encode`` (``bytes`` neither), so ``AttributeError`` escapes. It still fails
# closed: no result is returned and the verifier is never called (cf. V4).
@pytest.mark.parametrize("signature", [12345, b"AAAA", None, ["AAAA"], 1.5])
def test_non_str_signature_raises_before_the_verifier(signature: object) -> None:
    cp = _checkpoint()
    envelope = SignedProofReceipt(
        _verified(cp).receipt, "ed25519", "key-1", signature=signature  # type: ignore[arg-type]
    )
    verifier = MustNotBeCalledVerifier()
    with pytest.raises(AttributeError):
        verify_signed_receipt(envelope, cp, verifier)
    assert verifier.calls == 0


# ---------------------------------------------------------------------------
# verification.py: valid_until with an explicit now (T24 census, deterministic)
# ---------------------------------------------------------------------------

_NOW = datetime(2030, 1, 1, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    ("valid_until", "action"),
    [
        (None, ActionDecision.ALLOW),  # now given, no expiry: not stale
        ("2030-01-01T00:00:00+00:00", ActionDecision.ALLOW),  # equal to now: not past
        ("2031-01-01T00:00:00Z", ActionDecision.ALLOW),
        ("2029-12-31T23:59:59+00:00", ActionDecision.REVIEW_REQUIRED),  # past: STALE (SPEC §4)
    ],
)
@pytest.mark.parametrize("where", ["snapshot", "current"])
def test_valid_until_with_explicit_now(
    valid_until: str | None, action: ActionDecision, where: str
) -> None:
    evidence = EvidenceRecord("e1", {"v": "e1"}, _prov(), valid_until=valid_until)
    if where == "snapshot":
        result = verify_checkpoint(_checkpoint(evidence=(evidence,)), now=_NOW)
    else:
        plain = EvidenceRecord("e1", {"v": "e1"}, _prov())
        result = verify_checkpoint(
            _checkpoint(evidence=(plain,)), current_evidence={"e1": evidence}, now=_NOW
        )
    assert result.action is action
    expected_state = "STALE" if action is ActionDecision.REVIEW_REQUIRED else None
    states = {assessment.state.value for assessment in result.evidence}
    if expected_state:
        assert states == {expected_state}
    else:
        assert "STALE" not in states


# ---------------------------------------------------------------------------
# verification.py: provenance=None
# ---------------------------------------------------------------------------


def test_snapshot_evidence_without_provenance_blocks_when_provenance_is_required() -> None:
    cp = _checkpoint(evidence=(_ev("e1"), _ev("e2", provenance=None)))
    result = verify_checkpoint(cp)
    assert result.provenance_complete is False
    assert result.action is ActionDecision.BLOCK
    assert result.applicability is ApplicabilityStatus.BLOCKED
    assert "required provenance is incomplete" in result.reasons


def test_current_evidence_without_provenance_blocks_when_provenance_is_required() -> None:
    snapshot = _ev("e1")
    cp = _checkpoint(evidence=(snapshot,))
    current = {"e1": replace(snapshot, provenance=None)}  # same payload, provenance dropped
    result = verify_checkpoint(cp, current_evidence=current)
    assert result.provenance_complete is False
    assert result.action is ActionDecision.BLOCK
    assert "required provenance is incomplete" in result.reasons
    # The payload is unchanged, so the BLOCK comes from provenance alone.
    assert [a.state.value for a in result.evidence] == ["UNCHANGED"]


def test_new_current_evidence_without_provenance_blocks_when_provenance_is_required() -> None:
    cp = _checkpoint(evidence=(_ev("e1"),))
    current = {"e1": _ev("e1"), "e9": _ev("e9", provenance=None)}
    result = verify_checkpoint(cp, current_evidence=current)
    assert result.provenance_complete is False
    assert result.action is ActionDecision.BLOCK


@pytest.mark.parametrize("where", ["snapshot", "current"])
@pytest.mark.parametrize(
    "bad",
    [
        ProvenanceRecord(source=""),
        ProvenanceRecord(source=None, locator="x#1"),
        ProvenanceRecord(source="s", locator=""),
        ProvenanceRecord(source="s", locator=None),
    ],
)
def test_empty_provenance_fields_block_when_provenance_is_required(
    where: str, bad: ProvenanceRecord
) -> None:
    """Deterministic cover for each clause of the provenance check (not left to Hypothesis)."""
    snapshot = _ev("e1", provenance=bad if where == "snapshot" else "default")
    cp = _checkpoint(evidence=(snapshot,))
    current = None if where == "snapshot" else {"e1": replace(snapshot, provenance=bad)}
    result = verify_checkpoint(cp, current_evidence=current)
    assert result.provenance_complete is False
    assert result.action is ActionDecision.BLOCK


@pytest.mark.parametrize(
    "bad",
    [
        None,
        ProvenanceRecord(source=""),
        ProvenanceRecord(source=None, locator="x#1"),
        ProvenanceRecord(source="s", locator=""),
        ProvenanceRecord(source="s", locator=None),
    ],
)
def test_incomplete_snapshot_provenance_blocks_even_when_current_provenance_is_complete(
    bad: ProvenanceRecord | None,
) -> None:
    """T25 survivor V-M3: the snapshot clause must block on its own.

    With ``current_evidence=None`` the snapshot records double as current evidence, so
    the current-side clause also fails and hides a broken snapshot clause. Here the
    current record carries complete provenance and the same payload (UNCHANGED).
    """
    snapshot = _ev("e1", provenance=bad)
    cp = _checkpoint(evidence=(snapshot,))
    current = {"e1": replace(snapshot, provenance=_prov())}
    result = verify_checkpoint(cp, current_evidence=current)
    assert [a.state.value for a in result.evidence] == ["UNCHANGED"]
    assert result.provenance_complete is False
    assert result.action is ActionDecision.BLOCK
    assert result.applicability is ApplicabilityStatus.BLOCKED
    assert "required provenance is incomplete" in result.reasons


# ---------------------------------------------------------------------------
# verification.py: missing / mismatched current evidence (deterministic cover)
# ---------------------------------------------------------------------------


def test_snapshot_id_absent_from_current_mapping_is_missing_and_blocks() -> None:
    cp = _checkpoint(evidence=(_ev("e1"), _ev("e2")))
    result = verify_checkpoint(cp, current_evidence={"e1": _ev("e1")})
    states = {a.evidence_id: (a.state.value, a.current_digest) for a in result.evidence}
    assert states["e2"] == ("MISSING", None)
    assert result.action is ActionDecision.BLOCK
    assert "e2: MISSING" in result.reasons


def test_current_record_with_null_payload_is_missing_and_blocks() -> None:
    cp = _checkpoint(evidence=(_ev("e1"),))
    current = {"e1": EvidenceRecord("e1", None, _prov())}
    result = verify_checkpoint(cp, current_evidence=current)
    (assessment,) = result.evidence
    assert assessment.state.value == "MISSING"
    assert assessment.reason == "current evidence is missing"
    assert result.action is ActionDecision.BLOCK


def test_current_record_under_the_snapshot_key_with_another_id_is_missing_and_blocks() -> None:
    cp = _checkpoint(evidence=(_ev("e1"),))
    current = {"e1": _ev("e2")}
    result = verify_checkpoint(cp, current_evidence=current)
    (assessment,) = result.evidence
    assert assessment.state.value == "MISSING"
    assert assessment.reason == (
        "current evidence identity does not match the protected snapshot"
    )
    assert "current evidence mapping key does not match record evidence_id" in result.reasons
    assert result.action is ActionDecision.BLOCK


def test_snapshot_with_null_payload_has_no_digest_and_blocks() -> None:
    cp = _checkpoint(evidence=(EvidenceRecord("e1", None, _prov()),))
    result = verify_checkpoint(cp)
    (assessment,) = result.evidence
    assert assessment.snapshot_digest is None
    assert assessment.state.value == "MISSING"
    assert result.action is ActionDecision.BLOCK


@pytest.mark.parametrize("where", ["snapshot", "current"])
def test_provenance_none_without_require_provenance_is_reported_but_not_blocking(
    where: str,
) -> None:
    """Pinned: with ``require_provenance=False``, missing provenance is recorded, not enforced."""
    lax = PolicyBinding("policy.guard", "1", require_provenance=False)
    snapshot = _ev("e1", provenance=None if where == "snapshot" else "default")
    cp = _checkpoint(evidence=(snapshot,), policy=lax)
    current = None if where == "snapshot" else {"e1": replace(snapshot, provenance=None)}
    result = verify_checkpoint(cp, current_evidence=current)
    assert result.provenance_complete is False
    assert result.action is ActionDecision.ALLOW
    assert "required provenance is incomplete" not in result.reasons


# ---------------------------------------------------------------------------
# verification.py: receipt_version and verify_verification_receipt checkpoint_id
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("version", ["2", "", "1 ", "01", "v1"])
def test_verify_receipt_rejects_any_receipt_version_but_1(version: str) -> None:
    cp = _checkpoint()
    receipt = _verified(cp).receipt
    assert verify_receipt(receipt, cp) is True
    assert verify_receipt(replace(receipt, receipt_version=version), cp) is False


@pytest.mark.parametrize("version", ["2", ""])
def test_verify_verification_receipt_rejects_unknown_receipt_version(version: str) -> None:
    cp = _checkpoint()
    result = _verified(cp)
    forged = replace(result, receipt=replace(result.receipt, receipt_version=version))
    assert verify_verification_receipt(forged, cp) is False


@pytest.mark.parametrize("other_id", ["cp2", "", "CP1", "cp1 "])
def test_verify_verification_receipt_rejects_a_result_for_another_checkpoint_id(
    other_id: str,
) -> None:
    """Only ``result.checkpoint_id`` differs; receipt and body still bind the checkpoint.

    The verification digest is computed from ``checkpoint.checkpoint_id``, not from
    ``result.checkpoint_id``, so the explicit ID check is the only thing that rejects this.
    """
    cp = _checkpoint("cp1")
    result = _verified(cp)
    assert verify_verification_receipt(result, cp) is True
    relabelled = replace(result, checkpoint_id=other_id)
    assert verify_receipt(relabelled.receipt, cp) is True
    assert verify_verification_receipt(relabelled, cp) is False


def test_relabelled_result_is_also_rejected_by_the_signed_receipt_binding() -> None:
    cp = _checkpoint("cp1")
    result = _verified(cp)
    outcome = verify_signed_receipt(
        result.receipt, cp, MustNotBeCalledVerifier(),
        verification_result=replace(result, checkpoint_id="cp2"),
    )
    assert outcome.status is SignedReceiptStatus.INVALID_BINDING


def test_proof_receipt_default_version_is_1() -> None:
    receipt = ProofReceipt("c", "0" * 64, "0" * 64, "p", "1", "EBCJ-1")
    assert receipt.receipt_version == "1"
