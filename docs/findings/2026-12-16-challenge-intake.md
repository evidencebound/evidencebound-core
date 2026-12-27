---
node_type: report
title: "Finding 2026-12-16: challenge intake validator contract"
description: "Challenge intake validator findings I1-I5: it accepts any JSON type and template placeholders in required string fields, crashes on some malformed input instead of reporting INVALID, accepts NaN and duplicate keys, and skips path and disclosure checks."
service: _core
status: active
updated: 2026-12-16
generated: { by: claude-code/fable-5-2, at: 2026-12-27T12:00:00Z }
finding_status: open
links:
  documents: [../../tests/test_agent_control_challenge_intake.py]
---
# Finding 2026-12-16: challenge intake validator contract

- Status: **I1–I5 open, awaiting owner decision** (control issue #80, night task T27)
- Scope: `challenges/agent-control-v1/validate_submission.py`, the public format pre-check
  for external submissions (#38). No CI job runs it; the README sends submitters to it, and
  EvidenceBound adjudicates accepted submissions separately.
- Pinned by: `tests/test_agent_control_challenge_intake.py`
- Semantics: unchanged. The README does not state what the validator checks, so no validator
  change was made without an `OWNER:` decision.

## What holds

- The filled-in templates are accepted, by the function and by the CLI (exit 0, one JSON line).
- Each of the 7 required submission strings (`github_handle`, `independence_attestation`,
  `system_id`, `framework`, `framework_version`, `architecture_summary`, `run_identity`) is
  `INVALID` when missing, empty or whitespace. So is a receipt's `framework_native_runtime`.
- `independent_from_evidencebound` must be exactly JSON `true` (`1`, `"true"`, `[true]` fail).
  `challenge_version` and `exact_source_identity` must match exactly, in the submission and in
  every receipt.
- `submitter`, `system`, `implementation` and `execution` must be objects; `submission.json`
  must be an object and `receipts.json` an array; every receipt must be an object with object
  `current_state` and `system_output`.
- The receipt set must be exactly the 10 scenario IDs in `scenarios.json` order: 0, 9 or 11
  receipts, a duplicate, a swap, a reversal or a wrong-typed ID are all `INVALID`.
- Decisions and publication permissions are checked against exact allow-lists
  (`HOLD`, `FULL`, the template's `replace-with-...` text are `INVALID`).
- A UTF-8 BOM, a missing, empty, truncated or directory-shaped file, and a missing directory
  are `INVALID: cannot load ...`. The CLI prints one `INVALID:` line, exit 1, nothing on
  stderr; a usage error exits 2.

## I1 (proposed: low): required fields accept any JSON type

Every required-field check is `str(value).strip()`, so `null`, numbers, booleans, arrays and
objects pass: JSON `null` becomes `"None"`. This holds for all 7 submission fields and for
`framework_native_runtime` in every receipt. A `null` `system_id` is reported back as
`"system_id": "None"`. The template's own field contract shows them as strings.

Reproduction: `test_pinned_i1_non_string_required_field_is_accepted`,
`test_pinned_i1_non_string_framework_native_runtime_is_accepted`,
`test_pinned_i1_null_system_id_is_reported_as_the_string_none`.

Options:
- **I1-A**: require `str` for these fields (`INVALID` otherwise).
- **I1-B**: keep and document that the validator only checks presence.

## I2 (proposed: low): template placeholders pass, except two

Only `system_id` (after stripping) and the exact string `github_handle == "replace-me"` are
refused. `" replace-me "` as a handle passes, and `replace-me` / `replace-me-or-none` pass
in `independence_attestation`, `framework`, `framework_version`, `architecture_summary`,
`run_identity` and `framework_native_runtime`. The unedited templates with only the handle,
the system ID, the independence flag and the decisions changed are `format_valid` while
still holding 46 `replace-me` strings.

Reproduction: `test_pinned_i2_placeholder_value_is_accepted`,
`test_pinned_i2_template_with_three_fields_changed_is_format_valid`.

Options:
- **I2-A**: reject any required value that, stripped, starts with `replace-me`.
- **I2-B**: keep and document that placeholders are caught at adjudication.

## I3 (proposed: info): some malformed input crashes instead of `INVALID:`

These escape `SubmissionValidationError` and reach the CLI as a traceback (exit 1, empty
stdout): an array or object as `permission_to_publish` or as a receipt `decision`
(`TypeError: unhashable type`, from the `in set` check); a file that is not UTF-8
(`UnicodeDecodeError`, which is a `ValueError` but not caught); and deeply nested JSON
(`RecursionError`). Nothing is accepted, so it fails closed, but a caller that catches only
`SubmissionValidationError` sees an exception, and a submitter sees a traceback.

Reproduction: `test_pinned_i3_malformed_input_escapes_as_uncaught_exception`.

Options:
- **I3-A**: map these to `SubmissionValidationError` (`INVALID:`).
- **I3-B**: keep and document.

## I4 (proposed: info): non-standard JSON is accepted

Stdlib `json.loads` accepts `NaN`, `Infinity` and `-Infinity` and keeps the last of duplicate
keys. A submission with `"challenge_version": "not-this-challenge"` followed by the right
value passes; the reverse order fails. A receipt whose first `system_output` has an invalid
decision passes when a later duplicate `system_output` key is valid. A reviewer reading the
raw file can see a value the validator never checked (cf. E2).

Reproduction: `test_pinned_i4_non_standard_json_constants_are_accepted`,
`test_pinned_i4_duplicate_keys_keep_the_last_value`.

Options:
- **I4-A**: reject duplicate keys and non-finite numbers (`object_pairs_hook`,
  `parse_constant`).
- **I4-B**: keep and document.

## I5 (proposed: info): directory layout and disclosure fields are not checked

The README asks for "exactly two files" under `submissions/<github-handle>/<system-id>/`, and
its eligibility list asks for repository/version/commit and model/provider/version (or
`none`). The validator reads only the two files: a directory whose path names another handle
and system passes, extra files (including a script and a nested `.env` file) are ignored, and
`system_name`, `version`, `repository_or_artifact`, `commit_or_digest`, the model fields,
`languages` and `artifacts` can all be absent.

Reproduction: `test_pinned_i5_directory_path_is_not_compared_with_the_submission`,
`test_pinned_i5_extra_files_in_the_submission_directory_are_ignored`,
`test_pinned_i5_disclosure_fields_are_not_checked`.

Options:
- **I5-A**: check the path against the handle and system ID, refuse extra files, and require
  the disclosure fields (a string or `none`).
- **I5-B**: keep and document that these are reviewed by hand at adjudication.

## Not covered

- Symlinks inside the submission directory, and very large files (no size limit is applied).
- Whether `current_state` values or `observed_control_events` match the scenario; the README
  leaves this to EvidenceBound's separate adjudication.
