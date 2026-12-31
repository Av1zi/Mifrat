#!/usr/bin/env python
"""Local admin browser regressions; all APIs are stubbed, no live dispatches.

Build first, then run: python site/scripts/admin_smoke.py
Requires Playwright Chromium (same prerequisite as screenshots.py).
"""
from __future__ import annotations

import copy
import functools
import http.server
import json
import socketserver
import threading
from datetime import datetime, timezone
from pathlib import Path

from playwright.sync_api import sync_playwright

SITE = Path(__file__).resolve().parent.parent
NOW = "2026-11-19T12:00:00Z"
STATUS = {
    "schema": 1, "generated_at": NOW, "window_days": 120,
    "vendors": [{"id": "ksp", "label": "KSP", "host": "home", "active": True,
                 "min_rows": 800, "due_utc": "04:00", "dropped": None}],
    "first_snapshot": {}, "crawls": {},
    "catalog": {"generated_at": NOW, "products": 1, "listings": 1,
                "skipped_vendors": [], "review_queue": 4,
                "vendors": {"ksp": {"listings": 1, "stale": 0, "last_seen": "2026-11-19"}},
                "categories": {"cpu": 1},
                "qa": {"spec_conflict": 7, "core_gap": 3},
                "qa_summary": {
                    "open_product_fields": 5, "audit_only_spec_comparisons": 8,
                    "reopened_reviews": 2, "legacy_unverified": 6,
                    "sampled_open_by_kind": {"spec_conflict": 1, "core_gap": 1},
                },
                "spec_counts": {}},
}
CHANGES = {
    "schema": 1, "generated_at": NOW, "event_days": 30, "dropped": {}, "absent": [],
    "events": [{"type": "new_product", "at": NOW, "pid": "model:cpu:ryzen-test",
                "product": "Ryzen test processor", "category": "cpu", "vendors": ["ksp"], "price": 100}],
}
LONG_PRODUCT_ID = "model:memory:gskill-trident-z5-royal-neo-64gb-ddr5-6000-cl30-2x32gb-kit"
QA = {
    "schema": 1, "generated_at": NOW,
    "cases": [
        {"kind": "spec_conflict", "product_id": "model:cpu:ryzen-test",
         "category": "cpu", "vendor": "ksp", "field": "cores",
         "kept": 8, "dropped": 6,
         "offers": [{"vendor_sku": "KSP-CPU-1", "listing_key": "ksp:cpu:1",
                     "title": "Ryzen test processor", "price": 899}]},
        {"kind": "core_gap", "product_id": LONG_PRODUCT_ID,
         "category": "memory", "vendor": "ksp", "fields": ["cas_latency"],
         "offers": []},
    ],
    "identity_counts": {"spec_conflict": 1, "core_gap": 1},
    "open_caps": {"default": 2, "spec_conflict_per_category": 2,
                  "by_kind": {"spec_conflict": 1, "core_gap": 1}},
}
SPEC_REPORT = {
    "schema": 1, "generated_at": NOW, "products": 2,
    "counts": {"core_gaps": 1, "unknown": 1}, "derived": 1,
}


REPORTS = [
    {"id": "2026-11-19T10:00:00.000Z:0a1b2c3d", "at": "2026-11-19T10:00:00.000Z", "kind": "spec",
     "product": LONG_PRODUCT_ID, "category": "memory", "field": "cas_latency", "shown": "", "fix": "30",
     "source": "https://example.com/" + "long-address/" * 12, "note": "On the box"},
    {"id": "2026-11-18T10:00:00.000Z:0a1b2c3e", "at": "2026-11-18T10:00:00.000Z", "kind": "bug",
     "note": "The menu does not open", "page": "/#/build", "device": "390x844 · he", "done": NOW},
]


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        pass


