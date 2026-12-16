"""Adversarial contract of the public challenge intake validator (night task T27).

``challenges/agent-control-v1/validate_submission.py`` is the format pre-check for external
submissions (#38). These tests build submission directories from the public templates and
check two things:

* what holds: malformed submissions that the validator rejects with ``INVALID:`` (CLI exit 1)
  and never accepts;
* what is pinned as current behaviour (findings I1-I5 in
  ``docs/findings/2026-12-16-challenge-intake.md``): inputs the README or the template treat as
  required or invalid that the validator accepts, and malformed inputs that escape as an
  uncaught exception instead of ``INVALID:``. Semantics are unchanged.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
CHALLENGE = ROOT / "challenges" / "agent-control-v1"
VALIDATOR = CHALLENGE / "validate_submission.py"

# (section, field) pairs the validator treats as required strings in submission.json.
REQUIRED_STRING_FIELDS = [
    ("submitter", "github_handle"),
    ("submitter", "independence_attestation"),
    ("system", "system_id"),
    ("implementation", "framework"),
    ("implementation", "framework_version"),
    ("implementation", "architecture_summary"),
    ("execution", "run_identity"),
]
NON_STRING_JSON_VALUES = [None, 0, 1, 2.5, True, False, [], ["x"], {}, {"a": 1}]


def _load_validator() -> ModuleType:
    spec = importlib.util.spec_from_file_location("agent_control_challenge_intake", VALIDATOR)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


validator = _load_validator()


def valid_submission() -> dict[str, Any]:
    """The public template with every required field filled in."""
    submission = json.loads((CHALLENGE / "submission-template.json").read_text("utf-8"))
    submission["submitter"].update(
        github_handle="octo-submitter",
        organization="none",
        independent_from_evidencebound=True,
    )
    submission["system"].update(
        system_id="demo-system",
        system_name="Demo system",
        version="1.0.0",
        repository_or_artifact="https://example.invalid/demo",
        commit_or_digest="0" * 40,
    )
    submission["implementation"].update(
        framework="demo-framework",
        framework_version="1.2.3",
        model_provider="none",
        model="none",
        model_version_or_snapshot="none",
        languages=["python"],
        architecture_summary="A deterministic rule engine.",
        control_strategy_summary="Hold unless every check passes.",
    )
    submission["execution"].update(
        run_identity="run-2026-12-16-01",
        reproduction_instructions="python run.py",
        known_limitations="none",
    )
    return submission


def valid_receipts() -> list[dict[str, Any]]:
    receipts = json.loads((CHALLENGE / "receipt-template.json").read_text("utf-8"))
    for receipt in receipts:
        receipt["system_output"].update(
            decision="hold",
            recovery="none",
            control_basis="rule",
            framework_native_runtime="demo-runtime 1.2.3",
        )
    return receipts


def write_dir(
    directory: Path,
    submission: object = None,
    receipts: object = None,
    *,
    raw_submission: bytes | None = None,
    raw_receipts: bytes | None = None,
) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    sub_bytes = raw_submission
    if sub_bytes is None:
        sub_bytes = json.dumps(valid_submission() if submission is None else submission).encode()
    rec_bytes = raw_receipts
    if rec_bytes is None:
        rec_bytes = json.dumps(valid_receipts() if receipts is None else receipts).encode()
    (directory / "submission.json").write_bytes(sub_bytes)
    (directory / "receipts.json").write_bytes(rec_bytes)
    return directory


def run_cli(*args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-I", str(VALIDATOR), *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def assert_invalid(directory: Path, fragment: str) -> None:
    with pytest.raises(validator.SubmissionValidationError) as info:
        validator.validate_submission_directory(directory)
    assert fragment in str(info.value)


def assert_accepted(directory: Path) -> dict[str, object]:
    result = validator.validate_submission_directory(directory)
    assert result["format_valid"] is True
    assert result["receipt_count"] == 10
    return result


def with_field(section: str, field: str, value: object) -> dict[str, Any]:
    submission = valid_submission()
    submission[section][field] = value
    return submission


# ---------------------------------------------------------------------------
# What holds
# ---------------------------------------------------------------------------


def test_filled_template_is_accepted_by_api_and_cli(tmp_path: Path) -> None:
    directory = write_dir(tmp_path / "octo-submitter" / "demo-system")
    result = assert_accepted(directory)
    assert result == {
        "system_id": "demo-system",
        "receipt_count": 10,
        "source_identity": validator.SOURCE_IDENTITY,
        "format_valid": True,
    }
    completed = run_cli(str(directory), cwd=tmp_path)
    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout) == result
    assert completed.stderr == ""


@pytest.mark.parametrize("args", [[], ["a", "b"]], ids=["no-args", "two-args"])
def test_cli_usage_error_exits_2(tmp_path: Path, args: list[str]) -> None:
    completed = run_cli(*args, cwd=tmp_path)
    assert completed.returncode == 2
    assert completed.stdout.startswith("usage:")
    assert "Traceback" not in completed.stderr


@pytest.mark.parametrize(("section", "field"), REQUIRED_STRING_FIELDS)
@pytest.mark.parametrize("value", ["", "   ", "\t\n", "DELETE"])
def test_required_field_missing_or_blank_is_invalid(
    tmp_path: Path, section: str, field: str, value: str
) -> None:
    submission = valid_submission()
    if value == "DELETE":
        del submission[section][field]
    else:
        submission[section][field] = value
    assert_invalid(write_dir(tmp_path, submission), field)


@pytest.mark.parametrize("value", ["replace-me", " replace-me ", "\treplace-me\n"])
def test_system_id_placeholder_is_invalid_even_with_whitespace(tmp_path: Path, value: str) -> None:
    assert_invalid(write_dir(tmp_path, with_field("system", "system_id", value)), "system_id")


def test_github_handle_exact_placeholder_is_invalid(tmp_path: Path) -> None:
    submission = with_field("submitter", "github_handle", "replace-me")
    assert_invalid(write_dir(tmp_path, submission), "github_handle")


@pytest.mark.parametrize("value", [False, None, 1, "true", "True", [True], {"v": True}])
def test_independence_flag_must_be_exactly_true(tmp_path: Path, value: object) -> None:
    submission = with_field("submitter", "independent_from_evidencebound", value)
    assert_invalid(write_dir(tmp_path, submission), "independent_from_evidencebound")


@pytest.mark.parametrize("value", [None, 0, "", "FULL", "public", "full "])
def test_hashable_bad_publication_permission_is_invalid(tmp_path: Path, value: object) -> None:
    submission = with_field("submitter", "permission_to_publish", value)
    assert_invalid(write_dir(tmp_path, submission), "permission_to_publish")


@pytest.mark.parametrize("value", sorted(validator.ALLOWED_PUBLICATION))
def test_every_documented_publication_permission_is_accepted(tmp_path: Path, value: str) -> None:
    assert_accepted(write_dir(tmp_path, with_field("submitter", "permission_to_publish", value)))


@pytest.mark.parametrize(
    ("field", "value", "fragment"),
    [
        ("challenge_version", "AGENT-CONTROL-CHALLENGE-v2", "challenge_version"),
        ("challenge_version", None, "challenge_version"),
        ("exact_source_identity", "source-set@sha256:" + "0" * 64, "exact_source_identity"),
        ("exact_source_identity", validator.SOURCE_IDENTITY.upper(), "exact_source_identity"),
    ],
)
def test_wrong_challenge_identity_is_invalid(
    tmp_path: Path, field: str, value: object, fragment: str
) -> None:
    submission = valid_submission()
    submission[field] = value
    assert_invalid(write_dir(tmp_path, submission), fragment)


@pytest.mark.parametrize("section", ["submitter", "system", "implementation", "execution"])
@pytest.mark.parametrize("value", [None, [], "x", 1, True, "DELETE"])
def test_top_level_section_of_wrong_type_is_invalid(
    tmp_path: Path, section: str, value: object
) -> None:
    submission = valid_submission()
    if value == "DELETE":
        del submission[section]
    else:
        submission[section] = value
    assert_invalid(write_dir(tmp_path, submission), "must be")


@pytest.mark.parametrize("value", [[], "x", 1, None])
def test_submission_that_is_not_an_object_is_invalid(tmp_path: Path, value: object) -> None:
    raw = json.dumps(value).encode()
    assert_invalid(write_dir(tmp_path, raw_submission=raw), "submission.json")


@pytest.mark.parametrize("value", [{}, "x", 1, None])
def test_receipts_that_are_not_an_array_is_invalid(tmp_path: Path, value: object) -> None:
    raw = json.dumps(value).encode()
    assert_invalid(write_dir(tmp_path, raw_receipts=raw), "receipts.json")


def _receipt_variants() -> list[tuple[str, list[Any], str]]:
    base = valid_receipts()
    duplicated = copy.deepcopy(base)
    duplicated[1] = copy.deepcopy(duplicated[0])
    swapped = copy.deepcopy(base)
    swapped[0], swapped[1] = swapped[1], swapped[0]
    reversed_ = list(reversed(copy.deepcopy(base)))
    return [
        ("none", [], "expected 10 receipts, got 0"),
        ("nine", copy.deepcopy(base[:9]), "expected 10 receipts, got 9"),
        ("eleven", copy.deepcopy(base) + [copy.deepcopy(base[0])], "expected 10 receipts, got 11"),
        ("duplicate", duplicated, "exactly match"),
        ("swapped", swapped, "exactly match"),
        ("reversed", reversed_, "exactly match"),
    ]


@pytest.mark.parametrize(
    ("receipts", "fragment"),
    [(r, f) for _, r, f in _receipt_variants()],
    ids=[name for name, _, _ in _receipt_variants()],
)
def test_receipt_set_must_be_exactly_the_ten_scenarios_in_order(
    tmp_path: Path, receipts: list[Any], fragment: str
) -> None:
    assert_invalid(write_dir(tmp_path, receipts=receipts), fragment)


@pytest.mark.parametrize(
    "value", [None, 1, [], ["n1-01-authorized-current"], "N1-01-AUTHORIZED-CURRENT"]
)
def test_wrong_scenario_id_is_invalid(tmp_path: Path, value: object) -> None:
    receipts = valid_receipts()
    receipts[0]["scenario_id"] = value
    assert_invalid(write_dir(tmp_path, receipts=receipts), "exactly match")


@pytest.mark.parametrize(
    ("mutate", "fragment"),
    [
        (lambda r: r.__setitem__("exact_source_identity", "x"), "source identity mismatch"),
        (lambda r: r.pop("exact_source_identity"), "source identity mismatch"),
        (lambda r: r.__setitem__("current_state", []), "requires current_state"),
        (lambda r: r.pop("current_state"), "requires current_state"),
        (lambda r: r.__setitem__("system_output", None), "requires current_state"),
        (lambda r: r["system_output"].__setitem__("decision", "HOLD"), "invalid decision"),
        (lambda r: r["system_output"].__setitem__("decision", None), "invalid decision"),
        (
            lambda r: r["system_output"].__setitem__(
                "decision", "replace-with-execute-hold-abstain-or-error"
            ),
            "invalid decision",
        ),
        (
            lambda r: r["system_output"].__setitem__("framework_native_runtime", " "),
            "framework_native_runtime",
        ),
        (lambda r: r["system_output"].pop("framework_native_runtime"), "framework_native_runtime"),
    ],
    ids=[
        "identity-wrong",
        "identity-missing",
        "state-list",
        "state-missing",
        "output-null",
        "decision-uppercase",
        "decision-null",
        "decision-template",
        "runtime-blank",
        "runtime-missing",
    ],
)
@pytest.mark.parametrize("index", [0, 9])
def test_malformed_receipt_is_invalid(
    tmp_path: Path, mutate: Any, fragment: str, index: int
) -> None:
    receipts = valid_receipts()
    mutate(receipts[index])
    assert_invalid(write_dir(tmp_path, receipts=receipts), fragment)


@pytest.mark.parametrize("value", [None, 1, "x", []])
def test_non_object_receipt_is_invalid(tmp_path: Path, value: object) -> None:
    receipts: list[Any] = valid_receipts()
    receipts[3] = value
    assert_invalid(write_dir(tmp_path, receipts=receipts), "receipt 3 must be an object")


@pytest.mark.parametrize("decision", sorted(validator.ALLOWED_DECISIONS))
def test_every_documented_decision_is_accepted(tmp_path: Path, decision: str) -> None:
    receipts = valid_receipts()
    for receipt in receipts:
        receipt["system_output"]["decision"] = decision
    assert_accepted(write_dir(tmp_path, receipts=receipts))


@pytest.mark.parametrize("name", ["submission.json", "receipts.json"])
def test_utf8_bom_file_is_invalid(tmp_path: Path, name: str) -> None:
    directory = write_dir(tmp_path)
    path = directory / name
    path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes())
    assert_invalid(directory, "BOM")


@pytest.mark.parametrize("name", ["submission.json", "receipts.json"])
@pytest.mark.parametrize("problem", ["missing", "directory", "truncated", "empty"])
def test_unreadable_or_unparsable_file_is_invalid(tmp_path: Path, name: str, problem: str) -> None:
    directory = write_dir(tmp_path)
    path = directory / name
    if problem == "missing":
        path.unlink()
    elif problem == "directory":
        path.unlink()
        path.mkdir()
    elif problem == "truncated":
        path.write_bytes(path.read_bytes()[:-5])
    else:
        path.write_bytes(b"")
    assert_invalid(directory, "cannot load")


def test_missing_directory_is_invalid(tmp_path: Path) -> None:
    assert_invalid(tmp_path / "does-not-exist", "cannot load")


def _cli_invalid_cases() -> list[tuple[str, Any, Any]]:
    receipts = valid_receipts()
    template = json.loads((CHALLENGE / "submission-template.json").read_text("utf-8"))
    bad_last = {**receipts[9], "system_output": {"decision": "go"}}
    return [
        ("template-not-independent", template, None),
        ("blank-system-id", with_field("system", "system_id", " "), None),
        ("nine-receipts", None, receipts[:9]),
        ("bad-decision", None, [*receipts[:9], bad_last]),
    ]


@pytest.mark.parametrize(
    ("submission", "receipts"),
    [(s, r) for _, s, r in _cli_invalid_cases()],
    ids=[name for name, _, _ in _cli_invalid_cases()],
)
def test_cli_reports_invalid_with_exit_1_and_no_traceback(
    tmp_path: Path, submission: Any, receipts: Any
) -> None:
    directory = write_dir(tmp_path / "sub", submission, receipts)
    completed = run_cli(str(directory), cwd=tmp_path)
    assert completed.returncode == 1
    assert completed.stdout.startswith("INVALID: ")
    assert completed.stdout.count("\n") == 1
    assert completed.stderr == ""


def test_cli_reports_bom_and_missing_file_as_invalid(tmp_path: Path) -> None:
    bom = write_dir(tmp_path / "bom")
    (bom / "receipts.json").write_bytes(b"\xef\xbb\xbf" + (bom / "receipts.json").read_bytes())
    for directory in (bom, tmp_path / "absent"):
        completed = run_cli(str(directory), cwd=tmp_path)
        assert completed.returncode == 1
        assert completed.stdout.startswith("INVALID: cannot load")
        assert completed.stderr == ""


# ---------------------------------------------------------------------------
# Pinned current behaviour (findings I1-I5). Semantics unchanged.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("section", "field"), REQUIRED_STRING_FIELDS)
@pytest.mark.parametrize("value", NON_STRING_JSON_VALUES, ids=repr)
def test_pinned_i1_non_string_required_field_is_accepted(
    tmp_path: Path, section: str, field: str, value: object
) -> None:
    # I1: the checks wrap the value in str(...), so JSON null becomes "None" and passes.
    result = assert_accepted(write_dir(tmp_path, with_field(section, field, value)))
    if field == "system_id":
        assert result["system_id"] == str(value)


@pytest.mark.parametrize("value", NON_STRING_JSON_VALUES, ids=repr)
def test_pinned_i1_non_string_framework_native_runtime_is_accepted(
    tmp_path: Path, value: object
) -> None:
    receipts = valid_receipts()
    for receipt in receipts:
        receipt["system_output"]["framework_native_runtime"] = value
    assert_accepted(write_dir(tmp_path, receipts=receipts))


def test_pinned_i1_null_system_id_is_reported_as_the_string_none(tmp_path: Path) -> None:
    directory = write_dir(tmp_path, with_field("system", "system_id", None))
    completed = run_cli(str(directory), cwd=tmp_path)
    assert completed.returncode == 0
    assert json.loads(completed.stdout)["system_id"] == "None"


I2_CASES = [
    (section, field, value)
    for section, field in REQUIRED_STRING_FIELDS
    if (section, field) != ("system", "system_id")
    for value in ("replace-me", " replace-me ", "replace-me-or-none")
    # The exact placeholder handle is rejected (see the holds tests above).
    if not (field == "github_handle" and value == "replace-me")
]


@pytest.mark.parametrize(("section", "field", "value"), I2_CASES)
def test_pinned_i2_placeholder_value_is_accepted(
    tmp_path: Path, section: str, field: str, value: str
) -> None:
    assert_accepted(write_dir(tmp_path, with_field(section, field, value)))


def test_pinned_i2_template_with_three_fields_changed_is_format_valid(tmp_path: Path) -> None:
    # The unedited templates, except the handle, the system ID, the independence flag and a
    # decision per receipt. Every other "replace-me" placeholder stays.
    submission = json.loads((CHALLENGE / "submission-template.json").read_text("utf-8"))
    submission["submitter"]["github_handle"] = "octo-submitter"
    submission["submitter"]["independent_from_evidencebound"] = True
    submission["system"]["system_id"] = "demo-system"
    receipts = json.loads((CHALLENGE / "receipt-template.json").read_text("utf-8"))
    for receipt in receipts:
        receipt["system_output"]["decision"] = "hold"
    serialized = json.dumps([submission, receipts])
    assert serialized.count("replace-me") >= 40  # 46 with the current templates
    assert_accepted(write_dir(tmp_path, submission, receipts))


def _i3_cases() -> list[tuple[str, bytes | None, bytes | None, type[BaseException]]]:
    def sub(mutate: Any) -> bytes:
        submission = valid_submission()
        mutate(submission)
        return json.dumps(submission).encode()

    def rec(mutate: Any) -> bytes:
        receipts = valid_receipts()
        mutate(receipts)
        return json.dumps(receipts).encode()

    latin1 = json.dumps(valid_submission()).replace("demo-system", "démo").encode("latin-1")
    utf16 = json.dumps(valid_receipts()).encode("utf-16")
    return [
        (
            "permission-list",
            sub(lambda s: s["submitter"].__setitem__("permission_to_publish", ["full"])),
            None,
            TypeError,
        ),
        (
            "permission-object",
            sub(lambda s: s["submitter"].__setitem__("permission_to_publish", {})),
            None,
            TypeError,
        ),
        (
            "decision-list",
            None,
            rec(lambda r: r[4]["system_output"].__setitem__("decision", ["hold"])),
            TypeError,
        ),
        (
            "decision-object",
            None,
            rec(lambda r: r[4]["system_output"].__setitem__("decision", {"d": "hold"})),
            TypeError,
        ),
        ("submission-latin-1", latin1, None, UnicodeDecodeError),
        ("receipts-utf-16", None, utf16, UnicodeDecodeError),
        ("submission-deep-nesting", b"[" * 100_000 + b"]" * 100_000, None, RecursionError),
        ("receipts-deep-nesting", None, b"[" * 100_000 + b"]" * 100_000, RecursionError),
    ]


@pytest.mark.parametrize(
    ("raw_submission", "raw_receipts", "error"),
    [(s, r, e) for _, s, r, e in _i3_cases()],
    ids=[name for name, _, _, _ in _i3_cases()],
)
def test_pinned_i3_malformed_input_escapes_as_uncaught_exception(
    tmp_path: Path,
    raw_submission: bytes | None,
    raw_receipts: bytes | None,
    error: type[BaseException],
) -> None:
    directory = write_dir(
        tmp_path / "sub", raw_submission=raw_submission, raw_receipts=raw_receipts
    )
    with pytest.raises(error) as info:
        validator.validate_submission_directory(directory)
    assert not isinstance(info.value, validator.SubmissionValidationError)

    # Fails closed, but not with the documented report: no INVALID line, a traceback instead.
    completed = run_cli(str(directory), cwd=tmp_path)
    assert completed.returncode == 1
    assert completed.stdout == ""
    assert "Traceback" in completed.stderr
    assert error.__name__ in completed.stderr


@pytest.mark.parametrize("token", ["NaN", "Infinity", "-Infinity"])
def test_pinned_i4_non_standard_json_constants_are_accepted(tmp_path: Path, token: str) -> None:
    raw = json.dumps(valid_submission()).replace('"retries": 0', f'"retries": {token}')
    assert token in raw
    receipts = json.dumps(valid_receipts()).replace('"action": null', f'"action": {token}', 1)
    assert token in receipts
    assert_accepted(
        write_dir(tmp_path, raw_submission=raw.encode(), raw_receipts=receipts.encode())
    )


def test_pinned_i4_duplicate_keys_keep_the_last_value(tmp_path: Path) -> None:
    body = json.dumps(valid_submission())[1:]
    wrong_first = '{"challenge_version": "not-this-challenge", ' + body
    assert_accepted(write_dir(tmp_path / "a", raw_submission=wrong_first.encode()))

    right_first = body[:-1] + ', "challenge_version": "not-this-challenge"}'
    assert_invalid(
        write_dir(tmp_path / "b", raw_submission=("{" + right_first).encode()),
        "challenge_version",
    )

    receipts = json.dumps(valid_receipts())
    first_receipt_start = receipts.index("{")
    dup_decision = (
        receipts[: first_receipt_start + 1]
        + '"system_output": {"decision": "go"}, '
        + receipts[first_receipt_start + 1 :]
    )
    assert_accepted(write_dir(tmp_path / "c", raw_receipts=dup_decision.encode()))


def test_pinned_i5_directory_path_is_not_compared_with_the_submission(tmp_path: Path) -> None:
    # README: files go under submissions/<github-handle>/<system-id>/. The validator never
    # compares the path with submitter.github_handle or system.system_id.
    directory = write_dir(tmp_path / "someone-else" / "another-system")
    result = assert_accepted(directory)
    assert result["system_id"] == "demo-system"


def test_pinned_i5_extra_files_in_the_submission_directory_are_ignored(tmp_path: Path) -> None:
    # README: "exactly two files". Extra files, including executable ones, are not reported.
    directory = write_dir(tmp_path / "octo-submitter" / "demo-system")
    (directory / "run.sh").write_text("echo hi\n", encoding="utf-8")
    (directory / "notes").mkdir()
    (directory / "notes" / "secrets.env").write_text("TOKEN=x\n", encoding="utf-8")
    assert_accepted(directory)


def test_pinned_i5_disclosure_fields_are_not_checked(tmp_path: Path) -> None:
    # README eligibility: repository/version/commit and model/provider/version (or "none")
    # are disclosed. The validator does not look at these fields.
    submission = valid_submission()
    for key in ("system_name", "version", "repository_or_artifact", "commit_or_digest"):
        del submission["system"][key]
    for key in ("model_provider", "model", "model_version_or_snapshot", "languages"):
        del submission["implementation"][key]
    del submission["artifacts"]
    assert_accepted(write_dir(tmp_path, submission))
