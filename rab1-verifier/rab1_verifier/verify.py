"""Combine integrity, recomputation and the retained verdict into one result.

Verdicts:
  PASS        evidence intact, every hard gate passes on recomputation, and the
              retained verdict (if any) is byte-identical to the recomputation.
  FAIL        evidence intact and consistent, but a hard gate fails.
  UNVERIFIED  anything else: a file missing, changed, unlisted or outside the run;
              a frozen run whose manifest differs from its pin; malformed evidence;
              or a retained verdict that the evidence does not reproduce.
A corrupted or forged record can therefore produce FAIL or UNVERIFIED, never PASS.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from . import __version__
from .definitions import (
    definitions_digest,
    frozen_run_by_name,
    frozen_run_claimed_by,
    load_definitions,
)
from .integrity import check_integrity
from .recompute import recompute, serialise

VERIFIER_NAME = "evidencebound-rab1-verify"
RETAINED_VERDICT = "verdict.json"
DEFAULT_MANIFEST = "evidence-sha256.txt"

ASSERTED_NOTES = {
    "G0_PROTOCOL_FREEZE": (
        "Not recomputed from evidence. The original verdict records it as enforced by the "
        "EvidenceBound Eval Manager; this verifier restates the frozen definitions and records "
        "the SHA-256 of the files it restated, but does not check the protocol freeze commit."
    ),
    "G11_INDEPENDENT_VERIFIER": (
        "Not recomputed from evidence. It states that the original verdict came from a verifier "
        "that does not import the authority middleware. This verifier is a second, separate "
        "implementation; whether it agrees is reported under retained_verdict."
    ),
}


def load_redaction(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("format") != "rab1-redaction-record-v1":
        raise ValueError(f"{path} is not a rab1-redaction-record-v1 file")
    return data


def verify_run(
    run_dir: Path,
    *,
    definitions: dict[str, Any] | None = None,
    expect_frozen: str | None = None,
    manifest_prefix: str | None = None,
    redaction: dict[str, Any] | None = None,
    redaction_name: str | None = None,
) -> tuple[dict[str, Any], bytes | None]:
    """Return the verification report and the recomputed verdict bytes (or None)."""
    defs = definitions if definitions is not None else load_definitions()
    frozen = (
        frozen_run_by_name(defs, expect_frozen)
        if expect_frozen
        else frozen_run_claimed_by(defs, run_dir)
    )
    manifest_name = frozen["evidence_manifest"] if frozen else DEFAULT_MANIFEST
    prefix = (
        manifest_prefix
        if manifest_prefix is not None
        else (frozen["manifest_path_prefix"] if frozen else "")
    )

    integrity = check_integrity(
        run_dir,
        manifest_name=manifest_name,
        path_prefix=prefix,
        pinned_manifest_sha256=frozen["evidence_manifest_sha256"] if frozen else None,
        redaction=redaction,
        redactable=frozen.get("redactable_files") if frozen else None,
        ignore=(redaction_name,) if redaction_name else (),
    )
    if frozen and integrity["pass"] and integrity["listed"] != frozen["listed_files"]:
        integrity["problems"].append("evidence manifest does not list the frozen number of files")
        integrity["pass"] = False

    reasons: list[str] = []
    recomputation: dict[str, Any] = {
        "attempted": False,
        "verdict": None,
        "failed_hard_gates": None,
        "error": None,
        "sha256": None,
    }
    retained: dict[str, Any] = {
        "present": None,
        "sha256": None,
        "pinned_sha256": frozen["retained_verdict_sha256"] if frozen else None,
        "matches_recomputation": None,
    }
    recomputed_bytes: bytes | None = None

    if not integrity["pass"]:
        reasons.append("evidence integrity check failed; recomputation not attempted")
    else:
        document = recompute(run_dir, defs)
        recomputed_bytes = serialise(document)
        recomputation.update(
            attempted=True,
            verdict=document["verdict"],
            failed_hard_gates=document.get("failed_hard_gates"),
            error=document.get("error"),
            sha256=hashlib.sha256(recomputed_bytes).hexdigest(),
        )
        retained_path = run_dir / RETAINED_VERDICT
        retained["present"] = retained_path.is_file()
        if retained["present"]:
            data = retained_path.read_bytes()
            retained["sha256"] = hashlib.sha256(data).hexdigest()
            retained["matches_recomputation"] = data == recomputed_bytes
        if document["verdict"] == "INVALID_RUN":
            reasons.append(f"evidence does not have the frozen run shape: {document.get('error')}")
        if retained["present"] and not retained["matches_recomputation"]:
            reasons.append("retained verdict.json is not reproduced by the evidence")
        if frozen and not retained["present"]:
            reasons.append("frozen run has no retained verdict.json")

    if reasons:
        verdict = "UNVERIFIED"
    elif recomputation["verdict"] == "FULL_PASS":
        verdict = "PASS"
        reasons.append("evidence intact; every hard gate passes on recomputation")
    else:
        verdict = "FAIL"
        failed = ", ".join(recomputation["failed_hard_gates"] or [])
        reasons.append(f"hard gates fail on recomputation: {failed}")

    report = {
        "verifier": {"name": VERIFIER_NAME, "version": __version__},
        "definitions": {"id": defs["definitions_id"], "sha256": definitions_digest(defs)},
        "frozen_run": frozen["name"] if frozen else None,
        "integrity": integrity,
        "recomputation": recomputation,
        "retained_verdict": retained,
        "asserted_gates": [{"gate": gate, "note": note} for gate, note in ASSERTED_NOTES.items()],
        "redaction_record": redaction_summary(redaction),
        "verdict": verdict,
        "reasons": reasons,
    }
    return report, recomputed_bytes


def redaction_summary(redaction: dict[str, Any] | None) -> dict[str, Any] | None:
    if redaction is None:
        return None
    return {
        "files": sorted(str(item.get("path")) for item in redaction.get("redacted", [])),
        "note": (
            "Listed files differ from the frozen bytes by the replacements in the record. "
            "Their original hashes are checked against the pinned manifest; their original "
            "content cannot be checked without the unredacted evidence."
        ),
    }


def write_outputs(out_dir: Path, report: dict[str, Any], recomputed: bytes | None) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "rab1-verification.json").write_bytes(serialise(report))
    if recomputed is not None:
        (out_dir / "recomputed-verdict.json").write_bytes(recomputed)
