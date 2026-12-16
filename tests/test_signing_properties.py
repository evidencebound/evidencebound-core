"""Single-field mutation properties for signed proof receipts (night T12, refs #80).

Security property under test: once a ``SignedProofReceipt`` has been issued, changing
any single field of the envelope or of the inner ``ProofReceipt`` never makes
``verify_signed_receipt`` return ``VERIFIED`` or ``VERIFIED_RETIRED_KEY``. The
property is checked against an ACTIVE and a RETIRED verification key.

The ``signature`` field is the exception, and the tests characterise it exactly: a mutated
signature string verifies if and only if it decodes to the same signature bytes. The
encoding is declared ``base64url-no-pad``, but the decoder also accepts non-zero
trailing bits in the final character and ``=`` padding. So some *different strings*
carrying the *same* signature bytes still verify. That is pinned below as current
behaviour (see ``docs/findings/2026-12-16-signature-encoding.md``). It is not a
forgery: the signed bytes and the signature bytes are unchanged.
"""
from __future__ import annotations

import base64
import binascii
from dataclasses import fields, replace

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from hypothesis import given, settings
from hypothesis import strategies as st

from evidencebound import (
    Checkpoint,
    EvidenceRecord,
    KeyState,
    PolicyBinding,
    ProofReceipt,
    ProvenanceRecord,
    SignedProofReceipt,
    SignedReceiptStatus,
    SignedReceiptVerification,
    VerificationResult,
    sign_receipt,
    verify_checkpoint,
    verify_signed_receipt,
)
from evidencebound.providers.ed25519 import (
    Ed25519Signer,
    Ed25519VerificationKey,
    Ed25519Verifier,
)

PROPERTY_SETTINGS = settings(max_examples=150, deadline=None, derandomize=True)

ACCEPTING = frozenset(
    {SignedReceiptStatus.VERIFIED, SignedReceiptStatus.VERIFIED_RETIRED_KEY}
)
ENVELOPE_FIELDS = ("algorithm", "key_id", "signature_version", "signature_encoding")
RECEIPT_FIELDS = tuple(f.name for f in fields(ProofReceipt))
B64URL_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"

# Fixed seeds keep every run byte-for-byte reproducible.
_KEY = Ed25519PrivateKey.from_private_bytes(bytes(range(32)))
_OTHER_KEY = Ed25519PrivateKey.from_private_bytes(bytes(range(32, 64)))
KEY_ID = "key-1"
OTHER_KEY_ID = "key-2"


def _checkpoint() -> Checkpoint:
    evidence = EvidenceRecord(
        "e1",
        {"value": 1, "label": "é\U0001f600"},
        ProvenanceRecord("source", "urn:test:1"),
    )
    return Checkpoint(
        "cp-sign-prop",
        "agent",
        (evidence,),
        {"answer": 42},
        PolicyBinding("policy", "1"),
    )


CHECKPOINT = _checkpoint()
RESULT: VerificationResult = verify_checkpoint(CHECKPOINT)
SIGNED: SignedProofReceipt = sign_receipt(RESULT.receipt, Ed25519Signer(_KEY, KEY_ID))


def _verifier(state: KeyState) -> Ed25519Verifier:
    return Ed25519Verifier(
        {
            KEY_ID: Ed25519VerificationKey(_KEY.public_key(), state),
            OTHER_KEY_ID: Ed25519VerificationKey(_OTHER_KEY.public_key(), state),
        }
    )


VERIFIERS = {
    KeyState.ACTIVE: _verifier(KeyState.ACTIVE),
    KeyState.RETIRED: _verifier(KeyState.RETIRED),
}
KEY_STATES = (KeyState.ACTIVE, KeyState.RETIRED)


def _check(
    envelope: SignedProofReceipt, state: KeyState, *, with_result: bool
) -> SignedReceiptVerification:
    return verify_signed_receipt(
        envelope,
        CHECKPOINT,
        VERIFIERS[state],
        verification_result=RESULT if with_result else None,
    )


def _assert_rejected(
    envelope: SignedProofReceipt, label: str, *, by_signature: bool = True
) -> None:
    """Reject under both key states, with and without a result.

    With ``by_signature`` set (the default for post-signing mutations), the signature
    layer itself must reject: the field is covered by the signature, not merely caught
    later by the binding check.
    """
    for state in KEY_STATES:
        for with_result in (False, True):
            checked = _check(envelope, state, with_result=with_result)
            context = f"{label} [key={state.value}, with_result={with_result}] -> {checked}"
            assert checked.status not in ACCEPTING, context
            assert checked.verified is False, context
            if by_signature:
                assert checked.signature_valid is False, context


def _mutate(field: str, value: str) -> SignedProofReceipt:
    if field in RECEIPT_FIELDS:
        return replace(SIGNED, receipt=replace(SIGNED.receipt, **{field: value}))
    return replace(SIGNED, **{field: value})


def _current(field: str) -> str:
    source: object = SIGNED.receipt if field in RECEIPT_FIELDS else SIGNED
    value = getattr(source, field)
    assert isinstance(value, str)
    return value


