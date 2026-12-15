"""Malformed-input fuzz of ``verify_checkpoint`` / ``verify_receipt`` (night T13, refs #80).

Property under test (SPEC §4 fail-closed rules): a malformed input never produces an
``ALLOW`` that the SPEC conditions do not justify, and never a receipt that fails its own
binding check. A malformed input either

* raises a documented exception: ``ValueError``, which includes ``CanonicalizationError``
  and the naive-timestamp errors, or
* returns a ``VerificationResult`` whose receipt binds it, with ``ALLOW`` only when every
  SPEC §4 condition holds.

``verify_receipt`` is a predicate: for data it returns a ``bool``.

Some current behaviour falls outside that contract. The tests marked ``pinned`` record it
exactly, with trust semantics unchanged
(``docs/findings/2026-12-16-verification-input-types.md``):

* V1: ``verify_receipt`` accepts a ``list``/``tuple`` of 64 lowercase hex characters as
  ``verification_digest``. It raises ``TypeError`` for ``None``, numbers and 64-byte
  ``bytes`` instead of returning ``False``.
* V2: a non-``str`` ``valid_until`` raises ``AttributeError``, or ``TypeError`` on
  current-only ``bytes``. A malformed ``valid_until`` raises even when ``now`` is None.
* V3: wrong-typed but canonicalizable identity and flag fields are accepted. The digest
  binds the type, and flags are read by truthiness.
* V4: structurally wrong arguments (``None`` where a record is expected, a ``str`` in place
  of a mapping) raise ``AttributeError``/``TypeError``. They never return a result.
"""

from __future__ import annotations

import re
import string
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from evidencebound import (
    ActionDecision,
    ApplicabilityStatus,
    Checkpoint,
    EvidenceRecord,
    EvidenceState,
    IntegrityStatus,
    PolicyBinding,
    ProofReceipt,
    ProvenanceRecord,
    VerificationResult,
    verify_checkpoint,
    verify_receipt,
)
from evidencebound.canonical import CanonicalizationError
from evidencebound.verification import checkpoint_digest, verify_verification_receipt

FUZZ = settings(max_examples=200, deadline=None, derandomize=True)
DOCUMENTED = (ValueError,)
# Pinned V2/V4 classes. They are fail closed (no result), but outside DOCUMENTED.
PINNED_STRUCTURAL = (AttributeError, TypeError)

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)
PROVENANCE = ProvenanceRecord("source", "locator")
EVIDENCE = EvidenceRecord("e1", {"a": 1}, PROVENANCE, valid_until="2030-01-01T00:00:00+00:00")
CHECKPOINT = Checkpoint("c1", "agent", (EVIDENCE,), {"o": 1}, PolicyBinding("p", "1"))
GENUINE = verify_checkpoint(CHECKPOINT, now=NOW)
RECEIPT = GENUINE.receipt
RECEIPT_FIELDS = (
    "checkpoint_id",
    "checkpoint_digest",
    "verification_digest",
    "policy_id",
    "policy_version",
    "canonicalization_version",
    "receipt_version",
)
HEX = "0123456789abcdef"


def _run(call: Any) -> tuple[str, Any]:
    try:
        return "ok", call()
    except Exception as exc:  # noqa: BLE001 - the class is what is under test
        return "raise", exc


def _assert_sound_result(result: VerificationResult, checkpoint: Checkpoint) -> None:
    """A returned result must bind itself, and ALLOW must satisfy every SPEC §4 condition."""
    assert isinstance(result, VerificationResult)
    assert verify_verification_receipt(result, checkpoint)
    if result.action is ActionDecision.ALLOW:
        ids = [record.evidence_id for record in checkpoint.evidence]
        assert ids and len(ids) == len(set(ids))
        assert result.integrity is IntegrityStatus.VERIFIED
        assert result.applicability is ApplicabilityStatus.VERIFIED
        assert result.policy_compatible
        assert all(item.state is EvidenceState.UNCHANGED for item in result.evidence)
        if checkpoint.policy.require_provenance:
            assert result.provenance_complete


def _assert_fail_closed(call: Any, checkpoint: Checkpoint) -> tuple[str, Any]:
    kind, value = _run(call)
    if kind == "raise":
        assert isinstance(value, DOCUMENTED + PINNED_STRUCTURAL), repr(value)
    else:
        _assert_sound_result(value, checkpoint)
    return kind, value


