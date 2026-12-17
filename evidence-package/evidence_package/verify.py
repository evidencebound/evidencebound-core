"""Verify an evidence package with nothing but the archive and this repository.

Package verdicts:
  VERIFIED    the archive is intact, every file matches SHA256SUMS, the verifier
              versions match, and every run's verdicts are recomputed from its raw
              evidence and are byte-identical to the verdicts the package retains.
  UNVERIFIED  anything else.
A verified package can hold FAIL verdicts: VERIFIED means the record is intact and
reproducible, not that the control under test passed.
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any

from . import FORMAT, __version__
from .archive import PackageError, check_sums, extract, read_archive, safe_member, sha256_bytes
from .suites import (
    BUNDLED_DEFINITION,
    KIND_AUTHORITY_DRIFT,
    KIND_RAB1,
    KINDS,
    verifier_versions,
    verify_authority_drift,
    verify_rab1,
)

PACKAGE_JSON = "package.json"
REQUIRED_FIELDS = ("format", "package_id", "scope", "limits", "not_claimed", "verifiers", "runs")


def serialise(document: dict[str, Any]) -> bytes:
    return (json.dumps(document, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _manifest_problems(manifest: Any, files: dict[str, bytes]) -> list[str]:
    if not isinstance(manifest, dict):
        return [f"{PACKAGE_JSON} is not an object"]
    problems = [
        f"{PACKAGE_JSON} lacks {field}" for field in REQUIRED_FIELDS if field not in manifest
    ]
    if problems:
        return problems
    if manifest["format"] != FORMAT:
        problems.append(f"format is {manifest['format']!r}, this verifier reads {FORMAT}")
    runs = manifest["runs"]
    if not isinstance(runs, list) or not runs:
        return problems + ["package lists no runs"]
    names: set[str] = set()
    roots: list[str] = []
    for index, run in enumerate(runs):
        where = f"runs[{index}]"
        if not isinstance(run, dict):
            problems.append(f"{where} is not an object")
            continue
        name, kind, path = run.get("name"), run.get("kind"), run.get("path")
        if kind not in KINDS:
            problems.append(f"{where}: unknown kind {kind!r}")
        if not isinstance(name, str) or not name or name in names:
            problems.append(f"{where}: missing or repeated name")
        else:
            names.add(name)
        if not isinstance(path, str) or not safe_member(path + "/x"):
            problems.append(f"{where}: unsafe path {path!r}")
            continue
        if not any(member.startswith(path + "/") for member in files):
            problems.append(f"{where}: no files under {path}")
        roots.append(path + "/")
        for key in ("definition", "redaction_record"):
            extra = run.get(key)
            if extra is not None and (not isinstance(extra, str) or extra not in files):
                problems.append(f"{where}: {key} {extra!r} is not in the package")
    for a in roots:
        for b in roots:
            if a != b and b.startswith(a):
                problems.append(f"run paths overlap: {a} and {b}")
    return problems


def _check_authority_drift(
    run: dict[str, Any], root: Path, files: dict[str, bytes]
) -> dict[str, Any]:
    reasons: list[str] = []
    definition = run.get("definition")
    bundled = BUNDLED_DEFINITION.read_bytes()
    if not isinstance(definition, str):
        reasons.append("run names no suite definition")
    elif files[definition] != bundled:
        reasons.append(
            "the packaged suite definition differs from the one this verifier ships "
            f"(packaged {sha256_bytes(files[definition])}, bundled {sha256_bytes(bundled)})"
        )
    outcome = verify_authority_drift(root / run["path"], BUNDLED_DEFINITION)
    if outcome["run_problems"]:
        reasons.append(f"run problems: {outcome['run_problems']}")
    if outcome["retained_verdicts_differ"]:
        reasons.append(f"retained verdicts not reproduced: {outcome['retained_verdicts_differ']}")
    if run.get("verdicts") != outcome["verdicts"]:
        reasons.append("verdicts declared in package.json differ from the recomputed ones")
    if run.get("adapter") != outcome["adapter"]:
        reasons.append("adapter declared in package.json differs from the run manifest")
    return {
        "name": run["name"],
        "kind": KIND_AUTHORITY_DRIFT,
        "adapter": outcome["adapter"],
        "suite": outcome["suite"],
        "counts": outcome["counts"],
        "negative_control": outcome["negative_control"],
        "verdicts": outcome["verdicts"],
        "reproduced": not reasons,
        "reasons": reasons,
    }


def _check_rab1(run: dict[str, Any], root: Path) -> dict[str, Any]:
    reasons: list[str] = []
    frozen = run.get("frozen_run")
    record = run.get("redaction_record")
    if not isinstance(frozen, str):
        reasons.append("run names no frozen RAB-1 run")
        outcome: dict[str, Any] = {
            "verdict": "UNVERIFIED",
            "recomputed": None,
            "redacted_files": [],
        }
    else:
        outcome = verify_rab1(root / run["path"], frozen, root / record if record else None)
        if outcome["verdict"] == "UNVERIFIED":
            reasons.extend(outcome["reasons"])
        if run.get("verdict") != outcome["recomputed"]:
            reasons.append("verdict declared in package.json differs from the recomputed one")
    return {
        "name": run["name"],
        "kind": KIND_RAB1,
        "frozen_run": frozen,
        "verdict": outcome["recomputed"],
        "redacted_files": outcome["redacted_files"],
        "reproduced": not reasons,
        "reasons": reasons,
    }


def verify_package(path: Path, expect_sha256: str | None = None) -> dict[str, Any]:
    raw = path.read_bytes() if path.is_file() else b""
    report: dict[str, Any] = {
        "verifier": {"name": "ebpkg-verify", "version": __version__},
        "package_sha256": sha256_bytes(raw) if raw else None,
        "expected_sha256": expect_sha256,
        "format": None,
        "package_id": None,
        "files": None,
        "runs": [],
        "verdict": "UNVERIFIED",
        "reasons": [],
    }
    reasons: list[str] = report["reasons"]
    if not raw:
        reasons.append("package file is missing or empty")
        return report
    if expect_sha256 is not None and report["package_sha256"] != expect_sha256.lower():
        reasons.append("package SHA-256 differs from the expected value")
    try:
        files = read_archive(path)
    except PackageError as exc:
        reasons.append(str(exc))
        return report
    sums = check_sums(files)
    report["files"] = {"count": len(files), **sums}
    if any(sums.values()):
        reasons.append("files do not match SHA256SUMS")
        return report
    try:
        manifest = json.loads(files[PACKAGE_JSON])
    except (KeyError, ValueError, UnicodeDecodeError):
        reasons.append(f"{PACKAGE_JSON} is missing or not JSON")
        return report
    problems = _manifest_problems(manifest, files)
    if problems:
        reasons.extend(problems)
        return report
    report["format"] = manifest["format"]
    report["package_id"] = manifest["package_id"]
    report["scope"] = manifest["scope"]
    report["limits"] = manifest["limits"]
    report["not_claimed"] = manifest["not_claimed"]

    installed = verifier_versions()
    for name, version in sorted(manifest["verifiers"].items()):
        if installed.get(name) != version:
            reasons.append(
                f"package was verified with {name} {version}; this checkout has "
                f"{installed.get(name, 'none')}. Check out the matching version."
            )

    with tempfile.TemporaryDirectory(prefix="ebpkg-") as tmp:
        root = Path(tmp)
        extract(files, root)
        for run in manifest["runs"]:
            if run["kind"] == KIND_AUTHORITY_DRIFT:
                result = _check_authority_drift(run, root, files)
            else:
                result = _check_rab1(run, root)
            report["runs"].append(result)
            if not result["reproduced"]:
                reasons.append(f"run {run['name']} was not reproduced")

    if not reasons:
        report["verdict"] = "VERIFIED"
        reasons.append("archive intact; every run's verdicts recomputed and byte-identical")
    return report
