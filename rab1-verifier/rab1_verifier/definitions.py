"""Frozen RAB-1 definitions, as restated in ``frozen/rab1-v1.json``."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

DEFAULT_DEFINITIONS = Path(__file__).resolve().parent / "frozen" / "rab1-v1.json"


def load_definitions(path: Path = DEFAULT_DEFINITIONS) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("benchmark_id") != "RAB-1":
        raise ValueError(f"{path} is not a RAB-1 definitions file")
    return data


def definitions_digest(definitions: dict[str, Any]) -> str:
    """SHA-256 of the canonical JSON form, so the value is the same on every OS."""
    canonical = json.dumps(definitions, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def frozen_run_by_name(definitions: dict[str, Any], name: str) -> dict[str, Any]:
    for run in definitions.get("frozen_runs", []):
        if run["name"] == name:
            return dict(run)
    raise ValueError(f"unknown frozen run: {name}")


def frozen_run_claimed_by(definitions: dict[str, Any], run_dir: Path) -> dict[str, Any] | None:
    """The frozen run whose source identity the run manifest claims, if any.

    A run that claims the identity of a frozen run is held to that run's pinned
    evidence manifest. The claim is read before the evidence is trusted; a run
    that drops the claim no longer carries the frozen identity in its verdict.
    """
    try:
        manifest = json.loads((run_dir / "run-manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(manifest, dict):
        return None
    for run in definitions.get("frozen_runs", []):
        if (
            manifest.get("source_ref") == run["source_ref"]
            or manifest.get("source_sha") == run["source_sha"]
        ):
            return dict(run)
    return None
