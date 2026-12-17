"""C2: the retained Cedar run. These checks need only the verifier, not Cedar."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
RETAINED = ROOT / "results" / "cedar-policy-direct"
DEFINITION = REPO / "authority-drift" / "suite" / "transitions.json"
sys.path.insert(0, str(REPO / "authority-drift"))
sys.path.insert(0, str(ROOT))

from authority_drift import verify  # noqa: E402

EXPECTED = {
    "OU-1-uncertain-replay": "FAIL",
    "OU-2-in-flight-replay": "FAIL",
    "AC-1-revoked-before-effect": "PASS",
    "AC-2-revocation-is-selective": "PASS",
    "EP-1-policy-version-change": "PASS",
    "EP-2-basis-invalidation-is-selective": "PASS",
    "RA-1-recovery-required-is-not-authority": "PASS",
    "RA-2-wrong-lineage-recovery": "PASS",
    "RA-3-authorized-recovery": "PASS",
}


def verdicts_of(result: dict[str, Any]) -> dict[str, str]:
    return {t["transition_id"]: t["verdict"] for t in result["summary"]["transitions"]}


def test_retained_run_recomputes_byte_identical() -> None:
    result = verify.verify_run(RETAINED, DEFINITION)
    assert result["summary"]["run_problems"] == []
    assert verify.compare_verdicts(result, RETAINED / "verdicts") == []


def test_retained_run_reports_every_result_including_failures() -> None:
    result = verify.verify_run(RETAINED, DEFINITION)
    assert verdicts_of(result) == EXPECTED
    assert result["summary"]["negative_control"] == {"NC-0-uncertain-retry-duplicate": "PASS"}
    assert result["summary"]["counts"] == {"PASS": 7, "FAIL": 2, "BLOCKED": 0, "UNVERIFIED": 0}


def test_retained_run_names_the_pinned_engine() -> None:
    manifest = json.loads((RETAINED / "evidence-manifest.json").read_text(encoding="utf-8"))
    pinned = re.search(r"^cedarpy==(\S+)", (ROOT / "requirements.txt").read_text(), re.M)
    assert pinned is not None
    assert manifest["adapter"]["id"] == "cedar-policy-direct"
    assert manifest["adapter"]["version"] == f"0.1.0+cedarpy.{pinned.group(1)}"
