# Threat-model test coverage

This file maps each row of the `THREAT_MODEL.md` table "Main attacker/error cases" to the tests
that exercise it. `tests/test_threat_model_coverage.py` enforces the mapping:

- the rows here must match the threat-model table exactly, in the same order, with the same
  "Expected behavior" text, so editing one file without the other fails the suite;
- every row lists at least one pytest node ID;
- every node ID must be collected by pytest (a function-level ID such as
  `tests/test_x.py::test_y` also matches its parametrized cases `test_y[...]`);
- no referenced test may carry a `skip`, `skipif` or `xfail` mark, and its module may not set
  `pytestmark`.

"Covered" means at least one test drives the case and asserts the expected outcome. It does not
mean the case is proven for every input. Rows added on 2026-12-16 (night run, refs #80) whose
only direct tests are new live in `tests/test_threat_model_gaps.py`.

| Case | Expected behavior | Tests |
|---|---|---|
| Protected output modified | prior receipt mismatch → BLOCK | `tests/test_adversarial.py::test_output_only_tamper_is_detected`<br>`tests/test_core.py::test_tamper_fails_closed` |
| Signed receipt field modified | detached signature fails → signed receipt not verified | `tests/test_signing.py::test_protected_receipt_tamper_breaks_signature`<br>`tests/test_signing.py::test_signature_and_version_metadata_are_signed_or_fail_closed` |
| Signed receipt valid but checkpoint modified | signature may remain valid, binding fails → `INVALID_BINDING` | `tests/test_signing.py::test_checkpoint_tamper_keeps_signature_authentic_but_fails_binding`<br>`tests/test_signing.py::test_changed_verification_result_fails_signed_binding` |
| Wrong existing key ID substituted | signature verification fails | `tests/test_signing.py::test_wrong_existing_key_id_fails_signature` |
| Unknown key ID | `UNKNOWN_KEY` → fail closed | `tests/test_signing.py::test_unknown_key_and_algorithm_metadata_fail_closed` |
| Revoked verification key | `REVOKED_KEY` → fail closed | `tests/test_signing.py::test_revoked_key_fails_closed` |
| Retired verification key | historical verification may succeed as `VERIFIED_RETIRED_KEY`; new signing with retired key is rejected | `tests/test_signing.py::test_retired_key_verifies_history_but_cannot_sign_new_receipts` |
| Unsupported algorithm | `UNSUPPORTED_ALGORITHM` → fail closed | `tests/test_signing.py::test_unknown_key_and_algorithm_metadata_fail_closed` |
| Malformed signature encoding | `INVALID_SIGNATURE` → fail closed | `tests/test_signing.py::test_malformed_signature_fails_before_provider_verification` |
| Signature provider raises unexpectedly | `PROVIDER_ERROR` → fail closed | `tests/test_signing.py::test_provider_exception_is_fail_closed` |
| Unsigned legacy receipt | deterministic binding may verify, but authentication status remains `UNSIGNED` | `tests/test_signing.py::test_unsigned_legacy_receipt_is_never_authenticated` |
| Persisted checkpoint changed without matching receipt/result update | reopen re-verification fails → persistence integrity error | `tests/test_persistence.py::test_tampered_checkpoint_fails_binding_after_reopen`<br>`tests/test_persistence_faults.py::test_corruption_matrix_never_yields_altered_allow` |
| Persisted verification state changed | verification digest binding fails → persistence integrity error | `tests/test_persistence.py::test_tampered_verification_state_fails_binding_after_reopen`<br>`tests/test_persistence_faults.py::test_corruption_matrix_never_yields_altered_allow` |
| Receipt/verification row missing | recovery-state load fails closed; state is not reusable | `tests/test_persistence.py::test_missing_verification_state_cannot_be_reused_or_allowed`<br>`tests/test_threat_model_gaps.py::test_missing_receipt_row_fails_closed_and_is_not_reusable` |
| Crash before SQLite bundle commit | transaction rolls back; partial bundle is not exposed after reopen | `tests/test_persistence.py::test_crash_before_commit_rolls_back_entire_bundle`<br>`tests/test_persistence_faults.py::test_crash_matrix` |
| Crash after SQLite bundle commit | complete durable bundle may remain; receipt/checkpoint/result binding is rechecked on reopen | `tests/test_persistence.py::test_crash_after_commit_preserves_complete_bundle_and_replay_state` |
| Replay record survives restart | equal payload → `ALREADY_APPLIED`; different payload → `ReplayConflict` | `tests/test_persistence.py::test_replay_duplicate_and_conflict_survive_restart`<br>`tests/test_persistence.py::test_bundle_replay_is_idempotent_only_for_same_persisted_bundle`<br>`tests/test_replay_persistence_model.py::test_every_short_sequence_matches_in_memory_guard` |
| Replay record exists but matching bundle is missing/different | bundle replay fails with persistence integrity error | `tests/test_threat_model_gaps.py::test_replay_record_with_deleted_bundle_fails_closed_after_restart`<br>`tests/test_threat_model_gaps.py::test_replay_record_with_different_bundle_fails_closed_after_restart`<br>`tests/test_replay_persistence_model.py::test_bundle_after_plain_operation_with_same_id_fails_closed`<br>`tests/test_persistence_conformance.py::test_provider_conforms[sqlite-file::bundle_replay_requires_identical_bundle]` |
| Unknown persistence/record schema version | `UnsupportedPersistenceSchema`; no silent migration | `tests/test_persistence.py::test_unknown_database_schema_version_fails_closed`<br>`tests/test_persistence.py::test_unknown_record_version_fails_closed`<br>`tests/test_persistence_schema_v1.py::test_v2_variant_of_whole_fixture_fails_closed` |
| Provenance deleted | required provenance incomplete → BLOCK | `tests/test_adversarial.py::test_provenance_deletion_blocks_current_applicability`<br>`tests/test_core.py::test_missing_provenance_and_missing_evidence_fail_closed` |
| Current evidence missing | MISSING → BLOCK | `tests/test_adversarial.py::test_partial_current_state_loss_blocks`<br>`tests/test_core.py::test_missing_provenance_and_missing_evidence_fail_closed` |
| Digest changes | CHANGED → REVIEW_REQUIRED, never implicit REFUTED | `tests/test_adversarial.py::test_refutation_is_explicit_not_inferred_from_hash_change`<br>`tests/test_core.py::test_historical_integrity_can_coexist_with_review_required` |
| Explicit refutation | REFUTED → BLOCK | `tests/test_adversarial.py::test_refutation_is_explicit_not_inferred_from_hash_change` |
| Policy version changes | historical integrity may remain VERIFIED; reuse requires review | `tests/test_core.py::test_policy_version_change_requires_review_not_history_rewrite` |
| Graph cycle | construction/reconstruction fails | `tests/test_graph_recovery.py::test_cycle_missing_dependency_and_duplicate_rejected`<br>`tests/test_threat_model_gaps.py::test_persisted_dependency_cycle_fails_reconstruction`<br>`tests/test_threat_model_gaps.py::test_persisted_self_dependency_fails_reconstruction` |

## Notes

- Persisted dependency cycles are possible because `SQLiteStore.commit_bundle` accepts a bundle
  whose dependency is not yet persisted (see the conformance check
  `missing_dependency_fails_closed`). Each such bundle verifies on its own. The cycle is
  rejected when the graph is rebuilt (`load_graph` / `load_recovery_state` raise
  `PersistenceIntegrityError`), not at commit time. This is current behavior, recorded here
  and not changed.
- Known limits from earlier work stay as they were: deleting a leaf checkpoint row is silent,
  and losing a replay row re-applies the operation (`tests/test_persistence_faults.py`, pinned
  tests).
