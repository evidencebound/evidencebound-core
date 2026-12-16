"""T15: misbehaving ReceiptSigner / ReceiptVerifier providers and Ed25519 key rotation.

Contract under test (SPEC "Signed receipts", THREAT_MODEL signed-receipt rows,
docs/SIGNED_RECEIPTS.md): provider exceptions, unsupported algorithms, malformed
signatures, invalid signature results, and REVOKED/UNKNOWN keys fail closed. A
misbehaving provider must never turn into ``VERIFIED`` / ``VERIFIED_RETIRED_KEY``
except where pinned below as current behaviour (finding
``docs/findings/2026-12-16-signature-providers.md``, P1-P3).
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, replace
from typing import Any

import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from evidencebound import (
    Checkpoint,
    EvidenceRecord,
    KeyState,
    PolicyBinding,
    ProvenanceRecord,
    SignatureCheck,
    SignatureCheckStatus,
    SignedProofReceipt,
    SignedReceiptStatus,
    SignedReceiptVerification,
    VerificationResult,
    sign_receipt,
    signed_receipt_bytes,
    verify_checkpoint,
    verify_signed_receipt,
)
from evidencebound.providers.ed25519 import (
    ED25519_ALGORITHM,
    Ed25519Signer,
    Ed25519VerificationKey,
    Ed25519Verifier,
)

VERIFIED_STATUSES = {SignedReceiptStatus.VERIFIED, SignedReceiptStatus.VERIFIED_RETIRED_KEY}


def make_checkpoint(checkpoint_id: str = "cp-providers", answer: int = 42) -> Checkpoint:
    return Checkpoint(
        checkpoint_id,
        "agent",
        (EvidenceRecord("e1", {"value": 1}, ProvenanceRecord("source", "urn:test:1")),),
        {"answer": answer},
        PolicyBinding("policy", "1"),
    )


@dataclass
class Material:
    checkpoint: Checkpoint
    result: VerificationResult
    signed: SignedProofReceipt
    private_key: Ed25519PrivateKey


def material(key_id: str = "key-1") -> Material:
    cp = make_checkpoint()
    result = verify_checkpoint(cp)
    private_key = Ed25519PrivateKey.generate()
    signed = sign_receipt(result.receipt, Ed25519Signer(private_key, key_id))
    return Material(cp, result, signed, private_key)


class RecordingVerifier:
    """Returns a fixed value (or raises) and records every call."""

    def __init__(self, returns: Any = None, raises: BaseException | None = None) -> None:
        self.returns = returns
        self.raises = raises
        self.calls: list[dict[str, Any]] = []

    def verify(self, *, algorithm: str, key_id: str, message: bytes, signature: bytes) -> Any:
        self.calls.append(
            {"algorithm": algorithm, "key_id": key_id, "message": message, "signature": signature}
        )
        if self.raises is not None:
            raise self.raises
        return self.returns


def outcome(
    m: Material, verifier: Any, *, with_result: bool = False
) -> SignedReceiptVerification | Exception:
    try:
        return verify_signed_receipt(
            m.signed,
            m.checkpoint,
            verifier,
            verification_result=m.result if with_result else None,
        )
    except Exception as exc:  # noqa: BLE001 - the outcome itself is under test
        return exc


def assert_not_verified(checked: SignedReceiptVerification) -> None:
    assert checked.status not in VERIFIED_STATUSES
    assert checked.verified is False
    assert checked.signature_valid is False
    assert checked.binding_valid is False


# --- verifier raises -------------------------------------------------------------------

RAISED = [
    ValueError("boom"),
    RuntimeError("remote KMS unavailable"),
    KeyError("key-1"),
    TypeError("bad arg"),
    AttributeError("missing"),
    AssertionError("internal"),
    InvalidSignature(),
    TimeoutError("hsm"),
    OSError("socket"),
    RecursionError("deep"),
    NotImplementedError("todo"),
]


@pytest.mark.parametrize("exc", RAISED, ids=lambda e: type(e).__name__)
@pytest.mark.parametrize("with_result", [False, True])
def test_verifier_exception_is_provider_error(exc: Exception, with_result: bool) -> None:
    m = material()
    verifier = RecordingVerifier(raises=exc)
    checked = outcome(m, verifier, with_result=with_result)
    assert isinstance(checked, SignedReceiptVerification)
    assert checked.status is SignedReceiptStatus.PROVIDER_ERROR
    assert_not_verified(checked)
    assert checked.key_state is None
    assert checked.reason == f"signature verifier raised {type(exc).__name__}"
    assert len(verifier.calls) == 1


def test_verifier_base_exception_propagates() -> None:
    """KeyboardInterrupt/SystemExit are not provider errors; they are not swallowed."""
    m = material()
    for exc in (KeyboardInterrupt(), SystemExit(3)):
        with pytest.raises(type(exc)):
            verify_signed_receipt(m.signed, m.checkpoint, RecordingVerifier(raises=exc))


# --- verifier is called with exactly the signed bytes ----------------------------------


def test_verifier_receives_exact_envelope_inputs() -> None:
    m = material()
    verifier = RecordingVerifier(SignatureCheck(SignatureCheckStatus.VERIFIED, KeyState.ACTIVE))
    checked = verify_signed_receipt(m.signed, m.checkpoint, verifier)
    assert checked.status is SignedReceiptStatus.VERIFIED
    (call,) = verifier.calls
    assert call["algorithm"] == m.signed.algorithm == ED25519_ALGORITHM
    assert call["key_id"] == m.signed.key_id == "key-1"
    assert call["message"] == signed_receipt_bytes(m.signed)
    assert isinstance(call["signature"], bytes) and len(call["signature"]) == 64
    # and they are the bytes the real key signed
    m.private_key.public_key().verify(call["signature"], call["message"])


@pytest.mark.parametrize(
    "envelope_change",
    [
        {"signature_version": "2"},
        {"signature_encoding": "hex"},
        {"algorithm": "  "},
        {"key_id": ""},
        {"signature": ""},
        {"signature": "not base64!"},
        {"signature": "éééé"},
    ],
)
def test_verifier_not_consulted_for_invalid_envelope(envelope_change: dict[str, str]) -> None:
    m = material()
    m.signed = replace(m.signed, **envelope_change)
    verifier = RecordingVerifier(SignatureCheck(SignatureCheckStatus.VERIFIED, KeyState.ACTIVE))
    checked = outcome(m, verifier)
    assert isinstance(checked, SignedReceiptVerification)
    assert checked.status in {
        SignedReceiptStatus.INVALID_ENVELOPE,
        SignedReceiptStatus.INVALID_SIGNATURE,
    }
    assert_not_verified(checked)
    assert verifier.calls == []


# --- full SignatureCheck grid ----------------------------------------------------------

KEY_STATES: list[KeyState | None] = [*KeyState, None]

EXPECTED_NON_VERIFIED = {
    SignatureCheckStatus.INVALID_SIGNATURE: SignedReceiptStatus.INVALID_SIGNATURE,
    SignatureCheckStatus.UNSUPPORTED_ALGORITHM: SignedReceiptStatus.UNSUPPORTED_ALGORITHM,
    SignatureCheckStatus.UNKNOWN_KEY: SignedReceiptStatus.UNKNOWN_KEY,
    SignatureCheckStatus.REVOKED_KEY: SignedReceiptStatus.REVOKED_KEY,
}


def expected_status(
    status: SignatureCheckStatus, key_state: KeyState | None
) -> SignedReceiptStatus:
    if status is not SignatureCheckStatus.VERIFIED:
        return EXPECTED_NON_VERIFIED[status]
    if key_state is KeyState.ACTIVE:
        return SignedReceiptStatus.VERIFIED
    if key_state is KeyState.RETIRED:
        return SignedReceiptStatus.VERIFIED_RETIRED_KEY
    if key_state is KeyState.REVOKED:
        return SignedReceiptStatus.REVOKED_KEY
    return SignedReceiptStatus.UNKNOWN_KEY


@pytest.mark.parametrize(
    ("status", "key_state"),
    list(itertools.product(SignatureCheckStatus, KEY_STATES)),
    ids=lambda v: "None" if v is None else v.value,
)
@pytest.mark.parametrize("with_result", [False, True])
def test_signature_check_grid(
    status: SignatureCheckStatus, key_state: KeyState | None, with_result: bool
) -> None:
    """Every (status, key_state) pair, including disagreeing ones, maps fail-closed.

    Verified iff the provider says VERIFIED *and* the key state is ACTIVE or RETIRED.
    """
    m = material()
    checked = outcome(
        m, RecordingVerifier(SignatureCheck(status, key_state, "")), with_result=with_result
    )
    assert isinstance(checked, SignedReceiptVerification)
    want = expected_status(status, key_state)
    assert checked.status is want
    assert checked.key_state is key_state
    if want in VERIFIED_STATUSES:
        assert checked.verified and checked.signature_valid and checked.binding_valid
    else:
        assert_not_verified(checked)
        assert checked.reason  # never an empty explanation


@pytest.mark.parametrize("key_state", [KeyState.ACTIVE, KeyState.RETIRED])
def test_lying_verifier_cannot_bypass_binding(key_state: KeyState) -> None:
    """A verifier that always says VERIFIED still cannot make a wrong binding verify."""
    m = material()
    always = RecordingVerifier(SignatureCheck(SignatureCheckStatus.VERIFIED, key_state))
    other_cp = make_checkpoint(answer=43)
    other_result = verify_checkpoint(other_cp)
    cases = [
        (replace(m.signed, receipt=other_result.receipt), m.checkpoint, None),
        (m.signed, other_cp, None),
        (m.signed, m.checkpoint, other_result),
        (
            replace(m.signed, receipt=replace(m.signed.receipt, policy_version="2")),
            m.checkpoint,
            None,
        ),
    ]
    for envelope, cp, result in cases:
        checked = verify_signed_receipt(envelope, cp, always, verification_result=result)
        assert checked.status is SignedReceiptStatus.INVALID_BINDING
        assert checked.verified is False
        assert checked.binding_valid is False
        assert checked.signature_valid is True  # the provider's claim, reported as such


# --- verifier returns something that is not a SignatureCheck ---------------------------


@dataclass
class DuckCheck:
    status: Any
    key_state: Any = None
    reason: str = ""


NON_CHECKS: list[Any] = [
    None,
    True,
    1,
    "VERIFIED",
    b"VERIFIED",
    SignatureCheckStatus.VERIFIED,
    KeyState.ACTIVE,
    {"status": SignatureCheckStatus.VERIFIED, "key_state": KeyState.ACTIVE},
    (SignatureCheckStatus.VERIFIED, KeyState.ACTIVE),
    object(),
]


@pytest.mark.parametrize("returned", NON_CHECKS, ids=repr)
def test_non_signature_check_return_never_verifies(returned: Any) -> None:
    m = material()
    checked = outcome(m, RecordingVerifier(returned))
    if isinstance(checked, SignedReceiptVerification):
        assert_not_verified(checked)
    else:
        # P1 (pinned): raised outside the provider try-block, not PROVIDER_ERROR.
        assert isinstance(checked, AttributeError)


def test_pinned_p1_non_check_return_raises_instead_of_provider_error() -> None:
    m = material()
    for returned in NON_CHECKS:
        checked = outcome(m, RecordingVerifier(returned))
        assert isinstance(checked, AttributeError), returned


def test_pinned_p1_duck_typed_check_is_accepted() -> None:
    """Core reads ``.status``/``.key_state`` without an isinstance check."""
    m = material()
    duck = DuckCheck(SignatureCheckStatus.VERIFIED, KeyState.ACTIVE)
    checked = outcome(m, RecordingVerifier(duck))
    assert isinstance(checked, SignedReceiptVerification)
    assert checked.status is SignedReceiptStatus.VERIFIED
    for status in EXPECTED_NON_VERIFIED:
        checked = outcome(m, RecordingVerifier(DuckCheck(status, KeyState.ACTIVE)))
        assert isinstance(checked, SignedReceiptVerification)
        assert_not_verified(checked)


# --- non-enum status / key_state values ------------------------------------------------


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ("INVALID_SIGNATURE", SignedReceiptStatus.INVALID_SIGNATURE),
        ("UNSUPPORTED_ALGORITHM", SignedReceiptStatus.UNSUPPORTED_ALGORITHM),
        ("UNKNOWN_KEY", SignedReceiptStatus.UNKNOWN_KEY),
        ("REVOKED_KEY", SignedReceiptStatus.REVOKED_KEY),
        ("VERIFIED", SignedReceiptStatus.PROVIDER_ERROR),
        ("verified", SignedReceiptStatus.PROVIDER_ERROR),
        ("OK", SignedReceiptStatus.PROVIDER_ERROR),
        (True, SignedReceiptStatus.PROVIDER_ERROR),
        (0, SignedReceiptStatus.PROVIDER_ERROR),
        (None, SignedReceiptStatus.PROVIDER_ERROR),
    ],
)
def test_non_enum_status_with_reason_fails_closed(
    status: Any, expected: SignedReceiptStatus
) -> None:
    """A status that is not the VERIFIED enum member is never verified (identity check)."""
    m = material()
    checked = outcome(m, RecordingVerifier(SignatureCheck(status, KeyState.ACTIVE, "r")))
    assert isinstance(checked, SignedReceiptVerification)
    assert checked.status is expected
    assert_not_verified(checked)


@pytest.mark.parametrize("status", ["VERIFIED", "OK", True, None, 0])
def test_pinned_p3_non_enum_status_without_reason_raises(status: Any) -> None:
    """P3: the empty-reason fallback calls ``status.value``; a plain value raises."""
    m = material()
    checked = outcome(m, RecordingVerifier(SignatureCheck(status, KeyState.ACTIVE, "")))
    assert isinstance(checked, AttributeError)


@pytest.mark.parametrize("status", [["VERIFIED"], {"VERIFIED": 1}])
def test_pinned_p3_unhashable_status_raises(status: Any) -> None:
    m = material()
    checked = outcome(m, RecordingVerifier(SignatureCheck(status, KeyState.ACTIVE, "r")))
    assert isinstance(checked, TypeError)


@pytest.mark.parametrize(
    ("key_state", "expected"),
    [
        # The deny-list is a set (hash/eq), but the REVOKED label uses ``is``,
        # so a plain "REVOKED" string is reported as UNKNOWN_KEY. Still fail-closed.
        ("REVOKED", SignedReceiptStatus.UNKNOWN_KEY),
        ("UNKNOWN", SignedReceiptStatus.UNKNOWN_KEY),
    ],
)
def test_string_deny_listed_key_state_fails_closed(
    key_state: str, expected: SignedReceiptStatus
) -> None:
    """``KeyState`` is a ``str`` enum, so the plain strings hit the deny-list too."""
    m = material()
    checked = outcome(
        m, RecordingVerifier(SignatureCheck(SignatureCheckStatus.VERIFIED, key_state))
    )  # type: ignore[arg-type]
    assert isinstance(checked, SignedReceiptVerification)
    assert checked.status is expected
    assert_not_verified(checked)


# ``set()`` is included on purpose: ``set.__contains__`` retries an unhashable set
# as a frozenset, so it reaches the pass-through path instead of raising.
PASS_THROUGH_KEY_STATES: list[Any] = [
    "ACTIVE",
    "RETIRED",
    "COMPROMISED",
    "",
    "revoked",
    0,
    1,
    False,
    object(),
    set(),
]


@pytest.mark.parametrize("key_state", PASS_THROUGH_KEY_STATES, ids=repr)
@pytest.mark.parametrize("with_result", [False, True])
def test_pinned_p2_unrecognised_key_state_verifies_as_active(
    key_state: Any, with_result: bool
) -> None:
    """P2: the key-state check is a deny-list ({REVOKED, UNKNOWN, None}).

    Any other value, including a plain ``"RETIRED"`` string and unknown states, is
    reported as ``VERIFIED`` (not ``VERIFIED_RETIRED_KEY``).
    """
    m = material()
    checked = outcome(
        m,
        RecordingVerifier(SignatureCheck(SignatureCheckStatus.VERIFIED, key_state)),
        with_result=with_result,
    )
    assert isinstance(checked, SignedReceiptVerification)
    assert checked.status is SignedReceiptStatus.VERIFIED
    assert checked.verified is True
    assert checked.key_state is key_state


@pytest.mark.parametrize("key_state", [["ACTIVE"], {"s": 1}], ids=repr)
def test_pinned_p2_unhashable_key_state_raises(key_state: Any) -> None:
    m = material()
    checked = outcome(
        m, RecordingVerifier(SignatureCheck(SignatureCheckStatus.VERIFIED, key_state))
    )
    assert isinstance(checked, TypeError)


# --- misbehaving signers ---------------------------------------------------------------


class StubSigner:
    def __init__(
        self,
        sign_with: Ed25519PrivateKey | None = None,
        *,
        algorithm: Any = ED25519_ALGORITHM,
        key_id: Any = "key-1",
        key_state: Any = KeyState.ACTIVE,
        returns: Any = None,
        raises: BaseException | None = None,
        tamper: bytes = b"",
    ) -> None:
        self.sign_with = sign_with
        self.algorithm = algorithm
        self.key_id = key_id
        self.key_state = key_state
        self.returns = returns
        self.raises = raises
        self.tamper = tamper
        self.messages: list[bytes] = []

    def sign(self, message: bytes) -> Any:
        self.messages.append(message)
        if self.raises is not None:
            raise self.raises
        if self.sign_with is not None:
            return self.sign_with.sign(message + self.tamper)
        return self.returns


def receipt_and_cp() -> tuple[VerificationResult, Checkpoint]:
    cp = make_checkpoint()
    return verify_checkpoint(cp), cp


@pytest.mark.parametrize(
    "key_state",
    [KeyState.RETIRED, KeyState.REVOKED, KeyState.UNKNOWN, "ACTIVE", None, True],
    ids=repr,
)
def test_signer_must_be_active_enum(key_state: Any) -> None:
    result, _ = receipt_and_cp()
    signer = StubSigner(Ed25519PrivateKey.generate(), key_state=key_state)
    with pytest.raises(ValueError, match="only ACTIVE"):
        sign_receipt(result.receipt, signer)
    assert signer.messages == []


@pytest.mark.parametrize(
    "returned",
    [None, "", b"", "c2ln", bytearray(b"\x01" * 64), memoryview(b"\x01" * 64), 0, [1, 2], 64],
    ids=repr,
)
def test_signer_non_bytes_or_empty_signature_is_rejected(returned: Any) -> None:
    result, _ = receipt_and_cp()
    with pytest.raises(ValueError, match="empty or non-bytes"):
        sign_receipt(result.receipt, StubSigner(returns=returned))


@pytest.mark.parametrize("exc", [RuntimeError("kms"), InvalidSignature(), OSError("hsm")], ids=repr)
def test_signer_exception_propagates_and_no_envelope(exc: Exception) -> None:
    result, _ = receipt_and_cp()
    with pytest.raises(type(exc)):
        sign_receipt(result.receipt, StubSigner(raises=exc))


@pytest.mark.parametrize(
    ("field", "value"),
    [("algorithm", ""), ("algorithm", " \t"), ("key_id", ""), ("key_id", "  ")],
)
def test_signer_blank_metadata_rejected(field: str, value: str) -> None:
    result, _ = receipt_and_cp()
    signer = StubSigner(Ed25519PrivateKey.generate(), **{field: value})
    with pytest.raises(ValueError, match="non-empty"):
        sign_receipt(result.receipt, signer)
    assert signer.messages == []


def test_signer_metadata_is_stripped_and_signed_as_stripped() -> None:
    result, cp = receipt_and_cp()
    key = Ed25519PrivateKey.generate()
    signer = StubSigner(key, algorithm=f" {ED25519_ALGORITHM}\n", key_id="\tkey-1 ")
    signed = sign_receipt(result.receipt, signer)
    assert (signed.algorithm, signed.key_id) == (ED25519_ALGORITHM, "key-1")
    assert signer.messages == [signed_receipt_bytes(signed)]
    verifier = Ed25519Verifier({"key-1": Ed25519VerificationKey(key.public_key())})
    checked = verify_signed_receipt(signed, cp, verifier, verification_result=result)
    assert checked.status is SignedReceiptStatus.VERIFIED


def test_signer_metadata_disagreeing_with_its_key_never_verifies() -> None:
    """A signer whose claimed algorithm/key_id differ from what it signs with."""
    result, cp = receipt_and_cp()
    k1, k2, rogue = (Ed25519PrivateKey.generate() for _ in range(3))
    verifier = Ed25519Verifier(
        {
            "key-1": Ed25519VerificationKey(k1.public_key()),
            "key-2": Ed25519VerificationKey(k2.public_key()),
        }
    )
    cases = {
        # claims key-2, signs with key-1
        "wrong registered key": (
            StubSigner(k1, key_id="key-2"),
            SignedReceiptStatus.INVALID_SIGNATURE,
        ),
        # claims key-1, signs with an unregistered key
        "unregistered key": (
            StubSigner(rogue, key_id="key-1"),
            SignedReceiptStatus.INVALID_SIGNATURE,
        ),
        # claims an unregistered key_id
        "unknown key_id": (StubSigner(rogue, key_id="key-9"), SignedReceiptStatus.UNKNOWN_KEY),
        # claims another algorithm
        "other algorithm": (
            StubSigner(k1, algorithm="Ed448"),
            SignedReceiptStatus.UNSUPPORTED_ALGORITHM,
        ),
        "algorithm case": (
            StubSigner(k1, algorithm="ed25519"),
            SignedReceiptStatus.UNSUPPORTED_ALGORITHM,
        ),
        # signs something other than the message it was given
        "signs other bytes": (StubSigner(k1, tamper=b"x"), SignedReceiptStatus.INVALID_SIGNATURE),
        # returns a signature of the wrong length
        "short signature": (
            StubSigner(returns=b"\x00" * 32),
            SignedReceiptStatus.INVALID_SIGNATURE,
        ),
        "long signature": (StubSigner(returns=b"\x00" * 65), SignedReceiptStatus.INVALID_SIGNATURE),
    }
    for name, (signer, want) in cases.items():
        signed = sign_receipt(result.receipt, signer)
        for vr in (None, result):
            checked = verify_signed_receipt(signed, cp, verifier, verification_result=vr)
            assert checked.status is want, name
            assert_not_verified(checked)


# --- Ed25519 key rotation (same key_id) ------------------------------------------------


def verifier_for(key: Ed25519PrivateKey, state: KeyState, key_id: str = "k") -> Ed25519Verifier:
    return Ed25519Verifier({key_id: Ed25519VerificationKey(key.public_key(), state)})


@pytest.mark.parametrize("with_result", [False, True])
def test_ed25519_rotation_active_retired_revoked(with_result: bool) -> None:
    result, cp = receipt_and_cp()
    key = Ed25519PrivateKey.generate()
    signed = sign_receipt(result.receipt, Ed25519Signer(key, "k"))
    vr = result if with_result else None

    expected = {
        KeyState.ACTIVE: (SignedReceiptStatus.VERIFIED, True),
        KeyState.RETIRED: (SignedReceiptStatus.VERIFIED_RETIRED_KEY, True),
        KeyState.REVOKED: (SignedReceiptStatus.REVOKED_KEY, False),
        KeyState.UNKNOWN: (SignedReceiptStatus.UNKNOWN_KEY, False),
    }
    for state, (want, verified) in expected.items():
        checked = verify_signed_receipt(
            signed, cp, verifier_for(key, state), verification_result=vr
        )
        assert checked.status is want, state
        assert checked.verified is verified
        assert checked.key_state is state
        if not verified:
            assert_not_verified(checked)

    # Revocation wins regardless of signature validity: even a garbage signature
    # reports REVOKED_KEY, never INVALID_SIGNATURE-then-something-else.
    garbage = replace(signed, signature="A" * 86)
    checked = verify_signed_receipt(garbage, cp, verifier_for(key, KeyState.REVOKED))
    assert checked.status is SignedReceiptStatus.REVOKED_KEY


def test_ed25519_rotation_to_new_key() -> None:
    result, cp = receipt_and_cp()
    old, new = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    old_signed = sign_receipt(result.receipt, Ed25519Signer(old, "k-old"))

    # Retired/revoked signers cannot issue new receipts.
    for state in (KeyState.RETIRED, KeyState.REVOKED, KeyState.UNKNOWN):
        with pytest.raises(ValueError, match="only ACTIVE"):
            sign_receipt(result.receipt, Ed25519Signer(old, "k-old", key_state=state))

    new_signed = sign_receipt(result.receipt, Ed25519Signer(new, "k-new"))

    def keyring(old_state: KeyState) -> Ed25519Verifier:
        return Ed25519Verifier(
            {
                "k-old": Ed25519VerificationKey(old.public_key(), old_state),
                "k-new": Ed25519VerificationKey(new.public_key(), KeyState.ACTIVE),
            }
        )

    retired = keyring(KeyState.RETIRED)
    assert (
        verify_signed_receipt(old_signed, cp, retired).status
        is SignedReceiptStatus.VERIFIED_RETIRED_KEY
    )
    assert verify_signed_receipt(new_signed, cp, retired).status is SignedReceiptStatus.VERIFIED

    revoked = keyring(KeyState.REVOKED)
    assert verify_signed_receipt(old_signed, cp, revoked).status is SignedReceiptStatus.REVOKED_KEY
    assert verify_signed_receipt(new_signed, cp, revoked).status is SignedReceiptStatus.VERIFIED

    # Cross-splicing signatures between key ids never verifies.
    spliced_new_as_old = replace(new_signed, key_id="k-old")
    spliced_old_as_new = replace(old_signed, key_id="k-new")
    for envelope in (spliced_new_as_old, spliced_old_as_new):
        for ring in (retired, keyring(KeyState.ACTIVE)):
            checked = verify_signed_receipt(envelope, cp, ring)
            assert checked.status is SignedReceiptStatus.INVALID_SIGNATURE
            assert_not_verified(checked)


def test_ed25519_verifier_snapshots_its_keyring() -> None:
    """Revoking a key requires a new verifier: the constructor copies the mapping."""
    result, cp = receipt_and_cp()
    key = Ed25519PrivateKey.generate()
    signed = sign_receipt(result.receipt, Ed25519Signer(key, "k"))
    ring = {"k": Ed25519VerificationKey(key.public_key(), KeyState.ACTIVE)}
    verifier = Ed25519Verifier(ring)
    ring["k"] = Ed25519VerificationKey(key.public_key(), KeyState.REVOKED)
    del ring["k"]
    assert verify_signed_receipt(signed, cp, verifier).status is SignedReceiptStatus.VERIFIED
    assert (
        verify_signed_receipt(signed, cp, Ed25519Verifier(ring)).status
        is SignedReceiptStatus.UNKNOWN_KEY
    )
