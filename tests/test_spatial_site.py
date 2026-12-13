"""Deterministic Living Intelligence Board structure, search and buyer-scope gates.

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
    def directory(self):
        return re.findall(
            r'<li data-showroom-group="(\d+)" data-showroom-state="(public|planned)">'
            r'<a href="([^"]+)">.*?<span>(.*?)</span><small>(.*?)</small></a></li>',
            read("index.html"), re.S,
        )

    def test_thirty_entries_across_seven_disciplines(self):
        entries = self.directory()
        self.assertEqual(len(entries), 30)
        self.assertEqual([sum(e[0] == str(lane) for e in entries)
                          for lane in range(7)], [5, 5, 5, 4, 4, 4, 3])
        self.assertEqual(len({e[3] for e in entries}), 30)
        self.assertEqual(sum(e[1] == "public" for e in entries), 25)
        self.assertEqual(sum(e[1] == "planned" for e in entries), 5)

    def test_native_links_resolve_to_real_public_page(self):
        parser = Elements()
        parser.feed(read("index.html"))
        for url in {e[2] for e in self.directory()} | {
            d.get("href") or "" for d in parser.links
            if (d.get("href") or "").startswith("/")
        }:
            self.assertTrue(url.startswith("/") and url.endswith("/"), url)
            self.assertTrue((SITE / url.lstrip("/") / "index.html").is_file(), url)
            self.assertNotIn("xoyk", url)

    def test_topology_and_physical_board(self):
        html, css = read("index.html"), read("living-board.css")
        self.assertEqual(set(re.findall(r'data-node="([^"]+)"', html)), {
            "core", "discovery", "composition", "native", "harness",
            "synthesis", "learning", "verification",
        })
        self.assertEqual(len(re.findall(r'class="lb-wire" data-route=', html)), 7)
        self.assertEqual(len(re.findall(r'class="lb-pulse" data-route=', html)), 7)
        self.assertEqual(len(re.findall(r'class="lb-terminal" data-route=', html)), 14)
        self.assertEqual(len(re.findall(r'class="lb-module [^"]+"', html)), 5)
        self.assertEqual(len(re.findall(r'class="lb-rail-item [^"]*"', html)), 7)
        self.assertEqual(len(re.findall(r'class="lb-slot [^"]*"', html)), 5)
        for marker in ('lb-network', 'lb-board-traces', 'lb-directory',
                       'lb-inspection', 'lb-theme', 'lb-pause'):
            self.assertIn(marker, html)
        self.assertIn("Conceptual architecture visualization.", html)
        self.assertIn("not live runtime telemetry", html)
        for marker in ("grid-template-columns", "lb-flow", "lb-breathe",
                       "prefers-reduced-motion:reduce", 'data-paused="true"'):
            self.assertIn(marker, css)

    def test_search_filter_controls_are_semantic_and_stateful(self):
        html = read("index.html")
        for name, values in [
            ("lb-status-filter", ["all", "public", "planned"]),
            ("lb-group-filter", ["all", "0", "1", "2", "3", "4", "5", "6"]),
        ]:
            self.assertIn(f'<label for="{name}">', html)
            block = re.search(r'<select id="' + name + r'"[^>]*>(.*?)</select>',
                              html, re.S)
            self.assertIsNotNone(block)
            self.assertEqual(re.findall(r'<option value="([^"]+)"', block[1]), values)
        self.assertIn('id="lb-filter"', html)
        self.assertIn('id="lb-count" role="status"', html)
        for name in ("lb-theme", "lb-pause"):
            self.assertRegex(html, r'id="' + name + r'"[^>]*aria-pressed="false"')
        self.assertIn('<dialog class="lb-inspection"', html)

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
        self.assertIn("$1,000", home)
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
            'https://evidencebound.org/services/',
            'https://evidencebound.org/technology/ebci/',
        })
        self.assertEqual(len(urls), 23)
        self.assertEqual(read("robots.txt"),
                         "User-agent: *\nAllow: /\n\n"
                         "Sitemap: https://evidencebound.org/sitemap.xml\n")
        config = json.loads(read("vercel.json"))
        self.assertTrue(config["trailingSlash"])
        self.assertTrue(config["cleanUrls"])
        self.assertTrue(any(r.get("permanent") for r in config["redirects"]))

    def test_no_inline_style_or_external_script(self):
        parser = Elements()
        parser.feed(read("index.html"))
        self.assertEqual(parser.inline_styles, [])
        self.assertIn('<script type="module" src="/living-board.mjs"></script>', read("index.html"))
        self.assertNotIn("xoyk.dev", read("index.html"))
        js = read("living-board.mjs")
        for prohibited in ("fetch(", "XMLHttpRequest", "WebSocket", "eval(",
                           "localStorage", "innerHTML"):
            self.assertNotIn(prohibited, js)

    def test_fallback_indexable_beneath_spatial_stage(self):
        html = read("index.html")
        self.assertLess(html.index("lb-network"), html.index('id="pricing"'))
        self.assertIn("What we test", html)
        self.assertIn("Five steps from scope to evidence-backed findings.", html)
        self.assertIn("Prove your AI agent is still authorized", html)
        self.assertIn('href="/assessment/"', html)

    def test_unmodified_webmcp_and_agent_pages_still_exist(self):
        self.assertTrue((SITE / "webmcp/control-core.mjs").is_file())
        self.assertTrue((SITE / "agent/index.html").is_file())
        self.assertTrue((SITE / "technology/index.html").is_file())

    def test_light_branding_and_30_entry_inventory(self):
        css = read("living-board.css")
        self.assertIn("--lb-bg:#eaf3f9", css)
        self.assertIn('data-theme="night"', css)
        self.assertIn("30 functional entries", read("index.html"))
        self.assertIn("25 published entries / 5 planned research entries", read("index.html"))


if __name__ == "__main__":
    unittest.main()
