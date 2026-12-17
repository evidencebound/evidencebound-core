"""B3: the engagement kit stays consistent with the offer and asks for no credentials."""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KIT = ROOT / "engagement-kit"
DOCS = ("README.md", "intake-questionnaire.md", "scope-template.md", "staging-checklist.md")


def read(name: str) -> str:
    """The document with line breaks and runs of spaces collapsed to one space."""
    return " ".join((KIT / name).read_text(encoding="utf-8").split())


def test_every_document_is_marked_as_a_draft() -> None:
    for name in DOCS:
        assert re.search(r"Status: \*\*drafts? .*for owner review\*\*", read(name)), name


def test_no_document_asks_for_credentials() -> None:
    assert "**Do not send credentials.**" in read("intake-questionnaire.md")
    assert "## Not needed, and not accepted" in read("staging-checklist.md")
    assert "None are sent to EvidenceBound" in read("scope-template.md")


def test_prices_and_tier_names_match_the_claim_ledger() -> None:
    ledger = json.loads((ROOT / "site" / "data" / "claim-ledger.json").read_text(encoding="utf-8"))
    facts = {fact["id"]: fact for fact in ledger["facts"]}
    allowed = {value.lstrip("$") for value in facts["prices"]["allowed"]}
    text = "\n".join(read(name) for name in DOCS)
    for amount in re.findall(r"(?:USD |\$)(\d{1,3}(?:,\d{3})+)", text):
        assert amount in allowed, amount
    assert not re.search(r"\bpilot\b|\$1,000|Assurance Pack", text, re.I)


def test_scope_template_keeps_the_claim_boundaries() -> None:
    scope = read("scope-template.md")
    for verdict in ("PASS", "FAIL", "BLOCKED", "UNVERIFIED"):
        assert verdict in scope
    assert "Never production" in scope
    assert "not a safety verdict, a certificate or a guarantee" in scope
    assert "A refusal changes nothing" in scope


def test_kit_makes_no_forbidden_claims() -> None:
    text = "\n".join(read(name) for name in DOCS).lower()
    for banned in (
        "guaranteed safe",
        "certified compliant",
        "vendor-neutral",
        "endorsed by",
        "we certify",
    ):
        assert banned not in text, banned


def test_private_parts_stay_out_of_the_repository() -> None:
    readme = read("README.md")
    assert "lawyer's review is the owner's step" in readme
    names = {path.name.lower() for path in KIT.rglob("*")}
    assert not {n for n in names if "agreement" in n or "price" in n}
