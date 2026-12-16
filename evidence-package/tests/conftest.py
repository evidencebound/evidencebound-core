from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
REPO = ROOT.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(REPO / "authority-drift"))

from authority_drift.cli import main as drift_main  # noqa: E402
from evidence_package.build import build_package  # noqa: E402

DEMO_SCOPE = {
    "package_id": "test-demo",
    "scope": "Synthetic test package.",
    "limits": ["Test limit."],
    "not_claimed": ["Anything beyond this test."],
}


@pytest.fixture(scope="session")
def demo_runs(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("demo-runs")
    assert drift_main(["demo", "--out", str(out)]) == 0
    return out


def write_spec(directory: Path, runs: list[dict[str, str]], **extra: object) -> Path:
    spec = {**DEMO_SCOPE, **extra, "runs": runs}
    path = directory / "spec.json"
    path.write_text(json.dumps(spec), encoding="utf-8")
    return path


@pytest.fixture(scope="session")
def demo_package(demo_runs: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    work = tmp_path_factory.mktemp("demo-package")
    spec = write_spec(
        work,
        [
            {
                "name": "reference",
                "kind": "authority-drift",
                "source": str(demo_runs / "demo-reference-control"),
            },
            {
                "name": "vulnerable",
                "kind": "authority-drift",
                "source": str(demo_runs / "demo-vulnerable-control"),
            },
        ],
    )
    out = work / "demo.zip"
    build_package(spec, out)
    return out


@pytest.fixture(scope="session")
def rab1_package(tmp_path_factory: pytest.TempPathFactory) -> Path:
    work = tmp_path_factory.mktemp("rab1-package")
    evidence = REPO / "rab1-verifier" / "evidence"
    spec = write_spec(
        work,
        [
            {
                "name": "rab1",
                "kind": "rab1",
                "source": str(evidence / "rab1-full"),
                "frozen_run": "rab1-v1-full-pass-20260930",
                "redaction_record": str(evidence / "rab1-redaction-record.json"),
            }
        ],
    )
    out = work / "rab1.zip"
    build_package(spec, out)
    return out