def _with_valid_until(value: object) -> Checkpoint:
    return replace(CHECKPOINT, evidence=(replace(EVIDENCE, valid_until=value),))


def _oracle_time(value: str) -> datetime | None:
    """Independent reading of SPEC §4: aware ISO-8601 → UTC instant, anything else → None."""
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


# --------------------------------------------------------------------------------------
# Timestamps
# --------------------------------------------------------------------------------------

_ISO_PIECES = st.sampled_from(
    [
        "2030-01-01T00:00:00Z",
        "2030-01-01T00:00:00+00:00",
        "2025-12-31T23:59:59-05:00",
        "2030-01-01T00:00:00",
        "2030-01-01",
        "2025-06-01T12:00:00.123456+02:00",
        "2030-02-30T00:00:00Z",
        "2030-01-01T24:00:00Z",
        "2030-01-01T00:00:00+24:00",
        "2030-01-01T00:00:00ZZ",
        "Z",
        "",
        " 2030-01-01T00:00:00Z",
        "2030-01-01T00:00:00Z ",
        "٢٠٣٠-01-01T00:00:00Z",
    ]
)


@st.composite
def _garbled_iso(draw: st.DrawFn) -> str:
    base = draw(_ISO_PIECES)
    if not base or not draw(st.booleans()):
        return base
    index = draw(st.integers(0, len(base) - 1))
    op = draw(st.sampled_from(["replace", "delete", "insert"]))
    char = draw(st.sampled_from(list("0123456789-:+TZ .x ٠")))
    if op == "replace":
        return base[:index] + char + base[index + 1 :]
    if op == "delete":
        return base[:index] + base[index + 1 :]
    return base[:index] + char + base[index:]


TIMESTAMP_STRINGS = st.one_of(_garbled_iso(), st.text(max_size=40))


@FUZZ
@given(value=TIMESTAMP_STRINGS, where=st.sampled_from(["snapshot", "current"]))
def test_malformed_valid_until_never_allows_beyond_the_spec(value: str, where: str) -> None:
    if where == "snapshot":
        checkpoint = _with_valid_until(value)
        kind, outcome = _assert_fail_closed(
            lambda: verify_checkpoint(checkpoint, now=NOW), checkpoint
        )
    else:
        checkpoint = CHECKPOINT
        current = {"e1": replace(EVIDENCE, valid_until=value)}
        kind, outcome = _assert_fail_closed(
            lambda: verify_checkpoint(checkpoint, current_evidence=current, now=NOW), checkpoint
        )
    instant = _oracle_time(value)
    if instant is None:
        # A string the oracle rejects (garbled or naive) must not produce a result.
        assert kind == "raise" and isinstance(outcome, ValueError), (value, outcome)
        return
    assert kind == "ok", (value, outcome)
    if instant < NOW:
        assert outcome.action is ActionDecision.REVIEW_REQUIRED
        assert outcome.evidence[0].state is EvidenceState.STALE
    else:
        assert outcome.action is ActionDecision.ALLOW


@pytest.mark.parametrize(
    "value",
    [
        "2030-01-01T00:00:00",
        "2030-01-01",
        "2030-01-01T00:00:00.5",
        "garbage",
        "",
        "2030-13-01T00:00:00Z",
    ],
)
@pytest.mark.parametrize("now", [NOW, None])
def test_pinned_naive_or_garbled_valid_until_raises_value_error_even_without_now(
    value: str, now: datetime | None
) -> None:
    """V2: the timestamp is parsed even when ``now`` is None, so staleness is not evaluated."""
    with pytest.raises(ValueError):
        verify_checkpoint(_with_valid_until(value), now=now)
    with pytest.raises(ValueError):
        verify_checkpoint(
            CHECKPOINT, current_evidence={"e1": replace(EVIDENCE, valid_until=value)}, now=now
        )


