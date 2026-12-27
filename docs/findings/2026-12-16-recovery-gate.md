---
node_type: report
title: "Finding 2026-12-16: recovery gate trusts unbound results and non-transitive reuse"
description: "Recovery gate findings F1-F3: F1 (no receipt-binding check on re-verification results) and F2 (a reusable checkpoint depending on a non-reusable ancestor) are fixed; F3 (ALLOW results from before the invalidation are accepted when they come with the old checkpoints) is accepted and documented."
service: _core
status: active
updated: 2026-12-25
generated: { by: claude-code/fable-5-2, at: 2026-12-27T12:00:00Z }
finding_status: closed
links:
  documents: [../../src/evidencebound/recovery.py, ../../tests/test_recovery_gate_findings.py]
---
# Finding 2026-12-16: recovery gate trusts unbound results and non-transitive reuse

- Status: F1 **fixed** (owner decision F1-C, night 2026-12-17, commit e92ba6c); F2 **fixed** (owner decision F2-B, night 2026-12-17, T4); F3 **accepted** (owner decision F3-A, 2026-12-25). Recorded in control issue #80, night task T4
- Scope: `src/evidencebound/recovery.py` (`plan_recovery`, `action_after_recovery`), SPEC §7
- Pinned by: `tests/test_recovery_gate_findings.py`
- Trust semantics: changed for F1 (F1-C) and F2 (F2-B), see below. The Behaviour and Reproduction sections describe the behaviour before each fix.

