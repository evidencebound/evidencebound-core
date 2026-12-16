"""Re-run a package's authority-drift cases against the current build of a control.

This is the regression use of a package: the client's CI runs the same frozen
transitions against its current adapter and compares each verdict with the one
the package retains. It imports the suite runner, so it is kept apart from
package verification, which never runs anything.
"""

from __future__ import annotations

import importlib
import tempfile
from pathlib import Path
from typing import Any

from .archive import extract, read_archive
from .suites import (
    AUTHORITY_DRIFT,
    BUNDLED_DEFINITION,
    KIND_AUTHORITY_DRIFT,
    _ensure_path,
    verify_authority_drift,
)
from .verify import PACKAGE_JSON, verify_package


def load_adapter(spec: str) -> Any:
    module_name, _, class_name = spec.partition(":")
    if not module_name or not class_name:
        raise ValueError(f"adapter must be module:Class, got {spec!r}")
    return getattr(importlib.import_module(module_name), class_name)()


def regress(package: Path, adapter_spec: str, run_name: str | None = None) -> dict[str, Any]:
    report: dict[str, Any] = {"package": verify_package(package), "run": None, "changes": []}
    if report["package"]["verdict"] != "VERIFIED":
        report["verdict"] = "UNVERIFIED"
        return report
    import json

    files = read_archive(package)
    manifest = json.loads(files[PACKAGE_JSON])
    _ensure_path(AUTHORITY_DRIFT)
    from authority_drift.runner import run_suite

    control = load_adapter(adapter_spec)
    candidates = [
        run
        for run in manifest["runs"]
        if run["kind"] == KIND_AUTHORITY_DRIFT
        and (run["name"] == run_name if run_name else run["adapter"]["id"] == control.adapter_id)
    ]
    if len(candidates) != 1:
        report["verdict"] = "UNVERIFIED"
        report["changes"].append(
            f"expected one matching authority-drift run, found {len(candidates)}"
        )
        return report
    baseline = candidates[0]
    report["run"] = baseline["name"]
    with tempfile.TemporaryDirectory(prefix="ebpkg-regress-") as tmp:
        root = Path(tmp)
        extract(files, root / "package")
        run_dir = root / "rerun"
        run_suite(control, BUNDLED_DEFINITION, run_dir)
        outcome = verify_authority_drift(run_dir, BUNDLED_DEFINITION)
    report["adapter"] = outcome["adapter"]
    report["baseline_adapter"] = baseline["adapter"]
    for tid, verdict in sorted(baseline["verdicts"].items()):
        now = outcome["verdicts"].get(tid)
        if now != verdict:
            report["changes"].append(f"{tid}: {verdict} in the package, {now} now")
    if outcome["run_problems"]:
        report["changes"].append(f"run problems: {outcome['run_problems']}")
    report["verdict"] = "UNCHANGED" if not report["changes"] else "CHANGED"
    return report