def test_valid_until_boundary_is_strict_and_offset_independent() -> None:
    exact = verify_checkpoint(_with_valid_until("2026-01-01T00:00:00+00:00"), now=NOW)
    assert exact.action is ActionDecision.ALLOW
    shifted = verify_checkpoint(_with_valid_until("2026-01-01T02:00:00+02:00"), now=NOW)
    assert shifted.action is ActionDecision.ALLOW
    past = verify_checkpoint(_with_valid_until("2025-12-31T23:59:59.999999+00:00"), now=NOW)
    assert past.action is ActionDecision.REVIEW_REQUIRED
    assert past.evidence[0].state is EvidenceState.STALE
    zulu = verify_checkpoint(_with_valid_until("2025-12-31T23:59:59Z"), now=NOW)
    assert zulu.evidence[0].state is EvidenceState.STALE


@pytest.mark.parametrize("offset_hours", [-12, -5, 0, 3, 14])
def test_now_in_any_offset_is_equivalent_to_utc(offset_hours: int) -> None:
    tz = timezone(timedelta(hours=offset_hours))
    result = verify_checkpoint(CHECKPOINT, now=NOW.astimezone(tz))
    assert result == GENUINE


@pytest.mark.parametrize("now", [datetime(2026, 1, 1), datetime.min, datetime.max])
def test_naive_now_raises_value_error(now: datetime) -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        verify_checkpoint(CHECKPOINT, now=now)


@pytest.mark.parametrize(
    ("value", "where", "error"),
    [
        (123, "snapshot", AttributeError),
        (["2030-01-01T00:00:00Z"], "snapshot", AttributeError),
        (123, "current", AttributeError),
        ({"t": 1}, "current", AttributeError),
        (b"2030-01-01T00:00:00Z", "current", TypeError),
        (b"2030-01-01T00:00:00Z", "snapshot", CanonicalizationError),
    ],
)
def test_pinned_non_str_valid_until_raises_outside_value_error(
    value: object, where: str, error: type[Exception]
) -> None:
    """V2: non-``str`` timestamps fail closed, but mostly not as ``ValueError``.

    Snapshot ``bytes`` reach canonicalization first and raise ``CanonicalizationError``.
    Current-only values are never canonicalized: only the current payload is digested.
    """
    if where == "snapshot":
        call = lambda: verify_checkpoint(_with_valid_until(value), now=NOW)  # noqa: E731
    else:
        current = {"e1": replace(EVIDENCE, valid_until=value)}
        call = lambda: verify_checkpoint(CHECKPOINT, current_evidence=current, now=NOW)  # noqa: E731
    kind, outcome = _run(call)
    assert kind == "raise"
    assert type(outcome) is error, repr(outcome)


# --------------------------------------------------------------------------------------
# Non-EBCJ-1 values anywhere in the protected or current payload
# --------------------------------------------------------------------------------------

JSON = st.recursive(
    st.none() | st.booleans() | st.integers() | st.text(max_size=8),
    lambda inner: (
        st.lists(inner, max_size=3) | st.dictionaries(st.text(max_size=4), inner, max_size=3)
    ),
    max_leaves=8,
)
POISON = st.sampled_from([1.5, float("nan"), b"x", {1, 2}, frozenset(), object(), 1 + 2j])
POISON_KEYS = st.sampled_from([1, None, b"k", (1, 2), True])


@st.composite
def _poisoned(draw: st.DrawFn) -> Any:
    """A JSON value with exactly one non-EBCJ-1 value or key at a random depth."""
    depth = draw(st.integers(0, 3))
    if draw(st.booleans()):
        value: Any = {draw(POISON_KEYS): draw(JSON)}
    else:
        value = draw(POISON)
    for _ in range(depth):
        siblings = draw(st.lists(JSON, max_size=2))
        if draw(st.booleans()):
            value = [*siblings, value]
        else:
            value = {**{f"s{i}": s for i, s in enumerate(siblings)}, "k": value}
    return value


