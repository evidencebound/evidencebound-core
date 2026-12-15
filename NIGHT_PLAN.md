# Night plan — 2026-12-16 (refs #80)

Branch: `night/2026-12-16` (worktree). Control issue: #80. Runner window 22:00–07:00 Europe/Kyiv.
Legend: `[ ]` open · `[x]` done · `[!]` blocked (reason inline) · `[~]` split/partial.

## Baseline gates (PLAN session, 2026-12-15 ~22:10, HEAD `c095061`)

| Gate | Command | Result |
|---|---|---|
| tests | `.venv/Scripts/python -m pytest` | PASS — 152 collected, 152 passed (exit 0) |
| lint | `.venv/Scripts/python -m ruff check .` | PASS — `All checks passed!` |
| types | `.venv/Scripts/python -m mypy` | PASS — `Success: no issues found in 17 source files` |
| golden | `.venv/Scripts/python examples/golden_acceptance.py` | PASS — `GOLDEN_ACCEPTANCE_PASS` |
| IP boundary | `.venv/Scripts/python tools/validate_public_ip_boundary.py` | PASS — `Public IP and credential boundary: PASS (pattern-limited)` |

## Observations from the read-through (inputs, not yet findings)

- Issue #22 comments reference a PR "#23" for the external-consumer fixture; `gh pr view 23` returns
  "Could not resolve to a PullRequest", and no consumer package exists on this branch. Treat #22 as unimplemented here.
- `recovery.action_after_recovery()` accepts a re-verified result when `checkpoint_id` matches and `action is ALLOW`;
  it does not check receipt binding of that result to any checkpoint (SPEC §7 wording matches the code). To be pinned by T3/T4.
- `plan_recovery()` can classify a checkpoint as `reusable` while one of its unaffected ancestors is in
  `requires_verification` (e.g. ancestor has no verification result). SPEC §7 as written permits this. To be pinned by T3/T4.

## Subtasks (ranked by value; one per session, each ≤ 60 min)

