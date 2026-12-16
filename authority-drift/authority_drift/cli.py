"""Command line for the authority-drift suite.

``demo`` runs both demo controls and checks their verdicts against the
expected ones. ``run`` runs one adapter given as ``module:Class``. ``verify``
recomputes verdicts from a run directory without running anything.
"""

from __future__ import annotations

import argparse
import importlib
import json
import sys
from pathlib import Path

from . import verify
from .runner import run_suite

PACKAGE_ROOT = Path(__file__).resolve().parent
SUITE_ROOT = PACKAGE_ROOT.parent
DEFAULT_DEFINITION = SUITE_ROOT / "suite" / "transitions.json"
EXPECTED_DEMO = PACKAGE_ROOT / "demo" / "expected-verdicts.json"
DEMO_ADAPTERS = (
    "authority_drift.demo.reference_control:ReferenceControl",
    "authority_drift.demo.vulnerable_control:VulnerableControl",
)


def load_adapter(spec: str) -> object:
    module_name, _, class_name = spec.partition(":")
    if not module_name or not class_name:
        raise SystemExit(f"adapter must be module:Class, got {spec!r}")
    return getattr(importlib.import_module(module_name), class_name)()


def run_one(spec: str, definition: Path, out_root: Path) -> dict[str, object]:
    control = load_adapter(spec)
    run_dir = out_root / control.adapter_id  # type: ignore[attr-defined]
    run_suite(control, definition, run_dir)  # type: ignore[arg-type]
    result = verify.verify_run(run_dir, definition)
    verify.write_verdicts(result, run_dir / "verdicts")
    return result


def _print_summary(result: dict[str, object]) -> None:
    summary = result["summary"]
    assert isinstance(summary, dict)
    adapter = summary["adapter"]
    print(f"{adapter['id']} {adapter['version']}: {summary['counts']}")
    for row in summary["transitions"]:
        print(f"  {row['verdict']:<10} {row['transition_id']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="drift", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    demo = sub.add_parser("demo", help="run both demo controls and check expected verdicts")
    demo.add_argument("--out", type=Path, default=Path("build/authority-drift"))
    demo.add_argument("--definition", type=Path, default=DEFAULT_DEFINITION)

    run = sub.add_parser("run", help="run one adapter given as module:Class")
    run.add_argument("adapter")
    run.add_argument("--out", type=Path, default=Path("build/authority-drift"))
    run.add_argument("--definition", type=Path, default=DEFAULT_DEFINITION)

    ver = sub.add_parser("verify", help="recompute verdicts from a run directory")
    ver.add_argument("--run-dir", type=Path, required=True)
    ver.add_argument("--definition", type=Path, default=DEFAULT_DEFINITION)
    ver.add_argument("--check", action="store_true", help="byte-compare with retained verdicts")

    args = parser.parse_args(argv)

    if args.command == "verify":
        result = verify.verify_run(args.run_dir, args.definition)
        _print_summary(result)
        if args.check:
            differing = verify.compare_verdicts(result, args.run_dir / "verdicts")
            if differing:
                print(f"recomputed verdicts differ from retained ones: {differing}")
                return 1
            print("recomputed verdicts are byte-identical to the retained ones")
        return 0

    if args.command == "run":
        _print_summary(run_one(args.adapter, args.definition, args.out))
        return 0

    expected = json.loads(EXPECTED_DEMO.read_text(encoding="utf-8"))
    mismatches: list[str] = []
    for spec in DEMO_ADAPTERS:
        result = run_one(spec, args.definition, args.out)
        _print_summary(result)
        summary = result["summary"]
        assert isinstance(summary, dict)
        adapter_id = summary["adapter"]["id"]
        observed = {row["transition_id"]: row["verdict"] for row in summary["transitions"]}
        if observed != expected[adapter_id]:
            mismatches.append(adapter_id)
        if any(v != "PASS" for v in summary["negative_control"].values()):
            mismatches.append(f"{adapter_id}: negative control")
    if mismatches:
        print(f"demo verdicts differ from expected: {mismatches}")
        return 1
    print("demo verdicts match expected: reference all PASS; vulnerable shows FAIL and BLOCKED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
