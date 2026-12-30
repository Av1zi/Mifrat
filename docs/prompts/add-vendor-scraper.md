# Add a drop-in vendor scraper

Give this file to an AI coding assistant when adding a new Israeli PC-parts
vendor spider to Mifrat, or adapting a new storefront feed into
`scraper/spiders/<vendor>.py`.

Fill in the **Target vendor** block below before sending, or let the bot inspect
the storefront/HAR/sample payload first.

---

## Target vendor (fill in before sending)

- **Vendor ID (`<vendor>`):** `...` (lowercase ASCII slug, e.g. `yahav`, `tms`)
- **Display label & logo:** `...` (e.g. `YahavPC`, a small square `.webp`)
- **Domain:** `...` (e.g. `example.co.il`)
- **Host environment:** `cloud` (GitHub Actions) or `home` (Nano, residential IP)
- **Eilat branch:** `none` (add to `NO_EILAT_STORE`) or `separate` / `inline`
- **SKU type:** `mpn` (vendor exposes manufacturer part numbers) or `numeric` (internal DB ID only; requires detail-page `extra.real_sku`)
- **Source endpoints / HTML notes / sample response:**
  ```text
  Paste API URLs, curl/XHR notes, category URLs, pagination pattern, or HTML selectors here.
  ```
- **Scope:** `spider-only` (just drop in `scraper/spiders/<vendor>.py` and test locally) OR `full-integration` (wire into normalizer, ops registry, site UI, workflows, and checks)

---

## Required reading (read before writing code)

1. [README.md](../../README.md) — especially **Scraping rules** (home-IP rules, `robots.txt`, block stops).
2. [GLOSSARY.md](../../GLOSSARY.md) — domain terms (`listing`, `listing key`, `snapshot`, `partial crawl`, `Eilat price`).
3. [PROJECT_OVERVIEW.md](../../PROJECT_OVERVIEW.md) — pipeline boundaries and verification.
4. [scraper/items.py](../../scraper/items.py) — `ListingItem` and `DetailItem` schemas.
5. [scraper/settings.py](../../scraper/settings.py) — `TWISTED_REACTOR`, `PLAIN_HTTP_SETTINGS`, global Playwright default.
6. [scraper/crawl_outcome.py](../../scraper/crawl_outcome.py) — `StopOnBlockMiddleware`, `stop_failure`, `outcome`.
7. Nearest reference spider:
   - Sitemap + public product pages (Yahav; collection is paused): [scraper/spiders/yahav.py](../../scraper/spiders/yahav.py)
   - JSON PC-builder API (cloud, shared categories): [scraper/spiders/ivory.py](../../scraper/spiders/ivory.py)
   - Mixed JSON API + HTML categories + challenge detection (home): [scraper/spiders/onepc.py](../../scraper/spiders/onepc.py)
   - HTML storefront + stock widget + `robots.txt` (home): [scraper/spiders/tms.py](../../scraper/spiders/tms.py)

---

## Non-negotiable spider rules

1. **Plain HTTP by default:** `scraper/settings.py` enables `scrapy-playwright` globally for legacy Plonter support. Unless the site truly requires a browser, merge `PLAIN_HTTP_SETTINGS` into `custom_settings` so Chromium is never launched.
2. **Define BOTH Scrapy entrypoints:** Scrapy >=2.13 calls `async def start(self)` and ignores `start_requests()`, while older environments call `def start_requests(self)`. Always define both delegating to `_build_requests(self)`.
3. **Hard stop on blocks (no evasion):**
   - Include `"DOWNLOADER_MIDDLEWARES": {"scraper.crawl_outcome.StopOnBlockMiddleware": 950}` in `custom_settings` (or subclass `StopOnBlockMiddleware` if the vendor returns HTML challenge/CAPTCHA pages on 200/423, as in `OnePcStopOnBlockMiddleware`).
   - Never retry 403/429/challenges, never use proxies, never solve CAPTCHAs, never add stealth plugins or rotate fingerprints after a block.
