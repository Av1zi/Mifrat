"""Local builder regressions against site/dist. No vendor or Worker requests."""

import json
from urllib.parse import urlencode

from playwright.sync_api import expect, sync_playwright
from screenshots import DIST, serve


def products(category):
    return json.loads((DIST / "data" / "site" / f"{category}.json").read_bytes())


def main():
    cpus = products("cpu")
    cpu = next(p for p in cpus if p["specs"].get("socket") == "LGA1700")
    other = next(p for p in cpus if p["specs"].get("socket") == "AM5")
    drive = next(p for p in products("storage") if p.get("min_price") and p["in_stock"])
    server, port = serve()
    base = f"http://127.0.0.1:{port}/"
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for lang, width in [("he", 375), ("en", 1280)]:
                page = browser.new_page(viewport={"width": width, "height": 812})
                page.set_default_timeout(5000)
                page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(base) else r.abort())
                page.add_init_script(f"localStorage.setItem('mifrat:lang', '{lang}')")
                page.goto(base + "#/privacy")
                draft = {"cpu": [other["id"]]}
                page.evaluate("d => localStorage.setItem('mifrat:build', JSON.stringify(d))", draft)
                stored = "JSON.parse(localStorage.getItem('mifrat:build'))"
                missing = urlencode({"cpu": drive["id"]})
                page.goto(base + "#/build?" + missing)
                page.reload()
                expect(page.locator(".bt-part__text b")).to_be_visible()
                expect(page.locator(".build-table")).not_to_contain_text(drive["id"])
                assert page.evaluate(stored) == draft
                page.goto(base + "#/build?" + urlencode({"cpu": cpu["id"]}))
                page.locator('.bt-choose a[href*="pick=motherboard"]').click()
                title = page.locator(".row__title").first
                expect(title).to_be_visible()
                page.reload()
                title.click()
                expect(page.locator("#pdp-add")).to_be_visible()
                page.reload()
                expect(page.locator("#pdp-add")).to_be_visible()
                assert page.evaluate(stored) == draft
                page.locator("#pdp-add").click()
                expect(page.locator(".bt-part__name")).to_have_count(2)
                assert page.evaluate(stored)["cpu"] == [cpu["id"]]

                twins = urlencode({"storage": [drive["id"]] * 2}, doseq=True)
                page.goto(base + "#/build?" + twins)
                expect(page.locator(".bt-part__name")).to_have_count(2)
                page.locator('[data-role="save-build"]').click()
                page.goto(base + "#/saved")
                page.locator('.bcard a[href*="#/build"]').click()
                expect(page.locator(".bt-part__name")).to_have_count(2)
                page.locator('[data-action="remove"]').first.click()
                expect(page.locator(".bt-part__name")).to_have_count(1)
                assert page.evaluate(stored) == {"storage": [drive["id"]]}
                expect(page.locator(".bt-more")).to_have_count(1)
                page.locator('[data-role="start-new"]').click()
                page.locator('[data-role="confirm-no"]').click()
                expect(page.locator("dialog")).to_have_count(0)
                assert page.evaluate(stored) == {"storage": [drive["id"]]}
                page.locator('[data-role="start-new"]').click()
                page.locator('[data-role="confirm-yes"]').click()
                expect(page.locator(".bt-part__name")).to_have_count(0)
                assert page.evaluate(stored) == {}
                page.close()
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
    print("Builder shared picks, reload, draft, repeated SSD, save, remove and new-build question passed (he/mobile, en/desktop)")


if __name__ == "__main__":
    main()
