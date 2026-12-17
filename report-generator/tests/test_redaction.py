"""Redaction: placeholder substitution, then a scan that fails the build on any seeded leak."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import DEMO_MAP, ROOT, SAMPLE_PAGE, edited
from report_generator.redact import load_map, scan_text
from report_generator.render import ReportError, write_report


def seed(spec_path: Path, tmp_path: Path, text: str) -> Path:
    def edit(spec: dict) -> None:  # type: ignore[type-arg]
        spec["findings"][0]["paragraphs"].append(text)

    return edited(spec_path, tmp_path, edit)


# Credential-shaped seeds are assembled at runtime, so that this file itself passes the
# repository's public boundary scan (tools/validate_public_ip_boundary.py).
AWS_KEY = "AK" + "IA" + "IOSFODNN7EXAMPLE"
PEM_HEADER = "-----" + "BEGIN RSA " + "PRIVATE" + " KEY-----"

# Each seed is a leak that placeholder substitution does not cover.
SEEDS = {
    "client-name-variant": ("Escalation went to Example-Corp ops.", "map"),
    "deny-term": ("Project Kestrel owns this gate.", "map"),
    "host": ("Calls go to db1.corp-internal.net first.", "host"),
    "ipv4": ("The gateway listens on 10.20.30.40.", "ipv4"),
    "email": ("Contact ops@example.net for access.", "email"),
    "aws-account-id": ("Billing account 444455556666 is separate.", "account-id"),
    "account-label": ("tenant_id: 7a1c-staging", "account-id"),
    "aws-access-key": ("Key " + AWS_KEY + " was rotated.", "secret"),
    "github-token": ("Token ghp_" + "a" * 36 + " was rotated.", "secret"),
    "private-key": (PEM_HEADER + " MIIE", "secret"),
    "jwt": ("Header eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0In0.c2lnbmF0dXJlLXZhbHVl", "secret"),
    "password-assignment": ("password=hunter2hunter2", "secret"),
    "bearer": ("Authorization: Bearer abcdefghijklmnopqrstuvwx", "secret"),
    "url-credentials": ("Fetched https://svc:pa55word@internal.example/x", "secret"),
}


@pytest.mark.parametrize("name", sorted(SEEDS))
def test_seeded_leak_fails_the_build_and_writes_nothing(
    name: str, demo_spec: Path, tmp_path: Path
) -> None:
    text, kind = SEEDS[name]
    out = tmp_path / "out" / "report.html"
    with pytest.raises(ReportError) as caught:
        write_report(seed(demo_spec, tmp_path, text), out, redaction_map=DEMO_MAP)
    assert not out.exists()
    findings = caught.value.findings
    assert findings, name
    assert kind in {f["kind"] for f in findings}, (name, findings)


def test_findings_do_not_echo_the_secret(demo_spec: Path, tmp_path: Path) -> None:
    with pytest.raises(ReportError) as caught:
        write_report(
            seed(demo_spec, tmp_path, "Key " + AWS_KEY + " was rotated."),
            tmp_path / "r.html",
            redaction_map=DEMO_MAP,
        )
    assert AWS_KEY not in json.dumps(caught.value.findings)
    assert AWS_KEY not in str(caught.value)


def test_substitution_covers_case_variants_and_evidence_values(
    demo_spec: Path, tmp_path: Path
) -> None:
    out = tmp_path / "report.html"
    write_report(
        seed(demo_spec, tmp_path, "EXAMPLE CORP and example corp both appear."),
        out,
        redaction_map=DEMO_MAP,
    )
    html = out.read_text(encoding="utf-8")
    assert "example corp" not in html.lower()
    assert html.count("[CLIENT]") >= 3


def test_clean_demo_report_is_written(demo_spec: Path, tmp_path: Path) -> None:
    out = tmp_path / "report.html"
    write_report(demo_spec, out, redaction_map=DEMO_MAP)
    assert out.read_bytes().startswith(b"<!doctype html>")


def test_the_public_sample_page_scans_clean() -> None:
    assert scan_text(SAMPLE_PAGE.read_text(encoding="utf-8"), None) == []


@pytest.mark.parametrize(
    "leak",
    [
        "Example&#32;Corp",  # entity-encoded space
        "Example&nbsp;Corp",
        "Example%20Corp",  # URL-encoded in an href
        "EXAMPLE\nCORP",  # split across a line
        "Ex<b></b>ample Corp",  # split by markup
    ],
)
def test_scan_sees_through_encodings(leak: str) -> None:
    findings = scan_text(f'<p><a href="/x?q={leak}">see</a> {leak}</p>', load_map(DEMO_MAP))
    assert any(f["kind"] == "map" for f in findings), leak


def test_placeholders_must_be_well_formed(tmp_path: Path) -> None:
    bad = tmp_path / "map.json"
    bad.write_text(json.dumps({"replace": [{"find": "Example Corp", "with": "Acme"}]}))
    with pytest.raises(ReportError, match="placeholder"):
        load_map(bad)


def test_scan_command_fails_on_a_leaky_file(tmp_path: Path) -> None:
    leaky = tmp_path / "leaky.html"
    leaky.write_text("<p>Reach 192.168.1.20 with Example Corp keys.</p>", encoding="utf-8")
    cli = [
        sys.executable,
        "-I",
        str(ROOT / "ebreport.py"),
        "scan",
        str(leaky),
        "--map",
        str(DEMO_MAP),
    ]
    result = subprocess.run(cli, capture_output=True, text=True)
    assert result.returncode == 1
    assert "ipv4" in result.stdout and "map" in result.stdout
    clean = tmp_path / "clean.html"
    shutil.copy(SAMPLE_PAGE, clean)
    assert subprocess.run(cli[:-3] + [str(clean)], capture_output=True).returncode == 0