4. **`robots.txt` & pacing:**
   - **Cloud (`host="cloud"`):** `ROBOTSTXT_OBEY` inherits `False`. Keep requests polite and sequential per category/page when order matters.
   - **Home (`host="home"`):** Set `"ROBOTSTXT_OBEY": True`, `"CONCURRENT_REQUESTS": 1`, `"DOWNLOAD_DELAY": 2` (or higher), `"RETRY_HTTP_CODES": [500, 502, 503, 504]`, and browser-shaped headers (`Accept-Language: he-IL,he;q=0.9`). Respect `robots.txt` paths strictly.
5. **Deterministic category order:** If a product can appear in multiple categories/slots, chain or sort requests deterministically (e.g. `SCOPED_SLOTS` order in `yahav.py`) and keep a `self._seen` set so `category_guess` never flips between nights.
6. **Completeness tracking (`closed`):** Track expected vs completed sections/categories. On missing sections, unexpected JSON/HTML shapes, repeated pagination cards, or silent category fallbacks, omit adding that section to `_completed` and set `stats.set_value("crawl/incomplete", True)` in `closed()`.
   - Also set `stats.set_value("crawl/expected_sections", ...)` and `stats.set_value("crawl/completed_sections", ...)`.
   - Never let `run_spider.py` treat a partial/broken scrape as a clean complete snapshot.
7. **Raw data hygiene:**
   - **Do NOT parse or clean `title_raw`** in the spider — title parsing belongs in `normalize_and_match.py` / `matching.py`.
   - **Round prices half-up** to whole ILS `int` using `Decimal(..., rounding=ROUND_HALF_UP)` (never Python `round()`, which is half-to-even).
   - **Never invent stock or Eilat prices:** set `in_stock = True` / `False` only from real vendor signals (or `None` if unknown). Never calculate VAT-free Eilat prices; Eilat prices are observed only.
   - **PC parts only:** exclude monitors, peripherals, software, prebuilt PCs, and cables unless they belong to a part category.

---

## `ListingItem` field contract

| Field | Required | Value |
|---|---|---|
| `vendor_id` | yes | Exact lowercase vendor id (e.g. `"yahav"`) |
| `vendor_sku` | yes | Stable vendor key (`str`). Prefer MPN if exposed; otherwise store's stable product id |
| `url` | yes | Canonical `https://...` product URL |
| `title_raw` | yes | Verbatim product title (`str`) |
| `price_ils` | yes | Standalone regular price in whole ILS (`int`) or `None` |
| `in_stock` | yes | `bool` (`True`/`False`) or `None` if unknown |
| `category_guess` | yes | Use canonical keys from `CATEGORY_ALIASES` in [scraper/matching.py](../../scraper/matching.py): `cpu`, `motherboard`, `memory` (or `ram`), `gpu`, `storage` (or `ssd`/`hdd`/`harddrive`), `psu`, `case`, `case_fan` (or `case_fans`), `cooling` (or `cpu_cooler_air`/`cpu_cooler_aio`), `thermal_paste` |
| `image_url` | recommended | Full `https://...` image URL or `None` |
| `scraped_at` | yes | `datetime.now(timezone.utc).isoformat()` |
| `vendor_meta` | optional | Raw structured dict from API (never guessed labels) |
| `price_promo_ils` / `price_was_ils` / `promo_kind` / `promo_text_raw` | optional | Only when vendor has explicit bundle/new-PC or strikethrough sale prices |
| `channel` | optional | Omit or `"main"` for regular runs (`"eilat"` only for Eilat crawls) |

---

## Drop-in spider skeleton (`scraper/spiders/<vendor>.py`)

Use this template as the starting point for `scraper/spiders/<vendor>.py`:

