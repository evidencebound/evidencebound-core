# EvidenceBound report generator

Status: **In development** (generator 0.1.0). Not yet released.

The generator writes an Action-Control Check report, as HTML and PDF, from verdict
JSON. Its template is the public sample page, `site/sample-report/index.html`, and it
has the same sections: report header, control-boundary map, transition test record,
findings and limitations, and evidence references.

Standard library only. No language model. A PDF needs a local Chromium-family browser.

## How a report is made

1. **Verify.** The generator recomputes the verdicts from raw evidence with the suite
   verifier and refuses to continue unless they match the retained verdicts byte for
   byte. It never imports the system under test.
   * `authority-drift` runs: `authority-drift/authority_drift/verify.py`.
   * Frozen RAB-1 runs: `rab1-verifier/`, with the run's redaction record.
2. **Fill.** Text comes from a report spec (JSON). Verdict chips come from the
   evidence, not from the spec: each record row names the transitions, scenarios or
   hard gates it covers, and the row shows the worst verdict among them. Numbers in
   the prose are tokens such as `{{fact:gates_passed}}` and `{{verdict:fail-closed}}`.
   `requires` lists conditions the prose depends on (for example, every hard gate
   passed); the generator refuses to render if the evidence does not meet them.
3. **Redact.** For a client report, every original in the engagement's redaction map
   is replaced with its placeholder, such as `[CLIENT]` or `[HOST-1]`, in all text,
   including values taken from evidence.
4. **Scan.** The rendered HTML is scanned. The build fails, and nothing is written, if
   any of these remain:
   * an original or deny term from the map, also behind HTML entities, URL encoding,
     markup, case, whitespace or punctuation changes;
   * a hostname, an email address or an IPv4 address outside a short allowlist
     (`evidencebound.org`, `github.com`, `creativecommons.org`, loopback);
   * an account id: a 12-digit number, a UUID, or a labelled id such as `tenant_id: ...`;
   * a secret: cloud and API keys, GitHub and Slack tokens, private keys, JWTs,
     bearer tokens, credential assignments, credentials in a URL.

   Findings show the kind, the rule and a masked value, never the value itself.
5. **Print.** The PDF is printed from the scanned HTML by a headless browser that
   loads the page from `127.0.0.1` with the site's own styles and fonts. Nothing
   leaves the machine. PDF bytes include a creation time; the HTML is reproducible.

## Commands

```
python report-generator/ebreport.py check-sample
python report-generator/ebreport.py render --spec SPEC.json --out report.html [--pdf report.pdf] [--map MAP.json]
python report-generator/ebreport.py scan FILE... [--map MAP.json]
```

* `check-sample` regenerates the public sample page from the RAB-1 evidence
  (`specs/sample-rab1.json`) and compares it with `site/sample-report/index.html`
  byte for byte. CI runs it, so the page cannot drift from the evidence.
* `render` writes a report. A spec with `"kind": "client"` must be given a map with
  at least one replacement, gets `noindex` and no public canonical URL.
* `scan` checks any text file, for example evidence before it is handed over.

Exit codes: 0 done, 1 scan findings or a sample mismatch, 2 refused (unverified
evidence, unsupported prose, bad spec).

## The redaction map

The map belongs to the engagement and is never committed for a real client.

```json
{
  "replace": [{"find": "Client Name Ltd", "with": "[CLIENT]"}],
  "deny": ["internal project name"],
  "allow": ["exact string the scan may ignore"]
}
```

Placeholders must look like `[UPPER-CASE]`. `examples/demo-redaction-map.json` uses
fictitious values (Example Corp, an `example.com` host and the documentation account
id `111122223333`) to show the mechanism on the suite's demo run.

## Example

```
python authority-drift/drift.py demo
python report-generator/ebreport.py render \
  --spec report-generator/examples/demo-client.json \
  --map report-generator/examples/demo-redaction-map.json \
  --out build/report/demo.html --pdf build/report/demo.pdf
```

This reports on the suite's deliberately vulnerable demo control: 5 FAIL, 1 BLOCKED
and 3 PASS across 9 transitions, with the fictitious client details replaced.

## Tests

```
python -m pytest report-generator/tests -q
```

They cover the byte-for-byte sample, determinism, verdict chips taken from evidence,
refusal of edited evidence and unsupported prose, escaping and link targets, the
client-map requirement, fourteen seeded leaks (each fails the build and writes
nothing), encodings the scan must see through, masked findings, the `scan` command
and, where a browser is present, PDF output.

## Limits

* The scan is a safety net, not a guarantee. A person still reviews every client
  report before it leaves the engagement, and an anonymized case is published only
  with the client's written approval.
* The PDF is printed by the browser found on the machine; its look follows the
  site's CSS for that browser.

## Licence

Code: Apache-2.0. Documentation: CC BY 4.0. See `LICENSES.md`.
