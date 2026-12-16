"""Command line: python rab1-verifier/rab1_verify.py --run-dir DIR [options]."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .verify import load_redaction, verify_run, write_outputs

EXIT_CODES = {"PASS": 0, "FAIL": 1, "UNVERIFIED": 2}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="rab1_verify", description="Independent RAB-1 evidence verifier."
    )
    parser.add_argument(
        "--run-dir",
        type=Path,
        required=True,
        help="directory holding one RAB-1 run (for the frozen run: artifacts/rab1-full)",
    )
    parser.add_argument(
        "--expect-frozen",
        metavar="NAME",
        help="require the pinned manifest of this frozen run (rab1-v1-full-pass-20260930)",
    )
    parser.add_argument(
        "--manifest-prefix",
        help="path prefix in the evidence manifest (default: the frozen run's prefix, else none)",
    )
    parser.add_argument(
        "--redaction-record",
        type=Path,
        help="rab1-redaction-record-v1 file for a redacted copy of the evidence",
    )
    parser.add_argument(
        "--out", type=Path, help="write rab1-verification.json and recomputed-verdict.json here"
    )
    args = parser.parse_args(argv)

    if not args.run_dir.is_dir():
        print(f"not a directory: {args.run_dir}", file=sys.stderr)
        return 3
    redaction = None
    redaction_name = None
    if args.redaction_record:
        try:
            redaction = load_redaction(args.redaction_record)
        except (OSError, ValueError) as exc:
            print(f"cannot use redaction record: {exc}", file=sys.stderr)
            return 3
        try:
            redaction_name = (
                args.redaction_record.resolve().relative_to(args.run_dir.resolve()).as_posix()
            )
        except ValueError:
            redaction_name = None
    try:
        report, recomputed = verify_run(
            args.run_dir,
            expect_frozen=args.expect_frozen,
            manifest_prefix=args.manifest_prefix,
            redaction=redaction,
            redaction_name=redaction_name,
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 3
    if args.out:
        write_outputs(args.out, report, recomputed)

    integrity = report["integrity"]
    print(f"verdict: {report['verdict']}")
    print(f"frozen run: {report['frozen_run'] or 'none claimed'}")
    state = "ok" if integrity["pass"] else "FAILED"
    counts = (
        f"{integrity['unchanged']} unchanged, {len(integrity['redacted'])} redacted, "
        f"{integrity['listed']} listed"
    )
    print(f"integrity: {state} ({counts})")
    recomputation = report["recomputation"]
    if recomputation["attempted"]:
        failed = recomputation["failed_hard_gates"] or "none"
        print(f"recomputed: {recomputation['verdict']}; failed gates: {failed}")
        retained = report["retained_verdict"]
        if retained["present"]:
            same = "yes" if retained["matches_recomputation"] else "NO"
            print(f"retained verdict.json reproduced byte for byte: {same}")
    for reason in report["reasons"]:
        print(f"- {reason}")
    return EXIT_CODES[report["verdict"]]
