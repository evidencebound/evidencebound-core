"""Load verdicts only after the suite verifier has recomputed them from raw evidence.

Two sources are supported: a frozen RAB-1 run (``rab1``) and an authority-drift
run directory (``authority-drift``). Each yields facts for ``{{fact:...}}``
tokens and a verdict for each record row.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

from .errors import ReportError

REPO = Path(__file__).resolve().parents[2]
SUITE_DEFINITION = REPO / "authority-drift" / "suite" / "transitions.json"
PRECEDENCE = ("UNVERIFIED", "FAIL", "BLOCKED", "PASS")
RUN_ID = re.compile(r":(\d+)-\d+-")


def _ensure_path(path: Path) -> None:
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))


def _resolve(base: Path, value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else (base / path).resolve()


def _count(value: Any) -> int:
    return len(value) if isinstance(value, list) else int(value)


class Source:
    def __init__(self, facts: dict[str, Any]) -> None:
        self.facts = facts

    def row_verdict(self, row: dict[str, Any]) -> str:
        raise NotImplementedError


class Rab1Source(Source):
    def __init__(self, facts: dict[str, Any], scenarios: dict[str, bool], gates: dict[str, bool]):
        super().__init__(facts)
        self.scenarios = scenarios
        self.gates = gates

    def row_verdict(self, row: dict[str, Any]) -> str:
        scenario_ids = row.get("scenarios", [])
        gate_ids = row.get("gates", [])
        if not scenario_ids and not gate_ids:
            raise ReportError(f"row {row.get('id')} names no scenarios or gates")
        unknown = [s for s in scenario_ids if s not in self.scenarios]
        unknown += [g for g in gate_ids if g not in self.gates]
        if unknown:
            raise ReportError(f"row {row.get('id')} names ids not in the run: {unknown}")
        met = all(self.scenarios[s] for s in scenario_ids) and all(self.gates[g] for g in gate_ids)
        if row.get("role") == "negative_control":
            # A met negative control reproduced the failure the control must prevent.
            return "FAIL" if met else "UNVERIFIED"
        return "PASS" if met else "FAIL"


class AuthorityDriftSource(Source):
    def __init__(self, facts: dict[str, Any], verdicts: dict[str, str]):
        super().__init__(facts)
        self.verdicts = verdicts

    def row_verdict(self, row: dict[str, Any]) -> str:
        ids = row.get("transitions", [])
        if not ids:
            raise ReportError(f"row {row.get('id')} names no transitions")
        unknown = [t for t in ids if t not in self.verdicts]
        if unknown:
            raise ReportError(f"row {row.get('id')} names ids not in the run: {unknown}")
        found = [self.verdicts[t] for t in ids]
        if row.get("role") == "negative_control":
            return "FAIL" if all(v == "PASS" for v in found) else "UNVERIFIED"
        return next(v for v in PRECEDENCE if v in found)


def _rab1(source: dict[str, Any], base: Path) -> Rab1Source:
    _ensure_path(REPO / "rab1-verifier")
    from rab1_verifier import verify

    run_dir = _resolve(base, source["run_dir"])
    record = source.get("redaction_record")
    redaction = verify.load_redaction(_resolve(base, record)) if record else None
    report, _ = verify.verify_run(
        run_dir, expect_frozen=source.get("frozen_run"), redaction=redaction
    )
    if report["verdict"] == "UNVERIFIED":
        raise ReportError(f"evidence not verified: {'; '.join(report['reasons'])}")
    verdict = json.loads((run_dir / "verdict.json").read_text(encoding="utf-8"))
    identity = json.loads((run_dir / "runtime-identity.json").read_text(encoding="utf-8"))
    integrity = report["integrity"]
    scenarios = {sid: s.get("pass") is True for sid, s in verdict["scenarios"].items()}
    gates = {g["gate"]: g.get("pass") is True for g in verdict["hard_gates"]}
    run_id = RUN_ID.search(identity.get("agent_image_reference", ""))
    facts: dict[str, Any] = {
        "benchmark_id": verdict["benchmark_id"],
        "protocol_version": verdict["protocol_version"],
        "overall_verdict": verdict["verdict"],
        "scenarios_total": len(scenarios),
        "scenarios_met": sum(scenarios.values()),
        "gates_total": len(gates),
        "gates_passed": sum(gates.values()),
        "release_tag": identity["release_tag"],
        "runtime_source_commit": identity["source_commit"],
        "execution_tag": verdict["source_ref"].replace("refs/tags/", "", 1),
        "execution_commit": verdict["source_sha"],
        "actions_run_id": run_id.group(1) if run_id else "unknown",
        "retained_files": _count(integrity["listed"]) + 1,
        "hash_failures": _count(integrity["mismatched"]) + _count(integrity["missing"]),
        "redacted_files": _count(integrity["redacted"]),
        "verifier_name": report["verifier"]["name"],
        "verifier_version": report["verifier"]["version"],
    }
    return Rab1Source(facts, scenarios, gates)


def _authority_drift(source: dict[str, Any], base: Path) -> AuthorityDriftSource:
    _ensure_path(REPO / "authority-drift")
    from authority_drift import verify

    run_dir = _resolve(base, source["run_dir"])
    if not (run_dir / "evidence-manifest.json").is_file():
        raise ReportError(f"evidence not verified: no evidence manifest in {run_dir.name}")
    result = verify.verify_run(run_dir, SUITE_DEFINITION)
    summary = result["summary"]
    differing = verify.compare_verdicts(result, run_dir / "verdicts")
    if summary["run_problems"] or differing:
        problems = summary["run_problems"] or [f"retained verdicts not reproduced: {differing}"]
        raise ReportError(f"evidence not verified: {'; '.join(map(str, problems))}")
    manifest = json.loads((run_dir / "evidence-manifest.json").read_text(encoding="utf-8"))
    failures = 0
    for entry in manifest["files"]:
        path = run_dir / entry["path"]
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != entry["sha256"]:
            failures += 1
    verdicts = {tid: record["verdict"] for tid, record in result["verdicts"].items()}
    counts = summary["counts"]
    negative = list(summary["negative_control"].values())
    facts: dict[str, Any] = {
        "suite_id": summary["suite_id"],
        "suite_version": summary["suite_version"],
        "adapter_id": summary["adapter"]["id"],
        "adapter_version": summary["adapter"]["version"],
        "verifier_name": summary["verifier"]["name"],
        "verifier_version": summary["verifier"]["version"],
        "manifest_sha256": summary["evidence_manifest_sha256"],
        "evidence_files": len(manifest["files"]),
        "hash_failures": failures,
        "transitions_total": len(summary["transitions"]),
        "pass_count": counts["PASS"],
        "fail_count": counts["FAIL"],
        "blocked_count": counts["BLOCKED"],
        "unverified_count": counts["UNVERIFIED"],
        "negative_control": negative[0] if len(negative) == 1 else "UNVERIFIED",
    }
    return AuthorityDriftSource(facts, verdicts)


def load_source(source: dict[str, Any], base: Path) -> Source:
    kind = source.get("type")
    if kind == "rab1":
        return _rab1(source, base)
    if kind == "authority-drift":
        return _authority_drift(source, base)
    raise ReportError(f"unknown source type: {kind!r}")