@FUZZ
@given(
    poison=_poisoned(),
    where=st.sampled_from(
        ["payload", "output", "metadata", "agent", "current_payload", "observed_at"]
    ),
)
def test_non_ebcj1_values_raise_canonicalization_error(poison: Any, where: str) -> None:
    current = None
    checkpoint = CHECKPOINT
    if where == "payload":
        checkpoint = replace(CHECKPOINT, evidence=(replace(EVIDENCE, payload=poison),))
    elif where == "output":
        checkpoint = replace(CHECKPOINT, output=poison)
    elif where == "metadata":
        prov = replace(PROVENANCE, metadata={"m": poison})
        checkpoint = replace(CHECKPOINT, evidence=(replace(EVIDENCE, provenance=prov),))
    elif where == "agent":
        checkpoint = replace(CHECKPOINT, agent=poison)
    elif where == "observed_at":
        checkpoint = replace(CHECKPOINT, evidence=(replace(EVIDENCE, observed_at=poison),))
    else:
        current = {"e1": replace(EVIDENCE, payload=poison)}
    kind, outcome = _run(lambda: verify_checkpoint(checkpoint, current_evidence=current, now=NOW))
    assert kind == "raise"
    assert isinstance(outcome, CanonicalizationError), repr(outcome)


# --------------------------------------------------------------------------------------
# Prior receipts with malformed digests
# --------------------------------------------------------------------------------------

ANY_SCALAR = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(),
    st.binary(max_size=70),
    st.text(max_size=70),
    st.text(alphabet=HEX, min_size=64, max_size=64),
    st.text(alphabet=HEX.upper(), min_size=64, max_size=64),
    st.lists(st.sampled_from(list(HEX)), min_size=64, max_size=64),
)


@FUZZ
@given(value=ANY_SCALAR)
def test_prior_receipt_with_any_other_digest_blocks(value: object) -> None:
    prior = replace(RECEIPT, checkpoint_digest=value)
    result = verify_checkpoint(CHECKPOINT, prior_receipt=prior, now=NOW)
    if value == RECEIPT.checkpoint_digest:
        assert result == GENUINE
        return
    assert result.integrity is IntegrityStatus.FAILED
    assert result.action is ActionDecision.BLOCK
    _assert_sound_result(result, CHECKPOINT)


# --------------------------------------------------------------------------------------
# verify_receipt / verify_verification_receipt field fuzz
# --------------------------------------------------------------------------------------


@st.composite
def _field_value(draw: st.DrawFn, genuine: str) -> object:
    near = st.one_of(
        st.just(genuine.upper()),
        st.just(genuine + " "),
        st.just(" " + genuine),
        st.just(genuine + "\x00"),
        st.just(genuine.encode()),
        st.just(list(genuine)),
        st.just(tuple(genuine)),
        st.just(genuine[:-1]),
        st.integers(0, len(genuine) - 1).flatmap(
            lambda i: st.sampled_from(string.printable + "٠０").map(
                lambda c: genuine[:i] + c + genuine[i + 1 :]
            )
        ),
    )
    return draw(st.one_of(near, ANY_SCALAR))


