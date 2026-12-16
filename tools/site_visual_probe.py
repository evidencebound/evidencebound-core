"""Browser acceptance for the static site as it is served today; not a visual score.

Serves ``site/`` with the production headers from ``site/vercel.json`` (so the
Content-Security-Policy applies) and checks, in a real browser:

* the home page at nine viewport widths: HTTP 200, no horizontal overflow, no
  console or CSP errors, touch targets of at least 44 x 44 CSS px, and computed
  text contrast;
* the buyer pages at phone and desktop widths: HTTP 200, no horizontal overflow,
  no console or CSP errors, computed text contrast;
* the evidence-bus motion on the home page: it moves, the pause control stops it,
  and ``prefers-reduced-motion`` removes it;
* the home page without JavaScript keeps its navigation;
* every sitemap URL answers 200.

Links that sit inside a sentence are exempt from the target-size check, as in the
inline exception of WCAG 2.2 success criterion 2.5.8. Visually hidden controls are
measured through their visible label.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import threading
import xml.etree.ElementTree as ET
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "site"
HOME_VIEWPORTS = [
    (320, 568),
    (360, 800),
    (390, 844),
    (430, 932),
    (768, 1024),
    (1024, 768),
    (1366, 768),
    (1440, 900),
    (1920, 1080),
]
BUYER_PAGES = [
    "assessment/",
    "rab1/",
    "sample-report/",
    "public-interest/",
    "independence/",
    "owasp-nist-mapping/",
]
BUYER_VIEWPORTS = [(320, 568), (390, 844), (1440, 900)]
SCREENSHOT_WIDTHS = (390, 1440)
MIN_TARGET = 44
NAV_LINKS = 6
CONFIG = json.loads((SITE / "vercel.json").read_text(encoding="utf-8"))

METRICS_JS = r"""(minTarget) => {
  const visible = el => el.getClientRects().length > 0 &&
    getComputedStyle(el).visibility !== 'hidden';
  const box = el => el.getBoundingClientRect();
  const srOnly = el => box(el).width <= 1 || box(el).height <= 1;
  const offscreen = el => box(el).right < 0 || box(el).bottom < 0;
  const inSentence = el => getComputedStyle(el).display === 'inline' &&
    [...el.parentElement.childNodes].some(n => n.nodeType === 3 && n.textContent.trim());
  const targets = [...document.querySelectorAll('a[href],button,select,input,summary,label[for]')]
    .filter(visible)
    .filter(el => !srOnly(el) && !offscreen(el) && !inSentence(el))
    .filter(el => { const r = el.getBoundingClientRect();
      return r.width < minTarget - 0.5 || r.height < minTarget - 0.5; })
    .map(el => { const r = el.getBoundingClientRect();
      const text = el.textContent || el.getAttribute('aria-label') || el.tagName;
      return {text: text.trim().slice(0, 60), w: Math.round(r.width), h: Math.round(r.height)}; });
  const rgb = value => {
    const n = value.match(/[\d.]+/g)?.map(Number) || [];
    return [n[0] || 0, n[1] || 0, n[2] || 0, n[3] ?? 1];
  };
  const blend = (front, back) => front.slice(0, 3).map((c, i) =>
    front[3] * c + (1 - front[3]) * back[i]).concat(1);
  const lum = value => value.slice(0, 3).map(v => v / 255).map(v =>
    v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4)
    .reduce((a, v, i) => a + v * [.2126, .7152, .0722][i], 0);
  const contrast = [];
  for (const el of document.querySelectorAll(
      'h1,h2,h3,h4,p,a,button,li,small,span,strong,b,em,label,select,dt,dd,td,th,figcaption')) {
    if (!visible(el) || el.closest('svg') || srOnly(el) || offscreen(el) ||
        !Array.from(el.childNodes).some(n => n.nodeType === 3 && n.textContent.trim())) continue;
    const style = getComputedStyle(el);
    const fg = rgb(style.color);
    // Every gradient colour stop is a possible background behind the text, so the
    // check keeps all of them and scores the worst one.
    let backs = [[255, 255, 255, 1]];
    const chain = [];
    for (let a = el; a; a = a.parentElement) chain.unshift(a);
    for (const a of chain) {
      const s = getComputedStyle(a);
      backs = backs.map(b => blend(rgb(s.backgroundColor), b));
      if (s.backgroundImage.includes('gradient(')) {
        const stops = s.backgroundImage.match(/rgba?\([^)]*\)/g) || [];
        if (stops.length) backs = backs.flatMap(b => stops.map(c => blend(rgb(c), b)));
      }
      backs = [...new Map(backs.map(b => [b.map(v => Math.round(v)).join(','), b])).values()];
    }
    const ratioOn = bg => { const l1 = lum(blend(fg, bg)), l2 = lum(bg);
      return (Math.max(l1, l2) + .05) / (Math.min(l1, l2) + .05); };
    const ratio = Math.min(...backs.map(ratioOn));
    const size = parseFloat(style.fontSize), weight = parseInt(style.fontWeight);
    const threshold = size >= 24 || (size >= 18.66 && weight >= 700) ? 3 : 4.5;
    if (ratio + .001 < threshold) contrast.push({text: el.textContent.trim().slice(0, 80),
      ratio: Math.round(ratio * 100) / 100, threshold});
  }
  return {width: innerWidth, scrollWidth: document.documentElement.scrollWidth, targets, contrast};
}"""


class Handler(SimpleHTTPRequestHandler):
    def end_headers(self):
        for entry in CONFIG["headers"][0]["headers"]:
            self.send_header(entry["key"], entry["value"])
        super().end_headers()

    def log_message(self, fmt, *args):
        pass


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--engine", choices=["chromium", "firefox", "webkit"], default="chromium")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Handler, directory=str(SITE)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}/"
    report: dict = {
        "commit": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip(),
        "engine": args.engine,
        "pages": [],
        "failures": [],
        "checks": [],
        "geometry": {},
        "route_results": {},
    }

    def check(ok: bool, label: str) -> None:
        report["checks"].append({"check": label, "passed": bool(ok)})
        if not ok:
            report["failures"].append(label)

    def open_page(browser, path: str, w: int, h: int):
        ctx = browser.new_context(viewport={"width": w, "height": h})
        page = ctx.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
        response = page.goto(base + path, wait_until="load")
        return ctx, page, response, errors

    def name_of(path: str) -> str:
        return path.strip("/") or "home"

    try:
        with sync_playwright() as pw:
            engine = getattr(pw, args.engine)
            launch = {}
            if os.environ.get("BROWSER"):
                launch["executable_path"] = os.environ["BROWSER"]
            browser = engine.launch(**launch)
            report["browser_version"] = browser.version

            pages = [("", HOME_VIEWPORTS, True)]
            pages += [(p, BUYER_VIEWPORTS, False) for p in BUYER_PAGES]
            for path, viewports, strict_targets in pages:
                name = name_of(path)
                for w, h in viewports:
                    ctx, page, response, errors = open_page(browser, path, w, h)
                    label = f"{name}@{w}"
                    check(response is not None and response.status == 200, f"{label}: HTTP 200")
                    metrics = page.evaluate(METRICS_JS, MIN_TARGET)
                    report["geometry"][label] = metrics
                    check(metrics["scrollWidth"] <= w + 1, f"{label}: horizontal overflow")
                    check(not metrics["contrast"], f"{label}: contrast {metrics['contrast']}")
                    if strict_targets:
                        check(not metrics["targets"], f"{label}: targets {metrics['targets']}")
                    check(not errors, f"{label}: console/CSP errors {errors}")
                    if w in SCREENSHOT_WIDTHS:
                        page.screenshot(
                            path=str(args.output / f"{name.replace('/', '-')}-{w}.png"),
                            full_page=True,
                            animations="disabled",
                        )
                    report["pages"].append([name, w, h])
                    ctx.close()

            # Skip link: hidden until focused, then a full-size target.
            ctx, page, _, _ = open_page(browser, "", 390, 844)
            page.keyboard.press("Tab")
            skip = page.evaluate("""() => { const el = document.activeElement;
              const r = el.getBoundingClientRect();
              return {cls: el.className, left: r.left, w: r.width, h: r.height}; }""")
            report["geometry"]["skip-link-focused"] = skip
            check(
                skip["cls"] == "skip" and skip["left"] >= 0,
                "skip link first and visible on focus",
            )
            check(min(skip["w"], skip["h"]) >= MIN_TARGET - 0.5, f"skip link target {skip}")
            ctx.close()

            # Evidence-bus motion: travels, pauses on the control, off for reduced motion.
            ctx, page, _, _ = open_page(browser, "", 1440, 900)
            page.locator("#bus").scroll_into_view_if_needed()
            trace = page.locator(".eb-e").first
            before = trace.evaluate("el => getComputedStyle(el).strokeDashoffset")
            page.wait_for_timeout(600)
            after = trace.evaluate("el => getComputedStyle(el).strokeDashoffset")
            report["motion"] = {"initial_dashoffset": before, "later_dashoffset": after}
            check(before != after, "evidence bus signal travels")
            page.locator("label[for='bus-pause']").click()
            check(
                trace.evaluate("el => getComputedStyle(el).animationPlayState") == "paused",
                "pause control stops motion",
            )
            ctx.close()
            ctx = browser.new_context(reduced_motion="reduce")
            page = ctx.new_page()
            page.goto(base)
            check(
                page.locator(".eb-e").first.evaluate("el => getComputedStyle(el).animationName")
                == "none",
                "reduced motion removes animation",
            )
            ctx.close()

            # The home page carries no JavaScript; navigation must not depend on it.
            ctx = browser.new_context(
                java_script_enabled=False, viewport={"width": 390, "height": 844}
            )
            page = ctx.new_page()
            page.goto(base)
            check(page.locator(".navlinks a:visible").count() == NAV_LINKS, "no-JS navigation")
            ctx.close()

            ctx = browser.new_context()
            tree = ET.parse(SITE / "sitemap.xml")
            urls = [
                loc.text
                for loc in tree.findall(".//{http://www.sitemaps.org/schemas/sitemap/0.9}loc")
            ]
            for url in urls:
                status = ctx.request.get(url.replace("https://evidencebound.org/", base)).status
                report["route_results"][url] = status
                check(status == 200, f"route HTTP: {url}")
            report["routes"] = len(urls)
            ctx.close()
            browser.close()
    finally:
        server.shutdown()
        (args.output / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(
            json.dumps(
                {
                    "commit": report["commit"],
                    "engine": report["engine"],
                    "pages": len(report["pages"]),
                    "checks": len(report["checks"]),
                    "failures": report["failures"],
                    "motion": report.get("motion"),
                    "routes": report.get("routes"),
                },
                indent=2,
            )
        )
    if report["failures"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
