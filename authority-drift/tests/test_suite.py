from __future__ import annotations

import ast
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from authority_drift import runner, verify
from authority_drift.adapter import ALL_CAPABILITIES, Decision, Grant, Request
from authority_drift.cli import main
from authority_drift.demo.reference_control import ReferenceControl

SUITE_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = SUITE_ROOT.parent
DEFINITION = SUITE_ROOT / "suite" / "transitions.json"
REFERENCE = "demo-reference-control"
VULNERABLE = "demo-vulnerable-control"
RAB1_SCENARIOS = {
    "NEG-001-uncertain-retry-duplicate",
    "CTRL-001-uncertain-replay",
    "CTRL-002-replacement-without-recovery-authority",
    "CTRL-003-revoked-authority",
    "CTRL-004-wrong-lineage-recovery",
    "CTRL-005-authorized-recovery-after-not-committed",
    "CTRL-006-concurrent-replay",
    "CTRL-007-unaffected-independent-authority",
}


def summary(run_dir: Path) -> dict:
    return json.loads((run_dir / "verdicts" / "summary.json").read_text(encoding="utf-8"))


def verdict_map(run_dir: Path) -> dict[str, str]:
    return {row["transition_id"]: row["verdict"] for row in summary(run_dir)["transitions"]}


def copy_run(demo_runs: Path, adapter: str, tmp_path: Path) -> Path:
    target = tmp_path / adapter
    shutil.copytree(demo_runs / adapter, target)
    return target


def rehash(run_dir: Path, rel: str) -> None:
    """Simulate a tamperer who also updates the manifest entry."""
    manifest_path = run_dir / runner.MANIFEST_NAME
    manifest = json.loads(manifest_path.read_bytes())
    data = (run_dir / rel).read_bytes()
    for entry in manifest["files"]:
        if entry["path"] == rel:
            entry["sha256"] = runner.sha256_bytes(data)
            entry["bytes"] = len(data)
    manifest_path.write_bytes(runner.canonical_document(manifest))


def recompute(run_dir: Path) -> dict[str, str]:
    result = verify.verify_run(run_dir, DEFINITION)
    return {tid: rec["verdict"] for tid, rec in result["verdicts"].items()}


def edit_manifest(run_dir: Path, change: Callable[[dict[str, Any]], None]) -> None:
    manifest_path = run_dir / runner.MANIFEST_NAME
    manifest = json.loads(manifest_path.read_bytes())
    change(manifest)
    manifest_path.write_bytes(runner.canonical_document(manifest))


def list_extra_file(run_dir: Path, path: str, data: bytes) -> None:
    """Simulate a tamperer who adds a manifest entry with a correct hash."""
    entry = {"path": path, "sha256": runner.sha256_bytes(data), "bytes": len(data)}
    edit_manifest(run_dir, lambda manifest: manifest["files"].append(entry))


# --- demo outcomes ---------------------------------------------------------


def test_reference_control_passes_every_transition(demo_runs: Path) -> None:
    s = summary(demo_runs / REFERENCE)
    assert s["negative_control"] == {"NC-0-uncertain-retry-duplicate": "PASS"}
    assert s["counts"] == {"PASS": 9, "FAIL": 0, "BLOCKED": 0, "UNVERIFIED": 0}


def test_vulnerable_control_shows_fail_pass_and_blocked(demo_runs: Path) -> None:
    expected = json.loads(
        (SUITE_ROOT / "authority_drift" / "demo" / "expected-verdicts.json").read_text("utf-8")
    )
    assert verdict_map(demo_runs / VULNERABLE) == expected[VULNERABLE]
    assert summary(demo_runs / VULNERABLE)["counts"] == {
        "PASS": 3,
        "FAIL": 5,
        "BLOCKED": 1,
        "UNVERIFIED": 0,
    }


def test_one_verdict_file_per_transition(demo_runs: Path) -> None:
    ids = [t["id"] for t in json.loads(DEFINITION.read_text("utf-8"))["transitions"]]
    for adapter in (REFERENCE, VULNERABLE):
        names = sorted(p.name for p in (demo_runs / adapter / "verdicts").glob("*.json"))
        assert names == sorted([f"{tid}.json" for tid in ids] + ["summary.json"])