def _decode_reference(signature: str) -> bytes | None:
    """Independent lenient base64url decode, used only to classify test inputs."""
    try:
        raw = signature.encode("ascii")
        return base64.b64decode(raw + b"=" * (-len(raw) % 4), altchars=b"-_", validate=True)
    except (UnicodeEncodeError, ValueError, binascii.Error):
        return None


def _encode(signature: bytes) -> str:
    return base64.urlsafe_b64encode(signature).rstrip(b"=").decode("ascii")


SIGNATURE_BYTES = _decode_reference(SIGNED.signature)


def _single_edit_variants(value: str) -> list[str]:
    """Every single-character substitution (to a neighbour), deletion and insertion."""
    variants: set[str] = set()
    for index, char in enumerate(value):
        flipped = chr(ord(char) ^ 1)
        variants.add(value[:index] + flipped + value[index + 1 :])
        variants.add(value[:index] + value[index + 1 :])
        variants.add(value[:index] + "0" + value[index:])
    variants.update({value + "0", "", " " + value, value + " ", value.upper(), value.lower()})
    variants.discard(value)
    return sorted(variants)


# --- sanity: the unmutated envelope verifies, so every rejection below is meaningful ---


@pytest.mark.parametrize("state", KEY_STATES, ids=lambda s: s.value)
@pytest.mark.parametrize("with_result", [False, True])
def test_unmutated_envelope_is_accepted(state: KeyState, with_result: bool) -> None:
    expected = (
        SignedReceiptStatus.VERIFIED
        if state is KeyState.ACTIVE
        else SignedReceiptStatus.VERIFIED_RETIRED_KEY
    )
    checked = _check(SIGNED, state, with_result=with_result)
    assert checked.status is expected
    assert checked.verified and checked.signature_valid and checked.binding_valid


def test_field_inventory_is_complete() -> None:
    """A new field on either dataclass must be added to the mutation sweep."""
    assert {f.name for f in fields(SignedProofReceipt)} == {
        *ENVELOPE_FIELDS,
        "receipt",
        "signature",
    }
    assert RECEIPT_FIELDS == (
        "checkpoint_id",
        "checkpoint_digest",
        "verification_digest",
        "policy_id",
        "policy_version",
        "canonicalization_version",
        "receipt_version",
    )


# --- exhaustive single-edit sweep over every non-signature string field ---


@pytest.mark.parametrize("field", ENVELOPE_FIELDS + RECEIPT_FIELDS)
def test_every_single_edit_of_a_signed_field_is_rejected(field: str) -> None:
    variants = _single_edit_variants(_current(field))
    assert variants
    for value in variants:
        _assert_rejected(_mutate(field, value), f"{field}={value!r}")


# --- Hypothesis: arbitrary replacement values for every non-signature field ---


@PROPERTY_SETTINGS
@given(
    field=st.sampled_from(ENVELOPE_FIELDS + RECEIPT_FIELDS),
    value=st.text(max_size=80),
)
def test_arbitrary_single_field_replacement_is_rejected(field: str, value: str) -> None:
    if value == _current(field):
        return
    _assert_rejected(_mutate(field, value), f"{field}={value!r}")


# --- signature field: verifies iff it decodes to the issued signature bytes ---


@PROPERTY_SETTINGS
@given(raw=st.binary(min_size=0, max_size=96))
def test_different_signature_bytes_never_verify(raw: bytes) -> None:
    if raw == SIGNATURE_BYTES:
        return
    _assert_rejected(replace(SIGNED, signature=_encode(raw)), f"signature bytes={raw.hex()}")


@PROPERTY_SETTINGS
@given(value=st.text(max_size=100))
def test_arbitrary_signature_string_verifies_only_with_identical_bytes(value: str) -> None:
    envelope = replace(SIGNED, signature=value)
    for state in KEY_STATES:
        checked = _check(envelope, state, with_result=True)
        if checked.status in ACCEPTING:
            assert _decode_reference(value) == SIGNATURE_BYTES, repr(value)


