#!/usr/bin/env python3
"""One-shot Cloudflare probe for YahavPC from the datacenter.

YahavPC's product pages draw a Cloudflare managed challenge (403,
cf-mitigated: challenge) from the datacenter IP even through a real
Chromium. The earlier probe pinned navigator.webdriver=true as the
detection vector. This probe A/B/C-tests the candidate levers against a
product page in a single run:

  1. playwright-baseline  — the current spider fingerprint (webdriver=true).
  2. playwright-masked    — same, but navigator.webdriver masked to false
                            via an init script (no stealth plugin).
  3. curl_cffi-hints      — KSP's allowed lever: browser-shaped TLS
                            (chrome146) + high-entropy UA client hints, no JS.

Each variant navigates, polls for cf_clearance/breadcrumb, then re-navigates
(Plonter-style clear check). Prints a structured comparison and a diagnosis.
Exit 0 always (it is a probe, not a gate); the diagnosis is in the text.

Usage:
    python scripts/cf_probe.py [product_url]
"""
import re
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

# KSP's allowed lever (ksp.py): one pinned browser-shaped TLS profile plus the
# high-entropy UA client hints the edge asks for via Accept-CH/Critical-CH.
# TLS/headers, not evasion. Version values aligned to the Chrome/128 UA above.
IMPERSONATE = "chrome146"
CLIENT_HINTS = {
    "sec-ch-ua": '"Chromium";v="128", "Not-A.Brand";v="24", "Google Chrome";v="128"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Windows"',
    "sec-ch-ua-arch": '"x86"',
    "sec-ch-ua-bitness": '"64"',
    "sec-ch-ua-full-version": '"128.0.0.0"',
    "sec-ch-ua-full-version-list": (
        '"Chromium";v="128.0.0.0", "Not-A.Brand";v="24.0.0.0", '
        '"Google Chrome";v="128.0.0.0"'
    ),
    "sec-ch-ua-platform-version": '"15.0.0"',
    "sec-ch-ua-model": '""',
}

# Minimal webdriver mask: a single flag override, not a stealth plugin.
MASK_WEBDRIVER_JS = """
Object.defineProperty(navigator, 'webdriver', {
    get: () => false,
    configurable: true,
});
"""

DEFAULT_PRODUCT = "https://yahavpc.co.il/product/11853"
CHALLENGE_WAIT_MS = 45000


def _title(html):
    m = re.search(r"<title[^>]*>(.*?)</title>", html or "", re.S | re.I)
    return (m.group(1).strip() if m else "")[:80]


def probe_playwright(url, mask_webdriver):
    """Run one Playwright variant; return a result dict."""
    result = {
        "variant": "playwright-masked" if mask_webdriver else "playwright-baseline",
        "mask_webdriver": mask_webdriver,
    }
    with sync_playwright() as p:
        browser = p.chromium.launch(**LAUNCH_OPTIONS)
        context = browser.new_context(**CONTEXT)
        if mask_webdriver:
            context.add_init_script(MASK_WEBDRIVER_JS)
        page = context.new_page()
        page.set_default_navigation_timeout(90000)

        resp = page.goto(url, wait_until="domcontentloaded")
        result["status"] = resp.status if resp else None
        headers = resp.headers if resp else {}
        result["cf_mitigated"] = headers.get("cf-mitigated", "(none)")
        result["server"] = headers.get("server", "(none)")
        result["title"] = page.title()
        result["body_len"] = len(page.content())
        try:
            result["webdriver"] = page.evaluate("() => navigator.webdriver")
        except Exception as e:  # pragma: no cover - probe only
            result["webdriver"] = f"err:{e}"

        # Poll for cf_clearance / breadcrumb.
        resolved = False
        deadline = time.time() + CHALLENGE_WAIT_MS / 1000
        while time.time() < deadline:
            cookies = context.cookies()
            has_clearance = any(c["name"] == "cf_clearance" for c in cookies)
            has_breadcrumb = page.locator("ol.breadcrumb").count() > 0
            if has_clearance or has_breadcrumb:
                resolved = True
                result["cf_clearance"] = has_clearance
                result["breadcrumb"] = has_breadcrumb
                break
            time.sleep(2)
        result["resolved"] = resolved

        # Second navigation: does the challenge clear on a subsequent request?
        resp2 = page.goto(url, wait_until="domcontentloaded")
        result["status2"] = resp2.status if resp2 else None
        headers2 = resp2.headers if resp2 else {}
        result["cf_mitigated2"] = headers2.get("cf-mitigated", "(none)")
        result["title2"] = page.title()
        result["breadcrumb2"] = page.locator("ol.breadcrumb").count() > 0
        cookies = context.cookies()
        result["cf_clearance_final"] = any(c["name"] == "cf_clearance" for c in cookies)

        browser.close()
    return result


