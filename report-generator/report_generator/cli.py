"""Command line: python report-generator/ebreport.py {render,check-sample,scan} ..."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .errors import ReportError
from .redact import load_map, scan_text
from .render import render_report, write_report

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
SAMPLE_SPEC = ROOT / "specs" / "sample-rab1.json"
SAMPLE_PAGE = REPO / "site" / "sample-report" / "index.html"


def _print_findings(findings: list[dict[str, object]]) -> None:
    for finding in findings:
        line = finding.get("line")
        where = f"line {line}" if line else "encoded or split"
        print(f"- {finding['kind']} ({finding['rule']}): {finding['value']} at {where}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ebreport", description="EvidenceBound report generator.")
    sub = parser.add_subparsers(dest="command", required=True)
    render = sub.add_parser("render", help="render a report from a spec")
    render.add_argument("--spec", type=Path, required=True)
    render.add_argument("--out", type=Path, required=True, help="HTML output")
    render.add_argument("--map", type=Path, help="redaction map (required for client reports)")
    render.add_argument("--pdf", type=Path, help="also print a PDF")
    render.add_argument("--site-root", type=Path, default=REPO / "site")
    sample = sub.add_parser("check-sample", help="regenerate the public sample page and compare")
    sample.add_argument("--write", action="store_true", help="rewrite the page instead of failing")
    scan = sub.add_parser("scan", help="scan files for leaks; exit 1 on any finding")
    scan.add_argument("files", type=Path, nargs="+")
    scan.add_argument("--map", type=Path)
    args = parser.parse_args(argv)

    try:
        if args.command == "render":
            write_report(args.spec, args.out, args.map, args.pdf, args.site_root)
            print(f"report: {args.out}" + (f" and {args.pdf}" if args.pdf else ""))
            return 0
        if args.command == "check-sample":
            data = render_report(SAMPLE_SPEC)
            current = SAMPLE_PAGE.read_bytes().replace(b"\r\n", b"\n")
            if data == current:
                print("sample page matches the RAB-1 data byte for byte")
                return 0
            if args.write:
                SAMPLE_PAGE.write_bytes(data)
                print(f"rewrote {SAMPLE_PAGE.relative_to(REPO)}")
                return 0
            print("sample page differs from what the RAB-1 data generates", file=sys.stderr)
            return 1
        rmap = load_map(args.map) if args.map else None
        failed = False
        for path in args.files:
            findings = scan_text(path.read_text(encoding="utf-8", errors="replace"), rmap)
            print(f"{path}: {len(findings)} finding(s)")
            _print_findings(findings)
            failed = failed or bool(findings)
        return 1 if failed else 0
    except ReportError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        _print_findings(exc.findings)
        return 1 if exc.findings else 2