Both observations are consistent with the current SPEC §7 text and with the independent
reference model in `tests/model/recovery_model.py` (T3). They are therefore not
implementation bugs against the SPEC. They are questions about whether the SPEC wording
gives the guarantee that the `action_after_recovery` docstring ("Allow only trusted
reusable state or successfully re-verified prerequisites") suggests.

## F1 — `action_after_recovery` does not check receipt binding of re-verification results

**Owner decision F1-C (#82), code change night 2026-12-17 (T2).** `action_after_recovery` now
takes a mandatory keyword `checkpoints: Mapping[str, Checkpoint]` (the rebuilt checkpoints) and
blocks unless every required result passes `verify_verification_receipt(result,
checkpoints[id])`. The rows marked **`ALLOW`** below now give `BLOCK`. F1 is **fixed**
(commit e92ba6c): the breaking change and migration note are in `CHANGELOG.md` `Unreleased`,
SPEC §7 and `docs/INTEGRATION.md` describe the binding check, and invariant 7 in
`docs/SECURITY_INVARIANT_COVERAGE.md` is `covered` (night 2026-12-17, T3). Not decided: whether
the gate should also require `integrity is VERIFIED`.

**Proposed severity:** medium (owner to confirm).

### Behaviour

For a non-reusable checkpoint, the gate returns `ALLOW` when, for every ID in
`plan.reverification_requirements[checkpoint_id]`, `reverified[id]` exists, has
`checkpoint_id == id` and has `action is ALLOW`. Nothing else about the result is checked.
The function does not receive any checkpoint, so it cannot check the result's receipt.

By contrast, `plan_recovery` only treats a supplied result as `ALLOW` for reuse after
`verify_verification_receipt(result, graph.get(id))` succeeds (SPEC §7, `reusable` bullet).
The two halves of recovery therefore apply different standards.

### Reproduction

Graph `source → analysis → decision`, all verified, `decision` consequential, `analysis`
invalidated. The plan is `recompute = (analysis, decision)`, `blocked = (decision,)`,
`reverification_requirements["decision"] = (analysis, decision)`. Then:

| `reverified` supplied | Receipt binds a checkpoint in the plan's graph? | Gate result |
|---|---|---|
| `{}` | — | `BLOCK` |
| honest `BLOCK` results, or an `ALLOW` with a wrong ID | — | `BLOCK` |
| `ALLOW` results from checkpoints with the same IDs but unrelated payloads | no | **`ALLOW`** |
| honest `BLOCK` results with `action` rewritten to `ALLOW` via `dataclasses.replace` (the result no longer matches its own receipt) | no | **`ALLOW`** |
| honest `ALLOW` results for the correctly rebuilt checkpoints | no (they bind the *new* payloads) | `ALLOW` |

Tests (before F1-C, these pinned the rows above; since night 2026-12-17 they are regression
tests for the F1-C gate): `test_f1_unbound_same_id_allow_result_keeps_gate_blocked`,
`test_f1_hand_built_allow_result_keeps_gate_blocked`, `test_f1_control_*`,
`test_f1_rebuilt_checkpoint_results_open_gate_only_with_the_rebuilt_checkpoints`.

### Impact

The gate is only as strong as the caller's handling of `reverified`. A caller that mixes up
results (for example, a stale result for a previous version of the same step, or a result
loaded from a less trusted channel) gets `ALLOW` without any error. A `VerificationResult`
is a plain dataclass, so the `action` field alone is not evidence that verification passed.

The last row matters for any fix: after a step is recomputed under the same ID, its honest
re-verification result binds the **rebuilt** checkpoint, not the checkpoint the plan was
computed from. A binding check against the planning graph would reject the legitimate path.

### Remediation options

- **F1-A. Keep and document.** State in SPEC §7, the docstring and `docs/INTEGRATION.md`
  that the caller must check `verify_verification_receipt(result, rebuilt_checkpoint)`
  before passing results to the gate. No code change.
- **F1-B. Optional binding check (backward compatible).** Add a keyword argument such as
  `checkpoints: Mapping[str, Checkpoint] | None = None` holding the rebuilt checkpoints.
  When it is supplied, every required result must also pass
  `verify_verification_receipt(result, checkpoints[id])`, and a missing checkpoint is
  `BLOCK`. Default behaviour is unchanged. The external consumer and the T3 model would
  add the bound variant.
- **F1-C. Mandatory binding check (breaking).** Same as F1-B but required. Needs a SPEC §7
  change, a CHANGELOG entry and a version decision; out of scope for the night run.

For F1-B and F1-C the owner should also decide whether the gate should require
`integrity is VERIFIED` in addition to `action is ALLOW`.

## F3 — replayed pre-invalidation results open the gate

**Status: accepted** (owner decision F3-A, 2026-12-25: keep and document). Found 2026-12-25 while
reviewing the F1-C change. **Proposed severity:** medium.

### Behaviour

F1-C checks that each result is bound to the checkpoint supplied with it. It does not check that
the result was produced after the invalidation. If a caller passes the `ALLOW` results it held
before the invalidation, together with the old checkpoints, the gate returns `ALLOW` although
nothing was recomputed or re-verified. This holds for every `InvalidationReason`. The gate accepted
such results before F1-C too, so this is not a regression.

The gate cannot detect this from its arguments. Results carry no time or invalidation ID, and
honestly re-verifying an unchanged checkpoint gives a result equal to the old one.

Tests: `test_pinned_f3_replayed_pre_invalidation_results_open_the_gate`,
`test_f3_honest_reverification_of_an_unchanged_checkpoint_equals_the_old_result`.

### Remediation options

- **F3-A. Keep and document.** The caller must pass only results produced after the invalidation,
  verified against current evidence and policy. SPEC §7 and `docs/INTEGRATION.md` say so.
- **F3-B. Reject known results.** The plan records the results it was computed from, and the gate
  blocks an invalidated checkpoint whose result is unchanged. This also blocks an honest
  re-verification that changed nothing, and it adds a field to `RecoveryPlan`.

## F2 — a reusable checkpoint can depend on a non-reusable ancestor

**Owner decision F2-B (#82), night 2026-12-17 (T4).** Reuse is now transitive: `plan_recovery`
marks a checkpoint `reusable` only if it and every ancestor are reusable. Otherwise it is in
`requires_verification` with reason `ancestor_not_reusable:<sorted IDs>` (a checkpoint whose own
result already fails keeps its own reason), gets path requirements, and is `blocked` when
consequential. The planner and the reference model in `tests/model/recovery_model.py` changed in
the same commit. The `test_f2_pinned_*` tests became regression tests
(`test_f2_descendant_of_non_reusable_ancestor_is_not_reusable`,
`test_f2_reuse_is_transitive_over_a_longer_path`,
`test_f2_also_holds_next_to_an_unrelated_invalidation`, `test_f2_own_reason_wins_over_ancestor_reason`).
The rows below describe the behaviour before the fix; for each of them the plan is now
`requires_verification = (source, report)`, `reusable = ()`, `blocked = (report,)`, and the gate
for `report` is `BLOCK` until both are re-verified. Recorded in `CHANGELOG.md` `Unreleased`;
SPEC §7 and invariant 6 in `docs/SECURITY_INVARIANT_COVERAGE.md` are updated.

**Proposed severity:** medium (owner to confirm).

### Behaviour

`reusable` is decided per checkpoint: unaffected by the blast radius and backed by its own
bound `ALLOW` result. Ancestors are not consulted. So a descendant can be `reusable` (gate
`ALLOW`, never in `blocked`, no `reverification_requirements` entry) while an ancestor on
its path is in `requires_verification` — including when the ancestor's own verification
result is `BLOCK` (for example, its evidence is missing or refuted).

### Reproduction

Graph `source → report`, `report` consequential, `report` verified `ALLOW` and bound, no
invalidations. For each `source` state the plan is
`requires_verification = (source,)`, `reusable = (report,)`, `blocked = ()` and the gate
for `report` is `ALLOW`:

| `source` verification | `plan.reasons["source"]` |
|---|---|
| absent | `verification_missing` |
| honest `BLOCK` (`current_evidence={}`) | `verification_block` |
| `REVIEW_REQUIRED` (policy mismatch) | `verification_review_required` |
| `ALLOW` bound to a different payload | `verification_binding_invalid` |

The same holds when an unrelated branch is invalidated in the same plan. Once the
descendant itself is affected, path requirements do include the non-reusable ancestor
(control test). Tests: `test_f2_pinned_*`, `test_f2_control_*`.

### Impact

A consequential action can proceed on top of a prerequisite whose current applicability
is `BLOCK`. Each checkpoint's verification only assesses that checkpoint's own evidence,
so the descendant's `ALLOW` says nothing about the ancestor. SPEC §7 permits this
("`reusable` contains only unaffected checkpoints with a supplied `ALLOW` verification
result ..."). Path requirements (SPEC §7) only exist for non-reusable checkpoints, so a
reusable descendant never inherits its ancestors' unresolved state.

### Remediation options

- **F2-A. Keep and document.** State that `reusable` is a local property and that callers
  needing transitive trust must check ancestors themselves. No code change.
- **F2-B. Transitive reuse (plan change).** A checkpoint is `reusable` only if it and every
  ancestor are reusable; otherwise it goes to `requires_verification` with a reason such as
  `ancestor_not_reusable:<ids>`, and gets path requirements like any other non-reusable
  node. Changes `RecoveryPlan` output for existing callers; needs a SPEC §7 change and a
  version decision.
- **F2-C. Gate-only change.** Keep the `reusable` set as is, but put a consequential
  checkpoint in `blocked` (and give it path requirements) when any ancestor is non-reusable.
  Smaller blast radius than F2-B, but `reusable` and `blocked` would then overlap, which the
  owner may find confusing.

## What changes if the owner picks an option

Any option other than "keep and document" must, in one change: update the SPEC §7 text,
update `tests/model/recovery_model.py` and `tests/test_recovery_model.py`, flip the
`PINNED` tests in `tests/test_recovery_gate_findings.py` to assert the new behaviour,
update `integrations/external_consumer/` if its scenario is affected, and add a CHANGELOG
entry. No such change has been made.

## Evidence

Recorded in `NIGHT_PLAN.md` (T4) and on #80. Command:
`.venv/Scripts/python -m pytest tests/test_recovery_gate_findings.py`.
