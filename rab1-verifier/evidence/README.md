# Retained RAB-1 evidence (redacted copy)

`rab1-full/` is the evidence directory of the frozen RAB-1 run
`rab1-v1-full-pass-20260930`, taken from the original GitHub Actions artifact
`rab1-frozen-full-36759924096-1.zip` (SHA-256
`70df1a0b051b61a36900dbf7e23e7a1bfbf4776f9caf76546b92ff842ccb8e0c`).

Five files are redacted. In them, the home directory of the self-hosted CI runner is
replaced by `[RUNNER_HOME]` and the private IPv4 address of the host that served the
authority middleware by `[INTERNAL_HOST]`. `rab1-redaction-record.json` lists each of
the five files with its original SHA-256 (the value in `evidence-sha256.txt`), its
redacted SHA-256 and the number of replacements. Every other file, including
`verdict.json`, `evidence-sha256.txt` and all scenario rows, is byte-identical to the
artifact. The owner reviewed and approved this redaction on 2026-12-16.

Check it:

```
python rab1-verifier/rab1_verify.py --run-dir rab1-verifier/evidence/rab1-full --expect-frozen rab1-v1-full-pass-20260930 --redaction-record rab1-verifier/evidence/rab1-redaction-record.json
```

The verifier checks the 67 unchanged files against the pinned manifest, checks the
five redacted files against the record, recomputes the verdict and compares it byte
for byte with `verdict.json`. The original content of the five redacted files cannot
be checked from this copy.

`.gitattributes` turns off line-ending conversion for this directory, because the
files are compared byte for byte. Do not add files inside `rab1-full/`: an unlisted
file makes the run `UNVERIFIED`.

The unredacted artifact is kept privately and is not published.