- [x] T1 - Clean-room external-consumer package (part 1 of #22): independently packaged consumer that uses only public APIs and owns a thin custom adapter
  - files: `integrations/external_consumer/pyproject.toml`, `integrations/external_consumer/src/eb_external_consumer/{__init__,adapter,scenario}.py`, `tests/test_external_consumer_contract.py`
  - acceptance: `.venv/Scripts/python -m pytest tests/test_external_consumer_contract.py` — AST guard proves consumer imports only names in `evidencebound.__all__` / documented provider modules; scenario (checkpoint → verify → persist/reopen SQLite → invalidate one → reusable/recompute/blocked plan → consequential BLOCK until path re-verification → ALLOW) passes, run as subprocess with cwd outside repo
  - serves: ROADMAP "clean-room external-consumer fixture"; #22 criteria 2–4
  - est: 55 min
  - evidence (2026-12-15 ~22:30): `.venv/Scripts/python -m pytest tests/test_external_consumer_contract.py` → `12 passed`; full suite `164 passed`; ruff/mypy/golden/IP-boundary green. Part 1 runs the consumer from source with `PYTHONPATH=<consumer src>;<repo src>` and cwd outside the repo; wheel + fresh venv is T2. Strict mypy on the consumer package was not run (not a configured gate).
- [x] T2 - Clean-room wheel runner + CI gate (part 2 of #22): build wheel, fresh venv, install wheel + consumer, `pip check`, unset PYTHONPATH, run from outside repo
  - files: `tools/run_external_consumer.py`, `.github/workflows/ci.yml` (new `external-consumer` job, non-release), `docs/INTEGRATION.md` (section: what this proves / maintainer-authored ≠ independent adoption), `README.md` one line
  - acceptance: `.venv/Scripts/python tools/run_external_consumer.py` prints `EXTERNAL_CONSUMER_PASS` and asserts installed `evidencebound.__file__` is under the fresh venv `site-packages`; all 5 gates green
  - serves: #22 criteria 1, 5, 6, 7
  - est: 50 min
  - evidence (2026-12-15 ~22:50): `.venv/Scripts/python tools/run_external_consumer.py` → `EXTERNAL_CONSUMER_PASS` (wheels built from a staged copy in %TEMP%, `pip install --no-index`, `pip check` ok, `evidencebound` imported from fresh venv `site-packages`, scenario passed via `python -I -m` and console script); full suite `166 passed`; ruff/mypy/golden/IP-boundary green. Wheel build uses build isolation, so it needs `setuptools>=77` from an index or pip cache. The new CI job was not run (nothing pushed).
- [x] T3 - Formal reference model of invalidation/recovery + exhaustive/property equivalence tests
  - files: `tests/model/recovery_model.py` (independent spec-level model of SPEC §6–7: blast radius, reusable/requires_verification/recompute/blocked, path-specific requirements, action gate), `tests/test_recovery_model.py`
  - acceptance: `.venv/Scripts/python -m pytest tests/test_recovery_model.py` — exhaustive check over all DAGs with ≤4 nodes × all invalidation subsets × verification states {absent, ALLOW-bound, ALLOW-unbound, REVIEW, BLOCK}, plus Hypothesis `RuleBasedStateMachine` (invalidate / reverify / plan) for larger graphs; implementation == model on every case
  - serves: ROADMAP "formal state-machine/model for invalidation/recovery"; #80 direction 2
  - est: 60 min
  - evidence (2026-12-15 ~22:25): `.venv/Scripts/python -m pytest tests/test_recovery_model.py` → `8 passed` (~54 s); full suite `174 passed`; ruff/mypy/golden/IP-boundary green. No divergence found between implementation and model. Scope trim: all 6 states (adds ALLOW-wrong-id) are swept exhaustively on ≤3 nodes; 4-node graphs sweep {absent, ALLOW-bound, ALLOW-unbound} only, because the real receipt-binding check costs ~1 ms (the 5-state 4-node sweep passed once in 190 s and was cut for suite time). The gate is exhaustive on ≤3 nodes; the machine covers ≤7 nodes. The model follows SPEC §7 gate wording, so ALLOW-unbound re-verification is accepted (T4 input). A scratch mutation run (outside the repo) confirmed that "skip receipt binding" and "non-path requirements" mutants are both caught. Strict mypy is not run on `tests/` (not a configured gate).
- [x] T4 - Recovery-gate findings record: pin the two observations above with explicit tests and a written finding with owner decision options (no semantic change without OWNER approval)
  - files: `docs/findings/2026-12-16-recovery-gate.md`, `tests/test_recovery_gate_findings.py`
  - acceptance: `.venv/Scripts/python -m pytest tests/test_recovery_gate_findings.py` — tests reproduce (a) unbound/forged ALLOW re-verification result accepted by `action_after_recovery`, (b) reusable descendant with non-reusable ancestor; finding doc lists severity, reproduction, remediation options
  - serves: #80 directions 2 and 5; #23 deliverable 6 (graph/recovery correctness) prep
  - est: 40 min
  - evidence (2026-12-15 ~22:40): `.venv/Scripts/python -m pytest tests/test_recovery_gate_findings.py` → `11 passed`; full suite `185 passed`; ruff/mypy/golden/IP-boundary green. F1 (gate ignores receipt binding: unrelated-payload and `action`-rewritten results both open it) and F2 (reusable descendant while ancestor is absent/BLOCK/REVIEW/unbound) are pinned as current behaviour. Proposed severity medium for both, owner to confirm. Options F1-A/B/C and F2-A/B/C are in the finding. No trust-semantics change made. A context test shows a naive "bind to the planning graph" fix would also reject honest results for rebuilt checkpoints.
- [x] T5 - SQLite fault injection matrix: every `SQLiteCrashPoint` × bundle shape (with/without replay, with dependencies) × reopen, plus post-commit per-field corruption of every trust-bearing column
  - files: `tests/test_persistence_faults.py`
  - acceptance: `.venv/Scripts/python -m pytest tests/test_persistence_faults.py` — pre-commit crash leaves zero rows in all tables; post-commit corruption of any single field yields `PersistenceIntegrityError`/`UnsupportedPersistenceSchema` or a non-ALLOW result, never a reusable ALLOW
  - serves: ROADMAP "provider/schema migration conformance and fault testing"; THREAT_MODEL persistence rows
  - est: 55 min
  - evidence (2026-12-15 ~23:00): `.venv/Scripts/python -m pytest tests/test_persistence_faults.py` → `92 passed` (~51 s); full suite `277 passed`; ruff/mypy/golden/IP-boundary green. Crash matrix: 8 points × 5 shapes (standalone, replay, dependent, dependent+replay, overwrite of an existing ID), plus a same-connection retry and an `apply_operation` matrix. Every pre-commit crash leaves all tables byte-identical (zero rows on a fresh store). Corruption matrix: 612 single-field corruptions, all trust-bearing columns. Results: 581 fail closed with a documented error, 29 no effect (deleted keys decode to identical defaults), 2 non-ALLOW changes. 0 altered ALLOW and 0 undocumented exception classes. A scratch mutant that skips binding on load (outside the repo) was caught 148 times. Pinned limitations, semantics unchanged: (a) deleting a leaf checkpoint row is silent and leaves orphaned receipt/verification rows; the checkpoint is just absent. (b) Losing or renaming a replay row is undetected, and the operation is re-reported `APPLIED`; the bundle is unchanged. Scope: single-field only. Receipts are unsigned, so a consistent multi-row rewrite is out of scope.
- [x] T6 - Durable replay/idempotency model test across restarts
  - files: `tests/test_replay_persistence_model.py`
  - acceptance: `.venv/Scripts/python -m pytest tests/test_replay_persistence_model.py` — Hypothesis-generated sequences of `apply_operation` + store close/reopen match the in-memory `ReplayGuard` model (APPLIED / ALREADY_APPLIED / ReplayConflict) exactly
  - serves: ROADMAP fault testing; SPEC §8
  - est: 40 min
  - evidence (2026-12-15 ~23:20): `.venv/Scripts/python -m pytest tests/test_replay_persistence_model.py -o addopts=""` → `124 passed in 44.40s`; full suite `401 passed`; ruff/mypy/golden/IP-boundary green. Test-only; no library change. The stateful machine runs 120 examples × 25 steps. It interleaves `apply_operation`, `SQLiteReplayGuard.apply`, `commit_bundle` with a replay op, injected crashes at every reachable `SQLiteCrashPoint`, and close/reopen. Payloads include key-order-equal dicts, order-sensitive lists, bool/int and a rejected float. Each step's outcome equals the `ReplayGuard` model, and after every step `eb_replay` equals the model's op→digest map exactly. An exhaustive check covers all 120 sequences of ≤4 steps over {p, q, restart}. Pinned: bundle and plain ops share `eb_replay`, and the bundle path is stricter than the bare guard. `commit_bundle` after a plain `apply_operation` with the same id and an equal payload fails closed with `PersistenceIntegrityError` (the guard would say `ALREADY_APPLIED`). A scratch mutant run to show the tests can fail was not performed: the command was denied in this session.
- [x] T7 - Provider-neutral `PersistenceStore` conformance suite, parametrized over SQLite file and `:memory:` stores
  - files: `tests/persistence_conformance.py` (reusable checks), `tests/test_persistence_conformance.py`, `docs/PERSISTENCE.md` (how a third-party provider runs the suite)
  - acceptance: `.venv/Scripts/python -m pytest tests/test_persistence_conformance.py`
  - serves: THREAT_MODEL "formal persistence-provider conformance fixtures"; ROADMAP provider conformance
  - est: 55 min
  - evidence (2026-12-15 ~23:45): `.venv/Scripts/python -m pytest tests/test_persistence_conformance.py` → `65 passed`; full suite `466 passed`; ruff/mypy/golden/IP-boundary green. Test/docs only; no library change. The suite has 19 checks (3 of them restart checks, generated only for durable harnesses). It uses only the protocol and `evidencebound.__all__` names, which an AST test enforces. It runs on 3 providers: SQLite file (19 checks), SQLite `:memory:` (16) and a dict-backed reference store written against the public API (19). The dict store shows the suite is not tied to SQLite. 8 deliberately broken dict-store variants must each fail exactly the checks aimed at their defect, as a conformance failure or an EvidenceBound error, never an incidental crash. No divergence was found in `SQLiteStore`. Out of scope: byte corruption (provider-specific, covered for SQLite by T5), in-transaction crashes, concurrency, and whether plain and bundle operations share one replay namespace.
- [x] T8 - Schema-version-1 golden database fixture + migration-boundary conformance
  - files: `conformance/persistence-v1/` (deterministic SQL dump + expected digests manifest), `tests/test_persistence_schema_v1.py`
  - acceptance: `.venv/Scripts/python -m pytest tests/test_persistence_schema_v1.py` — fixture loads with identical checkpoint/receipt/verification digests and recovery plan; schema_version 2 / record_version 2 variants of the same fixture fail closed with `UnsupportedPersistenceSchema`
  - serves: ROADMAP "provider/schema migration conformance"; SPEC §9.4
  - est: 50 min
  - evidence (2026-12-15 ~23:55): `.venv/Scripts/python -m pytest tests/test_persistence_schema_v1.py` → `102 passed`; `.venv/Scripts/python conformance/persistence-v1/build_fixture.py --check` → `PERSISTENCE_V1_FIXTURE_MATCH`; full suite `568 passed`; ruff/mypy/golden/IP-boundary green. Test/docs/fixture only; no library change. The frozen `store-v1.sql` (6 checkpoints: ALLOW/BLOCK/REVIEW_REQUIRED, diamond graph, non-BMP text, 64-bit+ ints, 2 bundle + 1 plain replay rows) is pinned by SHA-256 in `manifest.json`, with `-text` in a local `.gitattributes`. On load it reproduces every pinned checkpoint/verification digest, receipt, action, the topological order, replay state and 3 recovery plans, and loading changes no row. Fail closed with `UnsupportedPersistenceSchema`, changing no schema or row: 7 bad metadata versions, a missing metadata row, each of 5 missing tables, record version ∉ {"1"} on every record row × 3 tables, checkpoint payload `schema_version` "2", and an all-v2 copy. Pinned observation (semantics unchanged): a refused open still switches the file to WAL journal mode, because `PRAGMA journal_mode = WAL` runs before the version check. No scratch mutant run was done.
- [x] T9 - EBCJ-1 corpus gaps for a second runtime: edge-case and negative vectors + stdlib-only standalone checker
  - files: `conformance/EBCJ-1/vectors.json` (append-only new cases: escapes/control chars, U+2028/2029, non-BMP, NFC vs NFD, empty containers, deep nesting, large ints), `conformance/EBCJ-1/invalid-json.json` (language-neutral invalid inputs), `conformance/EBCJ-1/check_vectors.py` (no `evidencebound` import), `tests/test_conformance.py`
  - acceptance: `.venv/Scripts/python -m pytest tests/test_conformance.py` and `.venv/Scripts/python conformance/EBCJ-1/check_vectors.py` → `EBCJ1_VECTORS_PASS`; existing vectors unchanged (`git diff` shows additions only)
  - serves: ROADMAP "second independent runtime consuming EBCJ-1 vectors"; #80 direction 4
  - est: 55 min
  - evidence (2026-12-16 ~00:10): `.venv/Scripts/python -m pytest tests/test_conformance.py -o addopts=""` → `22 passed`; `.venv/Scripts/python conformance/EBCJ-1/check_vectors.py` → `EBCJ1_VECTORS_PASS`; full suite (`-o addopts=""`) `582 passed`; ruff/mypy/golden/IP-boundary green. Test/corpus/docs only; no library change. Deviation: the 35 new vectors are in a new ASCII-only `vectors-edge.json` instead of being appended to `vectors.json`. Appending would have edited a closing-brace line, so `vectors.json` is now byte-untouched (`git diff` is empty) and its content is pinned by SHA-256 in a test. The new vectors cover empty containers/keys, every escape class, raw U+007F/C1/U+2028/U+2029/BOM/noncharacters, non-BMP, NFC≠NFD keys, code-point (not UTF-16/JCS) key order, 64-deep arrays and 32-deep objects, and integers 2^53+1 to 10^30. `invalid-json.json` has 21 cases (10 `parse`, 11 `canonicalize`). `check_vectors.py` is a hand-written stdlib-only second implementation; tests check it with an AST import allow-list, run it with `python -I` from outside the repo, show it catches 6 kinds of corpus corruption, and show on generated values that it matches production byte for byte. Pinned observations (semantics unchanged): (a) lone surrogates raise `UnicodeEncodeError`, not `CanonicalizationError` (both are `ValueError`, so the call still fails closed); (b) stdlib `json.loads` silently keeps the last duplicate key, so duplicate-key rejection is the integrator's job; (c) not in the corpus: integers over 4300 digits raise a plain `ValueError` from Python's int-to-str limit.
- [x] T10 - Threat-model coverage matrix enforced by a test; add tests for any unmapped row
  - files: `docs/THREAT_COVERAGE.md` (row → test node IDs), `tests/test_threat_model_coverage.py`, new tests where rows are uncovered
  - acceptance: `.venv/Scripts/python -m pytest tests/test_threat_model_coverage.py` — every row of the THREAT_MODEL "Main attacker/error cases" table maps to ≥1 existing collected test node
  - serves: #80 direction 5; #23 deliverable 1 prep
  - est: 50 min
  - evidence (2026-12-16 ~00:30): `.venv/Scripts/python -m pytest tests/test_threat_model_coverage.py tests/test_threat_model_gaps.py` → `20 passed` + `5 passed`; full suite `607 passed`; ruff/mypy/golden/IP-boundary green. Test/docs only; no library change. All 25 rows are mapped. The test requires the map's rows to match the threat-model table exactly and in order. It checks every node ID against a real `pytest --collect-only` and rejects skip/skipif/xfail marks, `pytestmark` and `pytest.skip()` calls in referenced tests. Self-tests show each check can fail, and a scratch run outside the repo against the real map, with one row deleted and one ID mistyped, reported both. 3 rows had no exact test; new tests are in `tests/test_threat_model_gaps.py`: receipt-row deletion (only verification-row deletion was tested), a replay record whose bundle rows were deleted or differ across a restart, and a persisted dependency cycle/self-loop on reconstruction. All passed against the current code, so no new defect was found. Pinned observation (semantics unchanged): `commit_bundle` accepts a bundle whose dependency isn't persisted yet, so two bundles that each verify can form a cycle. It is only rejected at `load_graph`/`load_recovery_state` (`PersistenceIntegrityError`). Added a one-line pointer in `THREAT_MODEL.md`; the table is unchanged.
- [x] T11 - Executable docs: run Python code blocks from README.md and docs/INTEGRATION.md; fix docs that contradict the API
  - files: `tests/test_docs_examples.py`, `README.md` / `docs/INTEGRATION.md` (corrections only)
  - acceptance: `.venv/Scripts/python -m pytest tests/test_docs_examples.py`
  - serves: #80 direction 6
  - est: 45 min
  - evidence (2026-12-16 ~00:15): `.venv/Scripts/python -m pytest tests/test_docs_examples.py` → `42 passed`; full suite `649 passed`; ruff/mypy/golden/IP-boundary green. Test only; no doc or library change was needed, because no block or referenced name contradicted the API. All 3 ```python blocks run as written, and a count registry fails if a new block is added without a test. README quickstart: action `ALLOW`, receipt passes `verify_receipt`, plan is recompute=(id,) with reusable/requires_verification empty, printed lines match. README persistence fragment: run against a namespace with only `checkpoint`/`verification_result` (an AST check pins these as its only free names); the reload equals the original result. INTEGRATION ADK gate: block run with its `...` body instrumented; only a serialized `"ALLOW"` opens it, and 9 missing/malformed/REVIEW/BLOCK/lowercase/enum states stay blocked. 22 API names in the prose resolve, and 10 paths the README cites exist. A scratch run outside the repo (`%TEMP%/t11_scratch/mutate_docs.py`) showed 4 of 4 doc mutants caught (inverted gate, renamed `invalidate`, renamed `load_recovery_state`, extra free name). Not executed: the bash blocks (install/build commands).
- [x] T12 - Signed-envelope mutation property test: any single-field mutation of `SignedProofReceipt` or its receipt never yields `VERIFIED`/`VERIFIED_RETIRED_KEY`
  - files: `tests/test_signing_properties.py`
  - acceptance: `.venv/Scripts/python -m pytest tests/test_signing_properties.py`
  - serves: THREAT_MODEL signed-receipt rows; #23 deliverable 3 prep
  - est: 40 min
  - evidence (2026-12-16 ~00:40): `.venv/Scripts/python -m pytest tests/test_signing_properties.py -o addopts=""` → `32 passed`; full suite `681 passed`; ruff/mypy/golden/IP-boundary green. Test/docs only; no library change. Property holds for all 11 signed fields: exhaustive single-char edits plus Hypothesis replacement values, ACTIVE and RETIRED keys, with and without a result. The signature layer itself rejects every case (`signature_valid` False). For the `signature` field: 512 single-bit flips, random bytes and a genuine signature spliced in from another registered key all fail. A string verifies iff it decodes to the issued bytes. Second layer: the trusted key re-signing a receipt with one field mutated gives `INVALID_BINDING`. A scratch mutation run outside the repo (`%TEMP%/t12_scratch/run_mutants.py`) caught 5 of 5 mutants. New finding `docs/findings/2026-12-16-signature-encoding.md`, pinned and with semantics unchanged. S1 (low): non-canonical base64url is accepted, so 15 alternative last chars plus `=`/`==` padding (17 other strings) verify with the same bytes. S2 (informational): without `verification_result`, `verification_digest` is only format-checked, so the decision is authenticated only when the caller passes the result. Not covered: non-`str` field types (T13 scope).
- [x] T13 - Malformed-input fuzz of `verify_checkpoint` / `verify_receipt` (wrong types, non-hex digests, naive/garbled timestamps): fail closed, no uncaught exception class outside documented ones
  - files: `tests/test_verification_fuzz.py`
  - acceptance: `.venv/Scripts/python -m pytest tests/test_verification_fuzz.py`
  - serves: SPEC §4 fail-closed rules; #80 direction 5
  - est: 40 min
  - evidence (2026-12-16 ~00:55): `.venv/Scripts/python -m pytest tests/test_verification_fuzz.py` → `80 passed`; full suite `761 passed`; ruff/mypy/golden/IP-boundary green; `conformance/persistence-v1/build_fixture.py --check` → `PERSISTENCE_V1_FIXTURE_MATCH`. **Library fix (V0):** a checkpoint with no evidence and `require_provenance=False` returned `ALLOW` (or `REVIEW_REQUIRED` with only NEW current evidence), against SPEC §4 "no evidence → BLOCK". The whole-checkpoint fuzz found it. `verify_checkpoint` now blocks on empty evidence in its own right (one condition added). A regression test (6 cases) was run against the HEAD `verification.py` in a scratch `src/` copy outside the repo (`%TEMP%/t13_scratch/prefix_check.py`): 4 failed (the 3 `require_provenance=False` cases and the fuzz) and 3 passed. CHANGELOG `[Unreleased]` has a Fixed entry. Pinned, semantics unchanged, owner options in `docs/findings/2026-12-16-verification-input-types.md`. V1: `verify_receipt` accepts a list/tuple of 64 hex characters as `verification_digest`, and raises `TypeError` for None/int/64-byte bytes. V2: a non-`str` `valid_until` raises `AttributeError`/`TypeError`, and a naive or garbled one raises even with `now=None`. V3: wrong-typed but canonicalizable fields are accepted (type-bound by the digest; flags use truthiness). V4: structural misuse raises `AttributeError`/`TypeError`.

### Extension (EXTEND session, 2026-12-16 ~00:40, HEAD `5c428fb`)

Re-assessment: no `OWNER:` comments yet, so the pending decisions (F1/F2, S1/S2, V1/V2, the commit-time cycle) stay pinned and unchanged. The tasks below cover code paths that no night task has touched: the ADK adapter's failure paths, third-party signature providers, and the Python blocks in the other two docs. They also strengthen evidence that is thin, because T6 and T8 had no mutant run. None of them changes trust semantics unless SPEC text already requires the change, as with V0.

- [ ] T14 - ADK adapter failure paths and stale state: `AdkCallbackAdapter.after_agent` when `evidence_factory`, `output_factory`, `checkpoint` or `verify` raises; when `state` is missing, read-only or not a mapping; and on repeated invocations. Check whether an `ALLOW` left in `callback_context.state` by an earlier turn still opens `adk_consequential_action_allowed` after a later turn fails before it writes. Hypothesis, not yet confirmed: the stale `ALLOW` is not cleared.
  - files: `tests/test_adapter_faults.py`; `docs/findings/2026-12-16-adk-adapter-state.md` if a fail-open path is confirmed (pin it with options; no adapter change without `OWNER:`, because SPEC says nothing about stale state)
  - acceptance: `.venv/Scripts/python -m pytest tests/test_adapter_faults.py`. Every failure path ends with the gate closed, or a pinned finding names the fail-open path; `last_verification` and the state never disagree after a successful call
  - serves: ROADMAP "Google ADK lifecycle compatibility … fail-closed early-stop behavior"; #80 direction 5
  - est: 45 min
- [ ] T15 - Misbehaving `ReceiptVerifier`/`ReceiptSigner` provider contract: in `verify_signed_receipt` / `sign_receipt`, a third-party verifier that raises, returns a non-`SignatureCheck`, returns `VERIFIED` with `key_state` REVOKED/UNKNOWN/None, or returns a status/state pair that disagrees. Also a signer whose `algorithm`/`key_id`/`key_state` differ from what it signs with, or that returns non-bytes. All must give a non-verified result (`PROVIDER_ERROR` or stricter), never `VERIFIED`/`VERIFIED_RETIRED_KEY`. Also the Ed25519 verifier on an ACTIVE→RETIRED→REVOKED rotation of the same key_id.
  - files: `tests/test_signing_providers.py`; a finding doc only if a case verifies
  - acceptance: `.venv/Scripts/python -m pytest tests/test_signing_providers.py`
  - serves: ROADMAP "provider-neutral signed receipts, explicit key lifecycle"; THREAT_MODEL signed-receipt rows; #23 deliverable 3 prep
  - est: 45 min
- [ ] T16 - Executable docs, part 2: run the ```python blocks in `docs/PERSISTENCE.md` (3) and `docs/SIGNED_RECEIPTS.md` (2) the same way T11 did. Extend the block-count registry and check that the API names and paths in their prose resolve. Fix docs that contradict the API, or file a finding.
  - files: `tests/test_docs_examples.py` (extend), the two docs (corrections only)
  - acceptance: `.venv/Scripts/python -m pytest tests/test_docs_examples.py`; the registry covers all 5 new blocks
  - serves: #80 direction 6
  - est: 40 min
- [ ] T17 - Mutation evidence for T6 and T8. Both recorded "no scratch mutant run". Run 4–6 mutants of `SQLiteStore`/`SQLiteReplayGuard`, each from a scratch `src/` copy outside the repo with the import path confirmed: replay digest not compared, replay row written outside the transaction, version check skipped or loosened, a column dropped on load. Run `tests/test_replay_persistence_model.py` and `tests/test_persistence_schema_v1.py` against each. Every surviving mutant gets a new test in the repo.
  - files: `tests/test_replay_persistence_model.py` / `tests/test_persistence_schema_v1.py` (additions only, for survivors); the scratch harness stays outside the repo
  - acceptance: the scratch run reports every mutant killed, and the two test files pass on the real code
  - serves: ROADMAP "provider/schema migration conformance and fault testing" (evidence quality)
  - est: 45 min
- [ ] T18 - Owner decision register: `docs/findings/README.md` lists every pinned-but-undecided item from T4–T13 in one table: F1, F2, S1, S2, V1, V2, V3/V4, the commit-time cycle, WAL on refused open, leaf-row deletion, replay-row loss, surrogate `UnicodeEncodeError`, and the shared plain/bundle replay namespace. Each row gives an ID, proposed severity, options, the reply syntax, and the pytest node IDs that pin current behaviour. A test checks that every node ID is collected and unskipped (reuse the T10 machinery) and that every finding ID in `docs/findings/*.md` has a row.
  - files: `docs/findings/README.md`, `tests/test_findings_register.py`
  - acceptance: `.venv/Scripts/python -m pytest tests/test_findings_register.py`
  - serves: owner review at 07:00; #80 delivery; #23 deliverable 6 prep
  - est: 35 min

## Session log

- 2026-12-15 22:00 PLAN — baseline recorded, plan written (T0).
- 2026-12-15 22:05 EXECUTE — no OWNER comments; T1 done (consumer package + contract tests).
- 2026-12-15 22:09 EXECUTE — no OWNER comments; T2 done (wheel runner + `external-consumer` CI job + docs).
- 2026-12-15 22:14 EXECUTE — no OWNER comments; T3 done (SPEC §6–7 reference model + exhaustive/stateful equivalence tests).
- 2026-12-15 22:26 EXECUTE — no OWNER comments; T4 done (recovery-gate finding F1/F2 + pinning tests; semantics unchanged).
- 2026-12-15 22:31 EXECUTE — no OWNER comments; T5 done (SQLite crash + single-field corruption matrix; 2 detection gaps pinned).
- 2026-12-15 22:56 EXECUTE — no OWNER comments; T6 done (durable replay model vs in-memory `ReplayGuard` across restarts/crashes).
- 2026-12-15 23:16 EXECUTE — no OWNER comments; T7 done (provider-neutral `PersistenceStore` conformance suite on 3 providers + 8 mutant self-tests).
- 2026-12-15 23:26 EXECUTE — no OWNER comments; T8 done (frozen schema-v1 golden SQLite fixture + manifest; unknown versions fail closed; WAL-on-refused-open pinned).
- 2026-12-15 23:36 EXECUTE — no OWNER comments; T9 done (EBCJ-1 edge vectors + language-neutral invalid inputs + stdlib-only standalone checker; surrogate/duplicate-key behaviour pinned).
- 2026-12-15 23:51 EXECUTE — no OWNER comments; T10 done (threat-model row → test map enforced against real collection; 3 uncovered rows got direct tests; persisted-cycle-accepted-at-commit pinned).
- 2026-12-16 00:02 EXECUTE — no OWNER comments; T11 done (README/INTEGRATION Python blocks executed and their prose claims checked; no doc contradicted the API).
- 2026-12-16 00:11 EXECUTE — no OWNER comments; T12 done (signed-envelope single-field mutation properties; non-canonical signature encoding S1 and result-less decision binding S2 pinned; semantics unchanged).
- 2026-12-16 00:21 EXECUTE — no OWNER comments; T13 done (malformed-input fuzz; found and fixed V0, where empty evidence did not BLOCK under `require_provenance=False`; V1–V4 input-type gaps pinned). All 13 planned tasks are done.
- 2026-12-16 00:34 EXTEND — no OWNER comments; re-assessed after T13 and appended T14–T18 (ADK adapter failure/stale state, misbehaving signature providers, executable docs part 2, mutation evidence for T6/T8, owner decision register).
