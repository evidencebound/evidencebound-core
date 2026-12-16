# Findings: owner decision register

This register lists every behaviour that the 2026-12-16 night run (control issue #80) pinned
with tests and left **unchanged**, pending an owner decision. V0 is the exception: it was fixed
to match SPEC §4, and the owner may still ask for a revert.

- Severities are **proposed**. The owner confirms or changes them.
- "Pinned by" lists pytest node IDs that assert the *current* behaviour. If an option is chosen,
  those tests flip in the same change. A test without a `[...]` suffix covers all its
  parametrized cases.
- To decide, comment on #80 with the reply syntax, for example `OWNER: F1-B, F2-A, W1-A`.
  Several decisions can go in one comment.
- `tests/test_findings_register.py` enforces this table. Every node ID must be collected and must
  not be skip- or xfail-marked. Every finding heading in `docs/findings/*.md` must have a row.
  Each row's options must match its reply syntax and, where the finding doc names options, the
  doc's options too.

## Register

| ID | Item | Source | Severity | Status | Options | Reply | Pinned by |
|---|---|---|---|---|---|---|---|
| F1 | `action_after_recovery` does not check the receipt binding of re-verification results | `docs/findings/2026-12-16-recovery-gate.md` | medium | open | **F1-A** keep and document; **F1-B** optional `checkpoints=` binding check; **F1-C** mandatory binding check (breaking) | `OWNER: F1-<A\|B\|C>` | `tests/test_recovery_gate_findings.py::test_f1_pinned_unbound_same_id_allow_result_opens_gate`<br>`tests/test_recovery_gate_findings.py::test_f1_pinned_hand_built_allow_result_opens_gate`<br>`tests/test_recovery_gate_findings.py::test_f1_context_rebuilt_checkpoint_results_do_not_bind_the_planned_graph` |
| F2 | A reusable checkpoint can depend on a non-reusable ancestor | `docs/findings/2026-12-16-recovery-gate.md` | medium | open | **F2-A** keep and document; **F2-B** transitive reuse (plan change); **F2-C** gate-only block | `OWNER: F2-<A\|B\|C>` | `tests/test_recovery_gate_findings.py::test_f2_pinned_reusable_descendant_of_non_reusable_ancestor`<br>`tests/test_recovery_gate_findings.py::test_f2_pinned_also_holds_next_to_an_unrelated_invalidation` |
| S1 | Non-canonical base64url signature strings verify (17 extra strings per receipt) | `docs/findings/2026-12-16-signature-encoding.md` | low | open | **S1-A** reject non-canonical encodings; **S1-B** document that identity is the decoded bytes; **S1-C** no change | `OWNER: S1-<A\|B\|C>` | `tests/test_signing_properties.py::test_pinned_non_canonical_signature_encodings_are_accepted` |
| S2 | Without a result, `verification_digest` is only format-checked | `docs/findings/2026-12-16-signature-encoding.md` | info | open | **S2-A** document in INTEGRATION.md; **S2-B** add a `require_result=True` mode | `OWNER: S2-<A\|B>` | `tests/test_signing_properties.py::test_pinned_verification_digest_is_unbound_without_a_result` |
| V0 | No evidence did not BLOCK under `require_provenance=False` (**fixed**) | `docs/findings/2026-12-16-verification-input-types.md` | medium | fixed | **V0-keep** keep the fix; **V0-revert** revert it | `OWNER: V0-<keep\|revert>` | `tests/test_verification_fuzz.py::test_empty_evidence_blocks_whatever_the_provenance_policy` |
| V1 | `verify_receipt` accepts a list/tuple digest; None/int/bytes raise `TypeError` | `docs/findings/2026-12-16-verification-input-types.md` | low | open | **V1-A** require `str` fields, return `False` otherwise; **V1-B** document as caller-typed; **V1-C** no change | `OWNER: V1-<A\|B\|C>` | `tests/test_verification_fuzz.py::test_pinned_sequence_of_hex_chars_passes_verify_receipt`<br>`tests/test_verification_fuzz.py::test_pinned_unsized_or_bytes_digest_raises_type_error` |
| V2 | Non-`str` `valid_until` raises outside `ValueError`; a naive/garbled one raises even without `now` | `docs/findings/2026-12-16-verification-input-types.md` | low | open | **V2-A** raise `ValueError` for non-`str`; **V2-B** parse only when `now` is given; **V2-C** no change | `OWNER: V2-<A\|B\|C>` | `tests/test_verification_fuzz.py::test_pinned_non_str_valid_until_raises_outside_value_error`<br>`tests/test_verification_fuzz.py::test_pinned_naive_or_garbled_valid_until_raises_value_error_even_without_now` |
| V3 | Wrong-typed but canonicalizable fields are accepted (type-bound by the digest) | `docs/findings/2026-12-16-verification-input-types.md` | info | open | **V3-A** add runtime type checks; **V3-B** no change (mypy strict rejects them) | `OWNER: V3-<A\|B>` | `tests/test_verification_fuzz.py::test_pinned_wrong_typed_canonicalizable_fields_are_accepted_and_type_bound` |
| V4 | Structurally wrong arguments raise `AttributeError`/`TypeError` | `docs/findings/2026-12-16-verification-input-types.md` | info | open | **V4-A** wrap in a documented `ValueError`; **V4-B** no change | `OWNER: V4-<A\|B>` | `tests/test_verification_fuzz.py::test_pinned_structural_misuse_raises_and_never_returns` |
| A1 | A stale `ALLOW` from an earlier ADK turn keeps the gate open after a failed later turn | `docs/findings/2026-12-16-adk-adapter-state.md` | medium | open | **A1-A** clear the key at the start of `after_agent`; **A1-B** bind the gate to the turn; **A1-C** keep and document | `OWNER: A1-<A\|B\|C>` | `tests/test_adapter_faults.py::test_finding_a1_stale_allow_survives_a_failed_later_turn`<br>`tests/test_adapter_faults.py::test_finding_a1_early_stopped_later_turn_leaves_earlier_allow_in_session_state` |
| A2 | A rejected state write leaves `last_verification` and the state disagreeing | `docs/findings/2026-12-16-adk-adapter-state.md` | low | open | **A2-A** write state first; **A2-B** assign both only after a successful write; **A2-C** keep and document | `OWNER: A2-<A\|B\|C>` | `tests/test_adapter_faults.py::test_finding_a2_rejected_write_raises_after_last_verification_is_updated`<br>`tests/test_adapter_faults.py::test_finding_a2_read_only_state_with_prior_allow_disagrees_with_last_verification` |
| A3 | An identical repeated ADK turn raises `ValueError` (duplicate checkpoint id) | `docs/findings/2026-12-16-adk-adapter-state.md` | info | open | **A3-A** pass an invocation id into `checkpoint()`; **A3-B** keep and document | `OWNER: A3-<A\|B>` | `tests/test_adapter_faults.py::test_finding_a3_identical_repeat_raises_and_keeps_previous_result` |
| A4 | The ADK adapter never supplies `now`, so expired evidence can `ALLOW` | `docs/findings/2026-12-16-adk-adapter-state.md` | info | open | **A4-A** optional `clock` field; **A4-B** keep and document | `OWNER: A4-<A\|B>` | `tests/test_adapter_faults.py::test_finding_a4_expired_valid_until_is_allowed_through_the_adapter` |
| P1 | A verifier returning a non-`SignatureCheck` raises instead of `PROVIDER_ERROR` | `docs/findings/2026-12-16-signature-providers.md` | low | open | **P1-A** return `PROVIDER_ERROR`; **P1-B** document; **P1-C** no change | `OWNER: P1-<A\|B\|C>` | `tests/test_signing_providers.py::test_pinned_p1_non_check_return_raises_instead_of_provider_error`<br>`tests/test_signing_providers.py::test_pinned_p1_duck_typed_check_is_accepted` |
| P2 | The key-state check is a deny-list, so unrecognised key states verify as ACTIVE | `docs/findings/2026-12-16-signature-providers.md` | low | open | **P2-A** allow-list ACTIVE/RETIRED; **P2-B** document; **P2-C** no change | `OWNER: P2-<A\|B\|C>` | `tests/test_signing_providers.py::test_pinned_p2_unrecognised_key_state_verifies_as_active`<br>`tests/test_signing_providers.py::test_pinned_p2_unhashable_key_state_raises`<br>`tests/test_signing_providers.py::test_string_deny_listed_key_state_fails_closed` |
| P3 | A non-enum status with an empty reason raises | `docs/findings/2026-12-16-signature-providers.md` | info | open | **P3-A** enum check (with P1-A); **P3-B** no change | `OWNER: P3-<A\|B>` | `tests/test_signing_providers.py::test_pinned_p3_non_enum_status_without_reason_raises`<br>`tests/test_signing_providers.py::test_pinned_p3_unhashable_status_raises` |
| G1 | A raising event sink fails a facade call after its state change was committed | `docs/findings/2026-12-16-facade-events.md` | low | open | **G1-A** document that sinks must not raise; **G1-B** catch sink errors in the facade; **G1-C** emit before committing or roll back | `OWNER: G1-<A\|B\|C>` | `tests/test_facade_events.py::test_sink_raising_on_checkpoint_created_leaves_checkpoint_registered`<br>`tests/test_facade_events.py::test_finding_g1_allow_stored_although_verify_raised`<br>`tests/test_facade_events.py::test_finding_g1_run_guarded_worker_ran_and_retry_is_refused`<br>`tests/test_facade_events.py::test_sink_raising_in_verify_of_block_keeps_stored_block` |
| G2 | `verify` with a foreign same-ID checkpoint replaces the stored result (fail-closed downgrade) | `docs/findings/2026-12-16-facade-events.md` | low | open | **G2-A** reject a foreign same-ID checkpoint; **G2-B** store only the registered checkpoint's result; **G2-C** keep and document | `OWNER: G2-<A\|B\|C>` | `tests/test_facade_events.py::test_finding_g2_foreign_same_id_allow_replaces_stored_result_but_never_binds`<br>`tests/test_facade_events.py::test_foreign_same_id_checkpoint_cannot_make_a_blocked_checkpoint_reusable` |
| G3 | `invalidate` with an unknown ID emits `invalidation_started`, then raises `GraphError` | `docs/findings/2026-12-16-facade-events.md` | info | open | **G3-A** check the ID before emitting; **G3-B** keep and document | `OWNER: G3-<A\|B>` | `tests/test_facade_events.py::test_finding_g3_unknown_invalidation_id_raises_after_started_event` |
| K1 | A concurrent first open of a fresh SQLite file fails for the losers, some with a misleading `UnsupportedPersistenceSchema` | `docs/findings/2026-12-16-sqlite-concurrency.md` | low | open | **K1-A** create the schema in one transaction; **K1-B** keep and document; **K1-C** raise a distinct retryable error | `OWNER: K1-<A\|B\|C>` | `tests/test_persistence_concurrency.py::test_k1_open_during_schema_creation_window_is_refused`<br>`tests/test_persistence_concurrency.py::test_k1_concurrent_first_open_fails_closed_and_leaves_a_usable_file` |
| K2 | Lock contention past the stdlib 5 s default surfaces as a raw `sqlite3.OperationalError`, not a `PersistenceError` | `docs/findings/2026-12-16-sqlite-concurrency.md` | info | open | **K2-A** wrap in a `PersistenceError` subclass; **K2-B** add a `timeout` parameter; **K2-C** keep and document | `OWNER: K2-<A\|B\|C>` | `tests/test_persistence_concurrency.py::test_k2_store_sets_no_busy_timeout_of_its_own`<br>`tests/test_persistence_concurrency.py::test_k2_lock_contention_raises_raw_operational_error_after_default_timeout`<br>`tests/test_persistence_concurrency.py::test_k2_locked_write_changes_nothing_and_store_recovers` |
| C1 | `commit_bundle` accepts a dependency cycle; it is rejected only at `load_graph`/`load_recovery_state` | T10, `tests/test_threat_model_gaps.py` | low | open | **C1-A** require dependencies to be persisted first; **C1-B** reject only edges that close a cycle; **C1-C** keep and document | `OWNER: C1-<A\|B\|C>` | `tests/test_threat_model_gaps.py::test_persisted_dependency_cycle_fails_reconstruction`<br>`tests/test_threat_model_gaps.py::test_persisted_self_dependency_fails_reconstruction` |
| W1 | A refused `SQLiteStore` open still switches the file to WAL journal mode | T8, `tests/test_persistence_schema_v1.py` | low | open | **W1-A** check the schema before the pragma; **W1-B** keep and document | `OWNER: W1-<A\|B>` | `tests/test_persistence_schema_v1.py::test_pinned_refused_open_still_switches_journal_mode` |
| D1 | Deleting a leaf checkpoint row is silent and leaves orphaned receipt/verification rows | T5, `tests/test_persistence_faults.py` | low | open | **D1-A** fail closed on orphaned rows at load; **D1-B** keep and document | `OWNER: D1-<A\|B>` | `tests/test_persistence_faults.py::test_pinned_leaf_checkpoint_row_deletion_is_silent` |
| D2 | A lost or renamed replay row is undetected; the operation is reported `APPLIED` again | T5, `tests/test_persistence_faults.py` | low | open | **D2-A** cross-check replay rows against bundle rows at load; **D2-B** keep and document | `OWNER: D2-<A\|B>` | `tests/test_persistence_faults.py::test_pinned_replay_row_loss_reapplies_operation` |
| N1 | Plain and bundle operations share one replay namespace; a bundle after a plain op with the same id fails closed | T6, `tests/test_replay_persistence_model.py` | info | open | **N1-A** separate namespaces; **N1-B** keep and document | `OWNER: N1-<A\|B>` | `tests/test_replay_persistence_model.py::test_bundle_after_plain_operation_with_same_id_fails_closed`<br>`tests/test_replay_persistence_model.py::test_plain_operation_after_bundle_with_same_id_matches_guard` |
| E1 | Lone surrogates raise `UnicodeEncodeError`, not `CanonicalizationError` (both are `ValueError`) | T9, `tests/test_conformance.py` | info | open | **E1-A** raise `CanonicalizationError`; **E1-B** keep and document | `OWNER: E1-<A\|B>` | `tests/test_conformance.py::test_invalid_json_corpus_python_reference_outcomes_are_pinned` |
| E2 | Stdlib `json.loads` keeps the last duplicate key, so duplicate-key rejection is the integrator's job | T9, `tests/test_conformance.py` | info | open | **E2-A** document in INTEGRATION.md; **E2-B** no change | `OWNER: E2-<A\|B>` | `tests/test_conformance.py::test_invalid_json_corpus_python_reference_outcomes_are_pinned` |
| E3 | An integer over CPython's int-to-str limit (4300 digits by default) raises a plain `ValueError`, not `CanonicalizationError`; the accepted range is interpreter configuration | T22, `tests/test_conformance.py` | info | open | **E3-A** keep and document; **E3-B** raise `CanonicalizationError`; **E3-C** add a corpus note that the integer range is implementation-defined | `OWNER: E3-<A\|B\|C>` | `tests/test_conformance.py::test_pinned_e3_over_limit_int_raises_plain_value_error`<br>`tests/test_conformance.py::test_e3_int_at_the_digit_limit_is_canonicalized_exactly`<br>`tests/test_conformance.py::test_pinned_e3_verification_raises_and_never_returns`<br>`tests/test_conformance.py::test_pinned_e3_sqlite_store_writes_nothing_for_over_limit_ints`<br>`tests/test_conformance.py::test_pinned_e3_limit_is_interpreter_config_and_reload_fails_closed` |
| R1 | `verify_signed_receipt` with a non-`str` signature raises `AttributeError` instead of returning `INVALID_SIGNATURE` | T24, `tests/test_guard_paths.py` | info | open | **R1-A** keep and document; **R1-B** return `INVALID_SIGNATURE` | `OWNER: R1-<A\|B>` | `tests/test_guard_paths.py::test_non_str_signature_raises_before_the_verifier` |
| R2 | A stored row rewritten to deeply nested JSON raises a raw `RecursionError`, not `PersistenceIntegrityError` | T24, `tests/test_persistence_guard_paths.py` | info | open | **R2-A** keep and document; **R2-B** map to `PersistenceIntegrityError` | `OWNER: R2-<A\|B>` | `tests/test_persistence_guard_paths.py::test_deeply_nested_row_payload_raises_recursion_error` |

## Items without a finding document

The night plan (T5–T10, T22, T24) recorded these. The register is their written record.

- **C1.** Each bundle is well bound on its own, so `commit_bundle` does not look at the graph.
  Two bundles can form a cycle (`a → b`, `b → a`) or a self-loop. Reconstruction raises
  `PersistenceIntegrityError("dependency graph is invalid")`, so the store fails closed, but
  only on the next load. C1-A breaks writers that commit children before parents.
- **W1.** `SQLiteStore.__init__` runs `PRAGMA journal_mode = WAL` before the version check. A
  file it refuses keeps no new table or row, but its header bytes 18–19 change.
- **D1.** Deleting the checkpoint row of a checkpoint that others depend on fails closed. A leaf
  simply disappears: it cannot be reused or allowed, but nothing reports the deletion. Receipts
  are unsigned, so a consistent multi-row deletion is out of scope either way.
- **D2.** `eb_replay` has no integrity binding to the checkpoint rows. The re-applied bundle is
  identical and the state stays bound, so no altered `ALLOW` results. Only the replay status
  is wrong.
- **N1.** The bare `ReplayGuard` would answer `ALREADY_APPLIED`. The store refuses instead,
  because it would otherwise report success for a bundle it never wrote. The reverse order
  matches the guard.
- **E1/E2.** How the Python reference handles inputs in `conformance/EBCJ-1/invalid-json.json`.
  The corpus says these inputs must be rejected. The test pins what Python actually does.
  A second runtime must not copy E2: a strict parser rejects duplicate keys.
- **E3.** SPEC §1 admits "integer" with no range. CPython refuses to turn an int with more
  than `sys.get_int_max_str_digits()` digits (default 4300; the sign does not count) into
  text, so `canonical_bytes`, `verify_checkpoint`, `verify_receipt`,
  `SQLiteStore.commit_bundle` and `apply_operation` raise a plain `ValueError` and return
  nothing. The store raises before `BEGIN`, so no row is written. This fails closed, but the
  error class is not `CanonicalizationError`, and the range depends on interpreter
  configuration: with the limit off (`PYTHONINTMAXSTRDIGITS=0`) the same checkpoint verifies
  `ALLOW` and persists, and reopening that store under the default limit raises
  `PersistenceIntegrityError("malformed canonical JSON ...")`. No EBCJ-1 vector exceeds the
  limit.
- **R1.** `_decode_signature` catches `UnicodeEncodeError`, `ValueError` and `binascii.Error`,
  but a non-`str` signature (int, bytes, None, list, float) has no `str.encode`, so
  `AttributeError` escapes. No result is returned and the verifier is never called, so it
  fails closed. The dataclass type says `str`, so mypy strict rejects these callers (cf. V4).
- **R2.** `_decode_json_object` catches `JSONDecodeError`, `TypeError` and `ValueError`, but
  not the `RecursionError` that `json.loads` raises on deeply nested input. A row rewritten to
  200 000 nested arrays makes `load_verification` and `load_recovery_state` raise it. Nothing
  is returned or written, so it fails closed, but `RecursionError` is not a `PersistenceError`,
  so a caller catching only the documented classes does not see it.