def main() -> int:
    if not (SITE / "dist" / "admin" / "index.html").exists():
        print("Build first: npm --prefix site run build")
        return 2
    handler = functools.partial(Quiet, directory=str(SITE / "dist"))
    server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}/admin/"
    problems: list[str] = []
    total = 0
    with sync_playwright() as pw:
        browser = pw.chromium.launch()

        def setup(width: int = 1280, theme: str = "light"):
            context = browser.new_context(viewport={"width": width, "height": 900})
            page = context.new_page()
            page.clock.install(time=datetime(2026, 11, 19, 12, tzinfo=timezone.utc))
            page.add_init_script(f"localStorage.setItem('mifrat:theme', {json.dumps(theme)})")
            calls = {"rebuild": 0, "status": 0, "fail_status": False,
                     "rebuild_status": 202, "rebuild_body": {"ok": True, "started_at": NOW},
                      "stamp": NOW, "paused": None}
            errors: list[str] = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.on("console", lambda message: errors.append(message.text) if message.type == "error" else None)

            def respond(route):
                path = route.request.url.split("?", 1)[0]
                status = 200
                if path.endswith("/status.json"):
                    calls["status"] += 1
                    status = 503 if calls["fail_status"] else 200
                    body = copy.deepcopy(STATUS)
                    body["generated_at"] = calls["stamp"]
                    if calls["paused"]:
                        body["vendors"][0]["paused"] = calls["paused"]
                elif path.endswith("/changes.json"):
                    body = CHANGES
                elif path.endswith("/checks.json"):
                    body = {"schema": 1, "generated_at": NOW, "night": "2026-11-19",
                            "suite": "publish", "escalate_nights": 3, "blocked": False, "checks": []}
                elif path.endswith("/runs"):
                    body = {"runs": []}
                elif path.endswith("/alerts"):
                    body = {"alerts": []}
                elif path.endswith("/visitors"):
                    body = {"days": [], "months": [], "all": 0}
                elif path.endswith("/reports"):
                    body = {"reports": REPORTS}
                elif path.endswith("/activity"):
                    hot = {"parts": [], "builds": []}
                    body = {"now": 0, "live": [], "weeks": [], "capped": False, "week": hot, "month": hot}
                elif path.endswith("/qa.json"):
                    body = QA
                elif path.endswith("/spec_report.json"):
                    body = SPEC_REPORT
                else:
                    calls["rebuild"] += 1
                    status, body = calls["rebuild_status"], calls["rebuild_body"]
                route.fulfill(status=status, content_type="application/json", body=json.dumps(body))

            page.route("**/admin/data/*.json", respond)
            page.route("**/api/admin/*", respond)
            return context, page, calls, errors

        def check(name, run, width=1280, theme="light"):
            nonlocal total
            total += 1
            context, page, calls, errors = setup(width, theme)
            try:
                run(page, calls)
                # A handled HTTP failure may be logged by Chromium itself.
                expected_http = {"503"} if calls["fail_status"] else set()
                if calls["rebuild_status"] == 429:
                    expected_http.add("429")
                unexpected = [e for e in errors if not (
                    "Failed to load resource" in e and any(code in e for code in expected_http))]
                assert not unexpected, f"console: {unexpected}"
            except Exception as error:
                problems.append(f"{name}: {str(error).splitlines()[0]}")
            finally:
                context.close()

        def open_page(page, hash_="#new"):
            page.goto(base + hash_)
            page.locator("#reload").filter(has_text="Reload").wait_for()
            page.locator("#main h2").first.wait_for()

        for width in (320, 375, 768, 1280):
            for theme in ("light", "dark"):
                for tab in ("tonight", "calendar", "new", "gone", "prices", "catalog", "log", "quality", "visitors", "reports"):
                    def route_check(page, calls, tab=tab):
                        open_page(page, "#" + tab)
                        assert page.locator('#main').inner_text().strip(), "empty screen"
                        overflow = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
                        assert overflow <= 1, f"horizontal overflow: {overflow}px"
                    check(f"{tab}/{theme}/{width}", route_check, width, theme)

        def search_spaces(page, calls):
            open_page(page)
            search = page.get_by_role("searchbox", name="Search")
            search.fill("Ryzen ")
            page.clock.fast_forward(250)
            assert search.input_value() == "Ryzen ", "search removes spaces while typing"
            assert page.evaluate("document.activeElement.name") == "q", "search lost focus"
        check("search spaces/focus", search_spaces)

        def tab_during_search(page, calls):
            open_page(page)
            page.get_by_role("searchbox", name="Search").fill("Ryzen")
            page.get_by_role("link", name="Prices", exact=True).click()
            page.clock.fast_forward(250)
            assert page.evaluate("location.hash.startsWith('#prices')"), "old search timer changed the current tab"
        check("navigate during search", tab_during_search)

        def quality_sample(page, calls):
            open_page(page, "#quality")
            overview = page.get_by_role("heading", name="Open quality cases", exact=True).locator(
                "xpath=ancestor::section[contains(concat(' ', normalize-space(@class), ' '), ' panel ')]")
            assert overview.count() == 1, "quality overview heading missing"
            full_total = overview.locator(".hrow").filter(has_text="Full open total").locator(".hrow__v")
            assert full_total.inner_text() == "10", "full open total does not sum qa counts"
            for label, value in (
                ("Open product–field decisions", "5"),
                ("Reopened reviews", "2"),
                ("Legacy dismissals awaiting evidence review", "6"),
            ):
                row = overview.locator(".hrow").filter(has_text=label).locator(".hrow__v")
                assert row.inner_text() == value, f"quality overview lost {label}"
            assert "8 spec comparisons kept for audit." in overview.inner_text(), "quality audit detail missing"
            quality_table = overview.locator("table.table")
            assert quality_table.count() == 1, "quality kind table missing table class"
            kind_rows = quality_table.locator("tbody tr")
            assert kind_rows.count() == 2, "quality kind breakdown missing"
            spec_counts = kind_rows.filter(has_text="spec conflict").locator("td")
            assert spec_counts.all_inner_texts() == ["7", "1"], "spec disagreement full or sampled count wrong"
            gap_counts = kind_rows.filter(has_text="core gap").locator("td")
            assert gap_counts.all_inner_texts() == ["3", "1"], "core gap full or sampled count wrong"
            raw_queue = overview.locator("p").filter(has_text="Raw review queue rows").locator("strong")
            assert raw_queue.inner_text() == "4", "raw review queue rows missing or wrong"
            long_link = page.get_by_role("link", name=LONG_PRODUCT_ID, exact=True)
            long_link.wait_for()
            sample = page.get_by_text(
                "Sample of open cases · up to 2 spec disagreements per category", exact=True)
            assert sample.count() == 1, "quality sample note missing or wrong spec cap"
            main_text = page.locator("#main").inner_text()
            assert "Products: 2" in main_text, "spec report products count missing"
            assert "Core gaps: 1" in main_text, "spec report core gaps count missing"
            assert "Unknown fields: 1" in main_text, "spec report unknown count missing"
            assert "Safe inferences: 1" in main_text, "spec report derived count missing"
            cpu_link = page.get_by_role("link", name="model:cpu:ryzen-test", exact=True)
            assert cpu_link.count() == 1, "spec conflict sample case missing"
            cpu_row = cpu_link.locator("xpath=ancestor::article[contains(concat(' ', normalize-space(@class), ' '), ' qa-case ')]")
            cpu_category_link = cpu_row.locator(".qa-meta a")
            assert cpu_category_link.count() == 1, "cpu category link missing"
            cpu_href = cpu_link.get_attribute("href") or ""
            cpu_category_href = cpu_category_link.first.get_attribute("href") or ""
            assert cpu_href.startswith("/#/") and "cpu" in cpu_href, f"cpu product link broken: {cpu_href}"
            assert cpu_category_href.startswith("/#/") and "cpu" in cpu_category_href and cpu_category_href != cpu_href, f"cpu category link broken: {cpu_category_href}"
            row = long_link.locator("xpath=ancestor::article[contains(concat(' ', normalize-space(@class), ' '), ' qa-case ')]")
            category_link = row.locator(".qa-meta a")
            assert category_link.count() == 1, "category link missing"
            product_href = long_link.get_attribute("href") or ""
            category_href = category_link.first.get_attribute("href") or ""
            assert product_href.startswith("/#/") and "memory" in product_href, f"product link broken: {product_href}"
            assert category_href.startswith("/#/") and "memory" in category_href and category_href != product_href, f"category link broken: {category_href}"
            filters = page.locator('#main a[href^="#quality?kind="]')
            assert filters.count() == 2, f"expected 2 kind filter links, found {filters.count()}"
            filter_hrefs = filters.evaluate_all("els => els.map((el) => el.getAttribute('href'))")
            assert "#quality?kind=core_gap" in filter_hrefs, "core gap filter link missing"
            assert "#quality?kind=spec_conflict" in filter_hrefs, "spec conflict filter link missing"
            overflow = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
            assert overflow <= 1, f"quality sample horizontal overflow: {overflow}px"
            page.locator('#main a[href="#quality?kind=core_gap"]').click()
            filtered_sample = page.get_by_text(
                "Sample of open cases · up to 1 examples of this kind", exact=True)
            filtered_sample.wait_for()
            assert page.get_by_role("link", name="model:cpu:ryzen-test", exact=True).count() == 0, "filter kept the spec conflict case"
            assert page.get_by_role("link", name=LONG_PRODUCT_ID, exact=True).count() == 1, "filter removed matching case"
            assert page.evaluate("location.hash") == "#quality?kind=core_gap", "filter did not update the hash"
            overflow = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
            assert overflow <= 1, f"quality filter horizontal overflow: {overflow}px"
        check("quality sample and filter", quality_sample, 320)

        def paused_source(page, calls):
            calls["paused"] = (
                "Recovery failed (stream HTTP 403); listing/detail timers remain disabled. "
                "Owner-reviewed cooldown and protocol evidence are required before recovery.")
            open_page(page, "#tonight")
            text = page.locator("#main").inner_text()
            assert "KSP collection paused" in text
            assert "Not scraped" not in text and "Nano down" not in text
            assert page.locator(".vcard__state").inner_text() == "Paused"
            assert page.locator(".nb__due").count() == 0
            overflow = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
            assert overflow <= 1, f"paused-source horizontal overflow: {overflow}px"
        for width in (320, 375, 1280):
            check(f"paused source/{width}", paused_source, width)

        def rebuild_once(page, calls):
            open_page(page)
            page.locator("#rebuild").evaluate("b => { b.click(); b.click(); }")
            page.get_by_role("status").wait_for()
            assert calls["rebuild"] == 1, f"dispatched {calls['rebuild']} rebuild requests"
        check("rebuild double click", rebuild_once)

        def reload_failure(page, calls):
            open_page(page)
            calls["fail_status"] = True
            page.locator("#reload").click()
            page.get_by_role("alert").wait_for(timeout=2000)
            assert page.get_by_role("heading", name="New products 1", exact=True).count() == 1, "reload error discarded existing report"
        check("failed reload preserves report", reload_failure)

        def storage_failure(page, calls):
            open_page(page)
            page.evaluate("() => { Storage.prototype.setItem = function() { throw new Error('storage disabled'); }; }")
            page.locator("#rebuild").click()
            page.get_by_role("status").wait_for(timeout=2000)
            assert page.locator("#rebuild").is_disabled(), "rebuild state did not render without session storage"
        check("rebuild without session storage", storage_failure)

        def auth_limit(page, calls):
            calls["rebuild_status"] = 429
            calls["rebuild_body"] = {"error": "Too many login attempts"}
            open_page(page)
            page.locator("#rebuild").click()
            page.get_by_role("alert").wait_for()
            assert page.get_by_role("alert").inner_text() == "Too many login attempts", "auth limit mistaken for running rebuild"
            assert page.locator("#rebuild").is_enabled()
        check("auth rate limit is not a rebuild", auth_limit)

        def cooldown(page, calls):
            calls["rebuild_status"] = 429
            calls["rebuild_body"] = {"error": "Already rebuilding", "retry_in_s": 100}
            open_page(page)
            page.locator("#rebuild").click()
            page.get_by_role("status").filter(has_text="Rebuilding").wait_for()
            assert page.locator("#rebuild").is_disabled()
        check("dispatch cooldown waits for existing rebuild", cooldown)

        def completed_rebuild(page, calls):
            open_page(page)
            page.locator("#rebuild").click()
            page.get_by_role("status").filter(has_text="Rebuilding").wait_for()
            calls["stamp"] = "2026-11-19T12:01:00Z"
            page.clock.fast_forward(20_000)
            page.wait_for_function("document.querySelector('#rebuild')?.disabled === false")
            assert page.evaluate("sessionStorage.getItem('mifrat:ops-rebuild')") is None
        check("rebuild polls and completes", completed_rebuild)

        def older_report(page, calls):
            open_page(page)
            page.locator("#rebuild").click()
            page.get_by_role("status").filter(has_text="Rebuilding").wait_for()
            before = calls["status"]
            calls["stamp"] = "2026-11-19T11:00:00Z"
            page.clock.fast_forward(20_000)
            page.wait_for_function("() => document.querySelector('[role=status]')?.innerText.includes('0:20')")
            assert calls["status"] > before, "poll did not run"
            assert page.locator("#rebuild").is_disabled(), "older report falsely completed rebuild"
        check("older report does not finish rebuild", older_report)
        browser.close()
    server.shutdown()
    server.server_close()
    print(f"{total} admin browser checks, {len(problems)} problems")
    for problem in problems:
        print("  " + problem)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
