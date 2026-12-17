# EvidenceBound evidence packages

Status: **In development** (format `eb-evidence-package-v1`, packager 0.1.0). Not yet released.

An evidence package is one archive that an insurer, an auditor, a buyer or a CI job
can verify on its own. It holds the retained raw evidence of one or more test runs,
the verdicts, the scope and limits of the work, and the names and versions of the
verifiers that reproduce the verdicts. Verification needs only the archive and a
checkout of this repository; it runs nothing against the system under test and
uses no language model.

## Verify a package

```
python evidence-package/ebpkg.py verify PACKAGE.zip --expect-sha256 HASH
```

`HASH` is the package SHA-256 published with the report. The command:

1. reads the archive and refuses unsafe member names (absolute paths, drive
   letters, `..`, backslashes, colons), directory entries, symbolic links and
   duplicate members;
2. checks every member against `SHA256SUMS`, with nothing missing, changed or
   unlisted;
3. checks that the verifier versions in `package.json` are the ones in this
   checkout;
4. for each run, recomputes every verdict from the raw evidence with the matching
   verifier and compares it byte for byte with the verdict the package retains:
   * `authority-drift` runs with `authority-drift/authority_drift/verify.py`, against
     the suite definition this checkout ships (a packaged definition that differs
     is refused);
   * `rab1` runs with `rab1-verifier/`, against the pinned frozen run and the
     package's redaction record.

The result is `VERIFIED` or `UNVERIFIED` (exit code 0 or 2). `--report FILE` writes
the full report as JSON; it has no timestamps and no local paths.

`VERIFIED` means the record is intact and reproducible. A verified package can hold
`FAIL` verdicts. It does not mean the control under test is safe.

### What the published hash adds

Without `--expect-sha256`, verification proves that the verdicts follow from the
evidence. Someone who rebuilds a package can still change its descriptive text
(`package.json` scope and limits, `README.txt`), or replace the whole record with a
different but internally consistent one. The SHA-256 published with the report
rules both out. Always pass it when you have it.

## Re-run the packaged cases (regression)

```
python evidence-package/ebpkg.py regress PACKAGE.zip --adapter my_module:MyControl
```

This verifies the package, runs the same frozen authority-drift transitions against
the adapter on the suite's synthetic target, and compares each verdict with the
package. The result is `UNCHANGED` (exit 0), `CHANGED` (exit 1) or `UNVERIFIED`
(exit 2). It imports the suite runner and your adapter, so it is kept apart from
`verify`, which never runs anything. `examples/client-ci.yml` shows it as a GitHub
Actions job in a client repository.

## Build a package

```
python authority-drift/drift.py demo
python evidence-package/ebpkg.py build --spec evidence-package/examples/demo-package.json --out build/demo-package.zip
python evidence-package/ebpkg.py build --spec evidence-package/examples/rab1-package.json --out build/rab1-package.zip
```

A spec names the package, its scope, limits and what is not claimed, and the runs
to include. The packager refuses a run whose retained verdicts it cannot reproduce,
and verifies the archive it wrote. The same inputs give the same bytes: entries are
stored uncompressed, in sorted order, with fixed timestamps and permissions.

For an authority-drift run, the package holds only what verification reads: the
evidence manifest, the files it lists, and the verdicts.

## Archive layout

```
package.json                     format, package id, scope, limits, not claimed,
                                 verifier versions, runs with their declared verdicts
README.txt                       how to verify
SHA256SUMS                       one line per member, sorted
suites/<suite>-<version>/transitions.json
runs/<name>/...                  retained raw evidence and verdicts of one run
```

## Tests

```
python -m pytest evidence-package/tests -q
```

They build the demo package twice and compare bytes, verify it, and change one byte
in every member, with `SHA256SUMS` kept and with it rewritten. They also cover
deleted and added members, unsafe names, symbolic links, duplicates, a changed
declared verdict, a different verifier version, a weakened suite definition, the
RAB-1 record, regression against the same and a worse control, and that
verification never loads the runner or an adapter.

## Licence

Code: Apache-2.0. Documentation: CC BY 4.0. See `LICENSES.md`.
