# SECURITY_REVIEW port plan (task 0 in #82)

Status: **plan only.** Nothing from the archived private labs repository is copied into this
repository. This file holds verdicts, citations into *this* repository, and proposed paths. Porting
any file needs a separate `OWNER: approve port <files>` comment in #82.

Source: the read-only local copy of the archived labs repository, directory `SECURITY_REVIEW/`
(14 Markdown files on disk). Part 1 (night 2026-12-17, T5) covers the first 7 files. Part 2 (T6)
covers the other 7 and ends with the exact list of files proposed for porting.

## How to read the table

- **Accurate vs current code**: checked against this repository at the T5 commit's parent
  `d23cd2a`. Citations are paths and pytest node IDs in this repository. A test listed here is
  collected by `pytest --collect-only` (see "Evidence" below).
- **Not applicable**: the labs packet describes a private reference stack with components that
  do not exist in this repository: an Enforcement Service, an operator current-context file, a
  trusted action-scope configuration, a capability mint and Consequential API, an OPA second gate,
  and an MCP v0 adapter. `src/`, `tests/`, `integrations/` and `examples/` contain none of them
  (searched this session: no Python file outside the website tests mentions an enforcement
  service, a Consequential API, OPA or MCP). Claims about those components cannot be checked
  here and must not be ported as claims about EvidenceBound Core.
- **Private content**: anything that must not appear in this public repository. Values are
  described, not repeated.
- **Proposed path**: where a ported (rewritten, core-scoped) version would live. `—` means
  "do not port".

## Part 1: first 7 files

