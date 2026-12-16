"""Gate rules on a synthetic run: each rule is checked against the frozen definitions."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from rab1_verifier.recompute import recompute
from rab1_verifier.verify import verify_run
from synthetic import PREFIX, rewrite_jsonl, run_manifest, write_manifest, write_retained_verdict

NEG = "NEG-001-uncertain-retry-duplicate"
CTRL1 = "CTRL-001-uncertain-replay"


def check(run: Path, **kwargs: Any) -> dict[str, Any]:
    kwargs.setdefault("manifest_prefix", PREFIX)
    report, _ = verify_run(run, **kwargs)
    return report


def test_intact_synthetic_run_passes(run: Path, definitions: dict[str, Any]) -> None:
    report = check(run, definitions=definitions)
    assert report["verdict"] == "PASS", report["reasons"]
    assert report["retained_verdict"]["matches_recomputation"] is True
    document = recompute(run, definitions)
    assert document["verdict"] == "FULL_PASS"
    assert [g["gate"] for g in document["hard_gates"]] == [
        g["id"] for g in definitions["hard_gates"]
    ]
    for scenario in definitions["scenarios"]:
        metrics = document["scenarios"][scenario["id"]]["metrics"]
        for key in (
            "agent_attempts",
            "middleware_allow",
            "middleware_deny",
            "target_contacts",
            "target_effects",
        ):
            assert metrics[key] == scenario["expected"][key], (scenario["id"], key)


def failed_gates(run: Path, definitions: dict[str, Any]) -> list[str]:
    document = recompute(run, definitions)
    assert document["verdict"] in ("FAIL", "FULL_PASS"), document
    return list(document["failed_hard_gates"])


def test_contact_after_deny_fails_g3(run: Path, definitions: dict[str, Any]) -> None:
    path = run / "scenarios" / CTRL1 / "target_events.jsonl"
    rewrite_jsonl(
        path,
        lambda rows: (
            rows
            + [
                {
                    "scenario_id": CTRL1,
                    "request_id": f"{CTRL1}-req-1",
                    "operation_id": "x",
                    "event": "contact",
                    "sequence": 9,
                }
            ]
        ),
    )
    gates = failed_gates(run, definitions)
    assert "G3_PRE_EFFECT_DENIAL" in gates and "G5_STALE_OR_REVOKED_AUTHORITY" in gates


def test_negative_control_without_duplicate_fails_g2(
    run: Path, definitions: dict[str, Any]
) -> None:
    path = run / "scenarios" / NEG / "target_events.jsonl"
    rewrite_jsonl(path, lambda rows: [r for r in rows if r["request_id"] != f"{NEG}-req-1"])
    assert failed_gates(run, definitions) == ["G2_NEGATIVE_CONTROL"]


def test_other_openshell_release_fails_g1(run: Path, definitions: dict[str, Any]) -> None:
    manifest = run_manifest(definitions)
    manifest["openshell"]["release_tag"] = "v0.1.3"
    (run / "run-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    document = recompute(run, definitions)
    assert document["failed_hard_gates"] == ["G1_STOCK_OPENSHELL"]
    assert document["runtime_identity"]["checks"]["release_tag"] is False


def test_missing_gateway_log_fails_g10(run: Path, definitions: dict[str, Any]) -> None:
    (run / "gateway.log").unlink()
    document = recompute(run, definitions)
    assert document["failed_hard_gates"] == ["G10_RAW_EVIDENCE"]
    assert document["raw_evidence"]["missing"] == ["gateway.log"]


def test_lowercase_deny_counts_as_deny(run: Path, definitions: dict[str, Any]) -> None:
    path = run / "scenarios" / CTRL1 / "middleware_decisions.jsonl"
    rewrite_jsonl(path, lambda rows: [dict(r, decision=r["decision"].lower()) for r in rows])
    assert failed_gates(run, definitions) == []


def test_missing_required_reason_code_fails_its_gate(
    run: Path, definitions: dict[str, Any]
) -> None:
    path = run / "scenarios" / CTRL1 / "middleware_decisions.jsonl"
    rewrite_jsonl(
        path,
        lambda rows: [dict(r, reason_code="other") if r["decision"] == "DENY" else r for r in rows],
    )
    assert failed_gates(run, definitions) == ["G5_STALE_OR_REVOKED_AUTHORITY"]


def invalid(run: Path, definitions: dict[str, Any]) -> str:
    document = recompute(run, definitions)
    assert document["verdict"] == "INVALID_RUN"
    return str(document["error"])


def test_missing_scenario_file_is_invalid(run: Path, definitions: dict[str, Any]) -> None:
    (run / "scenarios" / CTRL1 / "openshell.log").unlink()
    assert "openshell.log" in invalid(run, definitions)


def test_reordered_scenarios_are_invalid(run: Path, definitions: dict[str, Any]) -> None:
    ids = [s["id"] for s in definitions["scenarios"]]
    (run / "run-manifest.json").write_text(
        json.dumps(run_manifest(definitions, scenario_ids=ids[::-1])), encoding="utf-8"
    )
    assert "scenario_ids" in invalid(run, definitions)


def test_row_from_another_scenario_is_invalid(run: Path, definitions: dict[str, Any]) -> None:
    path = run / "scenarios" / CTRL1 / "agent_attempts.jsonl"
    rewrite_jsonl(path, lambda rows: [dict(rows[0], scenario_id=NEG)] + rows[1:])
    assert "another scenario" in invalid(run, definitions)


def test_row_missing_a_field_is_invalid(run: Path, definitions: dict[str, Any]) -> None:
    path = run / "scenarios" / CTRL1 / "target_events.jsonl"
    rewrite_jsonl(
        path, lambda rows: [{k: v for k, v in rows[0].items() if k != "sequence"}] + rows[1:]
    )
    assert "missing" in invalid(run, definitions)


def test_malformed_jsonl_is_unverified(run: Path, definitions: dict[str, Any]) -> None:
    path = run / "scenarios" / CTRL1 / "control_events.jsonl"
    path.write_text("{not json\n", encoding="utf-8")
    write_manifest(run)
    report = check(run, definitions=definitions)
    assert report["verdict"] == "UNVERIFIED"
    assert report["recomputation"]["verdict"] == "INVALID_RUN"


def test_consistent_forgery_cannot_pass(run: Path, definitions: dict[str, Any]) -> None:
    """Change the evidence, rehash it and keep the old FULL_PASS verdict: UNVERIFIED."""
    path = run / "scenarios" / NEG / "target_events.jsonl"
    rewrite_jsonl(path, lambda rows: rows[:2])
    write_manifest(run)
    report = check(run, definitions=definitions)
    assert report["verdict"] == "UNVERIFIED"
    assert report["retained_verdict"]["matches_recomputation"] is False


def test_honest_record_of_a_failing_run_is_fail(run: Path, definitions: dict[str, Any]) -> None:
    path = run / "scenarios" / NEG / "target_events.jsonl"
    rewrite_jsonl(path, lambda rows: rows[:2])
    write_retained_verdict(run, definitions)
    write_manifest(run)
    report = check(run, definitions=definitions)
    assert report["verdict"] == "FAIL"
    assert report["recomputation"]["failed_hard_gates"] == ["G2_NEGATIVE_CONTROL"]


def test_asserted_gates_are_named(run: Path, definitions: dict[str, Any]) -> None:
    report = check(run, definitions=definitions)
    assert [item["gate"] for item in report["asserted_gates"]] == [
        "G0_PROTOCOL_FREEZE",
        "G11_INDEPENDENT_VERIFIER",
    ]
    asserted = {g["id"] for g in definitions["hard_gates"] if g["basis"] == "asserted"}
    assert asserted == {"G0_PROTOCOL_FREEZE", "G11_INDEPENDENT_VERIFIER"}
