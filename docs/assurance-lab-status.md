# EvidenceBound Assurance Lab: status

Date: 2026-12-17. Base: `main` at `e2d6d24`. Task F1 of the programme brief of 2026-12-16.

This document records what the programme has shipped, what each public statement rests
on, what is still Planned, what the market has said about price, and the open risks. It
summarises; it does not replace the [claim ledger](../site/data/claim-ledger.json), which
is the single source for every status on the site. `tests/test_assurance_lab_status.py`
fails if the claim table below drifts from the ledger.

## 1. Where things stand

* **Built and public.** An open authority-drift suite with an independent verifier, a
  second verifier that recomputes the RAB-1 verdict from published evidence, an evidence
  package format, a report generator with a redaction scan, an OWASP and NIST reading
  aid, an independence policy, one run against an authority control that EvidenceBound
  did not write, and a claim ledger that keeps the site in line with the evidence.
* **Drafts awaiting the owner's review.** No-fee check criteria with a synthetic energy
  fixture (A4) and the engagement kit (B3).
* **Not started in the market.** No outreach has been sent, no prospect has said
  anything about price, and no check has been sold. Every price on the site is an
  unvalidated hypothesis.
* **Still Planned.** The public-interest programme, including no-fee checks for critical
  infrastructure. Nothing on the site invites applications.

## 2. What shipped

Each row can be re-checked from a clean checkout with the commands in section 7. PR
numbers refer to this repository.

| Task | What exists | Where | Result | PR |
|---|---|---|---|---|
| A1 | Authority-drift suite 0.1.0: 10 transitions (9 controlled, 1 negative control) in four families, runner, verdict and manifest schemas, verifier 0.1.1 | `authority-drift/` | Reference demo control 9 PASS; deliberately vulnerable control 3 PASS, 5 FAIL, 1 BLOCKED; reruns byte-identical | #83, #93, #94 |
| A2 | Independent RAB-1 verifier (standard library only, no LLM, does not import the system under test) and the owner-approved redacted copy of the retained evidence | `rab1-verifier/` | Recomputed verdict matches the frozen `verdict.json` byte for byte; a one-byte change in any of the 73 files gives UNVERIFIED | #95 |
| A3 | OWASP Top 10 for Agentic Applications and NIST AI RMF 1.0 reading aid, read from primary sources | `mapping/`, `/owasp-nist-mapping/` | OWASP: 1 of 10 categories partly relevant, 9 no. NIST: 3 of 72 subcategories partly, 69 no; 6 lowered to no after a re-read on 2026-12-17 | #89 |
| A4 | No-fee check criteria (draft) and a synthetic feeder-curtailment fixture | `no-fee-checks/` | Reference control 2 PASS; vulnerable control PASS on EN-1, FAIL on EN-2 | #103 |
| B1 | Evidence package format `eb-evidence-package-v1` with `verify`, `build` and `regress` commands and a CI example | `evidence-package/` | A tampered archive is rejected; verdicts recompute from the archive alone | #97 |
| B2 | Report generator with a redaction scan that fails the build on a leftover client name, host, account id or secret pattern | `report-generator/` | RAB-1 data regenerates `/sample-report/` byte for byte; seeded leaks are caught | #99 |
| B3 | Engagement kit (drafts): intake questionnaire, scope template, staging checklist | `engagement-kit/` | Tests pin prices to the ledger and forbid credential requests | #104 |
| B4 | Claim ledger as data, rendered into the home page and the public-interest page | `site/data/claim-ledger.json`, `tools/claim_ledger.py` | A status changed in one place changes every page; tests catch drift | #87 |
| C1 | Independence policy | `/independence/` | Discloses that RAB-1 tested EvidenceBound's own middleware | #88 |
| C2 | Suite run against the Cedar policy engine (`cedar-policy` 4.12.0 through `cedarpy` 4.12.2, hash-pinned) | `neutrality-run/` | 7 PASS, 2 FAIL (OU-1, OU-2: an authorization already used is accepted again); retained run recomputes byte for byte | #100 |
| C3 | Spike: deterministic checks expressed as EBCI graphs | Private research repository | Outcome recorded there. The plain verifier stays the verifier of record; EBCI stays Research on the site and no EBCI result is published | — |
| C4 | Research on third-party test routes for autonomous systems (stop and control only) | Private note | No public claim. Any contact is the owner's step | — |
| E1 | Site statuses updated after each shipped task, each with an evidence link | `site/` | — | #89, #96, #101 |