def probe_curl_cffi(url):
    """Run the curl_cffi + client-hints variant; return a result dict."""
    result = {"variant": "curl_cffi-hints", "mask_webdriver": False}
    try:
        from curl_cffi import requests as curl_requests
    except ImportError as e:
        result["error"] = f"curl_cffi import failed: {e}"
        return result
    headers = dict(DEFAULT_HEADERS)
    headers.update(CLIENT_HINTS)
    try:
        resp = curl_requests.get(
            url, impersonate=IMPERSONATE, headers=headers, timeout=60
        )
        result["status"] = resp.status_code
        result["cf_mitigated"] = resp.headers.get("cf-mitigated", "(none)")
        result["server"] = resp.headers.get("server", "(none)")
        result["title"] = _title(resp.text)
        result["body_len"] = len(resp.text)
        result["has_breadcrumb"] = "breadcrumb" in resp.text
        result["resolved"] = resp.status_code == 200
    except Exception as e:  # pragma: no cover - probe only
        result["error"] = f"{type(e).__name__}: {e}"
    return result


def print_result(result):
    print(f"\n--- {result['variant']} ---")
    if "error" in result:
        print(f"  ERROR: {result['error']}")
        return
    print(f"  status:        {result.get('status')}")
    print(f"  cf-mitigated:  {result.get('cf_mitigated')}")
    print(f"  server:        {result.get('server')}")
    print(f"  title:         {result.get('title')!r}")
    print(f"  body length:   {result.get('body_len')}")
    if "webdriver" in result:
        print(f"  webdriver:     {result.get('webdriver')}")
    print(f"  resolved:      {result.get('resolved')}")
    if result.get("resolved"):
        print(f"  cf_clearance:  {result.get('cf_clearance')}")
        print(f"  breadcrumb:    {result.get('breadcrumb')}")
    print(f"  second nav:    status={result.get('status2')} "
          f"cf-mitigated={result.get('cf_mitigated2')} "
          f"breadcrumb={result.get('breadcrumb2')}")
    print(f"  cf_clearance final: {result.get('cf_clearance_final')}")


def diagnose(results):
    print("\n=== DIAGNOSIS ===")
    by_variant = {r["variant"]: r for r in results}
    baseline = by_variant.get("playwright-baseline", {})
    masked = by_variant.get("playwright-masked", {})
    curl = by_variant.get("curl_cffi-hints", {})

    def cleared(r):
        if not r or "error" in r:
            return False
        if r.get("resolved"):
            return True
        if r.get("status") == 200 and r.get("cf_mitigated") == "(none)":
            return True
        if r.get("status2") == 200 and r.get("cf_mitigated2") == "(none)":
            return True
        return False

    if cleared(masked):
        print("WEBDRIVER MASK WORKS: masking navigator.webdriver clears the "
              "challenge from the datacenter. Adopt the init-script mask.")
    if cleared(curl):
        print("CURL_CFFI HINTS WORK: browser-shaped TLS + client hints clear "
              "the challenge without a browser. Adopt the KSP lever.")
    if cleared(baseline):
        print("BASELINE CLEARED: unexpected — the datacenter is not blocked; "
              "re-examine the spider path.")
    if not (cleared(masked) or cleared(curl) or cleared(baseline)):
        print("NO LEVER CLEARS: baseline, webdriver mask, and curl_cffi hints "
              "all stay challenged. The datacenter IP itself is likely scored "
              "too high; no disguise lever helps without a proxy (forbidden).")
    # Cross-check the webdriver flag specifically.
    if masked.get("webdriver") is False and not cleared(masked):
        print("NOTE: webdriver was masked to false but the challenge still "
              "did not clear — webdriver is not the only detection vector.")


def main():
    url = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_PRODUCT
    print(f"=== CF probe: {url} ===")
    print(f"UA: {USER_AGENT}")
    print(f"launch: {LAUNCH_OPTIONS}")
    print(f"context: locale={CONTEXT['locale']} tz={CONTEXT['timezone_id']} "
          f"viewport={CONTEXT['viewport']}")
    print(f"curl_cffi impersonate: {IMPERSONATE}")

    results = []
    results.append(probe_playwright(url, mask_webdriver=False))
    results.append(probe_playwright(url, mask_webdriver=True))
    results.append(probe_curl_cffi(url))

    for r in results:
        print_result(r)
    diagnose(results)


if __name__ == "__main__":
    main()