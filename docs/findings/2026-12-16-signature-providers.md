---
node_type: report
title: "Finding 2026-12-16: misbehaving signature providers"
description: "Signature provider findings P1-P3: a verifier returning a non-SignatureCheck raises instead of PROVIDER_ERROR; the key-state check is a deny-list, so unrecognised states verify as ACTIVE, also through the shipped Ed25519 provider when a keyring uses plain strings; a non-enum status with an empty reason raises."
service: _core
status: active
updated: 2026-12-25
generated: { by: claude-code/fable-5-2, at: 2026-12-27T12:00:00Z }
finding_status: open
links:
  documents: [../../src/evidencebound/signing.py, ../../src/evidencebound/providers/ed25519.py, ../../tests/test_signing_providers.py]
---
# Finding 2026-12-16: misbehaving signature providers

- Status: **open, awaiting owner decision** (control issue #80, night task T15)
- Scope: `src/evidencebound/signing.py` (`verify_signed_receipt`, `sign_receipt`),
  `src/evidencebound/providers/ed25519.py`
- Pinned by: `tests/test_signing_providers.py`
- Trust semantics: **unchanged**. This record only describes and pins current behaviour.

## What holds

- A verifier that raises any `Exception` (11 classes tried, including `InvalidSignature`,
  `TimeoutError`, `RecursionError`) gives `PROVIDER_ERROR`, with `verified`,
  `signature_valid` and `binding_valid` all `False`, with and without a result.
  `KeyboardInterrupt`/`SystemExit` propagate (not swallowed).
- Every `SignatureCheckStatus` × `KeyState ∪ {None}` pair (25 pairs, with and without a
  result) maps fail-closed. The result is verified **iff** the status is the `VERIFIED` enum
  member **and** the key state is `ACTIVE` (→ `VERIFIED`) or `RETIRED`
  (→ `VERIFIED_RETIRED_KEY`). Disagreeing pairs (for example `REVOKED_KEY` + `ACTIVE`, or
  `VERIFIED` + `REVOKED`) never verify.
- A verifier that always says `VERIFIED` cannot bypass binding: a swapped receipt, another
  checkpoint, another result, or a mutated receipt field give `INVALID_BINDING`.
- The verifier receives exactly `signed_receipt_bytes(envelope)` and the decoded 64 bytes. It
  is never called for an invalid envelope or a malformed signature string.
- A non-enum status (`"VERIFIED"`, `True`, `None`, …) with a non-empty reason never verifies.
  The check is an identity test against the enum member.
- Signers: a non-`ACTIVE`-enum `key_state` (including the plain string `"ACTIVE"`), blank
  metadata, or a non-`bytes`/empty signature (`bytearray`, `memoryview`, `str`, …) raise
  `ValueError` before an envelope exists. A signer exception propagates. A signer whose
  claimed `key_id`/`algorithm` differs from the key it signs with, that signs other bytes,
  or that returns a 32/65-byte signature, yields an envelope that never verifies
  (`INVALID_SIGNATURE` / `UNKNOWN_KEY` / `UNSUPPORTED_ALGORITHM`).
- Ed25519 rotation of one `key_id`: ACTIVE → `VERIFIED`, RETIRED → `VERIFIED_RETIRED_KEY`,
  REVOKED → `REVOKED_KEY` (even for a garbage signature), UNKNOWN → `UNKNOWN_KEY`.
  Rotating to a new `key_id` keeps old receipts verifiable as retired and then revoked,
  while new ones stay `VERIFIED`. Signatures spliced across key ids give
  `INVALID_SIGNATURE`. `Ed25519Verifier` copies its keyring, so revocation needs a new
  verifier instance (pinned).

## P1 (proposed low): a non-`SignatureCheck` return raises instead of `PROVIDER_ERROR`

`check.status` is read outside the `try` that wraps `verifier.verify`. A verifier that
returns `None`, a bool, a string, the `VERIFIED` enum member, a dict, a tuple or `object()`
makes `verify_signed_receipt` raise `AttributeError`. This fails closed (no result), but
SPEC says provider faults give `PROVIDER_ERROR`, and THREAT_MODEL row "Signature provider
raises unexpectedly" says the same. A duck-typed object with `.status`/`.key_state` is
accepted as if it were a `SignatureCheck`. Pins:
`test_pinned_p1_non_check_return_raises_instead_of_provider_error`,
`test_pinned_p1_duck_typed_check_is_accepted`.

- **P1-A**: if `not isinstance(check, SignatureCheck)`, return `PROVIDER_ERROR`.
- **P1-B**: document that a verifier must return a `SignatureCheck`, and that anything else
  raises.
- **P1-C**: no change.

## P2 (proposed low): the key-state check is a deny-list

After `VERIFIED`, core rejects only `key_state in {REVOKED, UNKNOWN, None}`. Any other value
passes and is reported as `VERIFIED` with `verified=True`: the plain strings `"ACTIVE"`,
`"RETIRED"` and `"COMPROMISED"`, `""`, `0`, `1`, `False`, `object()`, and `set()` (Python
retries an unhashable set as a frozenset). A plain `"RETIRED"` string therefore loses the
`VERIFIED_RETIRED_KEY` distinction. A list or dict key state raises `TypeError`. A plain
`"REVOKED"` string still fails closed, but it is labelled `UNKNOWN_KEY`, because the label
uses `is KeyState.REVOKED`. Pins: `test_pinned_p2_unrecognised_key_state_verifies_as_active`,
`test_pinned_p2_unhashable_key_state_raises`, `test_string_deny_listed_key_state_fails_closed`.

Addendum (night 2026-12-17, #82 T7): P2 also reaches through the shipped Ed25519 provider.
`Ed25519VerificationKey` does not check its `state`, and `Ed25519Verifier` passes it to core
unchanged. A keyring built with plain strings (for example read from a config file) verifies
`"COMPROMISED"`, `"revoked"`, `""`, `"ACTIVE"` and `"RETIRED"` as `VERIFIED`. A plain
`"REVOKED"` skips the provider's `is KeyState.REVOKED` short-circuit: a valid signature is
labelled `UNKNOWN_KEY`, an invalid one `INVALID_SIGNATURE`, never `REVOKED_KEY`. Signature and
binding checks still apply. Pins in `tests/test_signing_key_state_evidence.py`:
`test_pinned_p2_reference_keyring_string_state_verifies_as_active`,
`test_pinned_p2_string_state_still_needs_a_valid_signature_and_binding`,
`test_pinned_p2_plain_revoked_string_fails_closed_without_the_revoked_label`. P2-A would close
the provider path too; P2-B would need to name `Ed25519VerificationKey.state` as well.

Impact: only a buggy or non-enum third-party verifier, or a reference-provider keyring built
with non-enum states (addendum above), can trigger this, and the signature itself was
checked. The `ReceiptVerifier` protocol type
(`key_state: KeyState | None`) excludes these values under mypy. SPEC requires only that
REVOKED/UNKNOWN fail closed, and they do.

- **P2-A**: allow-list. Verify only when `key_state is KeyState.ACTIVE` or
  `is KeyState.RETIRED`. Everything else gives `UNKNOWN_KEY`. This is a tightening.
- **P2-B**: document that verifiers must return `KeyState` members.
- **P2-C**: no change.

## P3 (informational): a non-enum status with an empty reason raises

The non-verified branch builds its reason as `check.reason or check.status.value`. A plain
status value with `reason=""` raises `AttributeError`. A list/dict status raises `TypeError`
in the status-map lookup. Both fail closed, without a result. Pins:
`test_pinned_p3_non_enum_status_without_reason_raises`,
`test_pinned_p3_unhashable_status_raises`. P1-A plus an enum check would cover this too.

Reply `OWNER: P1-<A|B|C>, P2-<A|B|C>` to choose.

## Evidence (2026-12-16, this session)

- `.venv/Scripts/python -m pytest tests/test_signing_providers.py -o addopts=""` → `164 passed`.
- Scratch mutation run outside the repo
  (`%TEMP%/t15_scratch/run_mutants.py`, patched copy of `src/` on `PYTHONPATH`, import path
  printed per mutant) → `ALL_MUTANTS_KILLED`, 7 of 7: REVOKED dropped from the deny-list;
  verifier exceptions not caught; binding skipped after `VERIFIED`; RETIRED reported as
  `VERIFIED`; signer key state not checked; non-bytes signatures accepted; keyring not
  copied.
