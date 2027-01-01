"""Deterministic assurance-first homepage structure, claim-ledger and buyer-scope gates.

No aesthetic similarity is asserted by these tests. Visual resemblance requires
separate retained browser screenshots and a human review.
"""
from __future__ import annotations

import json
import re
import unittest
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path

SITE = Path(__file__).resolve().parents[1] / "site"
ORIGINAL_URLS = {
    "https://evidencebound.org/",
    "https://evidencebound.org/assessment/",
    "https://evidencebound.org/agent/",
    "https://evidencebound.org/technology/",
    "https://evidencebound.org/technology/google-adk-external-reproduction/",
    "https://evidencebound.org/rab1/",
    "https://evidencebound.org/partners/oem/",
    "https://evidencebound.org/research/",
    "https://evidencebound.org/research/deterministic-control-plane-for-ai-agents/",
    "https://evidencebound.org/research/audit-evidence-for-high-stakes-ai/",
    "https://evidencebound.org/research/verify-the-algorithm-not-the-outcome/",
    "https://evidencebound.org/assurance/",
    "https://evidencebound.org/privacy/",
    "https://evidencebound.org/case-studies/signalreview/",
    "https://evidencebound.org/papers/",
    "https://evidencebound.org/webmcp/",
}


def read(path: str) -> str:
    return (SITE / path).read_text(encoding="utf-8")


