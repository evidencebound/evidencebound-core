# Instructions for coding agents

EvidenceBound Core is a deterministic Python library that binds agent outputs to evidence,
provenance and policy, and fails closed when it cannot verify them. This repository is public.

## Start here

1. Read [control/CONTROL.yaml](control/CONTROL.yaml) and
   [control/ACCEPTANCE.md](control/ACCEPTANCE.md). Pick the one route that fits the task and
   read its `read_first` files. If no route fits, start from the documentation index below.
2. [control/AUTHORITY.md](control/AUTHORITY.md) says what an agent may do. If this file and a
   file in `control/` disagree, `control/` wins.
3. The documentation index is [docs/README.md](docs/README.md).

## Where things are

| Path | What it is |
|---|---|
| `src/evidencebound/` | The library. No runtime dependencies. |
| `tests/` | Tests for the library, the site and the documents. |
| `authority-drift/`, `rab1-verifier/`, `evidence-package/`, `report-generator/`, `neutrality-run/`, `no-fee-checks/` | Separate tools, each with its own README, tests and CI workflow. |
| `conformance/` | Fixed test vectors for EBCJ-1 and the persistence format. |
| `docs/findings/` | Known behaviours and the owner's decisions on them. |
| `site/` | Source of evidencebound.org. |

## Checks

Set up once, with Python 3.10 or later:

```bash
python -m pip install -e '.[dev]'
```

Run these before you open a pull request:

```bash
pytest
ruff check .
mypy src/evidencebound
python examples/golden_acceptance.py
python tools/validate_public_ip_boundary.py
```

`pytest` runs only `tests/`. If you change one of the separate tools, run its tests in their own
call, for example `python -m pytest rab1-verifier/tests -q`. Its workflow in `.github/workflows/`
lists anything else it needs.

If you change a page in `site/` or a status in `site/data/claim-ledger.json`, run
`python tools/claim_ledger.py`. It fails when a page and the ledger disagree.

Report what you ran and what it printed. A check that was skipped, or is still queued, has not
passed.

## Rules for code

- Keep the core deterministic: no LLM calls, no network access, no framework imports. Framework
  integrations are optional adapters.
- Fail closed. A path that did not complete verification must never return `ALLOW`.
- A changed digest means `CHANGED`. It does not mean `REFUTED`.
- Changes to canonicalization, receipts, verification outcomes, graph ordering or public types
  need regression tests and a compatibility note. See [CONTRIBUTING.md](CONTRIBUTING.md).
- Tests named in [docs/findings/README.md](docs/findings/README.md) pin current behaviour on
  purpose. Do not change that behaviour, or those tests, without the owner's decision.
- The project is in maintenance mode. Do not add features or adapters nobody has asked for. See
  [ROADMAP.md](ROADMAP.md).

## Rules for public text

- Never commit secrets, customer data, personal data or internal host names and paths.
- Do not restore a file that `tools/validate_public_ip_boundary.py` lists as private.
- Do not claim more than the evidence shows. No review, audit, certification, customer or
  adoption may be mentioned unless it happened and the repository links to the proof.
- Do not edit released facts or dated records to match today. Add a new note instead.

## Git

- Work on a branch, one task per branch, and open a pull request into `main`.
- The maintainer merges, releases and deploys. Do not merge, tag, publish or force-push without
  explicit approval for that specific action.
- Leave `night/*` branches alone. They belong to a separate automated run.
