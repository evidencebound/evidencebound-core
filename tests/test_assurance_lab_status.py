"""F1: the status document stays in line with the claim ledger and keeps private data out."""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATUS = ROOT / "docs" / "assurance-lab-status.md"
LEDGER = ROOT / "site" / "data" / "claim-ledger.json"
ROW = re.compile(r"^\| `([a-z0-9-]+)` \| ([A-Za-z ]+?) \| (.+) \|$")


def claim_rows() -> dict[str, tuple[str, str]]:
    section = STATUS.read_text(encoding="utf-8").split("## 3. ", 1)[1].split("\n## ", 1)[0]
    rows = {}
    for line in section.splitlines():
        match = ROW.match(line.strip())
        if match:
            rows[match.group(1)] = (match.group(2), match.group(3))
    return rows


def test_claim_table_matches_the_ledger() -> None:
    ledger = json.loads(LEDGER.read_text(encoding="utf-8"))
    rows = claim_rows()
    assert set(rows) == {claim["id"] for claim in ledger["claims"]}
    for claim in ledger["claims"]:
        status, evidence = rows[claim["id"]]
        assert status == claim["status"], claim["id"]
        assert re.findall(r"`([^`]+)`", evidence) == claim["evidence"], claim["id"]


def test_evidence_paths_in_the_table_exist() -> None:
    for _status, evidence in claim_rows().values():
        for path in re.findall(r"`([^`]+)`", evidence):
            assert (ROOT / path).exists(), path


def test_status_document_makes_no_forbidden_claims() -> None:
    text = STATUS.read_text(encoding="utf-8").lower()
    for banned in (
        "guaranteed safe",
        "certified compliant",
        "vendor-neutral",
        "endorsed by",
        "we certify",
    ):
        assert banned not in text, banned


def test_private_material_stays_out() -> None:
    text = STATUS.read_text(encoding="utf-8")
    assert "docs.google.com" not in text
    assert not re.search(r"[A-Za-z0-9_-]{40,}", text), "looks like a private document id"
    assert not re.search(r"\b(2/100|0/30)\b", text), "EBCI marathon score must not be published"
    assert "@" not in text