def _is_lower_hex64(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


@pytest.mark.parametrize("field_name", RECEIPT_FIELDS)
@FUZZ
@given(data=st.data())
def test_verify_receipt_accepts_only_the_genuine_value(
    field_name: str, data: st.DataObject
) -> None:
    genuine = getattr(RECEIPT, field_name)
    value = data.draw(_field_value(genuine))
    receipt = replace(RECEIPT, **{field_name: value})
    kind, outcome = _run(lambda: verify_receipt(receipt, CHECKPOINT))
    bound_kind, bound = _run(
        lambda: verify_verification_receipt(replace(GENUINE, receipt=receipt), CHECKPOINT)
    )

    if field_name != "verification_digest":
        assert kind == "ok" and outcome is (value == genuine), (value, outcome)
        assert bound_kind == "ok" and bound is (value == genuine), (value, bound)
        return

    # verification_digest: only its shape is checked without a result (S2), and the
    # result binding then pins the exact value.
    if isinstance(value, str):
        assert kind == "ok" and outcome is _is_lower_hex64(value), (value, outcome)
    else:
        expected = _pinned_non_str_digest_outcome(value)
        if expected is TypeError:
            assert kind == "raise" and type(outcome) is TypeError, (value, outcome)
        else:
            assert kind == "ok" and outcome is expected, (value, outcome)
    if kind == "raise":
        assert bound_kind == "raise" and type(bound) is TypeError
    else:
        assert bound_kind == "ok" and bound is (value == genuine), (value, bound)


def _pinned_non_str_digest_outcome(value: object) -> object:
    """V1: current behaviour of ``_is_sha256_hex`` on non-``str`` values."""
    if not hasattr(value, "__len__"):
        return TypeError
    if len(value) != 64:  # type: ignore[arg-type]
        return False
    if isinstance(value, bytes):
        return TypeError
    items = list(value)  # type: ignore[call-overload]
    for item in items:
        if not isinstance(item, str):
            return TypeError
        if item not in HEX:
            return False
    return True


def test_pinned_sequence_of_hex_chars_passes_verify_receipt() -> None:
    """V1: a non-``str`` digest passes the shape check; only the result binding rejects it."""
    for value in (list(RECEIPT.verification_digest), tuple("0" * 64)):
        receipt = replace(RECEIPT, verification_digest=value)
        assert verify_receipt(receipt, CHECKPOINT) is True
        assert verify_verification_receipt(replace(GENUINE, receipt=receipt), CHECKPOINT) is False


@pytest.mark.parametrize("value", [None, 0, 2**256, True, b"f" * 64])
def test_pinned_unsized_or_bytes_digest_raises_type_error(value: object) -> None:
    """V1: ``verify_receipt`` raises instead of returning False for these values."""
    receipt = replace(RECEIPT, verification_digest=value)
    with pytest.raises(TypeError):
        verify_receipt(receipt, CHECKPOINT)


def test_non_str_verification_digest_does_not_raise_when_an_earlier_field_mismatches() -> None:
    """The ``and`` chain short-circuits: the V1 TypeError needs an otherwise genuine receipt."""
    receipt = replace(RECEIPT, checkpoint_id="other", verification_digest=None)
    assert verify_receipt(receipt, CHECKPOINT) is False


# --------------------------------------------------------------------------------------
# Wrong-typed but canonicalizable fields (V3)
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("build", "expected"),
    [
        (lambda: replace(CHECKPOINT, checkpoint_id=5), ActionDecision.ALLOW),
        (lambda: replace(CHECKPOINT, checkpoint_id=None), ActionDecision.ALLOW),
        (lambda: replace(CHECKPOINT, schema_version=1), ActionDecision.ALLOW),
        (lambda: replace(CHECKPOINT, depends_on="ab"), ActionDecision.ALLOW),
        (lambda: replace(CHECKPOINT, evidence=[EVIDENCE]), ActionDecision.ALLOW),
        (
            lambda: replace(CHECKPOINT, evidence=(replace(EVIDENCE, evidence_id=None),)),
            ActionDecision.ALLOW,
        ),
        (
            lambda: replace(CHECKPOINT, evidence=(replace(EVIDENCE, explicitly_refuted="no"),)),
            ActionDecision.BLOCK,
        ),
        (
            lambda: replace(CHECKPOINT, evidence=(replace(EVIDENCE, explicitly_refuted=0),)),
            ActionDecision.ALLOW,
        ),
        (
            lambda: replace(
                CHECKPOINT, evidence=(replace(EVIDENCE, provenance=replace(PROVENANCE, source=5)),)
            ),
            ActionDecision.ALLOW,
        ),
        (
            lambda: replace(CHECKPOINT, policy=replace(CHECKPOINT.policy, require_provenance=0)),
            ActionDecision.ALLOW,
        ),
    ],
)
def test_pinned_wrong_typed_canonicalizable_fields_are_accepted_and_type_bound(
    build: Any, expected: ActionDecision
) -> None:
    """V3: no runtime type check; flags use truthiness; the digest still binds the type."""
    checkpoint = build()
    result = verify_checkpoint(checkpoint, now=NOW)
    assert result.action is expected
    _assert_sound_result(result, checkpoint)
    assert verify_receipt(result.receipt, checkpoint)
    # The receipt does not carry over to the well-typed checkpoint, or the reverse.
    if checkpoint != CHECKPOINT:
        assert not verify_receipt(result.receipt, CHECKPOINT) or checkpoint_digest(
            checkpoint
        ) == checkpoint_digest(CHECKPOINT)


