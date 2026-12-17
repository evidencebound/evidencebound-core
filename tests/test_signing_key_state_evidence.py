"""Invariant 11 evidence through the shipped Ed25519 reference provider (night 2026-12-17, T7).

``tests/test_signing_providers.py`` drives ``verify_signed_receipt`` mostly with stub
verifiers that return a fixed ``SignatureCheck``. The tests here go end to end through
``Ed25519Verifier`` with a real keyring, as an integrator would configure it:

- every ``KeyState`` member x {valid, garbage, other-key signature} x {with, without a
  result}: only ``ACTIVE``/``RETIRED`` with the valid signature verify;
- misconfigured keyring entries (a private key, raw bytes, ``None``, an X25519 or Ed448
  key, a bare public key instead of an ``Ed25519VerificationKey``) never verify;
- a retired or revoked key, and a signer with a plain-string state, cannot sign;
- pinned, semantics unchanged (register row P2): a keyring entry whose state is a plain
  string, as it would be if read from a config file, reaches core's deny-list unchanged.
  ``"COMPROMISED"``, ``"revoked"``, ``""``, ``"ACTIVE"`` and ``"RETIRED"`` verify as
  ``VERIFIED``; a plain ``"REVOKED"`` fails closed but skips the provider's revocation
  short-circuit, so it is labelled ``UNKNOWN_KEY`` or ``INVALID_SIGNATURE``, never
  ``REVOKED_KEY``.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed448 import Ed448PrivateKey
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

from evidencebound import (
    Checkpoint,
    EvidenceRecord,
    KeyState,
    PolicyBinding,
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

VERIFIED_STATUSES = {SignedReceiptStatus.VERIFIED, SignedReceiptStatus.VERIFIED_RETIRED_KEY}
KEY_ID = "issuer-k"

# One key pair and one signed envelope per module run keeps the grid fast; every test
# builds its own verifier, so no state is shared between tests.
_KEY = Ed25519PrivateKey.generate()
_OTHER_KEY = Ed25519PrivateKey.generate()


def _checkpoint() -> Checkpoint:
    return Checkpoint(
        "cp-key-state",
        "agent",
        (EvidenceRecord("e1", {"value": 1}, ProvenanceRecord("source", "urn:test:1")),),
        {"answer": 42},
        PolicyBinding("policy", "1"),
    )


_CP = _checkpoint()
_RESULT = verify_checkpoint(_CP)
_SIGNED = sign_receipt(_RESULT.receipt, Ed25519Signer(_KEY, KEY_ID))
_OTHER_SIGNED = sign_receipt(_RESULT.receipt, Ed25519Signer(_OTHER_KEY, KEY_ID))

SIGNATURES: dict[str, SignedProofReceipt] = {
    "valid": _SIGNED,
    # 86 base64url chars decode to 64 bytes: right length, wrong value.
    "garbage": replace(_SIGNED, signature="A" * 86),
    # A real Ed25519 signature over the same bytes, by a key not in the keyring.
    "other_key": _OTHER_SIGNED,
}


def check(
    entry: Any,
    envelope: SignedProofReceipt = _SIGNED,
    *,
    result: VerificationResult | None = None,
) -> SignedReceiptVerification:
    verifier = Ed25519Verifier({KEY_ID: entry})
    return verify_signed_receipt(envelope, _CP, verifier, verification_result=result)


def assert_not_verified(checked: SignedReceiptVerification) -> None:
    assert checked.status not in VERIFIED_STATUSES
    assert checked.verified is False
    assert checked.signature_valid is False
    assert checked.binding_valid is False
    assert checked.reason


def expected(state: KeyState, signature: str) -> SignedReceiptStatus:
    # The reference provider answers REVOKED before it checks the signature.
    if state is KeyState.REVOKED:
        return SignedReceiptStatus.REVOKED_KEY
    if signature != "valid":
        return SignedReceiptStatus.INVALID_SIGNATURE
    return {
        KeyState.ACTIVE: SignedReceiptStatus.VERIFIED,
        KeyState.RETIRED: SignedReceiptStatus.VERIFIED_RETIRED_KEY,
        KeyState.UNKNOWN: SignedReceiptStatus.UNKNOWN_KEY,
    }[state]


@pytest.mark.parametrize("state", list(KeyState), ids=lambda s: s.value)
@pytest.mark.parametrize("signature", sorted(SIGNATURES))
@pytest.mark.parametrize("with_result", [False, True])
def test_reference_keyring_state_grid_end_to_end(
    state: KeyState, signature: str, with_result: bool
) -> None:
    """Only ACTIVE/RETIRED keys with a valid signature verify; everything else fails closed."""
    checked = check(
        Ed25519VerificationKey(_KEY.public_key(), state),
        SIGNATURES[signature],
        result=_RESULT if with_result else None,
    )
    want = expected(state, signature)
    assert checked.status is want
    assert checked.key_state is state
    if want in VERIFIED_STATUSES:
        assert checked.verified and checked.signature_valid and checked.binding_valid
    else:
        assert_not_verified(checked)


def test_key_id_lookup_is_exact() -> None:
    """A key_id that differs only by case or whitespace is an unknown key."""
    entry = Ed25519VerificationKey(_KEY.public_key())
    for key_id in (KEY_ID.upper(), f" {KEY_ID}", f"{KEY_ID} ", f"{KEY_ID}\n"):
        checked = verify_signed_receipt(_SIGNED, _CP, Ed25519Verifier({key_id: entry}))
        assert checked.status is SignedReceiptStatus.UNKNOWN_KEY, repr(key_id)
        assert checked.key_state is KeyState.UNKNOWN
        assert_not_verified(checked)


def test_empty_keyring_is_unknown_key() -> None:
    checked = verify_signed_receipt(_SIGNED, _CP, Ed25519Verifier({}))
    assert checked.status is SignedReceiptStatus.UNKNOWN_KEY
    assert_not_verified(checked)


MISCONFIGURED: dict[str, Any] = {
    "private_key_in_keyring": Ed25519VerificationKey(_KEY),  # type: ignore[arg-type]
    "raw_public_bytes": Ed25519VerificationKey(_KEY.public_key().public_bytes_raw()),  # type: ignore[arg-type]
    "none_public_key": Ed25519VerificationKey(None),  # type: ignore[arg-type]
    "x25519_public_key": Ed25519VerificationKey(X25519PrivateKey.generate().public_key()),  # type: ignore[arg-type]
    "bare_public_key_entry": _KEY.public_key(),
    "none_entry": None,
}


@pytest.mark.parametrize("name", sorted(MISCONFIGURED))
@pytest.mark.parametrize("with_result", [False, True])
def test_misconfigured_keyring_entry_is_provider_error(name: str, with_result: bool) -> None:
    """A keyring value the provider cannot use raises inside it; core maps that to PROVIDER_ERROR.

    ``None`` as the whole entry is the exception: the provider reads it as a missing key.
    """
    checked = check(MISCONFIGURED[name], result=_RESULT if with_result else None)
    if name == "none_entry":
        assert checked.status is SignedReceiptStatus.UNKNOWN_KEY
    else:
        assert checked.status is SignedReceiptStatus.PROVIDER_ERROR
        assert checked.reason == "signature verifier raised AttributeError"
        assert checked.key_state is None
    assert_not_verified(checked)


def test_ed448_public_key_under_the_ed25519_name_never_verifies() -> None:
    entry = Ed25519VerificationKey(Ed448PrivateKey.generate().public_key())  # type: ignore[arg-type]
    checked = check(entry)
    assert checked.status is SignedReceiptStatus.INVALID_SIGNATURE
    assert_not_verified(checked)


@pytest.mark.parametrize(
    "state",
    [KeyState.RETIRED, KeyState.REVOKED, KeyState.UNKNOWN, "ACTIVE", "active", None],
    ids=repr,
)
def test_reference_signer_refuses_any_state_but_the_active_member(state: Any) -> None:
    """New receipts need ``KeyState.ACTIVE`` itself; a plain ``"ACTIVE"`` string is refused."""
    with pytest.raises(ValueError, match="only ACTIVE"):
        sign_receipt(_RESULT.receipt, Ed25519Signer(_KEY, KEY_ID, key_state=state))


# --- pinned (register row P2): plain-string keyring states ---------------------------------

STRING_STATES_THAT_VERIFY = ["COMPROMISED", "revoked", "", "ACTIVE", "RETIRED"]


@pytest.mark.parametrize("state", STRING_STATES_THAT_VERIFY, ids=repr)
@pytest.mark.parametrize("with_result", [False, True])
def test_pinned_p2_reference_keyring_string_state_verifies_as_active(
    state: str, with_result: bool
) -> None:
    """P2 through the shipped provider: the keyring state is passed to core unchanged.

    ``Ed25519VerificationKey`` does not check its ``state``. Core's deny-list does not hold
    these strings, so the receipt is ``VERIFIED``; a plain ``"RETIRED"`` loses the
    ``VERIFIED_RETIRED_KEY`` label.
    """
    checked = check(
        Ed25519VerificationKey(_KEY.public_key(), state),  # type: ignore[arg-type]
        result=_RESULT if with_result else None,
    )
    assert checked.status is SignedReceiptStatus.VERIFIED
    assert checked.verified is True
    assert checked.key_state == state


@pytest.mark.parametrize("state", STRING_STATES_THAT_VERIFY, ids=repr)
def test_pinned_p2_string_state_still_needs_a_valid_signature_and_binding(state: str) -> None:
    """The P2 pass-through only skips the key-state check; signature and binding still apply."""
    entry = Ed25519VerificationKey(_KEY.public_key(), state)  # type: ignore[arg-type]
    for name in ("garbage", "other_key"):
        checked = check(entry, SIGNATURES[name])
        assert checked.status is SignedReceiptStatus.INVALID_SIGNATURE, name
        assert_not_verified(checked)
    other_cp = replace(_CP, output={"answer": 43})
    checked = verify_signed_receipt(_SIGNED, other_cp, Ed25519Verifier({KEY_ID: entry}))
    assert checked.status is SignedReceiptStatus.INVALID_BINDING
    assert checked.verified is False


def test_pinned_p2_plain_revoked_string_fails_closed_without_the_revoked_label() -> None:
    """A plain ``"REVOKED"`` skips the provider's ``is KeyState.REVOKED`` short-circuit.

    The signature is checked first. A valid one then hits core's deny-list (``"REVOKED"``
    equals the ``str`` enum member) and is labelled ``UNKNOWN_KEY``; an invalid one is
    ``INVALID_SIGNATURE``. Neither verifies, and neither is ``REVOKED_KEY``.
    """
    entry = Ed25519VerificationKey(_KEY.public_key(), "REVOKED")  # type: ignore[arg-type]
    want = {
        "valid": SignedReceiptStatus.UNKNOWN_KEY,
        "garbage": SignedReceiptStatus.INVALID_SIGNATURE,
        "other_key": SignedReceiptStatus.INVALID_SIGNATURE,
    }
    for name, status in want.items():
        for result in (None, _RESULT):
            checked = check(entry, SIGNATURES[name], result=result)
            assert checked.status is status, name
            assert checked.status is not SignedReceiptStatus.REVOKED_KEY
            assert_not_verified(checked)
