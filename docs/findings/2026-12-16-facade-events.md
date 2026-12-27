---
node_type: report
title: "Finding 2026-12-16: facade state and the event sink"
description: "Facade and event sink findings G1-G3: a raising sink fails a call after its state change is committed; verify with a foreign same-ID checkpoint replaces the stored result (fail-closed); invalidate with an unknown ID emits an event before raising."
service: _core
status: active
updated: 2026-12-16
generated: { by: claude-code/fable-5-2, at: 2026-12-27T12:00:00Z }
finding_status: open
links:
  documents: [../../src/evidencebound/api.py, ../../src/evidencebound/events.py, ../../src/evidencebound/adapters/plain.py, ../../tests/test_facade_events.py]
---
# Finding 2026-12-16: facade state and the event sink

- Status: **G1–G3 open, awaiting owner decision** (control issue #80, night task T19)
- Scope: `src/evidencebound/api.py` (`EvidenceBound.checkpoint`, `verify`, `invalidate`),
  `src/evidencebound/events.py`, `src/evidencebound/adapters/plain.py` (`run_guarded`)
- Pinned by: `tests/test_facade_events.py`
- Trust semantics: unchanged. ARCHITECTURE §9 describes the sink only as "provider-neutral
  structured event sink"; SPEC does not define sink failure, so no change was made without an
  `OWNER:` decision.

## What holds

- Event sequences are exact. ALLOW: `checkpoint_created`, `verification_completed`. BLOCK and
  REVIEW_REQUIRED add `action_blocked` (with the decision). A prior receipt that does not match
  adds `integrity_failed` before `action_blocked`. `invalidate` emits `invalidation_started`,
  `blast_radius_computed`, `recovery_planned`, and the payloads equal the returned plan.
  `run_guarded` emits the same sequence as `checkpoint` + `verify`.
- A sink that clears or poisons `Event.attributes` and its lists changes no result, plan,
  graph node or later event: every emit builds fresh dicts and lists.
- A sink that raises inside `invalidate`, at any of its three emit points, leaves no state
  behind. A retry returns the same plan.
- **The T19 hypothesis does not fail open.** `verify` with a foreign `Checkpoint` that reuses a
  registered ID does replace the stored result (G2). But `plan_recovery` re-checks every stored
  result against the checkpoint in the graph (`verify_verification_receipt`). A forged ALLOW, a
  foreign ALLOW for a checkpoint whose own result is BLOCK, and a hand-edited stored result are
  all reported as `verification_binding_invalid` and never become `reusable`. A foreign
  checkpoint with an unregistered ID is stored but ignored by plans.

## G1 (proposed: low): a sink error after the state change surfaces as a failed call

The facade changes its state first and emits afterwards, and it does not catch sink errors.
So a raising sink turns a successful step into an exception:

- On `checkpoint_created`, the checkpoint is already registered. The caller gets no
  `Checkpoint` object, and the same call (same derived ID) is now refused with
  `ValueError("duplicate checkpoint id")`. The orphan has no verification, so it is never
  reusable (`verification_missing`); it can be reached with `graph().get(id)`.
- On `verification_completed` (or `integrity_failed` / `action_blocked`), the result is
  already stored. A stored ALLOW is used for reuse by a later `invalidate`, although the caller
  saw an exception. A sink error on `verification_completed` or `integrity_failed` also means
  `action_blocked` is never emitted, so an observer that counts blocks misses one.
- `run_guarded` has already run the worker. A retry runs the worker again and then fails on
  the duplicate ID.

Nothing here makes an unverified checkpoint reusable; the stored ALLOW is the genuine result.

Reproduction: `test_sink_raising_on_checkpoint_created_leaves_checkpoint_registered`,
`test_finding_g1_allow_stored_although_verify_raised`,
`test_finding_g1_run_guarded_worker_ran_and_retry_is_refused`,
`test_sink_raising_in_verify_of_block_keeps_stored_block[*]`,
`test_sink_raising_on_integrity_failed_suppresses_action_blocked`.

Options:
- **G1-A**: document that sinks must not raise and that state is committed before emitting.
- **G1-B**: catch sink exceptions in the facade (log or count them) so a sink failure never
  fails a step. Events can then be lost silently.
- **G1-C**: emit before committing (or roll back on a sink error), so a failed call leaves
  no state. A sink then becomes able to veto a step.

## G2 (proposed: low): a foreign same-ID checkpoint replaces the stored result

`verify` verifies whatever `Checkpoint` it is given and stores the result under
`checkpoint.checkpoint_id`. It does not check that this is the registered checkpoint. A
foreign checkpoint with a registered ID (different output or evidence) therefore:

- returns `ALLOW` to its caller and emits `verification_completed` with `action: ALLOW` under
  the registered ID, although the registered checkpoint was not verified;
- replaces the registered checkpoint's honest result, so a checkpoint that was reusable
  becomes `requires_verification` (`verification_binding_invalid`) until it is verified
  again. This is a fail-closed downgrade, not a fail-open.

Reproduction: `test_finding_g2_foreign_same_id_allow_replaces_stored_result_but_never_binds`,
`test_foreign_same_id_checkpoint_cannot_make_a_blocked_checkpoint_reusable`.

Options:
- **G2-A**: `verify` rejects (`ValueError`) a checkpoint whose ID is registered to a
  different checkpoint.
- **G2-B**: `verify` still returns the result but stores it only when the checkpoint is the
  registered one.
- **G2-C**: keep and document (plans re-check bindings, so this cannot fail open).

## G3 (proposed: informational): `invalidate` with an unknown ID emits a dangling start event

`invalidate` emits `invalidation_started` before it builds the blast radius, so an unknown ID
produces that event and then raises `GraphError` (a `ValueError`) with no completion event.

Reproduction: `test_finding_g3_unknown_invalidation_id_raises_after_started_event`.

Options:
- **G3-A**: check the ID before emitting anything.
- **G3-B**: keep and document (observers must pair start events with a plan or an error).

## Not covered

- Concurrent use of one facade from several threads (`_checkpoints`/`_verification` are plain
  dicts).
- A sink that re-enters the facade from `emit`.
