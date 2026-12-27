---
node_type: report
title: "Finding 2026-12-16: malformed inputs to `verify_checkpoint` / `verify_receipt`"
description: "Malformed-input findings for verify_checkpoint and verify_receipt: V0 (empty evidence did not BLOCK) is fixed; V1-V4 remain open and cover wrong-typed digests, non-string valid_until and exceptions outside ValueError."
service: _core
status: active
updated: 2026-12-16
generated: { by: claude-code/fable-5-2, at: 2026-12-27T12:00:00Z }
finding_status: open
links:
  documents: [../../src/evidencebound/verification.py, ../../tests/test_verification_fuzz.py]
---
# Finding 2026-12-16: malformed inputs to `verify_checkpoint` / `verify_receipt`

- Status: **V0 fixed** (SPEC conformance, fail-closed tightening); **V1–V4 open, awaiting owner decision**
  (control issue #80, night task T13)
- Scope: `src/evidencebound/verification.py`
- Pinned by: `tests/test_verification_fuzz.py`
- Trust semantics: V0 changes behaviour to match SPEC §4 as written. V1–V4 are unchanged and only pinned.

## Contract under test

A malformed input either raises a documented `ValueError` (this includes
`CanonicalizationError` and the naive-timestamp errors), or returns a `VerificationResult`
that passes `verify_verification_receipt`. That result is `ALLOW` only when every SPEC §4
condition holds: evidence is present, IDs are unique, every assessment is `UNCHANGED`,
integrity is `VERIFIED`, the policy is compatible, and provenance is complete when it is
required. `verify_receipt` returns a `bool`.

This holds for everything below, except the cases listed as V1–V4:

- garbled, naive and random-text `valid_until` values, on the snapshot or on current
  evidence only. An oracle that reads the string independently agrees with every outcome;
- non-EBCJ-1 values (float, NaN, complex, bytes, set, object, non-`str` keys) anywhere in
  the evidence payload, output, provenance metadata, agent, `observed_at` or current
  payload. All of them raise `CanonicalizationError`;
- a prior receipt with any other `checkpoint_digest`, of any type. The result is always
  integrity `FAILED` and `BLOCK`;
- every `ProofReceipt` field replaced with near-miss strings (case, whitespace, NUL,
  truncation, one character changed, Arabic-Indic or full-width digits) or with other
  types. Only the genuine value verifies;
- `valid_until == now` is not stale, 1 µs past it is stale, and offsets are compared
  as instants. A non-UTC `now` gives a result identical to UTC;
- a whole-checkpoint fuzz (400 examples) in which every field, the current-evidence
  mapping, the prior receipt and the expected policy are drawn from valid and malformed
  values.

## V0 (fixed): no evidence did not block when `require_provenance=False`

SPEC §4 says "no evidence → `BLOCK`". The code blocked an empty checkpoint only through
the provenance rule. With `require_provenance=False` it returned `ALLOW` (no current
evidence, or an empty mapping), or `REVIEW_REQUIRED` (only `NEW` current evidence). The
whole-checkpoint fuzz found this. The existing `test_empty_evidence_fails_closed` uses the
default policy, so it never reached this branch.

Fix: `not checkpoint.evidence` is now its own `BLOCK` condition. Regression:
`test_empty_evidence_blocks_whatever_the_provenance_policy` (6 cases). Run against the
pre-fix `verification.py` in a scratch copy of `src/` outside the repo, it failed the 3
`require_provenance=False` cases, and the fuzz test failed too. The frozen schema-v1 SQLite
fixture has no empty-evidence checkpoint, and its conformance test still passes.

Proposed severity: medium (owner to confirm). It is fail-open against an explicit SPEC
rule, but it needs a policy that already opts out of provenance.

## V1: `verify_receipt` and a non-`str` `verification_digest`

`_is_sha256_hex` checks `len(value) == 64` and membership of each item in a hex string:

- a `list` or `tuple` of 64 lowercase hex characters **passes** `verify_receipt`.
  `verify_verification_receipt` still rejects it, because the result binding compares the
  exact value;
- `None`, numbers, `bool` and 64-byte `bytes` raise `TypeError` instead of returning `False`.
  This only happens when every earlier field matched, because the `and` chain
  short-circuits.

Reach: `verify_signed_receipt` with `verification_result=None` uses `verify_receipt` for
binding (see S2 in `2026-12-16-signature-encoding.md`). So a trusted-key-signed receipt with
a list digest would bind to the checkpoint. That needs the issuer to sign a malformed
receipt. Proposed severity: low.

Options: **V1-A** `verify_receipt` requires `isinstance(..., str)` for every field and
returns `False` otherwise. **V1-B** document it as caller-typed only. **V1-C** no change.

## V2: non-`str` or malformed `valid_until`

- `int`, `list` or `dict` → `AttributeError` (`.replace` on a non-`str`). Current-only
  `bytes` → `TypeError`. Snapshot `bytes` → `CanonicalizationError`, because the snapshot is
  canonicalized first.
- A naive or garbled `valid_until` raises `ValueError` even when `now` is None, when
  staleness is not evaluated at all. A checkpoint that carries such a timestamp cannot be
  verified, even by a caller that does not use staleness.

All of these fail closed (no result), but V2's first group is outside `ValueError`.
Options: **V2-A** raise `ValueError` for non-`str` timestamps. **V2-B** parse only when
`now` is supplied (behaviour change: such a checkpoint could then `ALLOW`). **V2-C** no change.

## V3: wrong-typed but canonicalizable fields are accepted

There is no runtime type check. `checkpoint_id=5`/`None`, `evidence_id=None`,
`schema_version=1`, `depends_on="ab"`, and an `evidence` list instead of a tuple can all
`ALLOW`. `explicitly_refuted` and `require_provenance` are read by truthiness: `"no"`
refutes, and `0` disables the provenance requirement. The digest binds the type (`5` ≠
`"5"`, `0` ≠ `False`), so a receipt never carries over to the well-typed checkpoint.
Informational: mypy strict rejects all of these at the call site.

## V4: structurally wrong arguments

`None` or a `str` where a record, mapping, receipt, policy or `datetime` is expected raises
`AttributeError`/`TypeError` and never returns. That is fail closed, and outside the typed
API. Informational.

## Evidence (2026-12-16, this session)

- `.venv/Scripts/python -m pytest tests/test_verification_fuzz.py -o addopts=""` → `80 passed`.
- Pre-fix check (`%TEMP%/t13_scratch/prefix_check.py`, HEAD `verification.py` in a scratch
  copy of `src/`, import path confirmed) → `4 failed, 3 passed`. The failures are the 3
  `require_provenance=False` regression cases and the whole-checkpoint fuzz.
