---
node_type: report
title: "Finding 2026-12-16: supply-chain validator contract"
description: "Supply-chain validator findings B1-B4: every check is an assert, so python -O reports VALID for 25 of 40 negative cases; a loose Requires-Dist test; a boolean SBOM version is accepted; the sdist is not opened."
service: _core
status: active
updated: 2026-12-16
generated: { by: claude-code/fable-5-2, at: 2026-12-27T12:00:00Z }
finding_status: open
links:
  documents: [../../tests/test_supply_chain_validator.py]
---
# Finding 2026-12-16: supply-chain validator contract

- Status: **B1–B4 open, awaiting owner decision** (control issue #80, night task T28)
- Scope: `tools/validate_supply_chain.py`, the CI gate that checks `dist/` (artifact checksums,
  wheel metadata, CycloneDX SBOM shape) in the `supply-chain` and `attest-supply-chain` jobs of
  `.github/workflows/ci.yml`. It is in #23 review scope ("CI/build/SBOM/provenance
  supply-chain controls") and is step 5 of `docs/SUPPLY_CHAIN.md`.
- Pinned by: `tests/test_supply_chain_validator.py`
- Semantics: unchanged. No validator change without an `OWNER:` decision.

## What holds

- A synthetic `dist/` (stdlib `zipfile` wheel, `tarfile` sdist, `SHA256SUMS` in the
  `sha256sum | sort` format, minimal CycloneDX JSON) is accepted with the documented output
  lines, under plain `python -I`, `python -I -O` and `PYTHONOPTIMIZE=1`.
- Run the way CI runs it (plain `python`), each of 40 negative cases exits 1 with an
  `AssertionError` naming the problem and never prints `SUPPLY_CHAIN_EVIDENCE_VALID`:
  checksum mismatch; missing manifest; missing, extra or duplicated subject; a `/` or `\` in
  the path; uppercase hex; one space; the `*` binary marker; a blank line; 0 or 2 METADATA
  files; wrong name or version; an unconditional `Requires-Dist`; SBOM missing, empty, not an
  object, wrong `bomFormat`, missing/empty/non-string `specVersion`, empty or non-string
  `serialNumber`, `version` 0/-1/"1"/1.0/missing, non-list `components`/`vulnerabilities`;
  0 or 2 wheels; 0 or 2 sdists; a wrong artifact prefix; `dist` not a directory.
- `_EXPECTED_VERSION` equals the `pyproject.toml` version, and no workflow sets `-O` or
  `PYTHONOPTIMIZE`. Both CI invocations are exactly `python tools/validate_supply_chain.py dist`,
  so B1 is not reachable in CI today.

## B1 (proposed: low): every check is an `assert`, so `python -O` skips them

The validator has 21 `assert` statements and no `raise` or `sys.exit`. Under `python -O` or
`PYTHONOPTIMIZE=1`, 25 of the 40 negative cases print `SUPPLY_CHAIN_EVIDENCE_VALID` and exit 0.
They include a checksum mismatch, an unconditional `Requires-Dist`, a wrong package name or
version, a wrong `bomFormat`, two wheels and a wrong artifact prefix. The other 15 still exit
1, but only because a later line raises by accident (`KeyError`, `IndexError`,
`AttributeError`, `FileNotFoundError`, `JSONDecodeError`). CI does not set either option
today, so this needs a changed runner environment or workflow.

Reproduction: `test_pinned_b1_every_check_is_an_assert`,
`test_pinned_b1_optimised_run_skips_the_checks`.

Options:
- **B1-A**: replace each `assert` with an explicit check that raises (or exits non-zero), so
  the result does not depend on the optimisation level.
- **B1-B**: keep and document in `docs/SUPPLY_CHAIN.md` that the validator must not run with
  `-O`/`PYTHONOPTIMIZE`; `test_ci_runs_the_validator_without_optimisation` already guards the
  workflows.

## B2 (proposed: low): `Requires-Dist` conditionality is a substring test

A requirement counts as conditional if its text contains `extra ==` anywhere. So
`evil; python_version > "3" or extra == "x"` and `evil; extra == "x" or sys_platform != "none"`
pass, although both install `evil` without any extra on every supported Python. In the other
direction, valid PEP 508 forms such as `extra=="crypto"` (no spaces) and conditions on
`python_version` or `sys_platform` alone count as unconditional, so they are rejected (fail
closed, strict).

Reproduction: `test_pinned_b2_extra_substring_anywhere_counts_as_conditional`,
`test_other_markers_count_as_unconditional`, `test_extra_markers_count_as_conditional`.

Options:
- **B2-A**: accept only a marker that is exactly one `extra == "<name>"` clause, optionally
  `and`-ed with other clauses, and reject any `or` (stdlib-only parsing).
- **B2-B**: keep and document that the check is a substring heuristic.

## B3 (proposed: info): a boolean SBOM `version` is accepted

`isinstance(True, int)` is true in Python, so `"version": true` passes the
`isinstance(..., int) and ... > 0` check. `false` is rejected because it is not `> 0`.

Reproduction: `test_pinned_b3_boolean_sbom_version_is_accepted`.

Options:
- **B3-A**: reject `bool` explicitly.
- **B3-B**: keep and document.

## B4 (proposed: info): some inputs are not inspected

- The sdist's contents are never opened: a `.tar.gz` that is not a gzip archive passes if its
  checksum matches.
- Files outside the `*.whl` / `*.tar.gz` globs (an unlisted `.zip`, a script) are ignored and
  need not appear in `SHA256SUMS`.
- `SHA256SUMS` with CRLF line endings is accepted (`splitlines`).

Reproduction: `test_pinned_b4_sdist_contents_are_not_inspected`,
`test_pinned_b4_files_outside_the_artifact_globs_are_ignored`,
`test_pinned_b4_crlf_manifest_is_accepted`.

Options:
- **B4-A**: check the sdist's `PKG-INFO` name and version and reject unexpected files in `dist/`.
- **B4-B**: keep and document; attestation covers only the `SHA256SUMS` subjects.
