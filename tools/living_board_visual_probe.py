"""Browser acceptance against the actual static site; not a visual score."""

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
VIEWPORTS = [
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
CONFIG = json.loads((SITE / "vercel.json").read_text())


class Handler(SimpleHTTPRequestHandler):
    def end_headers(self):
        for entry in CONFIG["headers"][0]["headers"]:
            self.send_header(entry["key"], entry["value"])
        super().end_headers()

    def log_message(self, fmt, *args):
        pass


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--engine", choices=["chromium", "firefox", "webkit"], default="chromium")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Handler, directory=str(SITE)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}/"
    report = {
        "commit": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip(),
        "engine": args.engine,
        "viewports": [],
        "failures": [],
        "checks": [],
        "geometry": {},
        "route_results": {},
    }

    def check(ok, label):
        report["checks"].append({"check": label, "passed": bool(ok)})
        if not ok:
            report["failures"].append(label)

    try:
        with sync_playwright() as pw:
            engine = getattr(pw, args.engine)
            launch = {}
            if os.environ.get("BROWSER"):
                launch["executable_path"] = os.environ["BROWSER"]
            browser = engine.launch(**launch)
            report["browser_version"] = browser.version
            for w, h in VIEWPORTS:
                ctx = browser.new_context(viewport={"width": w, "height": h})
                page = ctx.new_page()
                errors = []
                page.on("pageerror", lambda exc, errors=errors: errors.append(str(exc)))
                page.on(
                    "console",
                    lambda msg, errors=errors: (
                        errors.append(msg.text) if msg.type == "error" else None
                    ),
                )
                response = page.goto(base, wait_until="load")
                check(response.status == 200, f"{w}: home HTTP")
                check(page.locator(".lb-node").count() == 8, f"{w}: nodes")
                check(page.locator(".lb-module").count() == 5, f"{w}: apps")
                check(page.locator(".lb-directory li").count() == 30, f"{w}: inventory")
                for theme in ("day", "night"):
                    if theme == "night":
                        page.locator("#lb-theme").click()
                    metrics = page.evaluate(r"""() => {
                      const els = [...document.querySelectorAll('[data-inspect]')];
                      const rects = els.map(el => el.getBoundingClientRect());
                      const overlap = rects.some((a,i) => rects.slice(i+1).some(b =>
                        a.left < b.right-1 && a.right > b.left+1 &&
                        a.top < b.bottom-1 && a.bottom > b.top+1));
                      const bad = els.filter(el => {
                        const r = el.getBoundingClientRect();
                        return r.left < -1 || r.right > innerWidth+1 ||
                          el.scrollWidth > el.clientWidth+2 ||
                          parseFloat(getComputedStyle(el.querySelector('h3')).fontSize)<18 ||
                          parseFloat(getComputedStyle(el.querySelector('p')).fontSize)<14 ||
                          parseFloat(getComputedStyle(el.querySelector('.lb-state')).fontSize)<12;
                      }).map(el => el.querySelector('h3').textContent);
                      const targets = [...document.querySelectorAll(
                        'a,button,select,input')]
                        .filter(el => el.getClientRects().length)
                        .filter(el => {const r=el.getBoundingClientRect();
                          return r.width<43.5 || r.height<43.5;})
                        .map(el=>el.textContent.trim());
                      const rgb = value => {
                        const n = value.match(/[\d.]+/g)?.map(Number) || [];
                        return [n[0]||0,n[1]||0,n[2]||0,n[3]??1];
                      };
                      const blend = (front,back) => front.slice(0,3).map((c,i)=>
                        front[3]*c+(1-front[3])*back[i]).concat(1);
                      const lum = value => value.slice(0,3).map(v=>v/255).map(v=>
                        v<=.04045?v/12.92:((v+.055)/1.055)**2.4)
                        .reduce((a,v,i)=>a+v*[.2126,.7152,.0722][i],0);
                      const contrast = [];
                      for (const el of document.querySelectorAll(
                        'h1,h2,h3,p,a,button,li,small,span,strong,b,label,select')) {
                        if (!el.getClientRects().length || el.closest('svg') ||
                            !Array.from(el.childNodes).some(n=>n.nodeType===3 &&
                            n.textContent.trim())) continue;
                        const style=getComputedStyle(el);
                        const fg=rgb(style.color);
                        let bg=[255,255,255,1], chain=[];
                        for(let a=el;a;a=a.parentElement)chain.unshift(a);
                        for(const a of chain)bg=blend(rgb(getComputedStyle(a).backgroundColor),bg);
                        const l1=lum(blend(fg,bg)),l2=lum(bg);
                        const ratio=(Math.max(l1,l2)+.05)/(Math.min(l1,l2)+.05);
                        const size=parseFloat(style.fontSize), weight=parseInt(style.fontWeight);
                        const threshold=size>=24 || (size>=18.66 && weight>=700)?3:4.5;
                        if(ratio+.001<threshold)contrast.push({text:el.textContent.trim().slice(0,80),
                          ratio:Math.round(ratio*100)/100,threshold});
                      }
                      return {width:innerWidth,scrollWidth:document.documentElement.scrollWidth,
                              overlap,bad,targets,contrast};
                    }""")
                    report["geometry"][f"{w}/{theme}"] = metrics
                    check(metrics["scrollWidth"] <= w + 1, f"{w}/{theme}: overflow")
                    check(not metrics["overlap"], f"{w}/{theme}: overlap")
                    check(not metrics["bad"], f"{w}/{theme}: text fit {metrics['bad']}")
                    check(not metrics["targets"], f"{w}/{theme}: targets {metrics['targets']}")
                    check(not metrics["contrast"], f"{w}/{theme}: computed solid-color contrast")
                    page.evaluate("scrollTo(0,0)")
                    page.screenshot(
                        path=str(args.output / f"{w}x{h}-{theme}.png"), animations="disabled"
                    )
                    if w in (390, 1440):
                        page.locator(".lb-network").screenshot(
                            path=str(args.output / f"network-{w}-{theme}.png"),
                            animations="disabled",
                        )
                        page.locator(".lb-board").screenshot(
                            path=str(args.output / f"board-{w}-{theme}.png"), animations="disabled"
                        )
                        page.locator(".lb-rail").screenshot(
                            path=str(args.output / f"rail-{w}-{theme}.png"), animations="disabled"
                        )
                        page.locator(".lb-slots").screenshot(
                            path=str(args.output / f"slots-{w}-{theme}.png"), animations="disabled"
                        )
                page.locator("#lb-pause").click()
                check(page.locator("body").get_attribute("data-paused") == "true", f"{w}: pause")
                trigger = page.locator(".lb-node .lb-inspect").first
                trigger.click()
                check(page.locator("#lb-inspection").is_visible(), f"{w}: panel open")
                check(
                    page.locator("#lb-inspect-title").inner_text() == "Composition Intelligence",
                    f"{w}: panel data",
                )
                for key in [
                    "Tab",
                    "Tab",
                    "Tab",
                    "Tab",
                    "Shift+Tab",
                    "Shift+Tab",
                    "Shift+Tab",
                    "Shift+Tab",
                ]:
                    page.keyboard.press(key)
                    check(
                        page.evaluate(
                            "document.activeElement===document.body || "
                            "document.querySelector('#lb-inspection').contains(document.activeElement)"
                        ),
                        f"{w}: modal focus containment {key}",
                    )
                page.keyboard.press("Escape")
                check(not page.locator("#lb-inspection").is_visible(), f"{w}: panel close")
                check(trigger.evaluate("el=>el===document.activeElement"), f"{w}: focus return")
                page.locator("#lb-catalog-fold > summary").click()
                page.locator("#lb-status-filter").select_option("planned")
                check(
                    page.locator("#lb-count").inner_text() == "5 of 30 entries",
                    f"{w}: planned filter",
                )
                page.locator("#lb-status-filter").select_option("public")
                check(
                    page.locator("#lb-count").inner_text() == "25 of 30 entries",
                    f"{w}: published filter",
                )
                page.locator("#lb-status-filter").select_option("all")
                page.locator("#lb-group-filter").select_option("1")
                check(
                    page.locator("#lb-count").inner_text() == "5 of 30 entries",
                    f"{w}: discipline filter",
                )
                page.locator("#lb-group-filter").select_option("all")
                page.locator("#lb-filter").fill("Energy Resilience")
                check(page.locator("#lb-count").inner_text() == "1 of 30 entries", f"{w}: search")
                check(not errors, f"{w}: JS/CSP errors {errors}")
                report["viewports"].append([w, h])
                ctx.close()

            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            page.goto(base)
            page.locator(".lb-network").scroll_into_view_if_needed()
            path = page.locator(".lb-pulse").first
            page.wait_for_timeout(150)
            before = path.evaluate("el=>getComputedStyle(el).strokeDashoffset")
            page.wait_for_timeout(550)
            after = path.evaluate("el=>getComputedStyle(el).strokeDashoffset")
            report["motion"] = {"initial_dashoffset": before, "later_dashoffset": after}
            check(before != after, "active pulse travels")
            page.screenshot(path=str(args.output / "motion-frame-1.png"))
            page.wait_for_timeout(700)
            page.screenshot(path=str(args.output / "motion-frame-2.png"))
            report["motion"]["raf_fps"] = page.evaluate("""() => new Promise(resolve=>{
              const start=performance.now();let n=0;const tick=t=>{n++;if(t-start<1000)
              requestAnimationFrame(tick);else resolve(n*1000/(t-start));};
              requestAnimationFrame(tick);})""")
            page.locator("#lb-pause").click()
            check(
                path.evaluate("el=>getComputedStyle(el).animationName") == "none",
                "manual pause all motion",
            )
            page.locator("#lb-pause").click()
            page.locator("#lb-service-fold > summary").click()
            page.locator(".footer").scroll_into_view_if_needed()
            page.wait_for_timeout(200)
            check(
                page.locator(".lb-network").get_attribute("data-offscreen") == "true",
                "offscreen observer",
            )
            check(
                path.evaluate("el=>getComputedStyle(el).animationPlayState") == "paused",
                "offscreen motion paused",
            )
            ctx.close()
            ctx = browser.new_context(
                java_script_enabled=False, viewport={"width": 390, "height": 844}
            )
            page = ctx.new_page()
            page.goto(base)
            page.locator("#lb-catalog-fold > summary").click()
            check(page.locator(".lb-directory li:visible").count() == 30, "no JS inventory")
            check(page.locator(".navlinks a:visible").count() == 6, "no JS navigation")
            page.locator(".lb-node h3 a").first.click()
            check(page.url.endswith("/technology/ebci/"), "no JS detail")
            ctx.close()
            ctx = browser.new_context(reduced_motion="reduce")
            page = ctx.new_page()
            page.goto(base)
            check(
                page.locator(".lb-pulse").first.evaluate("el => getComputedStyle(el).animationName")
                == "none",
                "reduced motion",
            )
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
        (args.output / "report.json").write_text(json.dumps(report, indent=2))
        print(
            json.dumps(
                {
                    "commit": report["commit"],
                    "engine": report["engine"],
                    "viewports": report["viewports"],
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
