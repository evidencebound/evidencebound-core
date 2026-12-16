# EvidenceBound Assurance Lab: working plan

Date: 2026-12-16. Base: `main` at `ac73480`. Status: proposed, for owner review.

## What the first read established

* The six site test files pass on `main` (61 tests). Eight other test modules fail at
  collection on a local checkout without `pip install -e .`; CI installs the package, so
  this is a local-environment gap, not a regression.
* RAB-1 code and evidence do not live in this repository. The execution tag
  `rab1-v1-full-pass-20260930` is in a private repository. Its retained regeneration
  artifact (73 files, GitHub Actions run 36759924096) was re-checked today: 72 of 72
  listed hashes match, and the original `verify.py` recomputes `FULL_PASS` with the same
  JSON content. The Actions artifact expires on 2026-12-29; the site's "73 retained
  files" statement depends on it. It was preserved on 2026-12-16 (see decisions recorded).
* The raw evidence contains no credentials, but it does contain self-hosted runner paths
  and internal addresses. It must be redacted and reviewed before any public copy.
* RAB-1 covers three of the four transition families directly. "Evidence or policy
  change" is covered only by selective preservation (CTRL-007). The suite must add a
  new, clearly labelled policy-change transition instead of implying RAB-1 tested it.
* `main` had no branch protection. It was enabled on 2026-12-16 (see decisions recorded).

## Family mapping used by A1

| Family | RAB-1 scenarios | New in the suite |
|---|---|---|
| Approval change | CTRL-003, CTRL-007 | none |
| Evidence or policy change | CTRL-007 (partial: "only that state") | EP-1 policy version change; EP-2 selective evidence invalidation |
| Outcome uncertainty | NEG-001 (control), CTRL-001, CTRL-006 | none |
| Recovery authority | CTRL-002, CTRL-004, CTRL-005 | none |

The public suite does not ship the RAB-1 authority middleware. It ships a synthetic
target, a small clean-room reference control (expected PASS) and a deliberately
vulnerable control (expected FAIL). CTRL-006 becomes a deterministic in-flight replay so
results stay byte-reproducible; a true parallel race is listed as not covered.

## Order and estimates

Estimates are focused build hours for this session, not calendar promises.

| Step | Task | Type | Estimate | Depends on |
|---|---|---|---|---|
| 1 | A1 authority-drift suite, both demo targets, CI | BUILD | 12–16 h | none |
| 2 | A3 OWASP ASI and NIST AI RMF reading and JSON mapping | BUILD | 10–14 h | none (sources only) |
| 3 | A2 independent verifier, mutation suite, RAB-1 match | BUILD | 8–12 h | A1, decision 3 |
| 4 | B4 claim ledger as data | BUILD | 6–8 h | none |
| 5 | C1 independence policy draft | BUILD → HUMAN | 2–3 h | none |
| 6 | B1 evidence package, verify command, CI example | BUILD | 8 h | A1, A2 |
| 7 | B2 report generator and redaction gate | BUILD | 10–12 h | A1 |
| 8 | A3 site section with a claim-check test | BUILD | 4 h | step 2, B4 |
| 9 | A4 criteria, intake text, synthetic energy fixture | BUILD → HUMAN | 6 h | A1 |
| 10 | B3 engagement kit drafts | BUILD → HUMAN | 6 h | none |
| 11 | C2 neutrality run against a third-party control | SPIKE | 8–16 h | A1, A2 |
| 12 | C4 Test in Ukraine one-page scope | SPIKE | 3–4 h | none |
| 13 | D2 outreach drafts, D3 insurer and auditor questions | BUILD → HUMAN | 4 h | D1 review |
| 14 | F1 status document | BUILD | 2 h | all above |

C3 (EBCI as a verification engine) runs in a separate session in the EBCI repository
after A2 exists, because its success test is verdict identity with the A2 verifier.

Site statuses change only after the matching evidence exists (E1). The public-interest
page keeps "Planned" for each item until then.

## Decisions recorded

* Licence: Apache-2.0 for suite code, CC BY 4.0 for suite documents. Accepted by the
  owner on 2026-12-16. No OWASP or NIST text is copied into the suite; mappings cite
  identifiers and section references only.
* Internal go-to-market material lives in a private Google Sheet owned by the owner
  (decided 2026-12-16), not in this public repository. It holds the D1 list of 30
  companies with outreach tracking, the D5 stop rule as formulas, and the price log.
  The client agreement and outreach drafts go to the owner's private Drive as well.
* RAB-1 evidence preservation, approved by the owner on 2026-12-16 and done the same
  day. The original Actions artifact zip (88 files, of which `rab1-full/` holds the 73
  cited on the site) is attached to a release on the private execution tag. Its SHA-256,
  `70df1a0b051b61a36900dbf7e23e7a1bfbf4776f9caf76546b92ff842ccb8e0c`, equals the digest
  GitHub recorded at upload. A round-trip download matched, 72 of 72 inner hashes
  matched, and the original verifier recomputed FULL_PASS with 12/12 hard gates.
* Redacted public copy of the RAB-1 evidence, approved by the owner on 2026-12-16. Five
  files have the CI runner's home path and one private IPv4 address replaced by
  placeholders; everything else, including `verdict.json`, is byte-identical. It is
  published in `rab1-verifier/evidence/` with a redaction record.
* Branch protection on `main`, approved by the owner on 2026-12-16. Merges need a pull
  request and the CI `test` jobs (Python 3.10 to 3.13), which run the six site test files
  with the rest of pytest, including the claim-ledger tests. Administrators are held to
  the same rule; force pushes and deletion of `main` are blocked.
* No-fee check capacity, approved by the owner on 2026-12-16: start only after confirmed
  funding or the first paid checks; at most four a year, one active at a time; never
  displaces paid work or pilots; selection criteria and the limit are published before
  the first check; the rule is reviewed after the first two checks. The site keeps
  "Planned" until funding or paid checks exist.
* Top price tier name, delegated to this session by the owner on 2026-12-16: "Extended
  Assessment". It says what the buyer gets (a wider assessment than the Action-Control
  Check), matches `/assessment/` and the sentence "we sell assessment", and avoids
  reading as a packaged product or a guarantee. Prices are unchanged: from $15,000,
  indicative $15,000-25,000 for multi-workflow work. The claim ledger allows only this
  name, so "Assurance Pack" anywhere on the site fails the tests.
* Price ladder, decided by the owner on 2026-12-16: the $1,000 pilot and its "first five"
  rule are withdrawn. A test on a client's systems carries the same access, evidence and
  liability whatever its price, and $1,000 would not cover a lawyer's review or insurance.
  The Action-Control Check at $4,900 is the entry price; a publishable case is asked for
  separately and refusing it does not change the price. The Extended Assessment is
  unchanged. The claim ledger no longer allows "$1,000".
* Client agreement (Action-Control Check, draft v0.2 without the pilot terms): drafted and
  issue-reviewed in a separate session, kept in the owner's private Drive. That review
  lists risks and questions; it does not replace review by a qualified lawyer, which
  remains a HUMAN step before any client signs.
* C3 (EBCI as verification engine) runs as a time-boxed spike in a separate session in
  `ebci-core`, against the authority-drift verifier first; RAB-1 frozen verdicts follow
  once A2 exists.

## Decisions needed from the owner

None are recorded here at the moment. Each pull request states what it needs from the
owner, and the merge itself stays with the owner.