```python
"""<VendorDisplayName> (<domain>) spider.

Rules: README.md "Scraping rules".
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from urllib.parse import urljoin

import scrapy

from scraper.crawl_outcome import StopOnBlockMiddleware, stop_failure
from scraper.items import ListingItem
from scraper.settings import PLAIN_HTTP_SETTINGS

VENDOR_ID = "<vendor>"
SITE_BASE = "https://<domain>"

# Map vendor category/slot keys -> (expected_label, category_guess)
# Keep order deterministic so cross-category duplicates always keep the same category_guess.
CATEGORIES = [
    # ("<source_key>", "cpu"),
]


def _round_price(raw_price) -> int | None:
    """Whole shekels, round-half-up."""
    if raw_price is None or raw_price == "":
        return None
    try:
        return int(Decimal(str(raw_price)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    except (InvalidOperation, ValueError):
        return None


class VendorSpider(scrapy.Spider):
    name = VENDOR_ID
    allowed_domains = ["<domain>"]
    custom_settings = {
        **PLAIN_HTTP_SETTINGS,
        "DOWNLOADER_MIDDLEWARES": {"scraper.crawl_outcome.StopOnBlockMiddleware": 950},
        # For home-IP vendors, uncomment:
        # "ROBOTSTXT_OBEY": True,
        # "CONCURRENT_REQUESTS": 1,
        # "DOWNLOAD_DELAY": 2,
        # "RETRY_HTTP_CODES": [500, 502, 503, 504],
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._seen_keys: set[str] = set()
        self._completed: set[str] = set()

    def start_requests(self):
        yield from self._build_requests()

    async def start(self):
        for request in self._build_requests():
            yield request

    def _build_requests(self):
        for source_key, category_guess in CATEGORIES:
            yield scrapy.Request(
                url=f"{SITE_BASE}/...",
                callback=self.parse_category,
                errback=self.handle_error,
                cb_kwargs={"source_key": source_key, "category_guess": category_guess},
            )

    def handle_error(self, failure):
        stop_failure(self, failure)
        self.logger.error("[%s] request failed (%s)", VENDOR_ID, type(failure.value).__name__)

    def parse_category(self, response, source_key: str, category_guess: str):
        # 1. Validate response shape (fail section without marking completed if invalid)
        # 2. Extract rows, guard against repeated pages/cards
        # 3. Mark section complete once verified: self._completed.add(source_key)
        # 4. Yield ListingItem(...) for each unseen item
        now = datetime.now(timezone.utc).isoformat()
        for row in []:
            sku = str(row["id"]).strip()
            if not sku or sku in self._seen_keys:
                continue
            self._seen_keys.add(sku)
            yield ListingItem(
                vendor_id=VENDOR_ID,
                vendor_sku=sku,
                url=urljoin(SITE_BASE, str(row["url"])),
                title_raw=str(row["title"]),
                price_ils=_round_price(row.get("price")),
                in_stock=bool(row.get("in_stock")),
                category_guess=category_guess,
                image_url=urljoin(SITE_BASE, str(row["image"])) if row.get("image") else None,
                scraped_at=now,
            )

    def closed(self, reason):
        stats = self.crawler.stats
        assert stats is not None
        expected = {k for k, _ in CATEGORIES}
        stats.set_value("crawl/expected_sections", len(expected))
        stats.set_value("crawl/completed_sections", len(self._completed))
        if self._completed != expected:
            stats.set_value("crawl/incomplete", True)
```

---

## Integration checklist (only when Scope = `full-integration`)

A standalone spider can be tested immediately with `scrapy crawl <vendor> -o <vendor>_test.jsonl`.
To include it in the catalog, ops console, site UI, and CI/Nano schedules, wire these touchpoints:

### 1. Pipeline & registries (Python)
- [scraper/ops/registry.py](../../scraper/ops/registry.py): Add `Vendor("<vendor>", "<Label>", "<cloud|home>", True, <min_rows>, "<06:00|04:00>")` to `VENDORS` (`min_rows` ≈ 75–80% of steady-state count).
- [scraper/normalize_and_match.py](../../scraper/normalize_and_match.py):
  - Add `"<vendor>"` to `VENDOR_SPIDER_NAMES`.
  - If `vendor_sku` is only an internal numeric DB id, add `"<vendor>"` to `NUMERIC_ID_VENDORS` (and build a detail spider supplying `extra.real_sku`).