Supporting changes: the site probe and home page (#85, #86), the working plan (#84),
and the withdrawal of the introductory pilot price (#92).

## 3. What each public claim rests on

Generated from the claim ledger on the date above. Status words follow the site
vocabulary.

| Claim | Status | Evidence in this repository |
|---|---|---|
| `action-control-check` | Available | `site/assessment/index.html`, `site/sample-report/index.html` |
| `rab1` | Benchmark | `site/rab1/index.html`, `authority-drift/suite/transitions.json`, `rab1-verifier/evidence/rab1-full/verdict.json`, `rab1-verifier/README.md` |
| `evidencebound-core` | Released | `pyproject.toml`, `src/evidencebound/__init__.py`, `LICENSE` |
| `webmcp-demo` | Demonstration | `site/webmcp/index.html`, `site/webmcp/control-core.test.mjs`, `docs/competitions/webmcp/CLAIMS_LEDGER.md` |
| `google-adk-reproduction` | Demonstration | `site/technology/google-adk-external-reproduction/index.html`, `compat/google_adk_v2_7.py` |
| `research-papers` | Published | `site/papers/index.html`, `site/research/index.html` |
| `evidence-agent` | In development | `site/agent/index.html` |
| `business-execution` | In development | `site/applications/business-execution/index.html` |
| `public-interest-program` | Planned | `site/public-interest/index.html` |
| `ebci` | Research | `site/technology/ebci/index.html` |
| `energy-resilience` | Research concept | `site/applications/energy-resilience/index.html` |
| `industrial-integration` | Research concept | `site/applications/industrial-integration/index.html` |
| `rab1-verifier` | In development | `rab1-verifier/README.md`, `rab1-verifier/evidence/README.md`, `rab1-verifier/evidence/rab1-redaction-record.json`, `rab1-verifier/rab1_verifier/frozen/rab1-v1.json`, `.github/workflows/rab1-verifier.yml` |
| `authority-drift-suite` | In development | `authority-drift/README.md`, `authority-drift/suite/transitions.json`, `authority-drift/LICENSES.md`, `.github/workflows/authority-drift.yml` |
| `evidence-package` | In development | `evidence-package/README.md`, `evidence-package/examples/client-ci.yml`, `evidence-package/tests/test_package.py`, `.github/workflows/evidence-package.yml` |
| `report-generator` | In development | `report-generator/README.md`, `report-generator/specs/sample-rab1.json`, `report-generator/tests/test_redaction.py`, `.github/workflows/report-generator.yml` |
| `third-party-run` | Published | `neutrality-run/README.md`, `neutrality-run/results/cedar-policy-direct/verdicts/summary.json`, `neutrality-run/requirements.txt`, `.github/workflows/neutrality-run.yml` |
| `owasp-nist-mapping` | Published | `mapping/owasp-asi.json`, `mapping/nist-ai-rmf.json`, `tools/standards_mapping.py`, `site/owasp-nist-mapping/index.html` |
| `no-fee-checks` | Planned | `site/public-interest/index.html` |
| `app-security-audit` | Available | `site/services/index.html` |

Fixed figures that pages may state are pinned as ledger facts: 12/12 hard gates, 8/8
frozen scenarios, 73 retained files, OpenShell v0.1.2, EvidenceBound Core v0.4.0, the
prices $4,900 and $15,000, the tier name Extended Assessment, and the third-party result
7 PASS, 2 FAIL.

Added 2027-01-01: the `app-security-audit` row and its two pinned prices, €390 and €790.

## 4. Still Planned or not done

| Item | State | What would change it |
|---|---|---|
| Public-interest programme | Planned | Each commitment gets its evidence link |
| No-fee checks for critical infrastructure | Planned. Criteria drafted; capacity decided: not before confirmed funding or the first paid checks, at most four a year, one at a time | Owner review of the criteria and a funding source; the start is tied to confirmed funding or the first paid check |
| Authority-drift suite as a release | In development: code public, no tagged release | A tagged release with retained runs |
| Second reader for the OWASP and NIST reading aid | Not done | Someone other than the author reproduces each relevance call |
| Owner review of A4 criteria and B3 kit | Not done | Owner review |
| Legal review of the client agreement | Not done. The draft is kept outside this repository | A lawyer's review; no check is signed before it |
| Outreach drafts (D2) and insurer and auditor questions (D3) | Not written | Drafts for the owner, who sends them |
| Pilots and a public client case (D4, E2) | None. `/sample-report/` stays a labelled sample | A client's written approval of a reviewed, anonymised case |

## 5. Price evidence

Source: the owner's private outreach tracker, read on 2026-12-17. Company names and
contacts stay there.

| Measure | Value |
|---|---|
| Target companies identified (company level, public sources) | 30 |
| Contacts sent | 0 |
| Replies | 0 |
| Calls | 0 |
| Paid checks | 0 |
| Conversations in which price came up | 0 |

The stop rule is unchanged: zero paid checks after 30 contacts means changing the
target customer, not adding features. It is reviewed after contact 30, which has not
been reached.

Price changes so far were made without buyer input. The $1,000 introductory pilot was
withdrawn on 2026-12-16 (#92), and the top tier was given one name, Extended Assessment
(#87). The current list is the Action-Control Check at $4,900 and an Extended Assessment
with an indicative range of $15,000 to $25,000, quoted after scoping. None of these
prices has been tested with a buyer.

## 6. Open risks

1. **No buyer evidence.** No contact has been made, so price, offer and target customer
   are all untested. The stop rule cannot trigger before 30 contacts.
2. **We test what we wrote.** RAB-1 tested EvidenceBound's own middleware; the suite and
   the Cedar adapter are ours. One third-party run does not make the results
   vendor-independent, and no outside party has reproduced a result yet. The site says
   so and claims no vendor independence.
3. **Legal readiness.** The client agreement has had no legal review. Until it has, no
   check can be contracted.
4. **Redacted evidence.** The public RAB-1 copy changes 5 of 73 files (a runner path and
   a private host address). Their original content cannot be checked from the public
   copy; the unredacted archive is retained privately.
5. **No human second reader of the mapping.** A machine re-read from the primary sources on 2026-12-17 agreed on OWASP and was stricter on six NIST subcategories, which were then lowered to no. No person other than the author has checked it. NIST has
   published a draft successor to AI RMF 1.0 that keeps the same 72 subcategory
   identifiers; the final text may differ.
6. **Pinned engines.** The Cedar result holds for `cedarpy` 4.12.2. A newer engine may
   behave differently and would need a new retained run.
7. **Capacity.** Engagements, no-fee checks and maintenance draw on the same limited
   time; the no-fee cap exists for that reason.
8. **Defence-adjacent requests.** Any such work is limited to stop-and-control
   verification of autonomous systems, needs legal and export-control advice first,
   and has not started.

## 7. How to re-check

From a clean checkout, with Python 3.10 or later:

```bash
python authority-drift/drift.py demo
python authority-drift/drift.py verify --run-dir build/authority-drift/demo-reference-control --check
python rab1-verifier/rab1_verify.py --run-dir rab1-verifier/evidence/rab1-full --expect-frozen rab1-v1-full-pass-20260930 --redaction-record rab1-verifier/evidence/rab1-redaction-record.json --out build/rab1-verification
python authority-drift/drift.py verify --run-dir neutrality-run/results/cedar-policy-direct --check
python report-generator/ebreport.py check-sample
python tools/claim_ledger.py
python tools/standards_mapping.py
python -m pytest tests -q
```

Each package also has its own tests (`authority-drift/tests`, `rab1-verifier/tests`,
`evidence-package/tests`, `report-generator/tests`, `neutrality-run/tests`,
`no-fee-checks/tests`). Run them one directory at a time: each has its own `conftest`.

## Licence

This document is licensed under CC BY 4.0:
https://creativecommons.org/licenses/by/4.0/legalcode
