# Finding 2026-12-16: ADK adapter failure paths and stale callback state

- Status: **A1 partly fixed; A1 early-stop case and A2–A4 open, awaiting owner decision**
  (control issue #80, night task T14). Owner decision A1-A (#82) was applied on night
  2026-12-17 in commit 9c6aa83: `after_agent` removes the state key before it calls any
  factory, so a failed later turn leaves the gate closed. A later turn that is early-stopped
  never runs the callback, so an earlier `ALLOW` still stays in session state; closing that
  needs A1-B (turn binding) or a documented caller-side clear. The night 2026-12-17 T8
  re-check pinned a second residual: the A1-A clearing only works when the state really
  deletes the key. A `Mapping` state with no `__delitem__` (the `AttributeError` is ignored)
  or a no-op one keeps the earlier `ALLOW` after a failed turn, and a `__delitem__` that
  raises another error class aborts the turn before any factory runs, also keeping it
  (`tests/test_adapter_faults.py::test_pinned_a1_*`). Whether ADK's own session state type
  supports deletion was not checked here (ADK is not installed locally).
- Scope: `src/evidencebound/adapters/google_adk.py` (`AdkCallbackAdapter.after_agent`,
  `adk_consequential_action_allowed`)
- Pinned by: `tests/test_adapter_faults.py`
- Trust semantics: unchanged. SPEC says nothing about callback state that outlives a turn, so
  no adapter change was made without an `OWNER:` decision.

## What holds

- After every successful `after_agent` call, `state[state_key] == last_verification.to_dict()`
  and the gate opens iff the action is `ALLOW`. Hypothesis checks this over sequences of up to
  8 ALLOW / BLOCK (no provenance) / BLOCK (refuted) turns, and unrelated state keys are kept.
- A later BLOCK turn closes a gate opened by an earlier ALLOW turn.
- Every failure path lets the exception propagate with its own class (no swallowing). It
  leaves the state and `last_verification` untouched. With no prior result, or a prior BLOCK,
  the gate stays closed. The failure paths are: `evidence_factory` raises, `output_factory`
  raises, `checkpoint` raises, `verify` raises, a float output (`ValueError` from EBCJ-1), and
  non-record evidence (`AttributeError`).
- A state with `__setitem__` that is not a `collections.abc.Mapping` is written to, but the gate
  still fails closed on it. A missing `state` attribute or `state=None` is skipped without error.
- A custom `state_key` is honoured, and the default key is not written.

## A1 (proposed: medium): a stale `ALLOW` from an earlier turn keeps the gate open

The adapter writes the state key only at the end of a successful call, and the gate checks only
`action == "ALLOW"`. ADK session state persists across invocations. So if turn 1 writes ALLOW
and turn 2 then fails before the write, the gate still answers ALLOW, and that ALLOW is for
turn 1's checkpoint. Turn 2 can fail through any of the six failure paths above, or it can be
early-stopped so that the callback never runs. The compat lane tests early stop only on a
fresh session (`compat/google_adk_v2_7.py::early_stopped_lifecycle_is_blocked`), so it does
not cover this case.

Reproduction: `test_finding_a1_stale_allow_survives_a_failed_later_turn[*]` (6 paths) and
`test_finding_a1_early_stopped_later_turn_leaves_earlier_allow_in_session_state`. Since A1-A
the first test asserts the fixed behaviour and is named
`test_a1a_failed_later_turn_closes_the_gate_an_earlier_allow_opened` (renamed night
2026-12-17, T10); the early-stop test still pins the open case.

Options:
- **A1-A**: at the start of `after_agent`, remove (or set to a non-ALLOW marker) `state[state_key]`
  before calling any factory. A turn that fails or never completes then leaves the gate
  closed. This is a small adapter change. It is visible to callers who read the key mid-turn.
- **A1-B**: bind the gate to the turn. Add an optional `expected_checkpoint_id` (or invocation
  id) argument to `adk_consequential_action_allowed`, and store the invocation id beside the
  result. This needs an API addition and a doc change.
- **A1-C**: keep the behaviour and document in INTEGRATION.md that the gate answers for the
  most recent *completed* callback in the session, not for the current turn.

## A2 (proposed: low): a rejected write leaves `last_verification` and the state disagreeing

`last_verification` is assigned before the state write. If the state rejects the write
(`MappingProxyType`, tuple, str, int, frozenset → `TypeError`), the exception propagates, but
`last_verification` already holds the new result. With a read-only state that already holds
an ALLOW, the new result can be BLOCK while the gate still answers ALLOW.

Reproduction: `test_finding_a2_rejected_write_raises_after_last_verification_is_updated[*]`,
`test_finding_a2_read_only_state_with_prior_allow_disagrees_with_last_verification`.

Options: **A2-A** write the state first, then assign `last_verification`. **A2-B** assign both
only after a successful write and re-raise. **A2-C** keep the behaviour and document it.

## A3 (proposed: informational): an identical repeated turn raises `ValueError`

The checkpoint id is derived from agent, evidence, output and policy. Repeating a turn with
identical inputs on the same adapter raises `ValueError("duplicate checkpoint id ...")`, and the
previous result stays in the state. The previous result is for identical inputs, so it is the
same decision, given A4. With time-based staleness (see A4) that would no longer hold.

Reproduction: `test_finding_a3_identical_repeat_raises_and_keeps_previous_result[*]`.

Options: **A3-A** pass an `operation_id` or invocation id into `checkpoint()` so repeated turns
get distinct ids. **A3-B** keep the behaviour and document it.

## A4 (proposed: informational): the adapter never supplies `now`

SPEC says staleness evaluation never reads wall-clock time, and a caller that needs it must
supply a timezone-aware `now`. `after_agent` calls `verify(checkpoint)` without `now`, and the
adapter has no parameter for it. So evidence past `valid_until` is verified as ALLOW through
the adapter. This is SPEC-consistent, but an ADK integrator cannot ask for time-based
staleness without wrapping the adapter.

Reproduction: `test_finding_a4_expired_valid_until_is_allowed_through_the_adapter`.

Options: **A4-A** add an optional `clock: Callable[[], datetime]` field to the adapter and pass
`now=clock()` when it is set. **A4-B** keep the behaviour and document it in INTEGRATION.md.

Reply on #80 with `OWNER: A1-<A|B|C>, A2-<A|B|C>, A3-<A|B>, A4-<A|B>`.

## Not covered

- A real ADK `State` object (no ADK in the default test environment). The compat lane reads
  the gate from `session.state`, which is a plain dict there.
- Concurrent invocations sharing one adapter or one session state.
- A scratch mutant run was not performed: the command to set it up outside the repo was denied
  in this session.
