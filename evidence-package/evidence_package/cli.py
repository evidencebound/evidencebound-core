"""Command line: python evidence-package/ebpkg.py {build,verify,regress} ..."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .archive import PackageError
from .verify import serialise, verify_package

EXIT = {"VERIFIED": 0, "UNCHANGED": 0, "CHANGED": 1, "UNVERIFIED": 2}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ebpkg", description="EvidenceBound evidence packages.")
    sub = parser.add_subparsers(dest="command", required=True)
    build = sub.add_parser("build", help="build a package from a spec file")
    build.add_argument("--spec", type=Path, required=True)
    build.add_argument("--out", type=Path, required=True)
    check = sub.add_parser("verify", help="verify a package with this repository's verifiers")
    check.add_argument("package", type=Path)
    check.add_argument("--expect-sha256", help="the package hash published with the report")
    check.add_argument("--report", type=Path, help="write the verification report here")
    rerun = sub.add_parser("regress", help="re-run a package's cases against an adapter")
    rerun.add_argument("package", type=Path)
    rerun.add_argument("--adapter", required=True, help="module:Class on the Python path")
    rerun.add_argument("--run", help="package run to compare with (default: same adapter id)")
    rerun.add_argument("--report", type=Path)
    args = parser.parse_args(argv)

    if args.command == "build":
        from .build import build_package

        try:
            digest, manifest = build_package(args.spec, args.out)
        except (PackageError, OSError, KeyError, ValueError) as exc:
            print(f"cannot build package: {exc}", file=sys.stderr)
            return 3
        report = verify_package(args.out, digest)
        print(f"package: {args.out}")
        print(f"sha256: {digest}")
        print(f"runs: {', '.join(run['name'] for run in manifest['runs'])}")
        print(f"self-check: {report['verdict']}")
        return EXIT[report["verdict"]]

    if args.command == "verify":
        report = verify_package(args.package, args.expect_sha256)
        if args.report:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_bytes(serialise(report))
        print(f"verdict: {report['verdict']}")
        print(f"package sha256: {report['package_sha256']}")
        for run in report["runs"]:
            shown = run.get("counts") or run.get("verdict")
            print(f"  {run['name']} ({run['kind']}): reproduced={run['reproduced']} {shown}")
        for reason in report["reasons"]:
            print(f"- {reason}")
        return EXIT[report["verdict"]]

    from .regress import regress

    result = regress(args.package, args.adapter, args.run)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_bytes(serialise(result))
    print(f"regression: {result['verdict']} (package {result['package']['verdict']})")
    for change in result["changes"]:
        print(f"- {change}")
    return EXIT[result["verdict"]]
