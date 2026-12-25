"""The claim ledger is the one source for every status on the site.

These tests fail when a page states a status, count, version, price or tier
name that site/data/claim-ledger.json does not support, and they show that
changing a status in the ledger changes it on every page that shows it.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("claim_ledger", ROOT / "tools" / "claim_ledger.py")
assert _spec and _spec.loader
claim_ledger = importlib.util.module_from_spec(_spec)
sys.modules["claim_ledger"] = claim_ledger
_spec.loader.exec_module(claim_ledger)

BRIEF_VOCABULARY = [
    "Available",
    "Benchmark",
    "Released",
    "Published",
    "Demonstration",
    "In development",
    "Research",
    "Research concept",
    "Planned",
]


def ledger() -> dict[str, Any]:
    return claim_ledger.load()


def pages() -> dict[str, str]:
    return claim_ledger.read_pages()


def test_ledger_is_valid_json_with_the_fixed_vocabulary() -> None:
    data = json.loads((ROOT / "site" / "data" / "claim-ledger.json").read_text(encoding="utf-8"))
    assert [s["status"] for s in data["statuses"]] == BRIEF_VOCABULARY
    assert claim_ledger.validate(data) == []


def test_site_matches_the_ledger() -> None:
    assert claim_ledger.check(ledger(), pages()) == []


def test_home_ledger_and_public_interest_table_are_rendered_from_the_ledger() -> None:
    data, site = ledger(), pages()
    home_rows = data["views"]["home-ledger"]["rows"]
    assert len(home_rows) == 12
    for view in ("home-ledger", "public-interest-today"):
        page = site[data["views"][view]["page"]]
        assert f"<!-- claim-ledger:{view} -->" in page
        assert claim_ledger.render_view(data, view) in page.replace("\r\n", "\n")


def test_every_status_chip_on_every_page_is_bound() -> None:
    data = ledger()
    for rel, text in pages().items():
        assert claim_ledger.binding_problems(data, text) == [], rel


def test_changing_one_status_changes_every_page_that_shows_it() -> None:
    data, site = ledger(), pages()
    changed = copy.deepcopy(data)
    for claim in changed["claims"]:
        if claim["id"] == "rab1":
            assert claim["status"] == "Benchmark"
            claim["status"] = "Research"
    rendered = {rel: claim_ledger.render_page(changed, text) for rel, text in site.items()}
    touched = sorted(rel for rel in site if rendered[rel] != site[rel])
    # RAB-1 appears in the home ledger, the home stack strip and the public-interest table.
    assert touched == ["index.html", "public-interest/index.html"]
    assert (
        rendered["index.html"].count(
            '<!--claim:rab1--><span class="h-status s-concept">Research</span>'
        )
        == 1
    )
    for rel in touched:
        assert (
            '<a href="/rab1/">RAB-1 benchmark</a><span class="h-status s-concept">Research</span>'
            in rendered[rel]
        )
        assert any("differs from the claim ledger" in p for p in claim_ledger.check(changed, site))
        assert claim_ledger.check(changed, rendered) == []


def test_a_hand_edited_status_is_caught() -> None:
    data, site = ledger(), pages()
    home = site["index.html"]
    original = (
        '<a href="/agent/">Evidence Agent</a><span class="h-status s-dev">In development</span>'
    )
    assert original in home
    site["index.html"] = home.replace(
        original,
        '<a href="/agent/">Evidence Agent</a><span class="h-status s-available">Available</span>',
    )
    problems = claim_ledger.check(data, site)
    assert (
        "index.html: differs from the claim ledger (run tools/claim_ledger.py --write)" in problems
    )


def test_a_status_chip_outside_the_ledger_is_caught() -> None:
    data, site = ledger(), pages()
    site["rab1/index.html"] = site["rab1/index.html"].replace(
        "</h1>", '</h1><span class="h-status s-available">Available</span>', 1
    )
    problems = claim_ledger.check(data, site)
    assert any(p.startswith("rab1/index.html: line ") and "not bound" in p for p in problems)


def test_a_marker_for_an_unknown_claim_is_caught() -> None:
    data, site = ledger(), pages()
    site["index.html"] = site["index.html"].replace("<!--claim:rab1-->", "<!--claim:rab2-->", 1)
    problems = claim_ledger.check(data, site)
    assert "index.html: chip marker names unknown claim 'rab2'" in problems


def test_counts_versions_prices_and_tier_names_must_match_ledger_facts() -> None:
    data, site = ledger(), pages()
    for wrong, fact in (
        ("11/12 hard gates", "rab1-hard-gates"),
        ("7/8 frozen scenarios", "rab1-frozen-scenarios"),
        ("74 retained files", "rab1-retained-files"),
        ("OpenShell v0.2.0", "rab1-runtime-version"),
        ("EvidenceBound Core v0.4.0", "core-version"),
        ("$3,900", "prices"),
        ("Assurance Pack", "top-tier-name"),
    ):
        mutated = dict(site)
        mutated["assessment/index.html"] = site["assessment/index.html"].replace(
            "</h1>", f"</h1><p>{wrong}</p>", 1
        )
        problems = claim_ledger.check(data, mutated)
        assert any(
            p.startswith("assessment/index.html: states ") and f"'{fact}'" in p for p in problems
        ), (wrong, problems)


def test_evidence_listed_for_every_claim_exists() -> None:
    for claim in ledger()["claims"]:
        assert claim["evidence"], claim["id"]
        for path in claim["evidence"]:
            assert (ROOT / path).exists(), (claim["id"], path)


def test_invalid_ledger_entries_are_rejected() -> None:
    data = ledger()
    broken = copy.deepcopy(data)
    broken["claims"][0]["status"] = "Certified"
    broken["claims"][1]["evidence"] = ["does/not/exist.md"]
    broken["claims"][2]["href"] = "/no-such-page/"
    broken["claims"].append(copy.deepcopy(broken["claims"][3]))
    problems = claim_ledger.validate(broken)
    assert any("'Certified' is not in the vocabulary" in p for p in problems)
    assert any("does/not/exist.md does not exist" in p for p in problems)
    assert any("/no-such-page/ does not resolve" in p for p in problems)
    assert any("duplicate id" in p for p in problems)


def test_ledger_is_published_and_linked_for_readers_and_agents() -> None:
    site = pages()
    alternate = '<link rel="alternate" type="application/json" href="/data/claim-ledger.json"'
    assert alternate in site["index.html"]
    assert alternate in site["public-interest/index.html"]
    assert re.search(
        r'<a href="/data/claim-ledger.json">[^<]+</a>', site["public-interest/index.html"]
    )