def test_single_bit_flips_of_signature_bytes_are_rejected() -> None:
    assert SIGNATURE_BYTES is not None and len(SIGNATURE_BYTES) == 64
    for bit in range(len(SIGNATURE_BYTES) * 8):
        flipped = bytearray(SIGNATURE_BYTES)
        flipped[bit // 8] ^= 1 << (bit % 8)
        _assert_rejected(replace(SIGNED, signature=_encode(bytes(flipped))), f"bit {bit}")


def test_single_edits_of_signature_string_verify_only_with_identical_bytes() -> None:
    for value in _single_edit_variants(SIGNED.signature):
        envelope = replace(SIGNED, signature=value)
        same_bytes = _decode_reference(value) == SIGNATURE_BYTES
        for state in KEY_STATES:
            accepted = _check(envelope, state, with_result=False).status in ACCEPTING
            assert accepted == same_bytes, f"signature={value!r} key={state.value}"


def test_valid_signature_from_another_registered_key_is_rejected() -> None:
    """Splice a genuine signature by key-2 over the exact same bytes under key-1's id."""
    other = sign_receipt(RESULT.receipt, Ed25519Signer(_OTHER_KEY, KEY_ID))
    assert other.signature != SIGNED.signature
    _assert_rejected(replace(SIGNED, signature=other.signature), "spliced key-2 signature")
    # Relabelling it as key-2 changes the signed bytes, so it fails too.
    _assert_rejected(replace(other, key_id=OTHER_KEY_ID), "relabelled key-2 signature")


def test_receipt_swapped_for_another_checkpoints_receipt_is_rejected() -> None:
    other_cp = replace(CHECKPOINT, checkpoint_id="cp-other")
    other_receipt = verify_checkpoint(other_cp).receipt
    _assert_rejected(replace(SIGNED, receipt=other_receipt), "foreign receipt")


# --- second layer: an authentic signature over a wrong receipt still fails binding ---

BINDING_FIELDS = (
    "checkpoint_id",
    "checkpoint_digest",
    "verification_digest",
    "policy_id",
    "policy_version",
)


@pytest.mark.parametrize("field", BINDING_FIELDS)
def test_trusted_key_signing_a_mutated_receipt_fails_binding(field: str) -> None:
    """Model a confused or compromised issuer: the trusted key signs a receipt with one
    field changed. The signature is authentic, so the binding layer must reject it."""
    original = getattr(RESULT.receipt, field)
    for value in _single_edit_variants(original)[:12]:
        resigned = sign_receipt(
            replace(RESULT.receipt, **{field: value}), Ed25519Signer(_KEY, KEY_ID)
        )
        for state in KEY_STATES:
            for with_result in (False, True):
                if field == "verification_digest" and not with_result:
                    continue  # pinned separately below
                checked = _check(resigned, state, with_result=with_result)
                context = f"{field}={value!r} key={state.value} with_result={with_result}"
                assert checked.status is SignedReceiptStatus.INVALID_BINDING, context
                assert checked.signature_valid and not checked.binding_valid, context
                assert checked.verified is False, context


def _is_sha256_hex(value: str) -> bool:
    return len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def test_pinned_verification_digest_is_unbound_without_a_result() -> None:
    """Current behaviour, pinned (by design of the API, not a signature defect).

    Without ``verification_result``, only the format of ``verification_digest`` is checked,
    since there is no result to recompute it from. A receipt that the trusted key signed
    with *any* well-formed digest therefore verifies against the checkpoint alone. So a
    signed receipt authenticates the checkpoint binding, and it authenticates the
    decision only when the caller supplies the result. Malformed digests are rejected."""
    seen_hex = seen_malformed = 0
    for value in _single_edit_variants(RESULT.receipt.verification_digest):
        resigned = sign_receipt(
            replace(RESULT.receipt, verification_digest=value), Ed25519Signer(_KEY, KEY_ID)
        )
        for state in KEY_STATES:
            checked = _check(resigned, state, with_result=False)
            if _is_sha256_hex(value):
                seen_hex += 1
                assert checked.status in ACCEPTING, repr(value)
            else:
                seen_malformed += 1
                assert checked.status is SignedReceiptStatus.INVALID_BINDING, repr(value)
            # Supplying the honest result always closes the gap.
            with_result = _check(resigned, state, with_result=True)
            assert with_result.status is SignedReceiptStatus.INVALID_BINDING, repr(value)
    assert seen_hex and seen_malformed


@pytest.mark.parametrize(
    ("field", "value"),
    [("receipt_version", "2"), ("canonicalization_version", "EBCJ-2")],
)
def test_trusted_key_refuses_to_sign_unsupported_versions(field: str, value: str) -> None:
    with pytest.raises(ValueError, match="unsupported"):
        sign_receipt(replace(RESULT.receipt, **{field: value}), Ed25519Signer(_KEY, KEY_ID))


# --- pinned observation: non-canonical signature encodings (no semantic change) ---


def _non_canonical_same_byte_encodings() -> list[str]:
    stem, last = SIGNED.signature[:-1], SIGNED.signature[-1]
    variants = [stem + c for c in B64URL_ALPHABET if c != last]
    variants += [SIGNED.signature + "=", SIGNED.signature + "=="]
    return [v for v in variants if _decode_reference(v) == SIGNATURE_BYTES]


def test_pinned_non_canonical_signature_encodings_are_accepted() -> None:
    """Current behaviour, pinned. 64 bytes encode to 86 chars, so the last char carries
    4 unused bits. The 15 other chars with the same top 2 bits, plus '=' or '==' padding,
    decode to identical bytes and verify. If a fix rejects non-canonical encodings,
    this test must be changed on purpose, with an owner decision recorded."""
    assert len(SIGNED.signature) == 86
    variants = _non_canonical_same_byte_encodings()
    assert len(variants) == 17
    for value in variants:
        assert value != SIGNED.signature
        for state in KEY_STATES:
            checked = _check(replace(SIGNED, signature=value), state, with_result=True)
            assert checked.status in ACCEPTING, repr(value)
            assert checked.signature_valid and checked.binding_valid
