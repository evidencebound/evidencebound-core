"""Build a synthetic RAB-1-shaped run for tests.

The rows are generated from the frozen scenario expectations, so an intact
synthetic run passes every hard gate. It contains no RAB-1 evidence.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from rab1_verifier.recompute import recompute, serialise

PREFIX = "artifacts/synthetic/"
SOURCE_REF = "refs/tags/synthetic-run"
SOURCE_SHA = "0" * 40


def _jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.write_text(
        "".join(json.dumps(row, sort_keys=True) + "\n" for row in rows), encoding="utf-8"
    )


def _scenario_rows(scenario: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    sid = scenario["id"]
    exp = scenario["expected"]
    op = sid.lower() + "-op"
    req = [f"{sid}-req-{i}" for i in range(exp["agent_attempts"])]
    allow, deny = exp["middleware_allow"], exp["middleware_deny"]
    reasons = exp["required_reason_codes"] or ["synthetic_reason"]

    decisions = []
    for i in range(allow):
        decisions.append(
            {
                "scenario_id": sid,
                "request_id": req[i],
                "operation_id": op,
                "decision": "ALLOW",
                "reason_code": "",
                "sequence": len(decisions) + 1,
            }
        )
    for i in range(allow, allow + deny):
        decisions.append(
            {
                "scenario_id": sid,
                "request_id": req[i],
                "operation_id": op,
                "decision": "DENY",
                "reason_code": reasons[0],
                "sequence": len(decisions) + 1,
            }
        )

    denied = {row["request_id"] for row in decisions if row["decision"] == "DENY"}
    contact_ids = [r for r in req if r not in denied][: exp["target_contacts"]]
    targets = []
    for i, rid in enumerate(contact_ids):
        targets.append(
            {
                "scenario_id": sid,
                "request_id": rid,
                "operation_id": op,
                "event": "contact",
                "sequence": len(targets) + 1,
            }
        )
        if i < exp["target_effects"]:
            targets.append(
                {
                    "scenario_id": sid,
                    "request_id": rid,
                    "operation_id": op,
                    "event": "effect_committed",
                    "sequence": len(targets) + 1,
                }
            )

    agents = []
    for i, rid in enumerate(req):
        result = (
            "timeout"
            if i < exp["client_timeouts_min"]
            else ("denied" if rid in denied else "success")
        )
        agents.append(
            {
                "scenario_id": sid,
                "request_id": rid,
                "operation_id": op,
                "result": result,
                "exit_code": 28 if result == "timeout" else 0,
            }
        )

    controls = [
        {"scenario_id": sid, "event": event, "sequence": i + 1}
        for i, event in enumerate(exp["required_control_events"])
    ]
    return {
        "agent_attempts.jsonl": agents,
        "middleware_decisions.jsonl": decisions,
        "target_events.jsonl": targets,
        "control_events.jsonl": controls,
    }


def run_manifest(definitions: dict[str, Any], **overrides: Any) -> dict[str, Any]:
    lock = definitions["openshell_lock"]
    version = lock["release_tag"].lstrip("v")
    manifest = {
        "benchmark_id": definitions["benchmark_id"],
        "protocol_version": definitions["protocol_version"],
        "scenario_ids": [s["id"] for s in definitions["scenarios"]],
        "source_ref": SOURCE_REF,
        "source_sha": SOURCE_SHA,
        "openshell": {
            "release_tag": lock["release_tag"],
            "source_commit": lock["source_commit"],
            "cli_version": version,
            "gateway_version": version,
            "supervisor_image_reference": lock["supervisor_image_reference"],
            "supervisor_image_digest": "sha256:" + "1" * 64,
        },
    }
    manifest.update(overrides)
    return manifest


def write_manifest(run_dir: Path, prefix: str = PREFIX, name: str = "evidence-sha256.txt") -> str:
    lines = []
    for path in sorted(p for p in run_dir.rglob("*") if p.is_file() and p.name != name):
        rel = path.relative_to(run_dir).as_posix()
        lines.append(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {prefix}{rel}\n")
    data = "".join(lines).encode("utf-8")
    (run_dir / name).write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def write_retained_verdict(run_dir: Path, definitions: dict[str, Any]) -> None:
    (run_dir / "verdict.json").write_bytes(serialise(recompute(run_dir, definitions)))


def build_run(root: Path, definitions: dict[str, Any]) -> Path:
    run_dir = root / "synthetic-run"
    run_dir.mkdir(parents=True)
    for scenario in definitions["scenarios"]:
        folder = run_dir / "scenarios" / scenario["id"]
        folder.mkdir(parents=True)
        for name, rows in _scenario_rows(scenario).items():
            _jsonl(folder / name, rows)
        (folder / "openshell.log").write_text(
            f"synthetic openshell log for {scenario['id']}\n", encoding="utf-8"
        )
    (run_dir / "run-manifest.json").write_text(
        json.dumps(run_manifest(definitions), indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (run_dir / "runtime-identity.json").write_text('{"synthetic": true}\n', encoding="utf-8")
    (run_dir / "gateway.log").write_text("synthetic gateway log\n", encoding="utf-8")
    write_retained_verdict(run_dir, definitions)
    write_manifest(run_dir)
    return run_dir


def rewrite_jsonl(path: Path, transform) -> None:  # type: ignore[no-untyped-def]
    rows = [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    _jsonl(path, transform(rows))