class Elements(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.displays: list[dict[str, str | None]] = []
        self.links: list[dict[str, str | None]] = []
        self.buttons: list[dict[str, str | None]] = []
        self.inline_styles: list[str] = []

    def handle_starttag(self, tag, attrs):
        d = dict(attrs)
        if d.get("style") is not None:
            self.inline_styles.append(tag)
        if tag == "a":
            self.links.append(d)
            if "eb-display" in (d.get("class") or "").split():
                self.displays.append(d)
        if tag == "button":
            self.buttons.append(d)


class SpatialSiteTests(unittest.TestCase):
    def ledger(self):
        block = re.search(r'<ul class="h-ledger">(.*?)</ul>', read("index.html"), re.S)
        self.assertIsNotNone(block)
        return re.findall(
            r'<li( id="[^"]+")?><a href="([^"]+)">(.*?)</a>'
            r'<span class="h-status [^"]+">(.*?)</span>',
            block[1], re.S,
        )

    def test_claim_ledger_has_one_status_per_entry(self):
        entries = self.ledger()
        self.assertEqual(len(entries), 12)
        self.assertEqual(len({e[2] for e in entries}), 12)
        vocabulary = {"Available", "Benchmark", "Released", "Published",
                      "Demonstration", "In development", "Research",
                      "Research concept", "Planned"}
        self.assertLessEqual({e[3] for e in entries}, vocabulary)
        by_name = {e[2]: e[3] for e in entries}
        self.assertEqual(by_name["Action-Control Check"], "Available")
        self.assertEqual(by_name["Evidence Agent"], "In development")
        self.assertEqual(by_name["Public-interest program"], "Planned")
        self.assertEqual(by_name["EBCI composition intelligence"], "Research")

    def test_native_links_resolve_to_real_public_page(self):
        parser = Elements()
        parser.feed(read("index.html"))
        for url in {
            d.get("href") or "" for d in parser.links
            if (d.get("href") or "").startswith("/")
        }:
            self.assertTrue(url.startswith("/") and url.endswith("/"), url)
            self.assertTrue((SITE / url.lstrip("/") / "index.html").is_file(), url)
            self.assertNotIn("xoyk", url)



    def test_development_status_remains_explicit(self):
        home = read("index.html")
        agent = read("agent/index.html")
        self.assertIn("no live agent or set price", home.lower())
        self.assertIn("Agent", home)
        self.assertIn("In development", agent)
        self.assertIn("NOT YET AVAILABLE", agent)
        self.assertIn("Scope &amp; pricing TBD", agent)
        self.assertIn('href="/agent/"', home)

    def test_buyer_price_and_limits_remain_clear(self):
        home, scope = read("index.html"), read("assessment/index.html")
        self.assertIn("Request a check", home)
        self.assertIn("$4,900", home)
        self.assertIn("Authorized staging or synthetic only", home)
        self.assertIn("RAB-1 reproduced a duplicate-consequence failure", home)
        self.assertIn("one protected action", scope.lower())
        self.assertIn("two scenarios", scope.lower())

    def test_metadata_canonical_and_org_graph_unchanged(self):
        home = read("index.html")
        self.assertEqual(len(re.findall(r"<h1(?:\s|>)", home)), 1)
        self.assertIn('<link rel="canonical" href="https://evidencebound.org/">', home)
        self.assertIn('<meta name="description" content="', home)
        blocks = re.findall(
            r'<script type="application/ld\+json">(.*?)</script>', home, re.S
        )
        self.assertEqual(len(blocks), 1)
        graph = json.loads(blocks[0])["@graph"]
        self.assertEqual({x["@type"] for x in graph}, {"Organization", "WebSite"})
        logo = next(x for x in graph if x["@type"] == "Organization")["logo"]["url"]
        self.assertEqual(logo, "https://evidencebound.org/assets/evidencebound-icon-primary.png")

    def test_sitemap_robots_and_routing_untouched(self):
        tree = ET.fromstring(read("sitemap.xml"))
        urls = [loc.text for loc in tree.findall(
            ".//{http://www.sitemaps.org/schemas/sitemap/0.9}loc"
        )]
        self.assertEqual(set(urls), ORIGINAL_URLS | {
            'https://evidencebound.org/applications/',
            'https://evidencebound.org/applications/business-execution/',
            'https://evidencebound.org/applications/energy-resilience/',
            'https://evidencebound.org/applications/industrial-integration/',
            'https://evidencebound.org/partners/',
            'https://evidencebound.org/public-interest/',
            'https://evidencebound.org/independence/',
            'https://evidencebound.org/owasp-nist-mapping/',
            'https://evidencebound.org/sample-report/',
            'https://evidencebound.org/services/',
            'https://evidencebound.org/impressum/',
            'https://evidencebound.org/technology/ebci/',
        })
        self.assertEqual(len(urls), 28)
        self.assertEqual(read("robots.txt"),
                         "User-agent: *\nAllow: /\n\n"
                         "Sitemap: https://evidencebound.org/sitemap.xml\n")
        config = json.loads(read("vercel.json"))
        self.assertTrue(config["trailingSlash"])
        self.assertTrue(config["cleanUrls"])
        self.assertTrue(any(r.get("permanent") for r in config["redirects"]))

    def test_home_is_static_and_script_free(self):
        parser = Elements()
        html = read("index.html")
        parser.feed(html)
        self.assertEqual(parser.inline_styles, [])
        self.assertEqual(parser.buttons, [])
        scripts = re.findall(r"<script\b([^>]*)>", html)
        self.assertEqual([x.strip() for x in scripts], ['type="application/ld+json"'])
        self.assertNotIn("<details", html)
        self.assertNotIn("<dialog", html)
        self.assertNotIn("xoyk.dev", html)
        self.assertNotIn("living-board", html)

    def test_offer_is_visible_before_secondary_research(self):
        html = read("index.html")
        self.assertLess(html.index("<h1"), html.index('id="pricing"'))
        self.assertLess(html.index('id="pricing"'), html.index('id="evidence"'))
        self.assertLess(html.index('id="evidence"'), html.index('id="research"'))
        self.assertIn("What we test", html)
        self.assertIn("Five steps from scope to evidence-backed findings.", html)
        self.assertIn("Check whether your AI agent is still authorized", html)
        self.assertIn('href="/assessment/"', html)
        for step in ("Scope", "Challenge", "Observe", "Report", "Retest"):
            self.assertIn("<h3>" + step + "</h3>", html)

    def test_home_stylesheet_is_self_hosted_and_tokenized(self):
        css = read("home.css")
        self.assertIn("--ink:#0c2745", css)
        self.assertIn("@media (max-width:680px)", css)
        for prohibited in ("@import", "url(http", "fonts.googleapis"):
            self.assertNotIn(prohibited, css)
        self.assertIn('rel="stylesheet" href="/home.css"', read("index.html"))
        for name in ("geist-latin-wght-normal", "geist-mono-latin-wght-normal",
                     "source-serif-4-latin-wght-normal"):
            self.assertIn("/assets/fonts/" + name + ".woff2", read("styles.css"))
            raw = (SITE / "assets" / "fonts" / (name + ".woff2")).read_bytes()
            self.assertEqual(raw[:4], b"wOF2")
        for licence in ("geist", "geist-mono", "source-serif-4"):
            self.assertTrue((SITE / "assets" / "fonts" / ("LICENSE-" + licence + ".txt")).is_file())

    def test_price_ladder_is_consistent_across_home_and_assessment(self):
        home, scope = read("index.html"), read("assessment/index.html")
        for text in ("$4,900", "From $15,000"):
            self.assertIn(text, home)
        self.assertIn("$4,900", scope)
        self.assertIn("$15,000", scope)
        offer = json.loads(re.search(
            r'<script type="application/ld\+json">(.*?)</script>', scope, re.S
        ).group(1))["offers"]
        self.assertEqual(offer["price"], "4900")
        for page in (home, scope):
            self.assertNotIn("$1,000", page)
            self.assertNotIn("first five engagements", page.lower())


    def test_unmodified_webmcp_and_agent_pages_still_exist(self):
        self.assertTrue((SITE / "webmcp/control-core.mjs").is_file())
        self.assertTrue((SITE / "agent/index.html").is_file())
        self.assertTrue((SITE / "technology/index.html").is_file())



if __name__ == "__main__":
    unittest.main()


class PublicInterestTests(unittest.TestCase):
    def test_commitments_are_labelled_planned_without_dates_or_awards(self):
        page = read("public-interest/index.html")
        text = re.sub(r"<[^>]+>", " ", page)
        self.assertEqual(len(re.findall(r"<h1(?:\s|>)", page)), 1)
        # The program and the no-fee checks stay planned; the suite and the reading aid
        # carry their own evidence-backed status from the claim ledger.
        self.assertEqual(page.count('class="h-status s-planned">Planned<'), 2)
        self.assertIn('class="h-status s-dev">In development<', page)
        self.assertIn('class="h-status s-released">Published<', page)
        for needle in ("planned, subject to funding", "No grant has been awarded",
                       "Open authority-drift test suite", "OWASP", "NIST",
                       "not affiliated with or endorsed by OWASP or NIST"):
            self.assertIn(needle.lower(), text.lower())
        for banned in ("grant awarded", "certified compliant", "guaranteed safe",
                       "compliant with OWASP", "NIST certified"):
            self.assertNotIn(banned.lower(), text.lower())
        self.assertNotRegex(text, r"\b(Q[1-4] 20\d\d|by 20\d\d|in 20\d\d)\b")

    def test_home_bus_is_decorative_script_free_and_pausable(self):
        home = read("index.html")
        self.assertIn('id="bus-pause"', home)
        self.assertIn("not live telemetry", home)
        self.assertNotIn("<script", home.replace('<script type="application/ld+json">', ""))
        css = read("home.css")
        self.assertIn("prefers-reduced-motion", css)
        self.assertIn("animation-play-state:paused", css)
        self.assertIn("Planned", home)
        self.assertIn('href="/public-interest/"', home)


class SampleReportTests(unittest.TestCase):
    def test_sample_is_labelled_a_format_sample_built_from_public_evidence(self):
        page = read("sample-report/index.html")
        text = re.sub(r"<[^>]+>", " ", page)
        self.assertEqual(len(re.findall(r"<h1(?:\s|>)", page)), 1)
        self.assertIn("Format sample, not a client engagement", text)
        self.assertIn("No client is involved", text)
        for anchor in ("rab1-v1-full-pass-20260930",
                       "5f4948894e0af6cb4a39f3823a400313c76d366b",
                       "36759924096", "73 files"):
            self.assertIn(anchor, text)
        for chip in ("h-chip fail", "h-chip pass", "h-chip neutral"):
            self.assertIn(chip, page)
        for banned in ("guaranteed safe", "certified", "2/100", "0/30"):
            self.assertNotIn(banned, text.replace("not a certification", ""))
        self.assertIn('href="/sample-report/"', read("index.html"))
        self.assertIn('href="/sample-report/"', read("assessment/index.html"))
