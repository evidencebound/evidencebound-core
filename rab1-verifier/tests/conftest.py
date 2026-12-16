from __future__ import annotations

import copy
import sys
from pathlib import Path
from typing import Any

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

from rab1_verifier.definitions import load_definitions  # noqa: E402
from synthetic import PREFIX, SOURCE_REF, SOURCE_SHA, build_run  # noqa: E402


@pytest.fixture
def definitions() -> dict[str, Any]:
    return load_definitions()


@pytest.fixture
def run(tmp_path: Path, definitions: dict[str, Any]) -> Path:
    return build_run(tmp_path, definitions)


@pytest.fixture
def pinned(definitions: dict[str, Any], run: Path) -> dict[str, Any]:
    """Definitions with a frozen-run pin for the synthetic run."""
    import hashlib

    defs = copy.deepcopy(definitions)
    manifest = (run / "evidence-sha256.txt").read_bytes()
    listed = sum(1 for line in manifest.decode().splitlines() if line.strip())
    defs["frozen_runs"] = [
        {
            "name": "synthetic-frozen",
            "source_ref": SOURCE_REF,
            "source_sha": SOURCE_SHA,
            "evidence_manifest": "evidence-sha256.txt",
            "manifest_path_prefix": PREFIX,
            "evidence_manifest_sha256": hashlib.sha256(manifest).hexdigest(),
            "listed_files": listed,
            "retained_verdict_sha256": hashlib.sha256(
                (run / "verdict.json").read_bytes()
            ).hexdigest(),
        }
    ]
    return defs