def test_digest_distinguishes_int_from_str_and_zero_from_false() -> None:
    assert checkpoint_digest(replace(CHECKPOINT, checkpoint_id=5)) != checkpoint_digest(
        replace(CHECKPOINT, checkpoint_id="5")
    )
    zero = replace(CHECKPOINT, policy=replace(CHECKPOINT.policy, require_provenance=0))
    false = replace(CHECKPOINT, policy=replace(CHECKPOINT.policy, require_provenance=False))
    assert checkpoint_digest(zero) != checkpoint_digest(false)
    # Checkpoint/str equality with a str subclass is plain equality: same digest.
    sub = type("Sub", (str,), {})
    assert checkpoint_digest(replace(CHECKPOINT, checkpoint_id=sub("c1"))) == checkpoint_digest(
        CHECKPOINT
    )


# --------------------------------------------------------------------------------------
# Structurally wrong arguments (V4)
# --------------------------------------------------------------------------------------

STRUCTURAL_CASES: dict[str, Any] = {
    "evidence=None": lambda: verify_checkpoint(replace(CHECKPOINT, evidence=None), now=NOW),
    "evidence=(None,)": lambda: verify_checkpoint(replace(CHECKPOINT, evidence=(None,)), now=NOW),
    "evidence=('x',)": lambda: verify_checkpoint(replace(CHECKPOINT, evidence=("x",)), now=NOW),
    "policy=None": lambda: verify_checkpoint(replace(CHECKPOINT, policy=None), now=NOW),
    "depends_on=None": lambda: verify_checkpoint(replace(CHECKPOINT, depends_on=None), now=NOW),
    "provenance='x'": lambda: verify_checkpoint(
        replace(CHECKPOINT, evidence=(replace(EVIDENCE, provenance="x"),)), now=NOW
    ),
    "current={'e1': None}": lambda: verify_checkpoint(
        CHECKPOINT, current_evidence={"e1": None}, now=NOW
    ),
    "current=list": lambda: verify_checkpoint(CHECKPOINT, current_evidence=[EVIDENCE], now=NOW),
    "current=str": lambda: verify_checkpoint(CHECKPOINT, current_evidence="e1", now=NOW),
    "prior_receipt=str": lambda: verify_checkpoint(CHECKPOINT, prior_receipt="x", now=NOW),
    "expected_policy=str": lambda: verify_checkpoint(CHECKPOINT, expected_policy="p", now=NOW),
    "now=str": lambda: verify_checkpoint(CHECKPOINT, now="2026-01-01T00:00:00Z"),
    "now=int": lambda: verify_checkpoint(CHECKPOINT, now=0),
    "receipt=None": lambda: verify_receipt(None, CHECKPOINT),
    "receipt=dict": lambda: verify_receipt(RECEIPT.to_dict(), CHECKPOINT),
    "checkpoint=None": lambda: verify_receipt(RECEIPT, None),
    "result=None": lambda: verify_verification_receipt(None, CHECKPOINT),
}


@pytest.mark.parametrize("case", sorted(STRUCTURAL_CASES))
def test_pinned_structural_misuse_raises_and_never_returns(case: str) -> None:
    """V4: these break the typed API (mypy strict rejects them). They raise, never return."""
    kind, outcome = _run(STRUCTURAL_CASES[case])
    assert kind == "raise", outcome
    assert isinstance(outcome, PINNED_STRUCTURAL), repr(outcome)
    assert not isinstance(outcome, ValueError)


@pytest.mark.parametrize("require_provenance", [True, False])
@pytest.mark.parametrize("current", [None, {}, {"e1": EVIDENCE}])
def test_empty_evidence_blocks_whatever_the_provenance_policy(
    require_provenance: bool, current: dict[str, EvidenceRecord] | None
) -> None:
    """Regression for V0, found by the whole-checkpoint fuzz below and fixed in T13.

    Before the fix, ``require_provenance=False`` with no evidence returned ``ALLOW``
    (``current=None``/``{}``) or ``REVIEW_REQUIRED`` (only NEW current evidence).
    SPEC §4 says "no evidence → BLOCK".
    """
    policy = PolicyBinding("p", "1", require_provenance=require_provenance)
    checkpoint = Checkpoint("c-empty", "agent", (), {"o": 1}, policy)
    result = verify_checkpoint(checkpoint, current_evidence=current, now=NOW)
    assert result.action is ActionDecision.BLOCK
    assert result.applicability is ApplicabilityStatus.BLOCKED
    assert "checkpoint has no evidence" in result.reasons
    _assert_sound_result(result, checkpoint)