| # | Labs file | Accurate vs current code | Outdated / not applicable | Private content | Proposed path |
|---|---|---|---|---|---|
| 1 | `README.md` (packet index) | Its list of non-claims (integrity is not truth, signatures are not truth, durability is not trust, `CHANGED` is not `REFUTED`, no external audit, no adoption) agrees with this repo's `docs/SECURITY_REVIEW_SCOPE.md` "Known limitations / explicit non-claims" and invariants 2, 3 and 10 there. Its claims about persistence reload re-checking binding hold here: `tests/test_persistence.py::test_tampered_checkpoint_fails_binding_after_reopen`, `tests/test_persistence.py::test_tampered_verification_state_fails_binding_after_reopen`. | Its 8 "intended to demonstrate" items are mostly about the private stack (capability topology, OPA, MCP, current context): 5 of 8 are not applicable. The reading order lists files of the private packet. Package and tag identity describe the private candidate, not this repo's releases. | Yes. It names the private repository and its owner account, a private baseline commit SHA and a private review tag. | — (this repo's entry point for reviewers is `docs/SECURITY_REVIEW_SCOPE.md`; a new index is only needed if other files are ported, and would be written fresh) |
| 2 | `SCOPE.md` | In-scope items for canonicalization and receipt binding, applicability decisions, graph and selective recovery, SQLite persistence with replay and rollback, and Ed25519 signing all exist here: `src/evidencebound/canonical.py`, `verification.py`, `graph.py`, `recovery.py`, `providers/sqlite.py`, `providers/ed25519.py`, `signing.py`. Its out-of-scope list (source truth, human policy correctness, production IAM/KMS/HSM, distributed persistence, exactly-once across external systems, certification, audit, adoption) is consistent with this repo's non-claims. | The action-gate stack, invalidation propagation through an Enforcement Service, OPA, MCP and the self-hosted-runner build evidence are not applicable. Its central review question (can an agent obtain a consequential capability) is about the private topology. This repo's question is the 12 invariants in `docs/SECURITY_REVIEW_SCOPE.md`. | Yes. The "candidate identity" paragraph names the private review tag and its freeze gate. | — (merge, do not port: the out-of-scope items that this repo's scope doc lacks, e.g. "prompt-injection resistance is not a boundary", "remote MCP hosting", could be added to `docs/SECURITY_REVIEW_SCOPE.md` non-claims in this repo's own words) |
| 3 | `TCB.md` | 4 of 10 table rows apply to Core: canonicalization/digest/verification code (`canonical.py`, `verification.py`; `tests/test_core.py::test_tamper_fails_closed`), the dependency graph (`graph.py`; `tests/test_graph_recovery.py::test_exact_blast_radius_branch_case`), the SQLite loader and transactions (`providers/sqlite.py`; `tests/test_persistence.py::test_crash_before_commit_rolls_back_entire_bundle`), and signer keys plus trust registry (`signing.py`, `providers/ed25519.py`; `tests/test_signing.py::test_revoked_key_fails_closed`). "Agent output is outside the TCB" and "a stored ALLOW is not trusted because it exists" hold (`tests/test_persistence.py::test_missing_verification_state_cannot_be_reused_or_allowed`). | 6 rows (Enforcement Service, current-context generator, action scope, OPA, Consequential API identity and capability registry) are not applicable. The build-evidence section describes private self-hosted runners; this repo's `.github/workflows/ci.yml` runs on GitHub-hosted `ubuntu-latest`. **One statement does not hold for Core:** it puts caller-supplied `RecoveryPlan` objects outside the TCB. Here `action_after_recovery` trusts the plan it is given (see "Observation O1"). | Indirectly: it describes the private repository's runner setup. No names, keys or customer data. | `docs/security-review/TCB.md` (new, rewritten for Core: the 4 applicable rows, the caller as TCB for `RecoveryPlan`, GitHub-hosted CI as evidence TCB). This repo has no TCB document today. |
| 4 | `TRUST_MODEL.md` | "Agent/model output is untrusted" and "evidence content is not assumed true" agree with `docs/SECURITY_REVIEW_SCOPE.md` §"What EvidenceBound is intended to enforce" ("the application remains responsible for evidence acquisition, domain truth, trust-root selection"). Persistence "not trusted by presence" holds (row 3 tests). Signer registry as trusted input holds (`signing.py` `KeyState`). Correction selectivity holds: `tests/test_graph_recovery.py::test_unrelated_invalidation_does_not_block_verified_other_branch`. | The authority-flow diagram, the correction flow through a current-context file, and 7 of 8 fail-closed rules describe the Enforcement Service, OPA and current context: not applicable. | No names; describes the private topology. | — (not portable as a whole; the applicable sentences are already stated by `docs/SECURITY_REVIEW_SCOPE.md` and `THREAT_MODEL.md`) |
| 5 | `KEY_TRUST_MODEL.md` | Accurate. The 4 signer states match `KeyState` (`src/evidencebound/signing.py:19`: `ACTIVE`, `RETIRED`, `REVOKED`, `UNKNOWN`). Each tested behaviour it lists has a test here: valid signing `tests/test_signing.py::test_ed25519_signed_receipt_verifies_with_active_key`; payload tamper `::test_protected_receipt_tamper_breaks_signature`; wrong key `::test_wrong_existing_key_id_fails_signature`; unknown signer/algorithm `::test_unknown_key_and_algorithm_metadata_fail_closed`; revoked `::test_revoked_key_fails_closed`; retired verifies history but cannot sign `::test_retired_key_verifies_history_but_cannot_sign_new_receipts`; malformed envelope `::test_malformed_signature_fails_before_provider_verification`. Its claim boundary and "no KMS/HSM custody" agree with `docs/SIGNED_RECEIPTS.md` and invariants 10 and 11 in `docs/SECURITY_REVIEW_SCOPE.md`. | Not outdated, but incomplete for Core: it does not state the open register rows that touch key trust, S1 (non-canonical base64url accepted), P2 (key-state check is a deny-list) and R1 (non-`str` signature raises), which `docs/SECURITY_INVARIANT_COVERAGE.md` lists against invariant 11. A port must add them. | None found. | `docs/security-review/KEY_TRUST_MODEL.md` (rewritten, with S1/P2/R1 and the node IDs above), or a section in `docs/SIGNED_RECEIPTS.md` |
| 6 | `ATTACK_MATRIX.md` | 6 of 38 rows have a Core equivalent: same-ID verification substitution (`tests/test_recovery_gate_findings.py::test_f1_unbound_same_id_allow_result_keeps_gate_blocked`, fixed by F1-C in `e92ba6c`); SQLite tamper (`tests/test_persistence.py::test_tampered_checkpoint_fails_binding_after_reopen`); SQLite replay conflict (`tests/test_persistence.py::test_replay_duplicate_and_conflict_survive_restart`); signed receipt tamper (`tests/test_signing.py::test_protected_receipt_tamper_breaks_signature`); wrong/unknown/revoked signer (`tests/test_signing.py::test_revoked_key_fails_closed`); current evidence CHANGED/MISSING/REFUTED/NEW at verification time (`tests/test_core.py::test_stale_and_refuted_semantics`, `tests/test_core.py::test_new_current_evidence_requires_review`, `tests/test_adversarial.py::test_partial_current_state_loss_blocks`). | 31 rows cite private test files that do not exist here (`test_reference_action_gate.py`, `test_action_gate_freshness.py`, `test_cross_layer_adversarial.py`, `test_opa_composition.py`, `test_opa_required.py`, `test_security_recovery_binding.py`, `test_mcp_v0.py`). **The "forged RecoveryPlan" row does not hold for Core** (Observation O1). This repo's enforced equivalent is `docs/THREAT_COVERAGE.md`. | Yes. It names a private tested commit SHA and a private self-hosted CI run ID. | — (do not port; any missing Core row goes into `docs/THREAT_COVERAGE.md` through `THREAT_MODEL.md`, with a Core test) |
| 7 | `INVARIANTS.md` | 9 of its 11 invariants map to the test-enforced Core list in `docs/SECURITY_INVARIANT_COVERAGE.md`: INV-02 binding → Core 1 and 6; INV-03 missing/refuted → Core 4; INV-04 changed/stale/new/policy drift → Core 2 and 4; INV-05 `CHANGED` ≠ `REFUTED` → Core 3 (`tests/test_adversarial.py::test_refutation_is_explicit_not_inferred_from_hash_change`); INV-06 invalidation selectivity → Core 5; INV-07 reuse needs exact binding → Core 6 (`tests/test_graph_recovery.py::test_mismatched_allow_result_cannot_make_graph_checkpoint_reusable`); INV-08 stored ALLOW not trusted → Core 9; INV-09 replay conflict → Core 8; INV-10 signer → Core 11. Its hardening finding on same-ID substitution corresponds to register row F1 (fixed). | INV-01 and INV-11 are about the capability topology: not applicable. Of the 4 private hardening findings, 2 are about the Enforcement Service (not applicable) and **1 does not hold for Core**: the forged-`RecoveryPlan` finding (Observation O1). Its PASS column refers to a private head and CI run, not to this repo. | Yes. Private commit SHAs, private self-hosted CI run and job IDs, private failure counts. | — (do not port; `docs/SECURITY_INVARIANT_COVERAGE.md` is the enforced Core equivalent) |

Provisional result of part 1: 2 of 7 files are candidates for a rewritten, Core-scoped port
(`TCB.md`, `KEY_TRUST_MODEL.md`); 1 contributes non-claims to merge into
`docs/SECURITY_REVIEW_SCOPE.md` (`SCOPE.md`); 4 should not be ported. The final list comes at the
end of part 2.

## Observation O1: caller-supplied `RecoveryPlan` is trusted by the Core gate

The labs packet states that a caller-built recovery plan cannot authorize reuse. In this
repository it can. `action_after_recovery` (`src/evidencebound/recovery.py:133`) returns `ALLOW`
when the target ID is in `plan.reusable`, and nothing re-derives the plan from a graph. Run this
session:

```text
.venv/Scripts/python -c "from evidencebound.recovery import RecoveryPlan, action_after_recovery; p = RecoveryPlan(invalidated=(), recompute=(), reusable=('x',), requires_verification=(), blocked=(), reasons={}, reverification_requirements={}); print(action_after_recovery('x', p, reverified={}, checkpoints={}))"
→ ActionDecision.ALLOW
```

SPEC §7 and `docs/INTEGRATION.md` do not say whether the plan argument is trusted. Semantics stay
unchanged. T13 pinned it: register row **O1** in `docs/findings/README.md` (options O1-A document
the plan as caller-trusted input, O1-B check the plan against a graph in the gate), pinned by the
`test_pinned_o1_*` tests in `tests/test_recovery_gate_findings.py`. Those tests also show that an
empty or shortened `reverification_requirements` entry drops prerequisites, and that the gate
does not read `blocked`. Until the owner decides, no ported document may claim that a forged
plan is rejected.

## Evidence

- Every node ID cited above is collected (21 distinct IDs; a `::name` shorthand in row 5 means
  `tests/test_signing.py::name`):
  `.venv/Scripts/python -m pytest -q --collect-only -o addopts= -p no:cacheprovider <the 21 IDs>`
  → `24 tests collected` (one ID is parametrized 4 ways).
- `.venv/Scripts/python tools/validate_public_ip_boundary.py` → PASS (T5 entry).
