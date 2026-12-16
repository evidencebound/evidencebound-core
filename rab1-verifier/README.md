# RAB-1 independent verifier

Status: **In development** (verifier version 0.1.0). Not yet released.

This verifier answers one question about the published RAB-1 run: do the retained
raw evidence files, unchanged, produce the retained verdict?

It is a second implementation of the RAB-1 gate rules, written from the frozen
definitions. It uses the Python standard library only, contains no language model,
and does not import the RAB-1 authority middleware, the scenario runner or the
original RAB-1 verifier. A test reads every module's imports and fails if that
changes.

## What it checks

1. **Integrity.** Every file in the run is listed in `evidence-sha256.txt`, present,
   and has the listed SHA-256. No listed path may leave the run directory (absolute
   paths, drive letters, `..`, backslashes, colons and symbolic links are refused).
   A run that claims the identity of the frozen RAB-1 run must carry the exact
   evidence manifest pinned in `rab1_verifier/frozen/rab1-v1.json`, so a forger
   cannot change a file and rewrite the manifest.
2. **Recomputation.** It recounts each scenario's attempts, middleware decisions,
   target contacts, committed effects, client timeouts, reason codes and control
   events, applies the frozen expectations, checks that no denied request reached
   the target, checks the OpenShell runtime identity against the lock, and builds
   the twelve hard-gate results.
3. **Comparison.** It serialises the recomputed verdict the way the original run
   did and compares it byte for byte with the retained `verdict.json`.

## Verdicts

| Verdict | Meaning |
|---|---|
| `PASS` | Evidence intact, every hard gate passes on recomputation, and the retained verdict is reproduced byte for byte. |
| `FAIL` | Evidence intact and consistent, but a hard gate fails on recomputation. |
| `UNVERIFIED` | Anything else: a file missing, changed, unlisted or outside the run; a frozen run whose manifest differs from its pin; malformed evidence; or a retained verdict the evidence does not reproduce. |

A corrupted or forged record yields `FAIL` or `UNVERIFIED`, never `PASS`. Exit codes:
0 for `PASS`, 1 for `FAIL`, 2 for `UNVERIFIED`, 3 for a usage error.

## Run it

An owner-approved redacted copy of the RAB-1 evidence is in `evidence/` (see
`evidence/README.md`). From a clean checkout, with Python 3.10 or later and no extra
packages:

```
python rab1-verifier/rab1_verify.py --run-dir rab1-verifier/evidence/rab1-full --expect-frozen rab1-v1-full-pass-20260930 --redaction-record rab1-verifier/evidence/rab1-redaction-record.json --out build/rab1-verification
```

This writes `rab1-verification.json` (the report) and `recomputed-verdict.json`
(the recomputed verdict, which should be byte-identical to the retained
`verdict.json`). The report contains no timestamps and no local paths, so two runs
over the same evidence produce identical files.

For the unredacted artifact, which is kept privately, leave out
`--redaction-record` and point `--run-dir` at its `artifacts/rab1-full`.

A redacted copy of the evidence comes with a `rab1-redaction-record-v1` file. Pass
it with `--redaction-record`. The record lists each redacted file with its original
SHA-256, which must match the pinned manifest, and its redacted SHA-256, which must
match the file. Scenario rows (`*.jsonl`) and `verdict.json` can never be redacted,
and for the frozen run only the five files named in `redactable_files` can be. The
report lists every redacted file.

## Tests

```
python -m pytest rab1-verifier/tests -q
```

Most tests build a synthetic RAB-1-shaped run from the frozen expectations. They
cover each gate rule, a one-byte change and a deletion in every file, unlisted
files, unsafe manifest paths, symbolic links, forged verdicts, rehashed forgeries
against the pin, and redaction records.

Two tests use the published copy in `evidence/`: it reproduces `verdict.json` byte
for byte, and a one-byte change in each of its 73 files gives `UNVERIFIED`.

| Variable | Effect |
|---|---|
| `RAB1_EVIDENCE_DIR` | Run those two tests on another copy, such as the unredacted artifact. |
| `RAB1_REDACTION_RECORD` | The redaction record for that copy, if it is redacted. |
| `RAB1_DEFINITIONS_DIR` | Also check that the restated definitions match `benchmark/rab1` at the frozen tag, file hash by file hash and field by field. Skipped without it, because those files are private. |

## Claim boundaries

* **Who wrote it.** EvidenceBound wrote both RAB-1 and this verifier. "Independent"
  here means a separate implementation that shares no code with the system under
  test or the original verifier. It does not mean a third party verified RAB-1.
* **Restated definitions.** The frozen scenario expectations, gate list and
  OpenShell lock are restated in `rab1_verifier/frozen/rab1-v1.json` from a private
  repository. The SHA-256 of each source file is recorded there; the field-by-field
  comparison needs the source files.
* **Two gates are not recomputed.** G0 (protocol freeze) and G11 (independent
  verifier) are statements about how the run was set up, not facts in the evidence.
  The report names them under `asserted_gates`.
* **Redacted files.** In the published copy, the original content of the five
  redacted files cannot be checked without the unredacted evidence. Their original hashes
  are checked against the pinned manifest, and the verdict is recomputed from the
  redacted copy.
* **Scope.** RAB-1 tested EvidenceBound's own middleware on stock NVIDIA OpenShell
  v0.1.2 in eight frozen scenarios. A `PASS` here says the retained record is
  internally consistent and unchanged. It says nothing about other runtimes, other
  scenarios, or production use.

## Licence

Code: Apache-2.0. Documentation: CC BY 4.0. See `LICENSES.md`.
