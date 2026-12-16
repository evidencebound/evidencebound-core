"""Build an evidence package from retained runs and a scope file."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import FORMAT, __version__
from .archive import PackageError, write_archive
from .suites import (
    BUNDLED_DEFINITION,
    KIND_AUTHORITY_DRIFT,
    KIND_RAB1,
    verifier_versions,
    verify_authority_drift,
    verify_rab1,
)
from .verify import PACKAGE_JSON, serialise

README = """EvidenceBound evidence package ({format})

Package: {package_id}

Verify it with a checkout of https://github.com/evidencebound/evidencebound-core
at a version whose verifiers match package.json:

    python evidence-package/ebpkg.py verify THIS-FILE.zip

Pass --expect-sha256 with the package hash published alongside the report to
also rule out a package rebuilt from altered evidence.

Scope: {scope}
"""


def _collect(source: Path, prefix: str) -> dict[str, bytes]:
    if not source.is_dir():
        raise PackageError(f"run directory not found: {source}")
    files: dict[str, bytes] = {}
    for item in sorted(source.rglob("*")):
        if item.is_symlink():
            raise PackageError(f"symbolic link in a run: {item}")
        if item.is_file() and "__pycache__" not in item.parts:
            files[f"{prefix}/{item.relative_to(source).as_posix()}"] = item.read_bytes()
    if not files:
        raise PackageError(f"run directory is empty: {source}")
    return files


def _collect_drift(source: Path, prefix: str) -> dict[str, bytes]:
    """Only what verification reads: the evidence manifest, the files it lists, the verdicts."""
    manifest = json.loads((source / "evidence-manifest.json").read_text(encoding="utf-8"))
    names = ["evidence-manifest.json"] + [entry["path"] for entry in manifest["files"]]
    names += [f"verdicts/{p.name}" for p in sorted((source / "verdicts").glob("*.json"))]
    files: dict[str, bytes] = {}
    for name in names:
        item = source / name
        if item.is_symlink() or not item.is_file():
            raise PackageError(f"run file missing or not a regular file: {item}")
        files[f"{prefix}/{name}"] = item.read_bytes()
    return files


def build_package(spec_path: Path, out: Path) -> tuple[str, dict[str, Any]]:
    """Return the archive SHA-256 and package.json. Refuses runs that do not reproduce."""
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    base = spec_path.parent
    files: dict[str, bytes] = {}
    runs: list[dict[str, Any]] = []
    definition_member = None
    for entry in spec["runs"]:
        name, kind = entry["name"], entry["kind"]
        source = (base / entry["source"]).resolve()
        run_path = f"runs/{name}"
        if kind == KIND_AUTHORITY_DRIFT:
            outcome = verify_authority_drift(source, BUNDLED_DEFINITION)
            if outcome["run_problems"] or outcome["retained_verdicts_differ"]:
                raise PackageError(f"run {name} does not reproduce its retained verdicts")
            suite = outcome["suite"]
            definition_member = f"suites/{suite['id']}-{suite['version']}/transitions.json"
            files[definition_member] = BUNDLED_DEFINITION.read_bytes()
            files.update(_collect_drift(source, run_path))
            runs.append(
                {
                    "name": name,
                    "kind": kind,
                    "path": run_path,
                    "definition": definition_member,
                    "adapter": outcome["adapter"],
                    "suite": suite,
                    "verdicts": outcome["verdicts"],
                }
            )
        elif kind == KIND_RAB1:
            record = (
                (base / entry["redaction_record"]).resolve()
                if entry.get("redaction_record")
                else None
            )
            outcome = verify_rab1(source, entry["frozen_run"], record)
            if outcome["verdict"] == "UNVERIFIED":
                raise PackageError(f"run {name} is UNVERIFIED: {outcome['reasons']}")
            files.update(_collect(source, f"{run_path}/{source.name}"))
            run: dict[str, Any] = {
                "name": name,
                "kind": kind,
                "path": f"{run_path}/{source.name}",
                "frozen_run": entry["frozen_run"],
                "verdict": outcome["recomputed"],
            }
            if record is not None:
                member = f"{run_path}/{record.name}"
                files[member] = record.read_bytes()
                run["redaction_record"] = member
            runs.append(run)
        else:
            raise PackageError(f"unknown run kind: {kind}")

    used = (
        {"authority-drift-verify"}
        if any(r["kind"] == KIND_AUTHORITY_DRIFT for r in runs)
        else set()
    )
    if any(r["kind"] == KIND_RAB1 for r in runs):
        used.add("evidencebound-rab1-verify")
    versions = verifier_versions()
    manifest = {
        "format": FORMAT,
        "package_id": spec["package_id"],
        "packager": {"name": "ebpkg", "version": __version__},
        "scope": spec["scope"],
        "limits": spec["limits"],
        "not_claimed": spec["not_claimed"],
        "verifiers": {name: versions[name] for name in sorted(used)},
        "runs": runs,
    }
    files[PACKAGE_JSON] = serialise(manifest)
    files["README.txt"] = README.format(
        format=FORMAT, package_id=spec["package_id"], scope=spec["scope"]
    ).encode("utf-8")
    return write_archive(out, files), manifest
