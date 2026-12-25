# Changelog

All notable changes are documented here. The project follows Semantic Versioning for published releases, with pre-1.0 APIs allowed to change when documented.

## [Unreleased]

## [0.5.0] - 2026-12-25

The changes to `action_after_recovery` and `plan_recovery` are breaking; each entry has a migration note. Google ADK integrations must register the new `before_agent` callback to get the full fix for stale `ALLOW` results.

### Added
- `AdkCallbackAdapter.before_agent`: register it as `before_agent_callback` next to `after_agent`. It resets the stored result before each turn, so a turn that fails or is stopped early no longer leaves an earlier `ALLOW` in the ADK session (finding A1, owner decision A1-D). Existing integrations must add this registration to get the fix.
- `tools/sentry_cron.py`: stdlib-only wrapper that reports a scheduled run (the night runner) to Sentry Crons as `in_progress` then `ok`/`error`, with the schedule kept in the repository. Off without `SENTRY_DSN`; a failed check-in never changes the job's exit code. The library itself stays dependency-free and sends nothing.
- `conformance/EBCJ-1/check_vectors.mjs`: a second, non-Python EBCJ-1 runtime. It is a Node.js checker that uses only Node built-in modules (no npm packages, no `JSON.parse`) and checks the same corpus files as `check_vectors.py`. It has its own strict JSON parser with BigInt integers and duplicate-key rejection, and it orders keys by code point, not UTF-16. `tests/test_conformance_second_runtime.py` guards its imports and checks that it passes the corpus. It also checks that the checker catches corrupted copies (rounded big integers, UTF-16 key order, escaped U+2028, surrogate-pair escapes, duplicate keys) and agrees with the production implementation on generated values. These tests are skipped when no `node` is on `PATH`. The package itself has no new dependency.

### Changed (breaking)
- `action_after_recovery` now requires a keyword argument `checkpoints: Mapping[str, Checkpoint]` and checks the receipt binding of every required re-verification result with `verify_verification_receipt(result, checkpoints[id])`. It returns `BLOCK` when a required result or checkpoint is missing, either carries another ID, the result is not `ALLOW`, or its receipt is not bound to that checkpoint. Before, a hand-built or unbound `ALLOW` result with a matching ID opened the gate (finding F1, owner decision F1-C).
  - Migration: pass the checkpoints the results were produced for, e.g. `action_after_recovery(cid, plan, reverified=results, checkpoints={c.checkpoint_id: c for c in rebuilt})`. After a step is recomputed under the same ID, pass the rebuilt checkpoint, not the one in the graph the plan was computed from; results for rebuilt checkpoints are not bound to the planning graph. Calls without `checkpoints=` now raise `TypeError`.
- `plan_recovery` now treats reuse as transitive. An unaffected checkpoint is `reusable` only if its own result is a bound `ALLOW` **and** every ancestor is reusable. Otherwise it is in `requires_verification` with the reason `ancestor_not_reusable:<sorted IDs>` (unless its own result already fails, which keeps its own reason), gets `reverification_requirements` like any other non-reusable checkpoint, and is in `blocked` if consequential. Before, a checkpoint with its own bound `ALLOW` was reusable even when an ancestor was absent, `BLOCK`, `REVIEW_REQUIRED` or unbound (finding F2, owner decision F2-B).
  - Migration: plans can now list fewer `reusable` and more `requires_verification` / `blocked` checkpoints for the same inputs. To keep a descendant reusable, supply bound `ALLOW` results for its ancestors too. Code that matched on reason strings should accept the new `ancestor_not_reusable:` prefix.

