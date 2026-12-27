---
node_type: report
title: "Finding 2026-12-16: signed-receipt signature string is not canonical; decision binding needs the result"
description: "Signed receipt findings S1-S2: several non-canonical base64url strings decode to the same signature bytes and verify (not a forgery), and without a verification result the verification_digest is only format-checked."
service: _core
status: active
updated: 2026-12-16
generated: { by: claude-code/fable-5-2, at: 2026-12-27T12:00:00Z }
finding_status: open
links:
  documents: [../../src/evidencebound/signing.py, ../../tests/test_signing_properties.py]
---
# Finding 2026-12-16: signed-receipt signature string is not canonical; decision binding needs the result

- Status: **open, awaiting owner decision** (control issue #80, night task T12)
- Scope: `src/evidencebound/signing.py` (`_decode_signature`, `verify_signed_receipt`)
- Pinned by: `tests/test_signing_properties.py`
- Trust semantics: **unchanged**. This record only describes and pins current behaviour.

## Property that holds

For an issued `SignedProofReceipt`, changing any single field (`algorithm`, `key_id`,
`signature_version`, `signature_encoding`, or any of the 7 `ProofReceipt` fields) never
yields `VERIFIED` or `VERIFIED_RETIRED_KEY`. This holds under an ACTIVE and a RETIRED key,
with and without a `verification_result`, and the signature layer itself rejects every
such change (`signature_valid is False`). No signature *bytes* other than the issued ones
ever verified (64×8 single-bit flips, random byte strings, and a genuine signature from
another registered key spliced in).

## S1: the `signature` string has several accepted encodings of the same bytes

**Proposed severity:** low (owner to confirm). This is not a forgery: the signed message
and the signature bytes are unchanged.

`signature_encoding` is declared `base64url-no-pad`, but `_decode_signature` re-pads the
string and calls `base64.b64decode(..., validate=True)`. That call does not reject:

- non-zero trailing bits in the final character. An Ed25519 signature (64 bytes) is 86
  characters, so the last one carries 4 unused bits. The 15 other characters with the
  same top 2 bits decode to identical bytes;
- explicit `=` / `==` padding.

So 17 strings other than the issued one verify for every receipt.
`test_pinned_non_canonical_signature_encodings_are_accepted` pins this.

Impact: anything that identifies a signed envelope by its serialized form (deduplication,
caching, a digest over `to_dict()`, equality of two stored envelopes) can see two
"different" envelopes that are the same signature. Trust decisions are unaffected.

Options:

- **S1-A**: reject non-canonical encodings in `_decode_signature`: re-encode the decoded
  bytes and require an exact match with the input string. This is a small tightening, and
  previously issued signatures still verify, because `sign_receipt` always emits the
  canonical form. A scratch mutant of exactly this change made only the pinning test fail
  (31 of 32 still passed).
- **S1-B**: keep the lenient decoder, and document that envelope identity is the decoded
  signature bytes, not the string.
- **S1-C**: no change; keep the pin as a known limitation.

## S2 (informational): without a result, `verification_digest` is only format-checked

With `verification_result=None`, `verify_signed_receipt` binds the receipt to the
checkpoint through `verify_receipt`. That checks `verification_digest` is 64 hex
characters, but it cannot recompute it. A receipt that the trusted key signed with any
well-formed digest therefore verifies against the checkpoint alone. When the honest result
is supplied, the check returns `INVALID_BINDING`.
`test_pinned_verification_digest_is_unbound_without_a_result` pins this.

This follows from the API shape, and it is consistent with the function's docstring. It
means a signed receipt authenticates *the decision* only when the caller passes the
result. Options: document this in `docs/INTEGRATION.md` (S2-A), or add a
`require_result=True` mode (S2-B). Both need an owner decision.

## Evidence (2026-12-16, this session)

- `.venv/Scripts/python -m pytest tests/test_signing_properties.py -o addopts=""` → `32 passed`.
- A scratch mutation run outside the repo (`%TEMP%/t12_scratch/run_mutants.py`, with
  `PYTHONPATH` set to a patched copy of `src/`) caught 5 of 5 mutants: `key_id` dropped
  from the signed payload; `policy_version` dropped from the receipt dict;
  `INVALID_SIGNATURE` treated as verified; binding skipped; and strict canonical decoding
  (S1-A, which fails only the S1 pin).
