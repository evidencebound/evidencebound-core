"""C1: the independence policy page states what the brief requires, and no page
claims neutrality before a run against a third-party control exists."""

from __future__ import annotations

import html
import re
from pathlib import Path

SITE = Path(__file__).resolve().parents[1] / "site"
POLICY = "independence/index.html"


def read(rel: str) -> str:
    return (SITE / rel).read_text(encoding="utf-8")


def visible_text(page: str) -> str:
    page = re.sub(r"<(script|style)\b.*?</\1>", " ", page, flags=re.S | re.I)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", page)))


def test_policy_covers_every_required_topic() -> None:
    text = visible_text(read(POLICY))
    required = {
        "who we test": "Who we test",
        "staging only": "staging or synthetic systems only",
        "no credentials": "we do not collect credentials",
        "defence boundary": "never targeting or weapon guidance",
        "RAB-1 tested our own middleware": "tested EvidenceBound’s own middleware",
        "no vendor-independence claim": "not a vendor-independent benchmark",
        "no selling tested controls": (
            "We do not sell, license, build or operate the controls we test for the same client"
        ),
        "fees independent of results": "the same whether the result is PASS or FAIL",
        "conflict disclosure": "Before scoping we disclose",
        "evidence ownership": "The client owns its evidence and findings",
        "retention": "for the period set in the engagement agreement",
        "deletion on request": "earlier on the client’s written request",
        "publication approval": (
            "Nothing about an engagement is published without the client’s written approval"
        ),
        "dispute process": "How a client disputes a finding",
        "no verdict change without evidence": "We do not change a verdict without evidence",
        "verifier without a language model": "The verifier contains no language model",
    }
    missing = [topic for topic, needle in required.items() if needle not in text]
    assert not missing, missing


def test_policy_makes_no_forbidden_claims() -> None:
    text = visible_text(read(POLICY)).lower()
    for banned in (
        "guaranteed safe",
        "certified compliant",
        "vendor-neutral",
        "endorsed by",
        "we certify",
        "independent of any vendor",
    ):
        assert banned not in text, banned


def test_policy_is_indexed_and_linked_from_buyer_pages() -> None:
    assert "https://evidencebound.org/independence/" in read("sitemap.xml")
    page = read(POLICY)
    assert '<link rel="canonical" href="https://evidencebound.org/independence/">' in page
    assert len(re.findall(r"<h1(?:\s|>)", page)) == 1
    for rel in ("index.html", "assessment/index.html", "public-interest/index.html"):
        assert 'href="/independence/"' in read(rel), rel


def test_no_page_claims_neutrality_before_a_third_party_run() -> None:
    # Brief C2: the word "neutral" may appear only after a run against a third-party
    # authority control exists, and then only with its scope stated.
    offenders = [
        str(page.relative_to(SITE))
        for page in SITE.rglob("*.html")
        if re.search(r"\bneutral", visible_text(page.read_text(encoding="utf-8")), re.I)
    ]
    assert offenders == []
