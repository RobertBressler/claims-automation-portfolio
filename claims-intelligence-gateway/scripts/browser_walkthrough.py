#!/usr/bin/env python3
"""Drive the five-minute demo in a real browser and save screenshots.

Requires the app running (./cig start) on a fresh database (./cig reset first).
Usage: uv run python scripts/browser_walkthrough.py [--base http://127.0.0.1:8765] [--out docs/screenshots]
Fails (exit 1) on any browser console error or failed step.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8765")
    ap.add_argument("--out", default="docs/screenshots")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    errors: list[str] = []
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except Exception:  # noqa: BLE001 - fall back to an installed Chrome
            browser = p.chromium.launch(channel="chrome")
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(str(e)))

        def shot(name: str, full: bool = True) -> None:
            page.screenshot(path=str(out / f"{name}.png"), full_page=full)
            print("saved", out / f"{name}.png")

        page.goto(a.base + "/")
        page.select_option("select[name=user]", "a.rivera")
        page.click("header form[action='/login'] button")
        page.click("text=Load synthetic sample documents")
        deadline = time.time() + 3600
        while time.time() < deadline:
            page.goto(a.base + "/")
            if "In extraction" in page.content() and page.locator(".card").nth(4).locator(".n").inner_text().strip() == "0":
                break
            time.sleep(3)
        shot("01-inbox")

        page.goto(a.base + "/documents/c1-froi")
        page.locator("tr[data-key=date_of_injury]").click()
        shot("02-clean-document")
        page.goto(a.base + "/documents/c5-bill-injection")
        shot("03-prompt-injection")
        page.goto(a.base + "/documents/c3-bill-dup")
        shot("04-duplicate-bill")
        page.goto(a.base + "/documents/c2-bill")
        shot("05-date-conflict")

        # approve a clean document while the claims system loses the first response
        page.goto(a.base + "/transactions")
        page.select_option("select[name=mode]", "lose_response")
        page.fill("input[name=count]", "1")
        page.click("text=Apply")
        page.goto(a.base + "/documents/c1-froi")
        page.click("button[value=approve]")
        assert "posting queued" in page.content(), "approval failed"
        page.goto(a.base + "/documents/c1-wage")
        page.click("button[value=approve]")
        time.sleep(8)  # first attempt fails, retry after 2 s returns the original receipt
        page.goto(a.base + "/transactions")
        shot("06-postings-retry-idempotent")

        # request information on an incomplete first report
        page.goto(a.base + "/documents/c4-froi-incomplete")
        page.click("button[value=request_info]")
        shot("07-information-request")

        page.goto(a.base + "/audit")
        shot("08-audit-trail", full=False)
        page.goto(a.base + "/reference?q=duplicate+bill")
        shot("09-reference-search", full=False)

        page.set_viewport_size({"width": 390, "height": 844})
        page.goto(a.base + "/documents/c2-bill")
        width = page.evaluate("document.documentElement.scrollWidth")
        if width > 400:
            errors.append(f"horizontal overflow at phone width: {width}px")
        browser.close()
    if errors:
        print("BROWSER ERRORS:", *errors, sep="\n  ")
        return 1
    print("walkthrough OK, no console errors")
    return 0


if __name__ == "__main__":
    sys.exit(main())
