from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
REPO = ROOT.parent
SAMPLE_SPEC = ROOT / "specs" / "sample-rab1.json"
SAMPLE_PAGE = REPO / "site" / "sample-report" / "index.html"
DEMO_SPEC = ROOT / "examples" / "demo-client.json"
DEMO_MAP = ROOT / "examples" / "demo-redaction-map.json"

sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(REPO / "authority-drift"))

from authority_drift.cli import main as drift_main  # noqa: E402


@pytest.fixture(scope="session")
def demo_runs(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("demo-runs")
    assert drift_main(["demo", "--out", str(out)]) == 0
    return out


@pytest.fixture()
def demo_spec(demo_runs: Path, tmp_path: Path) -> Path:
    """The demo client spec, pointed at freshly built demo runs."""
    spec = json.loads(DEMO_SPEC.read_text(encoding="utf-8"))
    spec["source"]["run_dir"] = str(demo_runs / "demo-vulnerable-control")
    path = tmp_path / "demo-client.json"
    path.write_text(json.dumps(spec), encoding="utf-8")
    return path


def edited(spec_path: Path, tmp_path: Path, edit) -> Path:  # type: ignore[no-untyped-def]
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    base = spec_path.parent
    source = spec["source"]
    for key in ("run_dir", "redaction_record"):
        if key in source and not Path(source[key]).is_absolute():
            source[key] = str((base / source[key]).resolve())
    edit(spec)
    path = tmp_path / f"edited-{len(list(tmp_path.iterdir()))}.json"
    path.write_text(json.dumps(spec), encoding="utf-8")
    return path
