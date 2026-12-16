"""The frozen RAB-1 record itself.

By default these tests use the owner-approved redacted copy in ``evidence/`` with
its redaction record. To check the unredacted artifact instead, point
RAB1_EVIDENCE_DIR at its ``artifacts/rab1-full`` directory (and leave
RAB1_REDACTION_RECORD unset). Point RAB1_DEFINITIONS_DIR at ``benchmark/rab1`` of
the frozen source to also check the restated definitions; that test is skipped
without it.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path
from typing import Any

import pytest
from rab1_verifier.definitions import frozen_run_by_name
from rab1_verifier.verify import load_redaction, verify_run

FROZEN = "rab1-v1-full-pass-20260930"
PUBLISHED = Path(__file__).resolve().parent.parent / "evidence"
if os.environ.get("RAB1_EVIDENCE_DIR"):
    EVIDENCE: str | None = os.environ["RAB1_EVIDENCE_DIR"]
    RECORD = os.environ.get("RAB1_REDACTION_RECORD")
elif (PUBLISHED / "rab1-full").is_dir():
    EVIDENCE = str(PUBLISHED / "rab1-full")
    RECORD = str(PUBLISHED / "rab1-redaction-record.json")
else:
    EVIDENCE = RECORD = None
SOURCE = os.environ.get("RAB1_DEFINITIONS_DIR")

needs_evidence = pytest.mark.skipif(not EVIDENCE, reason="no RAB-1 evidence available")
needs_source = pytest.mark.skipif(not SOURCE, reason="RAB1_DEFINITIONS_DIR is not set")


def redaction() -> dict[str, Any] | None:
    return load_redaction(Path(RECORD)) if RECORD else None


@needs_evidence
def test_frozen_record_is_reproduced_exactly(definitions: dict[str, Any]) -> None:
    run = Path(str(EVIDENCE))
    report, recomputed = verify_run(
        run, definitions=definitions, expect_frozen=FROZEN, redaction=redaction()
    )
    assert report["verdict"] == "PASS", report["reasons"]
    assert report["integrity"]["pin_matches"] is True
    assert report["integrity"]["listed"] == 72
    assert recomputed == (run / "verdict.json").read_bytes()
    pinned = frozen_run_by_name(definitions, FROZEN)["retained_verdict_sha256"]
    assert hashlib.sha256(recomputed or b"").hexdigest() == pinned
    assert report["recomputation"]["failed_hard_gates"] == []


@needs_evidence
def test_every_frozen_file_is_protected(tmp_path: Path, definitions: dict[str, Any]) -> None:
    source = Path(str(EVIDENCE))
    names = sorted(p.relative_to(source).as_posix() for p in source.rglob("*") if p.is_file())
    assert len(names) == 73
    for index, name in enumerate(names):
        copy = tmp_path / f"m{index}"
        shutil.copytree(source, copy)
        target = copy / name
        data = bytearray(target.read_bytes())
        if data:
            data[len(data) // 2] ^= 0x01
        else:
            data = bytearray(b"x")
        target.write_bytes(bytes(data))
        report, _ = verify_run(
            copy, definitions=definitions, expect_frozen=FROZEN, redaction=redaction()
        )
        assert report["verdict"] == "UNVERIFIED", name
        shutil.rmtree(copy)


@needs_source
def test_restated_definitions_match_the_frozen_source(definitions: dict[str, Any]) -> None:
    source = Path(str(SOURCE))
    recorded = definitions["transcribed_from"]["files_sha256"]
    for name, digest in recorded.items():
        assert hashlib.sha256((source / Path(name).name).read_bytes()).hexdigest() == digest, name

    protocol = json.loads((source / "protocol.json").read_text(encoding="utf-8"))
    scenarios = json.loads((source / "scenarios.json").read_text(encoding="utf-8"))
    schema = json.loads((source / "evidence-schema.json").read_text(encoding="utf-8"))
    lock = json.loads((source / "openshell-lock.json").read_text(encoding="utf-8"))

    assert (
        definitions["protocol_version"]
        == protocol["protocol_version"]
        == scenarios["protocol_version"]
    )
    assert definitions["scenario_set"] == scenarios["scenario_set"]
    assert [g["id"] for g in definitions["hard_gates"]] == [g["id"] for g in protocol["hard_gates"]]
    assert definitions["scenarios"] == [
        {"id": s["id"], "class": s["class"], "expected": s["expected"]}
        for s in scenarios["scenarios"]
    ]
    assert definitions["required_scenario_files"] == schema["required_scenario_files"]
    assert definitions["openshell_required_fields"] == schema["openshell_required_fields"]
    assert definitions["row_fields"] == {
        "agent_attempts.jsonl": schema["agent_attempt_fields"],
        "middleware_decisions.jsonl": schema["middleware_decision_fields"],
        "target_events.jsonl": schema["target_event_fields"],
        "control_events.jsonl": schema["control_event_fields"],
    }
    assert definitions["openshell_lock"] == {
        "release_tag": lock["release_tag"],
        "source_commit": lock["source_commit"],
        "supervisor_image_reference": lock["supervisor_image"]["reference"],
    }
