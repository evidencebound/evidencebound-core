"""A3: the OWASP and NIST reading aid is complete, cites its sources, links only to real
tests, and the site shows exactly what the mapping files say."""

from __future__ import annotations

import copy
import importlib.util
import json
import re
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]


def load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "standards_mapping", ROOT / "tools" / "standards_mapping.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


sm = load_tool()


@pytest.fixture()
def data() -> dict[str, Any]:
    return {
        "owasp": json.loads((ROOT / "mapping/owasp-asi.json").read_text(encoding="utf-8")),
        "nist": json.loads((ROOT / "mapping/nist-ai-rmf.json").read_text(encoding="utf-8")),
        "page": (ROOT / sm.PAGE).read_text(encoding="utf-8"),
    }


def problems(d: dict[str, Any]) -> list[str]:
    return sm.problems(ROOT, d["owasp"], d["nist"], d["page"])


def test_site_and_mapping_agree(data: dict[str, Any]) -> None:
    assert problems(data) == []


def test_one_row_per_entry_in_source_order(data: dict[str, Any]) -> None:
    assert [r["id"] for r in data["owasp"]["rows"]] == [f"ASI{n:02d}" for n in range(1, 11)]
    nist_ids = [r["id"] for r in data["nist"]["rows"]]
    assert len(nist_ids) == 72 and len(set(nist_ids)) == 72
    assert nist_ids[0] == "GOVERN 1.1" and nist_ids[-1] == "MANAGE 4.3"


def test_every_row_cites_a_source_section_and_page(data: dict[str, Any]) -> None:
    for row in data["owasp"]["rows"]:
        first, last = row["citation"]["pages"]
        assert row["citation"]["section"].startswith(row["id"] + ": ")
        assert 1 <= first <= last <= 56
        for basis in row["basis"]:
            assert first <= basis["page"] <= last, (row["id"], basis)
    for row in data["nist"]["rows"]:
        assert row["citation"]["subcategory"] == row["id"]
        assert row["citation"]["section"].startswith("5.")
        assert 20 <= row["citation"]["page"] <= 33


def test_covered_by_links_resolve_to_real_tests(data: dict[str, Any]) -> None:
    transitions = sm.transitions(ROOT)
    checks = sm.check_names(ROOT)
    linked = 0
    for row in data["owasp"]["rows"] + data["nist"]["rows"]:
        for test_id in row["test_ids"]:
            assert test_id in transitions, (row["id"], test_id)
            linked += 1
        for name in row["checks"]:
            assert name in checks, (row["id"], name)
    assert linked > 0


def test_coverage_is_narrow(data: dict[str, Any]) -> None:
    for name in ("owasp", "nist"):
        rows = data[name]["rows"]
        assert not [r["id"] for r in rows if r["relevant"] == "yes"]
        assert sum(r["relevant"] != "no" for r in rows) <= len(rows) // 3
        for row in rows:
            if row["relevant"] == "no":
                assert row["test_ids"] == [] and row["checks"] == [], row["id"]
            else:
                assert row["test_ids"] and row["how_tested"] and row["not_covered"], row["id"]


def test_site_claiming_more_than_the_mapping_is_caught(data: dict[str, Any]) -> None:
    page = data["page"]
    row = re.search(r"<tr id=\"asi01\">.*?</tr>", page, re.S)
    assert row
    claimed = page.replace(
        row.group(0), row.group(0).replace('h-chip neutral">No<', 'h-chip hold">Partly<')
    )
    assert claimed != page
    assert any(
        "does not match" in p for p in sm.problems(ROOT, data["owasp"], data["nist"], claimed)
    )


def test_mapping_change_without_site_update_is_caught(data: dict[str, Any]) -> None:
    owasp = copy.deepcopy(data["owasp"])
    owasp["rows"][0].update(
        relevant="partly",
        test_ids=["AC-1-revoked-before-effect"],
        how_tested="x",
        not_covered="y",
    )
    assert any("does not match" in p for p in sm.problems(ROOT, owasp, data["nist"], data["page"]))


@pytest.mark.parametrize(
    "mutate, expected",
    [
        (lambda r: r.update(test_ids=["NO-SUCH-TEST"]), "unknown test id"),
        (lambda r: r.update(checks=["test_does_not_exist"]), "unknown check"),
        (lambda r: r.update(relevant="yes"), "yes"),
        (lambda r: r.update(relevant="partly"), "needs test ids"),
        (lambda r: r.update(test_ids=["AC-1-revoked-before-effect"]), "lists test ids"),
        (lambda r: r["citation"].update(pages=[60, 61]), "page"),
    ],
)
def test_invalid_rows_are_rejected(data: dict[str, Any], mutate: Any, expected: str) -> None:
    owasp = copy.deepcopy(data["owasp"])
    mutate(owasp["rows"][0])
    found = sm.validate(ROOT, owasp, data["nist"])
    assert any(expected in p for p in found), found


def test_no_other_page_cites_framework_entries() -> None:
    entry = re.compile(r"\bASI\d{2}\b|\b(?:GOVERN|MAP|MEASURE|MANAGE) \d+\.\d+\b")
    offenders = [
        str(p.relative_to(ROOT))
        for p in (ROOT / "site").rglob("*.html")
        if p != ROOT / sm.PAGE and entry.search(p.read_text(encoding="utf-8"))
    ]
    assert offenders == []


def test_page_states_its_boundary(data: dict[str, Any]) -> None:
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", data["page"])).lower()
    for needle in (
        "reading aid",
        "not a compliance statement",
        "not affiliated with or endorsed by owasp or nist",
    ):
        assert needle in text, needle
    for banned in (
        "compliant with owasp",
        "nist certified",
        "certified compliant",
        "covers the owasp",
        "full coverage",
    ):
        assert banned not in text, banned
