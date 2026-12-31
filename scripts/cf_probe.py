#!/usr/bin/env python3
"""One-shot Cloudflare probe for YahavPC from the datacenter.

Runs Playwright Chromium with the SAME fingerprint the yahav spider uses
(settings.py: Chrome/128 UA, he-IL locale, Asia/Jerusalem timezone,
1366x768 viewport, channel:"chromium" full build) against a product page,
then captures the challenge body/headers so we can tell a managed challenge
(JS should solve it) from a hard block (never clears).

Usage:
    python scripts/cf_probe.py [product_url]

Prints a structured diagnosis to stdout. Exit 0 always (it is a probe, not a
gate); the diagnosis is in the printed text.
"""
import sys
import time

from playwright.sync_api import sync_playwright

# Windows consoles default to cp1252; the Hebrew page title/body would crash
# the print. Force UTF-8 so the probe output is readable everywhere.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# Mirror scraper/settings.py exactly.
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
)
DEFAULT_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7",
    "Accept-Language": "he-IL,he;q=0.9,en-US;q=0.8,en;q=0.7",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
    "Upgrade-Insecure-Requests": "1",
}
LAUNCH_OPTIONS = {"headless": True, "channel": "chromium"}
CONTEXT = {
    "user_agent": USER_AGENT,
    "viewport": {"width": 1366, "height": 768},
    "locale": "he-IL",
    "timezone_id": "Asia/Jerusalem",
}

DEFAULT_PRODUCT = "https://yahavpc.co.il/product/11853"
CHALLENGE_WAIT_MS = 60000


def _snippet(text, limit=600):
    text = " ".join((text or "").split())
    return text[:limit]


