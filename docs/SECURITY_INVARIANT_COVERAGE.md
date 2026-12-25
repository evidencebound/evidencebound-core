# Security invariant test coverage

This file maps each "Critical security invariant" in `docs/SECURITY_REVIEW_SCOPE.md` to the
tests that exercise it and to the rows of the owner decision register
(`docs/findings/README.md`) that bear on it. It is reviewer-packet preparation for #23, written
during the 2026-12-16 night run (refs #80) and refreshed on night 2026-12-17 (refs #82) after
the owner-decided fixes A1-A, F1-C and F2-B; the scope document's "Behaviour changes after the
packet baseline" section lists them. It is not a review, an audit or a proof: a passing
test shows that one or more concrete cases behave as stated, not that the invariant holds for
every input.

`tests/test_security_invariant_coverage.py` enforces the map:

- the "Invariant" cells must equal the numbered list in the scope document, word for word and in
  the same order, so editing one file without the other fails the suite;
- every row lists at least one pytest node ID, and every node ID must be collected and carry no
  `skip`/`skipif`/`xfail` mark (the same machinery as `docs/THREAT_COVERAGE.md`);
- every register ID cited must exist in the register, and a "Known gap" ID must be a row whose
  status is `open`;
- "Status" is `known gap` exactly when the "Known gaps" cell is not empty, otherwise `covered`;
- every repository path written in backticks in the scope document must exist.

Column meanings:

- **Tests**: tests that drive the invariant and assert the stated outcome.
- **Known gaps**: open register rows where current, pinned behaviour falls short of the invariant
  as worded, or where the night run could not rule that out. These invariants are **not**
  claimed to hold in full.
- **Related**: register rows that touch the invariant but fail closed or sit outside its wording
  (for example a raw exception instead of a documented error type, or storage tampering that
  SQLite is not claimed to prevent).

| # | Invariant | Tests | Known gaps | Related | Status |
|---|---|---|---|---|---|
| 1 | Protected checkpoint payload modification after receipt creation is detectable and cannot remain `ALLOW` under receipt verification. | `tests/test_core.py::test_tamper_fails_closed`<br>`tests/test_adversarial.py::test_output_only_tamper_is_detected`<br>`tests/test_adversarial.py::test_policy_binding_tamper_is_detected_by_prior_receipt`<br>`tests/test_persistence.py::test_tampered_checkpoint_fails_binding_after_reopen` | — | V3 | covered |
| 2 | Historical integrity `VERIFIED` can coexist with current applicability `REVIEW_REQUIRED`; current change does not rewrite historical integrity. | `tests/test_core.py::test_historical_integrity_can_coexist_with_review_required`<br>`tests/test_core.py::test_policy_version_change_requires_review_not_history_rewrite`<br>`tests/test_core.py::test_new_current_evidence_requires_review` | — | — | covered |
| 3 | A digest change is `CHANGED` and is never automatically interpreted as `REFUTED`. | `tests/test_adversarial.py::test_refutation_is_explicit_not_inferred_from_hash_change`<br>`tests/test_core.py::test_stale_and_refuted_semantics` | — | — | covered |
| 4 | Missing/refuted required evidence, required provenance loss, policy mismatch where applicable, malformed persisted trust state, and unverifiable protected state fail closed. | `tests/test_core.py::test_missing_provenance_and_missing_evidence_fail_closed`<br>`tests/test_core.py::test_empty_evidence_fails_closed`<br>`tests/test_core.py::test_stale_and_refuted_semantics`<br>`tests/test_adversarial.py::test_partial_current_state_loss_blocks`<br>`tests/test_adversarial.py::test_provenance_deletion_blocks_current_applicability`<br>`tests/test_persistence.py::test_unknown_record_version_fails_closed`<br>`tests/test_persistence_faults.py::test_corruption_matrix_never_yields_altered_allow` | — | V0, V1, V2, V4, E1, E3, R2 | covered |
| 5 | Invalidating one graph node affects exactly that node and real descendants, not unrelated branches. | `tests/test_graph_recovery.py::test_exact_blast_radius_branch_case`<br>`tests/test_graph_recovery.py::test_unrelated_invalidation_does_not_block_verified_other_branch`<br>`tests/test_recovery_model.py::test_plan_equals_model_exhaustively_up_to_four_nodes`<br>`tests/test_persistence.py::test_invalidation_blast_radius_is_identical_after_restart` | — | G3 | covered |
| 6 | Unaffected state is reusable only when an `ALLOW` verification result is cryptographically bound to the exact current checkpoint payload. | `tests/test_graph_recovery.py::test_recovery_reusable_means_verified_and_unaffected`<br>`tests/test_graph_recovery.py::test_unverified_unaffected_state_is_not_reusable`<br>`tests/test_graph_recovery.py::test_mismatched_allow_result_cannot_make_graph_checkpoint_reusable`<br>`tests/test_persistence.py::test_missing_verification_state_cannot_be_reused_or_allowed`<br>`tests/test_recovery_gate_findings.py::test_f2_descendant_of_non_reusable_ancestor_is_not_reusable`<br>`tests/test_recovery_gate_findings.py::test_f2_reuse_is_transitive_over_a_longer_path`<br>`tests/test_recovery_gate_findings.py::test_f2_also_holds_next_to_an_unrelated_invalidation`<br>`tests/test_recovery_model.py::test_plan_equals_model_exhaustively_up_to_four_nodes` | — | F2, G1, G2 | covered |
| 7 | A consequential action remains blocked until every path-specific required re-verification succeeds. | `tests/test_graph_recovery.py::test_consequential_action_blocked_until_path_reverification_succeeds`<br>`tests/test_recovery_model.py::test_gate_equals_model_exhaustively_up_to_three_nodes`<br>`tests/test_recovery_gate_findings.py::test_f1_control_honest_non_allow_and_wrong_id_results_still_block`<br>`tests/test_recovery_gate_findings.py::test_f1_unbound_same_id_allow_result_keeps_gate_blocked`<br>`tests/test_recovery_gate_findings.py::test_f1_hand_built_allow_result_keeps_gate_blocked`<br>`tests/test_recovery_gate_findings.py::test_f1_one_unbound_result_on_the_path_keeps_gate_blocked`<br>`tests/test_recovery_gate_findings.py::test_f1_missing_or_foreign_checkpoint_keeps_gate_blocked`<br>`tests/test_recovery_gate_findings.py::test_f1_rebuilt_checkpoint_results_open_gate_only_with_the_rebuilt_checkpoints` | — | F1, F2, O1 | covered |
| 8 | Replay/idempotency conflict cannot be silently treated as a duplicate success. | `tests/test_persistence.py::test_replay_duplicate_and_conflict_survive_restart`<br>`tests/test_persistence.py::test_bundle_replay_is_idempotent_only_for_same_persisted_bundle`<br>`tests/test_replay_persistence_model.py::test_every_short_sequence_matches_in_memory_guard`<br>`tests/test_persistence_concurrency.py::test_apply_operation_race_different_payloads_keeps_only_the_winner` | — | D2, N1, K2 | covered |
| 9 | Persisted history is not trusted merely because it exists; SQLite state is reconstructed and verification bindings are checked on load. | `tests/test_persistence.py::test_tampered_checkpoint_fails_binding_after_reopen`<br>`tests/test_persistence.py::test_tampered_verification_state_fails_binding_after_reopen`<br>`tests/test_persistence_faults.py::test_corruption_matrix_never_yields_altered_allow`<br>`tests/test_persistence_schema_v1.py::test_v2_variant_of_whole_fixture_fails_closed`<br>`tests/test_threat_model_gaps.py::test_persisted_dependency_cycle_fails_reconstruction` | — | C1, D1, D2, W1, K1, R2 | covered |
| 10 | Signed receipts authenticate bytes only under configured key trust; signatures do not prove upstream evidence truth. | `tests/test_signing.py::test_ed25519_signed_receipt_verifies_with_active_key`<br>`tests/test_signing.py::test_checkpoint_tamper_keeps_signature_authentic_but_fails_binding`<br>`tests/test_signing.py::test_unsigned_legacy_receipt_is_never_authenticated`<br>`tests/test_signing_properties.py::test_every_single_edit_of_a_signed_field_is_rejected`<br>`tests/test_signing_properties.py::test_valid_signature_from_another_registered_key_is_rejected` | — | S2 | covered |
| 11 | Unknown/revoked keys, unsupported algorithms, malformed signatures and provider failures fail closed; retired keys may verify historical receipts but must not sign new receipts. | `tests/test_signing.py::test_unknown_key_and_algorithm_metadata_fail_closed`<br>`tests/test_signing.py::test_revoked_key_fails_closed`<br>`tests/test_signing.py::test_malformed_signature_fails_before_provider_verification`<br>`tests/test_signing.py::test_provider_exception_is_fail_closed`<br>`tests/test_signing.py::test_retired_key_verifies_history_but_cannot_sign_new_receipts`<br>`tests/test_signing_providers.py::test_signature_check_grid`<br>`tests/test_signing_providers.py::test_ed25519_rotation_active_retired_revoked`<br>`tests/test_signing_key_state_evidence.py::test_reference_keyring_state_grid_end_to_end`<br>`tests/test_signing_key_state_evidence.py::test_misconfigured_keyring_entry_is_provider_error`<br>`tests/test_signing_key_state_evidence.py::test_reference_signer_refuses_any_state_but_the_active_member` | S1, P2 | P1, P3, R1 | known gap |
| 12 | Framework/adaptor lifecycle failure must not create an implicit `ALLOW` when EvidenceBound verification did not complete. | `tests/test_adapter.py::test_google_adk_gate_blocks_missing_or_malformed_state`<br>`tests/test_adapter_faults.py::test_failure_before_write_keeps_gate_closed_when_no_prior_allow`<br>`tests/test_adapter_faults.py::test_gate_accepts_only_the_exact_serialized_allow_string`<br>`tests/test_adapter_faults.py::test_mutable_non_mapping_state_is_written_but_gate_stays_closed`<br>`tests/test_adapter_faults.py::test_a1a_failed_later_turn_closes_the_gate_an_earlier_allow_opened`<br>`tests/test_adapter_faults.py::test_a1a_key_is_gone_before_any_factory_runs`<br>`tests/test_adapter_faults.py::test_a1a_custom_key_is_cleared_and_other_adapters_keys_are_untouched`<br>`tests/test_adapter_faults.py::test_a1a_successful_block_turn_closes_gate_even_when_state_cannot_delete`<br>`tests/test_adapter_faults.py::test_finding_a3_identical_repeat_raises_and_keeps_previous_result` | A1 | A2, A4, G1 | known gap |

## Notes on the known gaps

The register rows hold severity, options and the pinning tests. In short:

- **Invariant 6, F2 (fixed, no longer a gap).** `plan_recovery` used to mark a checkpoint
  `reusable` while one of its unaffected ancestors had no bound `ALLOW` (absent, `BLOCK`,
  `REVIEW_REQUIRED` or unbound result). Owner decision F2-B (night 2026-12-17, T4) made reuse
  transitive: a checkpoint is reusable only if it and every ancestor are, otherwise it is in
  `requires_verification` (reason `ancestor_not_reusable:<ids>`) and gets path requirements.
  The reference model in `tests/model/recovery_model.py` was changed in the same commit and the
  exhaustive equivalence test still passes. F2 is now listed as related.
- **Invariant 7, F1 (fixed, no longer a gap).** `action_after_recovery` used to accept a
  re-verification result whose `checkpoint_id` matched and whose `action` was `ALLOW`, without
  checking its receipt binding. Owner decision F1-C (night 2026-12-17, commit e92ba6c) made the
  binding check mandatory: the gate takes `checkpoints=` and blocks unless every required result
  passes `verify_verification_receipt` against its checkpoint. F1 is now listed as related. F2
  stays related to invariant 7 because the plan's requirements are what the gate enforces.
- **Invariant 7, O1 (open, related).** The tests above cover plans returned by
  `plan_recovery`. The gate does not check the plan itself: a hand-built or edited
  `RecoveryPlan` that lists the target as reusable, or that drops path requirements, opens the
  gate without re-verification (`tests/test_recovery_gate_findings.py::test_pinned_o1_*`).
  So invariant 7 holds only when the caller passes the planner's output unchanged. O1 is listed
  as related, not as a known gap, because the docs never said the plan argument is checked;
  the owner decides with `OWNER: O1-<A|B>` whether it is caller-trusted input (O1-A) or the
  gate must check it (O1-B). If O1-B is chosen, this row should cite O1 as a known gap until
  the fix lands.
- **Invariant 11, S1 and P2.** S1: non-canonical base64url signature strings (17 per receipt)
  verify, because they decode to the same bytes; authenticity of the bytes is unaffected, but a
  "malformed signature" in the encoding sense is accepted. P2: the key-state check is a
  deny-list, so a verifier provider that reports an unrecognised key state (for example
  `"COMPROMISED"`) together with `VERIFIED` is treated as an active key.
  T7 (night 2026-12-17) showed that this also reaches through the shipped Ed25519 provider:
  `Ed25519VerificationKey` does not check its `state`, so a keyring built with plain strings
  (as from a config file) verifies `"COMPROMISED"`, `"revoked"`, `""` and `"RETIRED"` as
  `VERIFIED`, and labels a plain `"REVOKED"` `UNKNOWN_KEY` or `INVALID_SIGNATURE` instead of
  `REVOKED_KEY` (still fail closed). Signature and binding checks still apply. With
  `KeyState` members, the end-to-end grid (every state x valid/garbage/other-key signature)
  and misconfigured keyring entries (`PROVIDER_ERROR`) behave as invariant 11 states, so the
  gap stays limited to S1 and P2; closing it needs `OWNER: S1-<A|B|C>` and `OWNER: P2-<A|B|C>`.
- **Invariant 12, A1.** In the Google ADK adapter, an `ALLOW` written by an earlier turn
  stays in session state when a later turn is early-stopped, because the callback never runs,
  so `adk_consequential_action_allowed` stays open. A later turn that fails inside
  `after_agent` no longer does this: owner decision A1-A (night 2026-12-17, commit 9c6aa83)
  clears the key before any factory runs. With no prior `ALLOW`, every failure path tested
  leaves the gate closed. Re-check after A1-A (night 2026-12-17, T8): with a prior `ALLOW`,
  every tested failure path (both factories, `checkpoint`, `verify`, a non-canonical output,
  non-record evidence, an identical repeat) now closes the gate, the key is gone before any
  factory runs, and a custom `state_key` is cleared without touching another adapter's key.
  Two residual cases are pinned, not fixed, and stay under A1: the clearing needs a state
  that really deletes the key. A `Mapping` state with no `__delitem__` or a no-op one keeps
  the earlier `ALLOW` after a failed turn, and a `__delitem__` that raises another error class
  aborts the turn before any factory runs, also keeping it. A successful later turn still
  overwrites the key in both kinds of state. Tests alone cannot close the early-stop case or
  these residuals; that needs `OWNER: A1-<A|B|C>` (A1-B, binding the gate to the turn, would
  cover both).

Invariants marked `covered` still have related rows; most of these fail closed with an
undocumented exception type (V1, V2, V4, E1, E3, R1, R2, P1, P3) or need write access to the
SQLite file, which SQLite is not claimed to protect (D1, D2, W1). None of them was found to
yield `ALLOW`, a reusable result or a duplicate success where the invariant forbids it, except
D2: after a replay row is deleted or renamed, the loss is not detected and the operation is
reported `APPLIED` again. That needs storage tampering, so it is listed as related to
invariant 8, not as a gap.