### Fixed
- `AdkCallbackAdapter.after_agent` now clears `state[state_key]` before it calls any factory: it writes `None`, then deletes the key if the state supports deletion (ADK's own `State` does not). A turn that raises no longer leaves an earlier `ALLOW` in the state object it was given (finding A1, owner decision A1-A). Callers that read the key mid-turn now see no result. The stored ADK session also needs `before_agent`, see "Added".
- `verify_checkpoint` now returns `BLOCK` for a checkpoint with no evidence even when its policy has `require_provenance=False`, as SPEC §4 requires. Before, it returned `ALLOW`, or `REVIEW_REQUIRED` when only new current evidence was supplied (`docs/findings/2026-12-16-verification-input-types.md`, V0).

### Known limitations
- Google ADK integrations that register only `after_agent` can still read an earlier turn's `ALLOW` from the stored session after a failed or early-stopped turn. Register `before_agent` too.
- `action_after_recovery` cannot tell whether a re-verification result was produced after the invalidation (finding F3), and it trusts the `RecoveryPlan` it is given (finding O1). Pass fresh results and the unmodified output of `plan_recovery`.
- A store migration through the `PersistenceStore` protocol loses replay protection unless the original operation payloads are supplied (finding M1).
- F3, O1 and M1 are kept by owner decision. The full list is in `docs/findings/README.md`.

## [0.4.0] - 2026-10-05

### Added
- provider-neutral `ReceiptSigner` / `ReceiptVerifier` protocols and detached `SignedProofReceipt` envelopes;
- explicit ACTIVE / RETIRED / REVOKED / UNKNOWN signing-key lifecycle semantics;
- fail-closed signed-receipt verification statuses for malformed signatures, unknown/revoked keys, unsupported algorithms, provider errors and receipt/checkpoint binding failures;
- optional `crypto` extra with an Ed25519 reference provider while preserving zero unconditional runtime dependencies;
- signed-receipt migration/security documentation and adversarial tests;
- provider-neutral `PersistenceStore` contract for durable checkpoint/receipt/verification/replay state;
- stdlib `SQLiteStore` and `SQLiteReplayGuard` reference providers with explicit transaction and schema/version semantics;
- restart, persisted-tamper, transaction crash-injection, replay persistence and graph-reconstruction tests;
- durable persistence/recovery documentation;
- pinned real-framework compatibility CI for `google-adk==2.7.0` on Python 3.13 using real `BaseAgent`, `Runner`, runtime keyword callback invocation/name enforcement, event streaming and `InMemorySessionService` without model/cloud credentials;
- dependency-free `adk_consequential_action_allowed()` application gate that requires explicit serialized EvidenceBound `ALLOW` callback state;
- versioned EBCJ-1 language-neutral canonicalization/digest conformance vectors and Python invalid-input expectations;
- bounded, deterministic Hypothesis property tests for canonicalization ordering/round-trip stability, digest domain separation, changed-evidence semantics, retained-receipt tamper detection, and exact generated-DAG blast radius;
- CI-built sdist/wheel SHA-256 manifest and CycloneDX runtime-dependency SBOM validation;
- trusted-`main` GitHub/Sigstore SLSA build-provenance and SBOM attestations using `actions/attest` pinned by exact commit SHA.

### Hardened
- legacy unsigned receipts remain distinguishable as `UNSIGNED` and are never silently upgraded to authenticated trust;
- retired keys may verify historical receipts but cannot create new signatures through core;
- algorithm, key ID, receipt/version/canonicalization metadata are covered by the detached signed payload;
- persisted verification state is re-bound to the exact stored checkpoint/receipt on load rather than trusted because it was previously stored;
- partial SQLite bundle writes roll back before commit, and unknown/incomplete persistence schemas fail closed rather than being silently repaired;
- durable replay records preserve duplicate/conflict semantics across restart but do not imply exactly-once execution or authorization to reuse mismatched checkpoint state;
- Google ADK event consumption is fail-closed: a completed v2.7.0 lifecycle persists EvidenceBound verification before the consequential gate allows action, while deliberately closing the real async event stream before the after-agent callback leaves verification missing and the gate blocked;
- fresh ADK v2.7.0 runner invocations in the compatibility lane satisfy the upstream `new_message` requirement with a synthetic user message and still perform no model/provider/network call;
- `google-adk` remains isolated from EvidenceBound runtime dependencies and Core imports;
- EBCJ-1 explicitly preserves Unicode code-point sequences without normalization; composed/decomposed fixtures remain intentionally distinct;
- property-testing tooling is dev-only and does not change the zero-unconditional-runtime-dependency contract;
- attestation-capable OIDC/write permissions are isolated from pull-request validation and exist only in the trusted `main`-push job;
- the already-published `v0.3.0` release is explicitly excluded from retroactive provenance/SBOM-attestation claims.

## [0.3.0] - 2026-08-17

### Added
- independent stdlib-only Python core and typed contracts;
- EBCJ-1 deterministic canonicalization and domain-separated SHA-256;
- integrity/applicability separation and fail-closed verification;
- explicit `UNCHANGED`, `NEW`, `CHANGED`, `STALE`, `MISSING`, and `REFUTED` evidence semantics;
- tamper-evident checkpoint receipts plus verification-result receipt validation;
- exact dependency blast radius and selective recovery planning;
- `reusable`, `requires_verification`, `recompute`, and `blocked` recovery separation;
- path-specific post-recovery consequential action gate;
- replay/idempotency guard;
- provider-neutral structured event hooks;
- plain Python and dependency-free Google ADK callback integration seams;
- threat model, specification, adoption/funding docs, benchmark and release checklist;
- Python 3.10-3.13 CI, clean-room installation, Ruff, strict mypy, package build, pip-audit and Bandit gates.

### Hardened
- hash changes never imply `REFUTED` without explicit upstream refutation;
- duplicate evidence IDs reject/fail closed;
- current evidence mapping keys must match contained evidence IDs;
- unaffected state is reusable only with an `ALLOW` result bound to the exact graph checkpoint payload;
- unrelated invalidations cannot become false prerequisites for independent branches;
- receipt policy/version/result/digest tampering fails verification;
- package licensing metadata uses an SPDX expression rather than deprecated setuptools metadata.

GitHub source release `v0.3.0` was published from exact accepted commit `2477164acfbdca6a843bf7b2eac5fa21ce9901b2` after CI run `31991997448` completed successfully. PyPI publication is a separate distribution action and is **not** implied by this changelog.
