"""The two verifiers a package can name, loaded from this repository.

Only verifier modules are imported here: ``authority_drift.verify`` (which has
no runtime imports of its own package) and ``rab1_verifier``. The runner, the
adapters and the demo controls are never imported during verification.
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import ModuleType
from typing import Any

REPO = Path(__file__).resolve().parents[2]
AUTHORITY_DRIFT = REPO / "authority-drift"
RAB1 = REPO / "rab1-verifier"
BUNDLED_DEFINITION = AUTHORITY_DRIFT / "suite" / "transitions.json"

KIND_AUTHORITY_DRIFT = "authority-drift"
KIND_RAB1 = "rab1"
KINDS = (KIND_AUTHORITY_DRIFT, KIND_RAB1)


def _ensure_path(path: Path) -> None:
    text = str(path)
    if text not in sys.path:
        sys.path.insert(0, text)


def authority_drift_verify() -> ModuleType:
    _ensure_path(AUTHORITY_DRIFT)
    from authority_drift import verify

    module: ModuleType = verify
    return module


def rab1_verify() -> ModuleType:
    _ensure_path(RAB1)
    from rab1_verifier import verify

    module: ModuleType = verify
    return module


def verifier_versions() -> dict[str, str]:
    ad = authority_drift_verify()
    rab1 = rab1_verify()
    import rab1_verifier

    return {
        str(ad.VERIFIER_NAME): str(ad.VERIFIER_VERSION),
        str(rab1.VERIFIER_NAME): str(rab1_verifier.__version__),
    }


def verify_authority_drift(run_dir: Path, definition: Path) -> dict[str, Any]:
    """Recompute verdicts; report whether they are byte-identical to the retained ones."""
    verify = authority_drift_verify()
    result = verify.verify_run(run_dir, definition)
    differing = verify.compare_verdicts(result, run_dir / "verdicts")
    summary = result["summary"]
    return {
        "verdicts": {tid: record["verdict"] for tid, record in sorted(result["verdicts"].items())},
        "counts": summary["counts"],
        "negative_control": summary["negative_control"],
        "run_problems": summary["run_problems"],
        "adapter": summary["adapter"],
        "suite": {"id": summary["suite_id"], "version": summary["suite_version"]},
        "retained_verdicts_differ": differing,
    }


def verify_rab1(run_dir: Path, frozen_run: str, record: Path | None) -> dict[str, Any]:
    verify = rab1_verify()
    redaction = verify.load_redaction(record) if record else None
    report, _ = verify.verify_run(run_dir, expect_frozen=frozen_run, redaction=redaction)
    return {
        "verdict": report["verdict"],
        "recomputed": report["recomputation"]["verdict"],
        "retained_matches": report["retained_verdict"]["matches_recomputation"],
        "reasons": report["reasons"],
        "redacted_files": report["integrity"]["redacted"],
    }
