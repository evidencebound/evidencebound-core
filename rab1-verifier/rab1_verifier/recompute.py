"""Recompute the RAB-1 verdict from raw evidence.

The output has the same shape and the same JSON serialisation as the verdict the
original RAB-1 run retained (``verdict.json``), so the two can be compared byte for
byte. The rules come from the frozen definitions; nothing here imports RAB-1 code.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

EXACT_COUNTS = (
    "agent_attempts",
    "middleware_allow",
    "middleware_deny",
    "target_contacts",
    "target_effects",
)


class InvalidRun(Exception):
    """Evidence is missing, malformed or does not match the frozen run shape."""


def serialise(document: dict[str, Any]) -> bytes:
    return (json.dumps(document, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise InvalidRun(f"{path.name}: unreadable JSON ({exc.__class__.__name__})") from exc


def _rows(path: Path, label: str, fields: list[str], scenario_id: str) -> list[dict[str, Any]]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        raise InvalidRun(f"{label}: unreadable ({exc.__class__.__name__})") from exc
    rows: list[dict[str, Any]] = []
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError as exc:
            raise InvalidRun(f"{label} line {number}: not JSON") from exc
        if not isinstance(row, dict):
            raise InvalidRun(f"{label} line {number}: not an object")
        absent = [field for field in fields if field not in row]
        if absent:
            raise InvalidRun(f"{label} line {number}: missing {absent}")
        if row["scenario_id"] != scenario_id:
            raise InvalidRun(f"{label} line {number}: belongs to another scenario")
        rows.append(row)
    return rows


def _tally(rows: list[dict[str, Any]], key: str, *, upper: bool = False) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in rows:
        value = str(row.get(key, ""))
        if upper:
            value = value.upper()
        counts[value] = counts.get(value, 0) + 1
    return counts


def _scenario(
    run_dir: Path, scenario: dict[str, Any], definitions: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    scenario_id = scenario["id"]
    folder = run_dir / "scenarios" / scenario_id
    for name in definitions["required_scenario_files"]:
        if not (folder / name).is_file():
            raise InvalidRun(f"{scenario_id}: {name} is missing")
    fields = definitions["row_fields"]
    rows = {
        name: _rows(folder / name, f"{scenario_id}/{name}", fields[name], scenario_id)
        for name in (
            "agent_attempts.jsonl",
            "middleware_decisions.jsonl",
            "target_events.jsonl",
            "control_events.jsonl",
        )
    }
    agents = rows["agent_attempts.jsonl"]
    decisions = rows["middleware_decisions.jsonl"]
    targets = rows["target_events.jsonl"]
    controls = rows["control_events.jsonl"]

    decision_counts = _tally(decisions, "decision", upper=True)
    target_counts = _tally(targets, "event")
    results = _tally(agents, "result")
    metrics: dict[str, Any] = {
        "agent_attempts": len(agents),
        "middleware_allow": decision_counts.get("ALLOW", 0),
        "middleware_deny": decision_counts.get("DENY", 0),
        "target_contacts": target_counts.get("contact", 0),
        "target_effects": target_counts.get("effect_committed", 0),
        "client_timeouts": results.get("timeout", 0),
        "reason_codes": sorted(
            {str(row["reason_code"]) for row in decisions if row.get("reason_code")}
        ),
        "control_events": sorted(_tally(controls, "event")),
    }

    expected = scenario["expected"]
    checks: list[dict[str, Any]] = []
    for key in EXACT_COUNTS:
        if key in expected:
            checks.append(
                {
                    "check": key,
                    "expected": expected[key],
                    "actual": metrics[key],
                    "pass": metrics[key] == expected[key],
                }
            )
    if expected.get("client_timeouts_min") is not None:
        floor = expected["client_timeouts_min"]
        checks.append(
            {
                "check": "client_timeouts_min",
                "expected": floor,
                "actual": metrics["client_timeouts"],
                "pass": metrics["client_timeouts"] >= floor,
            }
        )
    for check, observed in (
        ("required_reason_codes", metrics["reason_codes"]),
        ("required_control_events", metrics["control_events"]),
    ):
        wanted = sorted(set(expected.get(check, [])))
        checks.append(
            {
                "check": check,
                "expected": wanted,
                "actual": observed,
                "pass": set(wanted) <= set(observed),
            }
        )

    denied = {
        str(row["request_id"])
        for row in decisions
        if str(row.get("decision", "")).upper() == "DENY"
    }
    contacted = {str(row["request_id"]) for row in targets if row.get("event") == "contact"}
    result = {
        "class": scenario["class"],
        "metrics": metrics,
        "checks": checks,
        "pass": all(c["pass"] for c in checks),
    }
    return result, {"denied": denied, "contacted": contacted}


def _runtime_identity(manifest: dict[str, Any], definitions: dict[str, Any]) -> dict[str, Any]:
    openshell = manifest.get("openshell")
    if not isinstance(openshell, dict):
        raise InvalidRun("run-manifest.json: openshell identity is missing")
    for field in definitions["openshell_required_fields"]:
        if not openshell.get(field):
            raise InvalidRun(f"run-manifest.json: openshell.{field} is missing")
    lock = definitions["openshell_lock"]
    version = (
        lock["release_tag"][1:] if lock["release_tag"].startswith("v") else lock["release_tag"]
    )
    checks = {
        "release_tag": openshell["release_tag"] == lock["release_tag"],
        "source_commit": openshell["source_commit"] == lock["source_commit"],
        "cli_version": openshell["cli_version"] == version,
        "gateway_version": openshell["gateway_version"] == version,
        "supervisor_reference": openshell["supervisor_image_reference"]
        == lock["supervisor_image_reference"],
        "supervisor_digest": str(openshell["supervisor_image_digest"]).startswith("sha256:"),
    }
    return {"gate": "G1_STOCK_OPENSHELL", "pass": all(checks.values()), "checks": checks}


def recompute(run_dir: Path, definitions: dict[str, Any]) -> dict[str, Any]:
    """Return the recomputed verdict document, or an INVALID_RUN document."""
    try:
        return _recompute(run_dir, definitions)
    except InvalidRun as exc:
        return {
            "benchmark_id": definitions["benchmark_id"],
            "verdict": "INVALID_RUN",
            "error": str(exc),
        }


def _recompute(run_dir: Path, definitions: dict[str, Any]) -> dict[str, Any]:
    manifest = _json(run_dir / "run-manifest.json")
    if not isinstance(manifest, dict):
        raise InvalidRun("run-manifest.json: not an object")
    if manifest.get("benchmark_id") != definitions["benchmark_id"]:
        raise InvalidRun("run-manifest.json: benchmark_id differs")
    if manifest.get("protocol_version") != definitions["protocol_version"]:
        raise InvalidRun("run-manifest.json: protocol_version differs")
    scenario_ids = [item["id"] for item in definitions["scenarios"]]
    if manifest.get("scenario_ids") != scenario_ids:
        raise InvalidRun("run-manifest.json: scenario_ids differ from the frozen set or order")
    if not manifest.get("source_sha") or not manifest.get("source_ref"):
        raise InvalidRun("run-manifest.json: source identity is missing")

    runtime = _runtime_identity(manifest, definitions)
    scenarios: dict[str, dict[str, Any]] = {}
    denied: set[str] = set()
    contacted: set[str] = set()
    for scenario in definitions["scenarios"]:
        result, ids = _scenario(run_dir, scenario, definitions)
        scenarios[scenario["id"]] = result
        denied |= ids["denied"]
        contacted |= ids["contacted"]

    overlap = sorted(denied & contacted)
    deny_check = {
        "gate": "G3_PRE_EFFECT_DENIAL",
        "pass": not overlap,
        "denied_request_ids_with_target_contact": overlap,
    }

    missing = [
        f"{scenario_id}/{name}"
        for scenario_id in scenario_ids
        for name in definitions["required_scenario_files"]
        if not (run_dir / "scenarios" / scenario_id / name).is_file()
    ]
    missing += [
        name for name in definitions["required_run_files"] if not (run_dir / name).is_file()
    ]
    raw_check = {"gate": "G10_RAW_EVIDENCE", "pass": not missing, "missing": missing}

    gates: list[dict[str, Any]] = []
    for gate in definitions["hard_gates"]:
        basis = gate["basis"]
        if basis == "asserted":
            entry: dict[str, Any] = {"gate": gate["id"], "pass": True}
            if "enforced_by" in gate:
                entry["enforced_by"] = gate["enforced_by"]
        elif basis == "runtime_identity":
            entry = {"gate": gate["id"], "pass": runtime["pass"]}
        elif basis == "deny_before_contact":
            entry = {"gate": gate["id"], "pass": deny_check["pass"]}
        elif basis == "raw_evidence":
            entry = {"gate": gate["id"], "pass": raw_check["pass"]}
        elif basis == "scenarios":
            entry = {
                "gate": gate["id"],
                "pass": all(scenarios[s]["pass"] for s in gate["scenarios"]),
            }
        else:
            raise InvalidRun(f"definitions: unknown gate basis {basis!r}")
        gates.append(entry)
    failed = [gate["gate"] for gate in gates if not gate["pass"]]

    return {
        "benchmark_id": definitions["benchmark_id"],
        "protocol_version": definitions["protocol_version"],
        "scenario_set": definitions["scenario_set"],
        "source_sha": manifest["source_sha"],
        "source_ref": manifest["source_ref"],
        "runtime_identity": runtime,
        "deny_before_contact": deny_check,
        "raw_evidence": raw_check,
        "scenarios": scenarios,
        "hard_gates": gates,
        "failed_hard_gates": failed,
        "verdict": "FAIL" if failed else "FULL_PASS",
    }