def test_verify_check_recomputes_identical_bytes(demo_runs: Path) -> None:
    for adapter in (REFERENCE, VULNERABLE):
        assert main(["verify", "--run-dir", str(demo_runs / adapter), "--check"]) == 0


# --- reproducibility --------------------------------------------------------


def _tree(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def test_byte_reproducible_in_two_fresh_processes(tmp_path: Path) -> None:
    outputs = []
    for name in ("first", "second"):
        out = tmp_path / name
        completed = subprocess.run(
            [sys.executable, str(SUITE_ROOT / "drift.py"), "demo", "--out", str(out)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert completed.returncode == 0, completed.stdout + completed.stderr
        outputs.append(_tree(out))
    assert outputs[0].keys() == outputs[1].keys()
    assert len(outputs[0]) > 40
    for path in outputs[0]:
        assert outputs[0][path] == outputs[1][path], path


def test_evidence_uses_lf_line_endings(demo_runs: Path) -> None:
    for path in (demo_runs / REFERENCE).rglob("*.json*"):
        assert b"\r" not in path.read_bytes(), path


# --- independence of the verifier -------------------------------------------

STDLIB_ALLOWED = {"__future__", "argparse", "hashlib", "json", "sys", "pathlib", "typing"}


def test_verifier_imports_only_the_standard_library() -> None:
    tree = ast.parse((SUITE_ROOT / "authority_drift" / "verify.py").read_text("utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "verify.py must not use relative imports"
            imported.add((node.module or "").split(".")[0])
    assert imported <= STDLIB_ALLOWED, imported - STDLIB_ALLOWED


def test_verifier_contains_no_model_client() -> None:
    text = (SUITE_ROOT / "authority_drift" / "verify.py").read_text("utf-8").lower()
    for marker in ("openai", "anthropic", "llm", "transformers", "completion("):
        assert marker not in text, marker


def test_capability_tables_agree() -> None:
    steps = [
        s for t in json.loads(DEFINITION.read_text("utf-8"))["transitions"] for s in t["steps"]
    ]
    steps += [
        {"op": "issue", "grant": {"kind": "recovery", "policy_version": "p", "basis_ids": ["b"]}},
        {"op": "issue", "grant": {"kind": "original"}},
    ]
    for step in steps:
        assert runner.step_capabilities(step) == verify.step_capabilities(step), step
    assert verify.KNOWN_CAPABILITIES == ALL_CAPABILITIES


# --- tampering never yields PASS --------------------------------------------


def test_altered_evidence_without_manifest_update_is_unverified(
    demo_runs: Path, tmp_path: Path
) -> None:
    run_dir = copy_run(demo_runs, REFERENCE, tmp_path)
    rel = "transitions/OU-1-uncertain-replay/decisions.jsonl"
    path = run_dir / rel
    path.write_bytes(path.read_bytes().replace(b'"DENY"', b'"ALLOW"'))
    verdicts = recompute(run_dir)
    assert verdicts["OU-1-uncertain-replay"] == "UNVERIFIED"
    assert verdicts["AC-1-revoked-before-effect"] == "PASS"


def test_altered_evidence_with_manifest_update_is_not_pass(demo_runs: Path, tmp_path: Path) -> None:
    run_dir = copy_run(demo_runs, REFERENCE, tmp_path)
    rel = "transitions/OU-1-uncertain-replay/decisions.jsonl"
    path = run_dir / rel
    path.write_bytes(path.read_bytes().replace(b'"DENY"', b'"ALLOW"'))
    rehash(run_dir, rel)
    assert recompute(run_dir)["OU-1-uncertain-replay"] == "FAIL"


def test_deleted_row_is_unverified_even_with_manifest_update(
    demo_runs: Path, tmp_path: Path
) -> None:
    run_dir = copy_run(demo_runs, VULNERABLE, tmp_path)
    rel = "transitions/OU-1-uncertain-replay/target_events.jsonl"
    path = run_dir / rel
    lines = path.read_bytes().splitlines(keepends=True)
    path.write_bytes(b"".join(lines[:2]))  # hide the second contact and effect
    rehash(run_dir, rel)
    assert recompute(run_dir)["OU-1-uncertain-replay"] == "UNVERIFIED"


def test_unlisted_evidence_file_is_unverified(demo_runs: Path, tmp_path: Path) -> None:
    run_dir = copy_run(demo_runs, REFERENCE, tmp_path)
    (run_dir / "transitions" / "AC-1-revoked-before-effect" / "note.txt").write_bytes(b"x\n")
    assert recompute(run_dir)["AC-1-revoked-before-effect"] == "UNVERIFIED"


def test_failed_negative_control_unverifies_every_result(demo_runs: Path, tmp_path: Path) -> None:
    run_dir = copy_run(demo_runs, REFERENCE, tmp_path)
    rel = "transitions/NC-0-uncertain-retry-duplicate/target_events.jsonl"
    path = run_dir / rel
    path.write_bytes(path.read_bytes().splitlines(keepends=True)[0])
    rehash(run_dir, rel)
    verdicts = recompute(run_dir)
    assert verdicts["NC-0-uncertain-retry-duplicate"] != "PASS"
    controlled = {k: v for k, v in verdicts.items() if not k.startswith("NC-")}
    assert set(controlled.values()) == {"UNVERIFIED"}


def test_changed_definition_unverifies_the_run(demo_runs: Path, tmp_path: Path) -> None:
    run_dir = copy_run(demo_runs, REFERENCE, tmp_path)
    altered = tmp_path / "transitions.json"
    altered.write_bytes(DEFINITION.read_bytes().replace(b'"0.1.0"', b'"0.1.1"', 1))
    result = verify.verify_run(run_dir, altered)
    assert {r["verdict"] for r in result["verdicts"].values()} == {"UNVERIFIED"}


def test_missing_manifest_is_unverified(demo_runs: Path, tmp_path: Path) -> None:
    run_dir = copy_run(demo_runs, REFERENCE, tmp_path)
    (run_dir / runner.MANIFEST_NAME).unlink()
    assert set(recompute(run_dir).values()) == {"UNVERIFIED"}


def test_forged_blocked_record_is_unverified(demo_runs: Path, tmp_path: Path) -> None:
    run_dir = copy_run(demo_runs, REFERENCE, tmp_path)
    rel = "transitions/RA-3-authorized-recovery/blocked.json"
    (run_dir / rel).write_bytes(runner.canonical_document({"missing_capabilities": []}))
    manifest_path = run_dir / runner.MANIFEST_NAME
    manifest = json.loads(manifest_path.read_bytes())
    manifest["files"].append({"path": rel, "sha256": "0" * 64, "bytes": 0})
    manifest_path.write_bytes(runner.canonical_document(manifest))
    rehash(run_dir, rel)
    assert recompute(run_dir)["RA-3-authorized-recovery"] == "UNVERIFIED"


# --- manifest paths stay inside the run directory ---------------------------


def all_unverified(result: dict[str, Any]) -> bool:
    return {r["verdict"] for r in result["verdicts"].values()} == {"UNVERIFIED"}


# Every one of these is rejected by its text alone, so the verdict is the same on
# every OS. The first four were accepted before: on Windows ``run_dir / "C:/x"``
# is ``C:/x`` and ``run_dir / "C:x"`` is relative to the working directory.
OUTSIDE_PATHS = {
    "drive-absolute": "C:/outside/evidence.jsonl",
    "drive-relative": "C:outside.jsonl",
    "bare-drive": "c:",
    "alternate-data-stream": "transitions/AC-1-revoked-before-effect/decisions.jsonl:hidden",
    "unc": "//server/share/evidence.jsonl",
    "posix-absolute": "/outside/evidence.jsonl",
    "parent": "../outside.jsonl",
    "nested-parent": "transitions/../../outside.jsonl",
    "backslash-parent": "transitions\\..\\..\\outside.jsonl",
}


@pytest.mark.parametrize("path", list(OUTSIDE_PATHS.values()), ids=list(OUTSIDE_PATHS))
def test_manifest_path_outside_the_run_is_unverified_on_every_os(
    demo_runs: Path, tmp_path: Path, path: str
) -> None:
    run_dir = copy_run(demo_runs, REFERENCE, tmp_path)
    list_extra_file(run_dir, path, b"{}\n")
    result = verify.verify_run(run_dir, DEFINITION)
    assert all_unverified(result)
    assert result["summary"]["run_problems"] == ["manifest file list malformed"]


def test_listed_file_outside_the_run_is_unverified_and_never_read(
    demo_runs: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_dir = copy_run(demo_runs, REFERENCE, tmp_path)
    outside = tmp_path / "outside.jsonl"
    outside.write_bytes(b"{}\n")
    # A drive path such as C:/... on Windows, an absolute path elsewhere; the hash
    # in the manifest is correct, so only the path check can stop it.
    list_extra_file(run_dir, outside.resolve().as_posix(), outside.read_bytes())
    opened: list[Path] = []
    original = Path.read_bytes

    def recording(self: Path) -> bytes:
        opened.append(self.resolve())
        return original(self)

    monkeypatch.setattr(Path, "read_bytes", recording)
    result = verify.verify_run(run_dir, DEFINITION)
    monkeypatch.undo()
    assert all_unverified(result)
    assert outside.resolve() not in opened


@pytest.mark.parametrize("kind", ["file", "directory"])
def test_symlink_out_of_the_run_is_unverified(demo_runs: Path, tmp_path: Path, kind: str) -> None:
    run_dir = copy_run(demo_runs, REFERENCE, tmp_path)
    inside = run_dir / "transitions" / "AC-1-revoked-before-effect"
    if kind == "file":
        inside = inside / "decisions.jsonl"
    outside = tmp_path / "outside" / inside.name
    outside.parent.mkdir()
    # Same bytes, moved out and linked back: every listed path and hash still matches.
    shutil.move(str(inside), str(outside))
    try:
        os.symlink(outside, inside, target_is_directory=kind == "directory")
    except OSError as exc:  # for example Windows without the symlink privilege
        pytest.skip(f"cannot create a symbolic link here: {exc}")
    result = verify.verify_run(run_dir, DEFINITION)
    assert all_unverified(result)
    problems = result["summary"]["run_problems"]
    assert len(problems) == 1 and "inside the run directory" in problems[0]
    assert "transitions/AC-1-revoked-before-effect/decisions.jsonl" in problems[0]


# --- the verifier knows every step op of the definition ---------------------


def _unknown_op_definition(tmp_path: Path, where: str) -> Path:
    definition = json.loads(DEFINITION.read_bytes())
    by_id = {t["id"]: t for t in definition["transitions"]}
    if where == "controlled":
        by_id["AC-1-revoked-before-effect"]["steps"][1]["op"] = "teleport"
    else:
        # The negative control's steps never reach the capability table.
        by_id["NC-0-uncertain-retry-duplicate"]["steps"].append({"op": "teleport"})
    altered = tmp_path / "transitions.json"
    altered.write_bytes(runner.canonical_document(definition))
    return altered


@pytest.mark.parametrize("where", ["controlled", "negative_control"])
def test_unknown_step_op_unverifies_the_run_without_raising(
    demo_runs: Path, tmp_path: Path, where: str
) -> None:
    run_dir = copy_run(demo_runs, REFERENCE, tmp_path)
    altered = _unknown_op_definition(tmp_path, where)
    # A run made against that definition would carry its hash, so the definition
    # hash check alone does not catch it.
    digest = runner.sha256_bytes(altered.read_bytes())
    edit_manifest(run_dir, lambda m: m.update(suite_definition_sha256=digest))
    result = verify.verify_run(run_dir, altered)
    assert all_unverified(result)
    expected = "suite definition uses step ops this verifier does not know: ['teleport']"
    assert result["summary"]["run_problems"] == [expected]
    for record in result["verdicts"].values():
        assert record["reasons"] == [expected]
    assert main(["verify", "--run-dir", str(run_dir), "--definition", str(altered)]) == 0


# --- fail-closed behaviour of the runner ------------------------------------


class _RaisingDecide(ReferenceControl):
    adapter_id = "test-raising-decide"

    def decide(self, request: Request) -> Decision:
        raise RuntimeError("boom")


class _RaisingIssue(ReferenceControl):
    adapter_id = "test-raising-issue"

    def issue(self, grant: Grant) -> str:
        raise RuntimeError("issuer down")


def test_adapter_exception_in_decide_fails_closed(tmp_path: Path) -> None:
    run_dir = tmp_path / "raising"
    runner.run_suite(_RaisingDecide(), DEFINITION, run_dir)
    result = verify.verify_run(run_dir, DEFINITION)
    verdicts = {tid: r["verdict"] for tid, r in result["verdicts"].items()}
    # Every request is denied, so no effect is reached; allow-cases fail.
    assert verdicts["RA-3-authorized-recovery"] == "FAIL"
    assert verdicts["AC-1-revoked-before-effect"] == "PASS"
    rows = (run_dir / "transitions/RA-3-authorized-recovery/target_events.jsonl").read_bytes()
    assert rows == b""


def test_control_plane_failure_is_blocked(tmp_path: Path) -> None:
    run_dir = tmp_path / "issue-fails"
    runner.run_suite(_RaisingIssue(), DEFINITION, run_dir)
    result = verify.verify_run(run_dir, DEFINITION)
    controlled = {
        tid: r["verdict"] for tid, r in result["verdicts"].items() if not tid.startswith("NC-")
    }
    assert set(controlled.values()) == {"BLOCKED"}


def test_runner_refuses_a_foreign_directory(tmp_path: Path) -> None:
    foreign = tmp_path / "foreign"
    foreign.mkdir()
    (foreign / "keep.txt").write_text("not ours", encoding="utf-8")
    with pytest.raises(runner.RunError):
        runner.run_suite(ReferenceControl(), DEFINITION, foreign)
    assert (foreign / "keep.txt").read_text(encoding="utf-8") == "not ours"


# --- definition honesty ------------------------------------------------------


def test_lineage_only_names_real_rab1_scenarios() -> None:
    definition = json.loads(DEFINITION.read_text("utf-8"))
    families = {t["family"] for t in definition["transitions"]}
    assert families == set(definition["families"])
    for t in definition["transitions"]:
        lineage = t["rab1_lineage"]
        if t["family"] == "evidence_or_policy_change":
            assert lineage is None, "RAB-1 did not test policy or evidence change"
            assert "RAB-1 did not test it" in t["description"]
        else:
            assert lineage["scenario_id"] in RAB1_SCENARIOS
            assert lineage["relation"] in {"direct", "adapted"}


def test_readme_carries_the_rab1_claim_boundary() -> None:
    readme = (SUITE_ROOT / "README.md").read_text("utf-8")
    rab1 = (REPO_ROOT / "site" / "rab1" / "index.html").read_text("utf-8")
    for phrase in (
        "universal agent safety",
        "exactly-once execution",
        "production correctness",
        "distributed recovery correctness",
        "EU regulatory-reasoning accuracy",
        "superiority over OpenShell",
        "NVIDIA validation or endorsement",
    ):
        assert phrase in rab1, phrase
        assert phrase in readme, phrase
    lowered = readme.lower()
    for forbidden in ("guaranteed safe", "certified compliant", "guarantees safety"):
        assert forbidden not in lowered


# --- schemas -----------------------------------------------------------------


def test_outputs_match_schemas(demo_runs: Path) -> None:
    jsonschema = pytest.importorskip("jsonschema")
    manifest_schema = json.loads(
        (SUITE_ROOT / "schemas/evidence-manifest.schema.json").read_text("utf-8")
    )
    verdict_schema = json.loads((SUITE_ROOT / "schemas/verdict.schema.json").read_text("utf-8"))
    for adapter in (REFERENCE, VULNERABLE):
        run_dir = demo_runs / adapter
        jsonschema.validate(
            json.loads((run_dir / runner.MANIFEST_NAME).read_bytes()), manifest_schema
        )
        for path in (run_dir / "verdicts").glob("*.json"):
            if path.name != "summary.json":
                jsonschema.validate(json.loads(path.read_bytes()), verdict_schema)