- [scraper/build_price_history.py](../../scraper/build_price_history.py): Add `"<vendor>"` to `SNAPSHOT_VENDORS`.
- [scraper/eilat.py](../../scraper/eilat.py): If the vendor has no Eilat branch, add `"<vendor>"` to `NO_EILAT_STORE`.
- [scraper/image_score.py](../../scraper/image_score.py) & [data/matching/image_vendor_priority.json](../../data/matching/image_vendor_priority.json): Add `"<vendor>"` to `DEFAULT_ORDER` and category priority lists.

### 2. Frontend UI (`site/`)
- [site/src/i18n.ts](../../site/src/i18n.ts): Add `"<vendor>"` to `ACTIVE_VENDORS` and `<vendor>: "<Label>"` to `VENDOR_LABELS`.
- [site/src/ui/vendor.ts](../../site/src/ui/vendor.ts): Add `"<vendor>"` to `KNOWN`, put the logo in `site/src/assets/vendors/<vendor>.webp`, import it and add it to `LOGOS`. Without a logo the first three letters of the label are shown.
- [site/src/styles/tokens.css](../../site/src/styles/tokens.css) & [site/src/styles/components/vendor.css](../../site/src/styles/components/vendor.css): Add light/dark `--v-<vendor>` and `--v-<vendor>-soft` tokens plus `.vdot--<vendor>`.

### 3. Scheduling & detail enrichment (optional)
- **Cloud vendor:** Add `"<vendor>"` to the `list` output in `.github/workflows/scrape-cloud.yml`.
- **Home vendor:** Create a wrapper in `nano/` modeled on `nano/run_onepc.sh` (never add home vendors to `scrape-cloud.yml`).
- **Detail enrichment (if specs/MPNs require product pages):** Add `<Vendor>DetailSpider` in [scraper/spiders/detail_pages.py](../../scraper/spiders/detail_pages.py), register in `SPIDERS` in [scraper/run_cloud_detail.py](../../scraper/run_cloud_detail.py) (if cloud), and add `"<vendor>"` to `VENDORS` in [scraper/make_detail_pending.py](../../scraper/make_detail_pending.py).

### 4. Checks & tests that pin vendor lists
Update offline tests when adding a vendor or workflow entry:
- [scripts/check_vendor_listing_crawls.py](../../scripts/check_vendor_listing_crawls.py) — add offline fixture tests for complete, error, block, and incomplete cases.
- [scripts/check_cloud_schedule.py](../../scripts/check_cloud_schedule.py), [scripts/check_cloud_detail.py](../../scripts/check_cloud_detail.py), [scripts/check_ops_report.py](../../scripts/check_ops_report.py), [scripts/check_ledgers.py](../../scripts/check_ledgers.py), [scripts/check_detail_pending.py](../../scripts/check_detail_pending.py) — check if vendor tuples need the new vendor.

---

## Verification before finishing

1. **Test crawl (never write to `data/raw/` during development):**
   ```bash
   scrapy crawl <vendor> -o <vendor>_test.jsonl
   ```
   Verify non-zero rows, valid `ListingItem` fields, realistic `price_ils` integers, valid `category_guess` values, no duplicate `vendor_sku` rows, and clean logs (no `robotstxt/forbidden`, no unhandled spider exceptions). Note `*_test.jsonl` is gitignored.
2. **Offline code suite (required):**
   ```bash
   python scripts/run_checks.py --suite code
   ```
3. **Frontend checks (required if `site/` was edited):**
   ```bash
   npm --prefix site test
   npm --prefix site run lint
   npm --prefix site run build
   ```
4. **Never** run `python scraper/run_spider.py <vendor>` for a home-IP vendor from a datacenter/unapproved host, and **never** commit `*_test.jsonl`, credentials, or unrequested production crawls.
