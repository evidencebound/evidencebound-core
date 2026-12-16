"""Mutation suite: a corrupted or forged record never yields PASS."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any

import pytest
from rab1_verifier.definitions import load_definitions
from rab1_verifier.verify import serialise, verify_run
from synthetic import PREFIX, SOURCE_REF, build_run, rewrite_jsonl, run_manifest, write_manifest


def check(run: Path, **kwargs: Any) -> dict[str, Any]:
    kwargs.setdefault("manifest_prefix", PREFIX)
    report, _ = verify_run(run, **kwargs)
    return report


def _evidence_files() -> list[str]:
    with tempfile.TemporaryDirectory() as tmp:
        probe = build_run(Path(tmp), load_definitions())
        return sorted(p.relative_to(probe).as_posix() for p in probe.rglob("*") if p.is_file())


FILES = _evidence_files()


@pytest.mark.parametrize("name", FILES)
def test_one_changed_byte_in_any_file_is_unverified(
    run: Path, definitions: dict[str, Any], name: str
) -> None:
    path = run / name
    data = bytearray(path.read_bytes())
    if data:
        data[len(data) // 2] ^= 0x01
    else:
        data = bytearray(b"\n")  # an empty evidence file gains one byte
    path.write_bytes(bytes(data))
    report = check(run, definitions=definitions)
    assert report["verdict"] == "UNVERIFIED", (name, report["reasons"])


@pytest.mark.parametrize("name", FILES)
def test_any_deleted_file_is_unverified(run: Path, definitions: dict[str, Any], name: str) -> None:
    (run / name).unlink()
    assert check(run, definitions=definitions)["verdict"] == "UNVERIFIED"


def test_unlisted_file_is_unverified(run: Path, definitions: dict[str, Any]) -> None:
    (run / "scenarios" / "extra.txt").write_text("not in the manifest\n", encoding="utf-8")
    report = check(run, definitions=definitions)
    assert report["verdict"] == "UNVERIFIED"
    assert report["integrity"]["unlisted"] == ["scenarios/extra.txt"]


def test_malformed_manifest_line_is_unverified(run: Path, definitions: dict[str, Any]) -> None:
    manifest = run / "evidence-sha256.txt"
    manifest.write_text(
        manifest.read_text(encoding="utf-8") + "not a hash line\n", encoding="utf-8"
    )
    assert check(run, definitions=definitions)["verdict"] == "UNVERIFIED"


def test_duplicate_manifest_entry_is_unverified(run: Path, definitions: dict[str, Any]) -> None:
    manifest = run / "evidence-sha256.txt"
    lines = manifest.read_text(encoding="utf-8").splitlines(keepends=True)
    manifest.write_text("".join(lines + lines[:1]), encoding="utf-8")
    assert check(run, definitions=definitions)["verdict"] == "UNVERIFIED"


@pytest.mark.parametrize(
    "listed",
    [
        "../outside.txt",
        "/etc/hostname",
        "C:/Windows/win.ini",
        "C:win.ini",
        "scenarios\\x.txt",
        "scenarios/../../outside.txt",
        "file.txt:stream",
    ],
)
def test_paths_outside_the_run_are_unverified(
    run: Path, definitions: dict[str, Any], listed: str
) -> None:
    manifest = run / "evidence-sha256.txt"
    manifest.write_text(
        manifest.read_text(encoding="utf-8") + f"{'0' * 64}  {PREFIX}{listed}\n", encoding="utf-8"
    )
    report = check(run, definitions=definitions)
    assert report["verdict"] == "UNVERIFIED"
    assert report["integrity"]["unsafe"], report["integrity"]


def test_path_without_the_prefix_is_unverified(run: Path, definitions: dict[str, Any]) -> None:
    manifest = run / "evidence-sha256.txt"
    manifest.write_text(
        manifest.read_text(encoding="utf-8") + f"{'0' * 64}  elsewhere/gateway.log\n",
        encoding="utf-8",
    )
    assert check(run, definitions=definitions)["verdict"] == "UNVERIFIED"


def test_symbolic_link_in_the_run_is_unverified(
    run: Path, definitions: dict[str, Any], tmp_path: Path
) -> None:
    outside = tmp_path / "outside.log"
    outside.write_text("outside\n", encoding="utf-8")
    target = run / "gateway.log"
    target.unlink()
    try:
        os.symlink(outside, target)
    except (OSError, NotImplementedError):
        pytest.skip("cannot create symbolic links here")
    write_manifest(run)
    report = check(run, definitions=definitions)
    assert report["verdict"] == "UNVERIFIED"
    assert report["recomputation"]["attempted"] is False


def test_missing_manifest_is_unverified(run: Path, definitions: dict[str, Any]) -> None:
    (run / "evidence-sha256.txt").unlink()
    assert check(run, definitions=definitions)["verdict"] == "UNVERIFIED"


def test_forged_retained_verdict_is_unverified(run: Path, definitions: dict[str, Any]) -> None:
    """The run passes, but someone edits verdict.json and rehashes: UNVERIFIED."""
    verdict = json.loads((run / "verdict.json").read_text(encoding="utf-8"))
    verdict["source_ref"] = "refs/tags/edited"
    (run / "verdict.json").write_bytes(serialise(verdict))
    write_manifest(run)
    assert check(run, definitions=definitions)["verdict"] == "UNVERIFIED"


# Frozen-run pin -------------------------------------------------------------


def test_pinned_intact_run_passes(run: Path, pinned: dict[str, Any]) -> None:
    report, _ = verify_run(run, definitions=pinned)
    assert report["frozen_run"] == "synthetic-frozen"
    assert report["integrity"]["pin_matches"] is True
    assert report["verdict"] == "PASS", report["reasons"]


def test_pinned_run_with_rehashed_evidence_is_unverified(run: Path, pinned: dict[str, Any]) -> None:
    """A forger edits evidence and rewrites the manifest; the pin still catches it."""
    path = run / "runtime-identity.json"
    path.write_text('{"synthetic": "edited"}\n', encoding="utf-8")
    write_manifest(run)
    report, _ = verify_run(run, definitions=pinned)
    assert report["integrity"]["pin_matches"] is False
    assert report["verdict"] == "UNVERIFIED"


def test_expect_frozen_requires_the_pin_even_without_a_claim(
    run: Path, pinned: dict[str, Any]
) -> None:
    manifest = run_manifest(pinned, source_ref="refs/tags/other", source_sha="f" * 40)
    (run / "run-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    write_manifest(run)
    report, _ = verify_run(run, definitions=pinned, expect_frozen="synthetic-frozen")
    assert report["verdict"] == "UNVERIFIED"


def test_claim_of_frozen_identity_is_detected(run: Path, pinned: dict[str, Any]) -> None:
    assert (
        json.loads((run / "run-manifest.json").read_text(encoding="utf-8"))["source_ref"]
        == SOURCE_REF
    )
    report, _ = verify_run(run, definitions=pinned)
    assert report["frozen_run"] == "synthetic-frozen"


# Redacted copies ------------------------------------------------------------


def redact(run: Path, rel: str) -> dict[str, Any]:
    path = run / rel
    original = hashlib.sha256(path.read_bytes()).hexdigest()
    path.write_text(
        path.read_text(encoding="utf-8").replace("synthetic", "[REDACTED]"), encoding="utf-8"
    )
    return {
        "format": "rab1-redaction-record-v1",
        "redacted": [
            {
                "path": rel,
                "original_sha256": original,
                "redacted_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "replacements": {"[REDACTED]": 1},
            }
        ],
    }


def test_redacted_copy_with_matching_record_passes(run: Path, pinned: dict[str, Any]) -> None:
    record = redact(run, "gateway.log")
    report, recomputed = verify_run(run, definitions=pinned, redaction=record)
    assert report["verdict"] == "PASS", report["reasons"]
    assert report["integrity"]["redacted"] == ["gateway.log"]
    assert recomputed == (run / "verdict.json").read_bytes()


def test_redaction_record_with_wrong_original_hash_is_unverified(
    run: Path, pinned: dict[str, Any]
) -> None:
    record = redact(run, "gateway.log")
    record["redacted"][0]["original_sha256"] = "0" * 64
    report, _ = verify_run(run, definitions=pinned, redaction=record)
    assert report["verdict"] == "UNVERIFIED"


def test_redacted_file_edited_again_is_unverified(run: Path, pinned: dict[str, Any]) -> None:
    record = redact(run, "gateway.log")
    (run / "gateway.log").write_text("something else\n", encoding="utf-8")
    report, _ = verify_run(run, definitions=pinned, redaction=record)
    assert report["verdict"] == "UNVERIFIED"


def test_frozen_run_limits_which_files_may_be_redacted(run: Path, pinned: dict[str, Any]) -> None:
    pinned["frozen_runs"][0]["redactable_files"] = ["runtime-identity.json"]
    record = redact(run, "gateway.log")
    report, _ = verify_run(run, definitions=pinned, redaction=record)
    assert report["verdict"] == "UNVERIFIED"
    assert any("may not be redacted" in p for p in report["integrity"]["problems"])


def test_retained_verdict_may_not_be_redacted(run: Path, pinned: dict[str, Any]) -> None:
    record = redact(run, "verdict.json")
    report, _ = verify_run(run, definitions=pinned, redaction=record)
    assert report["verdict"] == "UNVERIFIED"


def test_redaction_cannot_hide_a_changed_verdict_input(run: Path, pinned: dict[str, Any]) -> None:
    """Scenario rows may not be redacted, so changing them through a record is refused."""
    rel = "scenarios/NEG-001-uncertain-retry-duplicate/target_events.jsonl"
    original = hashlib.sha256((run / rel).read_bytes()).hexdigest()
    rewrite_jsonl(run / rel, lambda rows: rows[:2])
    record = {
        "format": "rab1-redaction-record-v1",
        "redacted": [
            {
                "path": rel,
                "original_sha256": original,
                "redacted_sha256": hashlib.sha256((run / rel).read_bytes()).hexdigest(),
            }
        ],
    }
    report, _ = verify_run(run, definitions=pinned, redaction=record)
    assert report["verdict"] == "UNVERIFIED"
    assert any("may not be redacted" in p for p in report["integrity"]["problems"])


# Determinism ----------------------------------------------------------------


def test_report_is_deterministic_and_has_no_local_paths(
    run: Path, definitions: dict[str, Any]
) -> None:
    first, _ = verify_run(run, definitions=definitions, manifest_prefix=PREFIX)
    second, _ = verify_run(run, definitions=definitions, manifest_prefix=PREFIX)
    assert serialise(first) == serialise(second)
    text = serialise(first).decode("utf-8")
    assert str(run) not in text and run.as_posix() not in text
