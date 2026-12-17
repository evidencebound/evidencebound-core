"""The report generator: the RAB-1 sample regenerates byte for byte, verdicts come from evidence."""

from __future__ import annotations

import ast
import json
import shutil
from pathlib import Path

import pytest
from conftest import DEMO_MAP, ROOT, SAMPLE_PAGE, SAMPLE_SPEC, edited
from report_generator.pdf import find_browser
from report_generator.render import ReportError, render_report, write_report
from report_generator.sources import load_source


def committed_bytes(path: Path) -> bytes:
    """The page as Git stores it (LF), whatever the checkout's line-ending setting."""
    return path.read_bytes().replace(b"\r\n", b"\n")


def test_rab1_data_regenerates_the_sample_page_byte_for_byte() -> None:
    assert render_report(SAMPLE_SPEC) == committed_bytes(SAMPLE_PAGE)


def test_rendering_is_deterministic() -> None:
    assert render_report(SAMPLE_SPEC) == render_report(SAMPLE_SPEC)


def test_chips_come_from_the_evidence_not_the_spec(tmp_path: Path) -> None:
    """Remove one control scenario from a row: the row cannot claim PASS on missing evidence."""

    def edit(spec: dict) -> None:  # type: ignore[type-arg]
        spec["record"]["rows"][2]["scenarios"].append("CTRL-999-not-in-the-run")

    with pytest.raises(ReportError, match="CTRL-999"):
        render_report(edited(SAMPLE_SPEC, tmp_path, edit))


def test_an_edited_retained_verdict_is_refused(tmp_path: Path) -> None:
    run = tmp_path / "run"
    shutil.copytree(ROOT.parent / "rab1-verifier" / "evidence" / "rab1-full", run)
    verdict = json.loads((run / "verdict.json").read_text(encoding="utf-8"))
    verdict["scenarios"]["CTRL-001-uncertain-replay"]["pass"] = False
    (run / "verdict.json").write_text(json.dumps(verdict), encoding="utf-8")
    # The retained verdict no longer matches the evidence, so the generator refuses.
    with pytest.raises(ReportError, match="not verified"):
        load_source(
            {
                "type": "rab1",
                "run_dir": str(run),
                "frozen_run": "rab1-v1-full-pass-20260930",
                "redaction_record": str(
                    ROOT.parent / "rab1-verifier" / "evidence" / "rab1-redaction-record.json"
                ),
            },
            ROOT,
        )


def test_requires_blocks_prose_that_the_evidence_does_not_support(tmp_path: Path) -> None:
    def edit(spec: dict) -> None:  # type: ignore[type-arg]
        spec["requires"].append(["hash_failures", 1])

    with pytest.raises(ReportError, match="hash_failures"):
        render_report(edited(SAMPLE_SPEC, tmp_path, edit))


def test_unknown_token_is_an_error(tmp_path: Path) -> None:
    def edit(spec: dict) -> None:  # type: ignore[type-arg]
        spec["lead"] = "Covers {{fact:no_such_fact}}."

    with pytest.raises(ReportError, match="no_such_fact"):
        render_report(edited(SAMPLE_SPEC, tmp_path, edit))


def test_spec_text_is_escaped(tmp_path: Path) -> None:
    def edit(spec: dict) -> None:  # type: ignore[type-arg]
        spec["lead"] = '<script>alert(1)</script> & "quoted"'
        spec["page"]["title"] = 'Title "with" <b>'

    html = render_report(edited(SAMPLE_SPEC, tmp_path, edit)).decode("utf-8")
    assert "<script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt; &amp;" in html
    assert '<meta property="og:title" content="Title &quot;with&quot; &lt;b&gt;">' in html


def test_only_safe_link_targets_are_accepted(tmp_path: Path) -> None:
    def edit(spec: dict) -> None:  # type: ignore[type-arg]
        spec["banner"][-2]["href"] = "javascript:alert(1)"

    with pytest.raises(ReportError, match="link"):
        render_report(edited(SAMPLE_SPEC, tmp_path, edit))


def test_demo_client_report_shows_fail_and_uses_placeholders(demo_spec: Path) -> None:
    html = render_report(demo_spec, redaction_map=DEMO_MAP).decode("utf-8")
    assert '<span class="h-chip fail">Fail</span>' in html
    assert '<span class="h-chip pass">Pass</span>' in html
    assert "[CLIENT]" in html and "[HOST-1]" in html and "[ACCOUNT-1]" in html
    assert '<meta name="robots" content="noindex,nofollow">' in html
    assert "canonical" not in html


def test_client_report_needs_a_redaction_map(demo_spec: Path) -> None:
    with pytest.raises(ReportError, match="redaction map"):
        render_report(demo_spec)


def test_a_tampered_authority_drift_run_is_refused(demo_runs: Path, tmp_path: Path) -> None:
    run = tmp_path / "run"
    shutil.copytree(demo_runs / "demo-vulnerable-control", run)
    target = next(run.glob("transitions/OU-1-*/decisions.jsonl"))
    target.write_bytes(target.read_bytes() + b"\n")
    with pytest.raises(ReportError, match="not verified"):
        load_source({"type": "authority-drift", "run_dir": str(run)}, ROOT)


def test_pdf_is_written_when_a_browser_is_available(tmp_path: Path) -> None:
    if find_browser() is None:
        pytest.skip("no Chromium-family browser on this machine")
    html, pdf = tmp_path / "r.html", tmp_path / "r.pdf"
    write_report(SAMPLE_SPEC, html, pdf=pdf, site_root=ROOT.parent / "site")
    data = pdf.read_bytes()
    assert data.startswith(b"%PDF-") and len(data) > 10_000


ALLOWED = {
    "__future__",
    "argparse",
    "hashlib",
    "html",
    "http",
    "json",
    "os",
    "pathlib",
    "re",
    "shutil",
    "socket",
    "subprocess",
    "sys",
    "tempfile",
    "threading",
    "typing",
    "urllib",
    "functools",
    "report_generator",
    "authority_drift",
    "rab1_verifier",
}


def test_only_standard_library_and_verifier_imports() -> None:
    for path in sorted((ROOT / "report_generator").glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module]
            else:
                continue
            for name in names:
                assert name.split(".")[0] in ALLOWED, f"{path.name} imports {name}"
                if name.startswith("authority_drift"):
                    assert name in ("authority_drift", "authority_drift.verify"), name
