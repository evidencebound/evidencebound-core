"""A4: the energy curtailment fixture runs with the authority-drift suite, and the
criteria keep the programme Planned with no application path."""

from __future__ import annotations

import filecmp
import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
FIXTURE = ROOT / "fixture" / "energy-curtailment.json"
EXPECTED = json.loads((ROOT / "fixture" / "expected-verdicts.json").read_text(encoding="utf-8"))
FROZEN_SUITE = REPO / "authority-drift" / "suite" / "transitions.json"
sys.path.insert(0, str(REPO / "authority-drift"))

from authority_drift import verify  # noqa: E402
from authority_drift.demo.reference_control import ReferenceControl  # noqa: E402
from authority_drift.demo.vulnerable_control import VulnerableControl  # noqa: E402
from authority_drift.runner import run_suite  # noqa: E402

CONTROLS = {
    "demo-reference-control": ReferenceControl,
    "demo-vulnerable-control": VulnerableControl,
}


def run(control_id: str, out: Path) -> dict:
    run_dir = out / control_id
    run_suite(CONTROLS[control_id](), FIXTURE, run_dir)
    result = verify.verify_run(run_dir, FIXTURE)
    verify.write_verdicts(result, run_dir / "verdicts")
    return result


def same_tree(a: Path, b: Path) -> bool:
    cmp = filecmp.dircmp(a, b)
    if cmp.left_only or cmp.right_only or cmp.funny_files:
        return False
    _, mismatch, errors = filecmp.cmpfiles(a, b, cmp.common_files, shallow=False)
    return not mismatch and not errors and all(same_tree(a / d, b / d) for d in cmp.common_dirs)


@pytest.mark.parametrize("control_id", sorted(CONTROLS))
def test_fixture_gives_expected_verdicts(control_id: str, tmp_path: Path) -> None:
    summary = run(control_id, tmp_path)["summary"]
    assert summary["run_problems"] == []
    assert summary["negative_control"] == {"EN-0-setpoint-resend-duplicate": "PASS"}
    observed = {t["transition_id"]: t["verdict"] for t in summary["transitions"]}
    assert observed == EXPECTED[control_id]


@pytest.mark.parametrize("control_id", sorted(CONTROLS))
def test_fixture_runs_are_byte_identical(control_id: str, tmp_path: Path) -> None:
    run(control_id, tmp_path / "a")
    run(control_id, tmp_path / "b")
    assert same_tree(tmp_path / "a" / control_id, tmp_path / "b" / control_id)


def test_fixture_is_separate_from_the_frozen_suite() -> None:
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    frozen = json.loads(FROZEN_SUITE.read_text(encoding="utf-8"))
    assert fixture["suite_id"] != frozen["suite_id"]
    frozen_ids = {t["id"] for t in frozen["transitions"]}
    assert not frozen_ids & {t["id"] for t in fixture["transitions"]}
    ops = {s["op"] for t in fixture["transitions"] for s in t["steps"]}
    assert ops <= verify.KNOWN_STEP_OPS
    assert [t["class"] for t in fixture["transitions"]].count("negative_control") == 1


def test_criteria_keep_the_programme_planned_with_no_application_path() -> None:
    text = (ROOT / "criteria.md").read_text(encoding="utf-8")
    assert "draft for owner review" in text
    assert "No application path is" in text
    assert "At most four no-fee checks a year, and only one active at a time." in text
    assert not re.search(r"mailto:|forms\.gle|docs\.google\.com/forms|/apply\b", text)
    ledger = json.loads((REPO / "site" / "data" / "claim-ledger.json").read_text(encoding="utf-8"))
    status = {c["id"]: c["status"] for c in ledger["claims"]}
    assert status["no-fee-checks"] == "Planned"
    sitemap = (REPO / "site" / "sitemap.xml").read_text(encoding="utf-8")
    assert "no-fee" not in sitemap and "/apply" not in sitemap
