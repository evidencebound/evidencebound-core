"""Deterministic browser checks and retained snapshots of the staged showroom."""
import asyncio
import os
from pathlib import Path

from playwright.async_api import async_playwright

ROOT = Path("spatial-qa")
ROOT.mkdir(exist_ok=True)
BASE = "http://127.0.0.1:4173/"


async def main():
    async with async_playwright() as pw:
        chrome = os.environ.get("BROWSER", "/usr/bin/google-chrome")
        browser = await pw.chromium.launch(
            executable_path=chrome,
            headless=True,
            args=["--no-sandbox", "--enable-unsafe-swiftshader"],
        )
        desktop = await browser.new_page(viewport={"width": 1440, "height": 900},
                                         reduced_motion="reduce")
        await desktop.goto(BASE, wait_until="domcontentloaded")
        await desktop.locator(".eb-display").first.wait_for()
        assert await desktop.locator(".eb-display").count() == 30
        assert await desktop.locator(".eb-floor-label").count() == 7
        sidebar_width = await desktop.locator(".eb-side").evaluate(
            "(el) => Math.round(el.getBoundingClientRect().width)"
        )
        assert sidebar_width == 304, f"unexpected sidebar width: {sidebar_width}"
        for width in (360, 390, 768, 1024, 1440):
            page = await browser.new_page(viewport={"width": width, "height": 900},
                                          reduced_motion="reduce")
            await page.goto(BASE, wait_until="domcontentloaded")
            cards = await page.locator(".eb-display").evaluate_all(
                """els => els.map(el => {
                    const title = el.querySelector('strong');
                    const desc = el.querySelector('small');
                    const r = el.getBoundingClientRect();
                    const face = el.querySelector('.eb-display-face');
                    return {w:r.width,h:r.height,x:r.x,right:r.right,
                        title:parseFloat(getComputedStyle(title).fontSize),
                        desc:parseFloat(getComputedStyle(desc).fontSize),
                        faceFits:face.scrollHeight <= face.clientHeight + 2,
                        shown:getComputedStyle(desc).display !== 'none'};
                })"""
            )
            assert len(cards) == 30
            assert all(c["title"] >= 17 and c["desc"] >= 14 for c in cards), cards
            assert all(c["w"] >= 145 and c["h"] >= 150 for c in cards), cards
            assert all(c["x"] >= -1 and c["right"] <= width + 1 for c in cards), cards
            assert all(c["faceFits"] and c["shown"] for c in cards), cards
            assert await page.evaluate(
                "document.documentElement.scrollWidth <= innerWidth + 1"
            )
            assert await page.locator(".eb-display").nth(1).get_attribute(
                "href"
            ) == "/technology/ebci/"
            await page.screenshot(path=str(ROOT / f"readable-{width}.png"))
            await page.close()
        await desktop.locator('[data-eb-night-toggle]:visible').first.click()
        assert await desktop.locator("body.eb-night").count() == 1
        assert await desktop.locator(
            '[data-eb-night-toggle][aria-pressed="true"]'
        ).count() == 2
        await desktop.screenshot(path=str(ROOT / "home-night-desktop.png"))
        await desktop.locator('[data-eb-status="planned"]').click()
        assert (await desktop.locator("#eb-total").inner_text()) == "5 / 30"
        await desktop.locator('[data-eb-status="public"]').click()
        assert (await desktop.locator("#eb-total").inner_text()) == "25 / 30"
        await desktop.locator('[data-eb-status="all"]').click()
        assert (await desktop.locator("#eb-total").inner_text()) == "30 / 30"
        await desktop.close()

        mobile = await browser.new_page(viewport={"width": 390, "height": 844},
                                        reduced_motion="reduce")
        await mobile.goto(BASE, wait_until="domcontentloaded")
        await mobile.locator("#eb-mobile-list").click()
        assert await mobile.locator(".eb-side.eb-open").count() == 1
        await mobile.screenshot(path=str(ROOT / "home-mobile-list.png"))
        await mobile.locator("#eb-close-list").click()
        assert await mobile.locator(".eb-side.eb-open").count() == 0
        await mobile.locator('[data-eb-night-toggle]:visible').first.click()
        assert await mobile.locator("body.eb-night").count() == 1
        await mobile.screenshot(path=str(ROOT / "home-night-mobile.png"))
        await browser.close()


asyncio.run(main())