def probe(url):
    with sync_playwright() as p:
        browser = p.chromium.launch(**LAUNCH_OPTIONS)
        context = browser.new_context(**CONTEXT)
        page = context.new_page()
        page.set_default_navigation_timeout(90000)

        print(f"=== CF probe: {url} ===")
        print(f"UA: {USER_AGENT}")
        print(f"launch: {LAUNCH_OPTIONS}")
        print(f"context: locale={CONTEXT['locale']} tz={CONTEXT['timezone_id']} viewport={CONTEXT['viewport']}")

        # --- Browser fingerprint checks (bot detection vectors). ---
        fp = page.evaluate(
            """() => ({
                webdriver: navigator.webdriver,
                plugins: navigator.plugins.length,
                languages: navigator.languages,
                hasChrome: typeof window.chrome !== 'undefined',
                hasCdc: Object.keys(navigator).some(k => k.startsWith('cdc_')),
                ua: navigator.userAgent,
                width: window.outerWidth,
                height: window.outerHeight,
            })"""
        )
        print(f"\n--- Browser fingerprint ---")
        for k, v in fp.items():
            print(f"  {k}: {v}")

        # --- First navigation: capture the raw challenge response. ---
        resp = page.goto(url, wait_until="domcontentloaded")
        status = resp.status if resp else None
        headers = resp.headers if resp else {}
        cf_mitigated = headers.get("cf-mitigated", "(none)")
        server = headers.get("server", "(none)")
        title = page.title()
        body = page.content()
        print(f"\n--- First navigation ---")
        print(f"status: {status}")
        print(f"cf-mitigated: {cf_mitigated}")
        print(f"server: {server}")
        print(f"title: {title!r}")
        print(f"body length: {len(body)}")
        print(f"has 'Just a moment': {'Just a moment' in body}")
        print(f"has 'cf-chl': {'cf-chl' in body}")
        print(f"has 'challenge-platform': {'challenge-platform' in body}")
        print(f"has 'turnstile': {'turnstile' in body or 'challenges.cloudflare.com' in body}")
        print(f"has breadcrumb (ol.breadcrumb): {page.locator('ol.breadcrumb').count() > 0}")

        # --- Challenge interactivity: is there a clickable Turnstile? ---
        interactive = page.evaluate(
            """() => ({
                checkbox: document.querySelectorAll('input[type=checkbox]').length,
                turnstileIframe: document.querySelectorAll('iframe[src*="challenges.cloudflare.com"]').length,
                challengeForm: document.querySelectorAll('#challenge-form, form#challenge-form').length,
                recaptcha: document.querySelectorAll('.g-recaptcha, .h-captcha, [class*="captcha"]').length,
                buttons: Array.from(document.querySelectorAll('button, input[type=submit], a.cf-button')).slice(0,5).map(b => (b.textContent||'').trim().slice(0,40)),
            })"""
        )
        print(f"\n--- Challenge interactivity ---")
        for k, v in interactive.items():
            print(f"  {k}: {v}")

        # --- Full challenge body (first 4000 chars) for manual inspection. ---
        print(f"\n--- Full challenge body (first 4000 chars) ---")
        print(body[:4000])

        # --- Poll for cf_clearance / breadcrumb for up to CHALLENGE_WAIT_MS. ---
        print(f"\n--- Polling for challenge resolution (up to {CHALLENGE_WAIT_MS//1000}s) ---")
        resolved = False
        deadline = time.time() + CHALLENGE_WAIT_MS / 1000
        while time.time() < deadline:
            cookies = context.cookies()
            has_clearance = any(c["name"] == "cf_clearance" for c in cookies)
            has_breadcrumb = page.locator("ol.breadcrumb").count() > 0
            if has_clearance or has_breadcrumb:
                resolved = True
                print(f"  RESOLVED: cf_clearance={has_clearance}, breadcrumb={has_breadcrumb}")
                break
            time.sleep(2)
        if not resolved:
            print(f"  NOT resolved after {CHALLENGE_WAIT_MS//1000}s: cf_clearance=False, breadcrumb=False")

        # --- Second navigation: does the challenge clear on a subsequent request? ---
        print(f"\n--- Second navigation (Plonter-style: does it clear?) ---")
        resp2 = page.goto(url, wait_until="domcontentloaded")
        status2 = resp2.status if resp2 else None
        headers2 = resp2.headers if resp2 else {}
        cf_mitigated2 = headers2.get("cf-mitigated", "(none)")
        title2 = page.title()
        body2 = page.content()
        print(f"status: {status2}")
        print(f"cf-mitigated: {cf_mitigated2}")
        print(f"title: {title2!r}")
        print(f"has breadcrumb: {page.locator('ol.breadcrumb').count() > 0}")

        # --- Cookies: is cf_clearance set? ---
        cookies = context.cookies()
        cf_clearance = [c for c in cookies if c["name"] == "cf_clearance"]
        print(f"\n--- Cookies ---")
        print(f"cf_clearance present: {bool(cf_clearance)}")
        if cf_clearance:
            print(f"cf_clearance value: {cf_clearance[0]['value'][:40]}...")

        browser.close()

        # --- Diagnosis ---
        print(f"\n=== DIAGNOSIS ===")
        if status == 200 and cf_mitigated == "(none)":
            print("NO CHALLENGE: product page returned 200 with no cf-mitigated header.")
        elif resolved:
            print("MANAGED CHALLENGE (solved): the JS challenge resolved within the wait window.")
        elif status2 == 200 and cf_mitigated2 == "(none)":
            print("MANAGED CHALLENGE (cleared on second request): first request challenged, second cleared.")
        elif interactive["checkbox"] > 0 or interactive["turnstileIframe"] > 0:
            print("INTERACTIVE TURNSTILE: the challenge has a clickable widget the headless browser must solve.")
        elif fp["webdriver"]:
            print("BOT DETECTED (navigator.webdriver=true): Cloudflare likely refuses to clear an automated browser.")
        elif "Just a moment" in body or "challenge-platform" in body:
            print("CHALLENGE PRESENT BUT NEVER SOLVED: challenge page shown, JS did not clear it.")
            print("  -> Likely headless detection or a hard block. Needs a different approach.")
        else:
            print(f"UNKNOWN: status={status}, cf-mitigated={cf_mitigated}, no challenge markers found.")


if __name__ == "__main__":
    url = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_PRODUCT
    probe(url)