def test_mismatched_current_mapping_key_with_non_str_key_blocks() -> None:
    result = verify_checkpoint(CHECKPOINT, current_evidence={5: EVIDENCE}, now=NOW)  # type: ignore[dict-item]
    assert result.action is ActionDecision.BLOCK
    _assert_sound_result(result, CHECKPOINT)


# --------------------------------------------------------------------------------------
# Whole-checkpoint fuzz: every field drawn from a mix of valid and malformed values
# --------------------------------------------------------------------------------------

WEIRD = st.one_of(
    st.none(), st.booleans(), st.integers(-3, 3), st.text(max_size=6), st.just(1.5), st.just(b"b")
)
ID = st.one_of(st.sampled_from(["e1", "e2", "e3"]), WEIRD)
TIMESTAMP = st.one_of(st.none(), TIMESTAMP_STRINGS, WEIRD)


@st.composite
def _provenance(draw: st.DrawFn) -> Any:
    if draw(st.integers(0, 9)) == 0:
        return draw(WEIRD)
    return ProvenanceRecord(
        draw(st.one_of(st.just("src"), WEIRD)),
        draw(st.one_of(st.just("loc"), WEIRD)),
        metadata=draw(
            st.one_of(st.just({}), st.dictionaries(st.text(max_size=3), JSON, max_size=2))
        ),
    )


@st.composite
def _evidence(draw: st.DrawFn) -> Any:
    if draw(st.integers(0, 14)) == 0:
        return draw(WEIRD)
    return EvidenceRecord(
        draw(ID),
        draw(st.one_of(JSON, WEIRD)),
        draw(_provenance()),
        observed_at=draw(TIMESTAMP),
        valid_until=draw(TIMESTAMP),
        explicitly_refuted=draw(st.one_of(st.booleans(), WEIRD)),
    )


@st.composite
def _checkpoint(draw: st.DrawFn) -> Checkpoint:
    return Checkpoint(
        draw(st.one_of(st.just("c1"), WEIRD)),
        draw(st.one_of(st.just("agent"), WEIRD)),
        tuple(draw(st.lists(_evidence(), max_size=3))),
        draw(st.one_of(JSON, WEIRD)),
        PolicyBinding(
            draw(st.one_of(st.just("p"), WEIRD)),
            draw(st.one_of(st.just("1"), WEIRD)),
            require_provenance=draw(st.one_of(st.booleans(), WEIRD)),
            consequential=draw(st.booleans()),
        ),
        depends_on=tuple(draw(st.lists(st.text(max_size=3), max_size=2))),
        operation_id=draw(st.one_of(st.none(), st.text(max_size=4), WEIRD)),
        schema_version=draw(st.one_of(st.just("1"), WEIRD)),
    )


@settings(max_examples=400, deadline=None, derandomize=True)
@given(
    checkpoint=_checkpoint(),
    current=st.one_of(st.none(), st.dictionaries(ID, _evidence(), max_size=3)),
    now=st.one_of(st.none(), st.just(NOW)),
    prior=st.one_of(st.none(), st.just(RECEIPT), st.builds(ProofReceipt, *(WEIRD,) * 6)),
    expected_policy=st.one_of(
        st.none(), st.just(PolicyBinding("p", "1")), st.just(PolicyBinding("q", "1"))
    ),
)
def test_any_checkpoint_fails_closed_with_known_exception_classes(
    checkpoint: Checkpoint,
    current: dict[Any, Any] | None,
    now: datetime | None,
    prior: ProofReceipt | None,
    expected_policy: PolicyBinding | None,
) -> None:
    kind, outcome = _assert_fail_closed(
        lambda: verify_checkpoint(
            checkpoint,
            current_evidence=current,
            expected_policy=expected_policy,
            prior_receipt=prior,
            now=now,
        ),
        checkpoint,
    )
    if kind == "ok":
        if prior is not None and prior.checkpoint_digest != outcome.receipt.checkpoint_digest:
            assert outcome.action is ActionDecision.BLOCK
        if expected_policy is not None and expected_policy.policy_id != checkpoint.policy.policy_id:
            assert outcome.action is not ActionDecision.ALLOW
        if not checkpoint.evidence:
            assert outcome.action is ActionDecision.BLOCK
        assert verify_receipt(outcome.receipt, checkpoint) in (True, False)
