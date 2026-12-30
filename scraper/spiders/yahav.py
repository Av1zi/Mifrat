"""
YahavPC (yahavpc.co.il) spider - public product pages.

## Why this file exists

YahavPC ("יהב מחשבים") is an Israeli vendor whose storefront category pages and
PC-builder endpoints sit behind Cloudflare. The builder API used previously
(`/api/BuildInit`, `/api/BuildSearch`) now answers the cloud crawler with a
Cloudflare challenge (403), so automated listing collection moved to the
public product pages on 2026-12-19. `sitemap.xml` and `/product/<id>` pages
load normally and are the approved price source.

Discovery:
- `sitemap.xml` lists `/product/<id>/<slug>` URLs for the store's catalogue.
- The latest installed `data/raw/<day>/yahav.jsonl` snapshot is unioned in so
  a scoped product that is temporarily absent from the sitemap is not dropped
  from tonight's refresh. New products come from the sitemap.
- Product pages redirect `/product/<id>` -> `/product/<id>/<slug>`; redirects
  are followed normally (there is no POST body to lose).

Scope: the PC-part breadcrumb categories in SCOPED_SLOTS only (identical
vendor category ids to the old builder slots). Software, monitors,
peripherals, UPSes, printers, cables and the rest of the store are skipped
after reading the product's breadcrumb. Category pages are NOT fetched:
Cloudflare challenges them, while product pages load normally.

## Disguise (Playwright Chromium)

YahavPC sits behind Cloudflare. The cloud crawler's plain-HTTP TLS
fingerprint was answered with repeated 403s (see decisions.md), while the
same pages load from a residential IP. The 403 is a Cloudflare JS challenge
(`cf-mitigated: challenge`), not a hard IP block: from the same datacenter IP
the sitemap answers 200 while product pages 403. curl_cffi impersonates the
TLS handshake but cannot execute the challenge's JavaScript, so every request
now runs through the project's Playwright handler (Chromium, the shared
`default` context), which executes JS and clears the challenge. One profile
per run, no rotation: a 403 is a stop signal (StopOnBlockMiddleware), not a
cue to probe other fingerprints. The browser-shaped UA and client hints come
from the global settings and the shared Playwright context.

## Product page fields

Verified against live public pages 2026-12-19 (`/product/11270` etc.):

  <ol class=breadcrumb>...<a href=/category/19/...>...</a></ol>
  <h1 itemprop=name class=p-name>...</h1>
  <h2 class=p-sn>מק"ט: SPATIUM-S270-480GB</h2>
  <span itemprop=price content=400>400 ₪</span>
  <img itemprop=image src="/img/p/11270/g1.png?v=...">

The listing keeps the numeric product id as `vendor_sku` (same identity as
before; detail rows still provide `extra.real_sku` from `h2.p-sn`). The
breadcrumb's deepest category link supplies `category_guess` via
SCOPED_SLOTS. Prices are integer ILS from `itemprop=price content`; 0,
negative and missing prices are skipped rather than guessed.

## Stock

The public product page has no availability signal (it says to contact the
store for current stock). As instructed, this spider leaves `in_stock` as
None ("unknown"); it does NOT infer in-stock from the presence of an
"add to cart" button. The old builder emitted True because the builder only
listed buildable items.

## Completeness

`crawl/expected_sections` is the number of discovered product pages (sitemap
union previous snapshot) and `crawl/completed_sections` is the number of
pages that answered cleanly (including a 404/410 gone and out-of-scope pages).
A sitemap failure or a product request/parse failure sets `crawl/incomplete`
so `run_spider.py` does not install a thin snapshot. Block responses
(403/429/Cloudflare challenge) still stop the whole run via
StopOnBlockMiddleware.

## Gotcha (binding, same as every other spider here)
Scrapy >=2.13 uses `async def start()`; older environments only call
`start_requests()`. Both are defined and share `_build_requests()` —
removing either silently yields a 0-request, 0-item, instant close.
"""
import html
import json
import re
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path

import scrapy
from scrapy_playwright.page import PageMethod

from scraper.items import ListingItem

VENDOR_ID = "yahav"
SITE_BASE = "https://yahavpc.co.il"
SITEMAP_URL = f"{SITE_BASE}/sitemap.xml"
PRODUCT_URL = f"{SITE_BASE}/product/{{pid}}"
IMAGE_URL = f"{SITE_BASE}/img/p/{{pid}}/g1.png"

# Route every yahav request through the project's Playwright handler so
# Cloudflare's JS challenge is executed and cleared (same shape as
# PlonterDetailSpider). The shared "default" context carries the browser-
# shaped Chrome/128 UA + he-IL headers from settings.py.
_PLAYWRIGHT_META = {
    "playwright": True,
    "playwright_include_page": False,
    "playwright_context": "default",
}

# Cloudflare JS-challenge wait. The scrapy-playwright handler captures the
# response at page.goto() time, before the challenge JavaScript has run, so
# a challenged product page arrives as a stale 403 carrying the challenge
# body. The page method below waits for the real breadcrumb, which only
# appears once the challenge JS has solved and reloaded the page; the solved
# cf_clearance cookie then lives on the shared "default" context. A hard IP
# block never produces the breadcrumb and the wait times out, so parse_product
# can judge the stale response and retry (Plonter-style bounded retries).
_CHALLENGE_TIMEOUT_MS = 20000
_MAX_CHALLENGE_RETRIES = 3


async def _wait_for_challenge(page):
    """Wait for Cloudflare's JS challenge to resolve on this page.

    page.goto() returns the initial 403 challenge page before the challenge
    JavaScript has run. The JS then sets cf_clearance and reloads to the real
    product page. Waiting for the real breadcrumb gives the challenge time to
    solve. The timeout is swallowed so parse_product can judge the stale
    response (resolved challenge carries the real body under a stale 403).

    Must be a coroutine: the scrapy-playwright handler awaits page methods via
    _maybe_await (handler.py _apply_page_methods), so an async def is awaited
    and the wait actually blocks until the challenge resolves or times out. A
    sync function returning the coroutine would leave it unawaited (no-op).
    """
    try:
        await page.wait_for_selector("ol.breadcrumb", timeout=_CHALLENGE_TIMEOUT_MS)
    except Exception:
        pass

# Project data/raw directory; module-relative so a scrapy crawl from any cwd
# still finds the last installed snapshot.
RAW_DIR = Path(__file__).resolve().parents[2] / "data" / "raw"

_PRODUCT_PATH_RE = re.compile(r"/product/(\d+)(?:/|$)")
_NUMERIC_ID_RE = re.compile(r"\d+")
_CATEGORY_PATH_RE = re.compile(r"/category/(\d+)(?:/|$)")

# Vendor category id slots -> (expected Hebrew slot name, category_guess).
#
# Kept identical to the old builder slot keys: they are the store's CMS
# taxonomy. category_guess strings intentionally reuse the vocabulary the
# other spiders emit ("ram" like TMS, "cpu_cooling"/"case_fans"/"harddrive"
# like 1PC, "storage"/"case" everywhere) so matching.CATEGORY_ALIASES
# resolves them unchanged. Definition order is also the priority when a
# breadcrumb ever carries more than one scoped category.
SCOPED_SLOTS = {
    (11, 12): ("מעבד", "cpu"),
    (13, 14): ("לוח אם", "motherboard"),
    (15,): ("זיכרון", "ram"),
    (17,): ("כרטיס מסך", "gpu"),
    (18, 21): ("כונן קשיח", "harddrive"),
    (19,): ("כונן SSD", "storage"),
    (24,): ("מארז", "case"),
    (26,): ("ספק כוח", "psu"),
    (27, 28): ("מערכת קירור מעבד", "cpu_cooling"),
    (29, 73): ("מאווררים למארז", "case_fans"),
    (31,): ("משחה טרמית (אופציונלי)", "thermal_paste"),
}


def _round_price(raw_price):
    """Whole shekels, round-half-up."""
    if raw_price is None or raw_price == "":
        return None
    try:
        return int(Decimal(str(raw_price)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    except (InvalidOperation, ValueError):
        return None


def _parse_price(values):
    """First positive integer price from content/text values, else None."""
    for raw in values or ():
        if raw is None:
            continue
        text = html.unescape(str(raw))
        text = text.replace(",", "").replace("₪", "").strip()
        if not re.fullmatch(r"-?\d+(?:\.\d+)?", text):
            continue
        price = _round_price(text)
        if price is not None and price > 0:
            return price
    return None


def _clean_text(parts):
    return re.sub(r"\s+", " ", html.unescape(" ".join(parts))).strip()


def _product_id(url):
    match = _PRODUCT_PATH_RE.search(str(url or ""))
    return match.group(1) if match else None


def previous_product_ids(raw_dir=None):
    """Product ids from the newest installed YahavPC snapshot, if any.

    The sitemap alone misses a few current products (observed 2026-12-19);
    carrying the last successful snapshot's ids forward keeps nightly price
    refresh coverage complete. Returns an empty set when no snapshot exists.
    """
    root = Path(raw_dir) if raw_dir is not None else RAW_DIR
    if not root.is_dir():
        return set()
    folders = [p for p in root.iterdir()
               if p.is_dir() and p.name != "detail"
               and re.fullmatch(r"\d{4}-\d{2}-\d{2}", p.name)]
    for folder in sorted(folders, key=lambda p: p.name, reverse=True):
        path = folder / f"{VENDOR_ID}.jsonl"
        if not path.is_file():
            continue
        ids = set()
        try:
            with path.open(encoding="utf-8") as handle:
                for line in handle:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(row, dict) or row.get("vendor_id") != VENDOR_ID:
                        continue
                    sku = str(row.get("vendor_sku") or "").strip()
                    if _NUMERIC_ID_RE.fullmatch(sku):
                        ids.add(sku)
        except OSError:
            continue
        if ids:
            return ids
    return set()


class YahavSpider(scrapy.Spider):
    name = "yahav"
    custom_settings = {
        # No DOWNLOAD_HANDLERS override: inherit the project's global
        # Playwright handler so Cloudflare's JS challenge is executed and
        # cleared. Each request opts in via meta["playwright"] (see
        # _sitemap_request / _product_request); without it the handler falls
        # back to plain HTTP, which is the fingerprint that drew the 403s.
        "DOWNLOADER_MIDDLEWARES": {
            "scraper.crawl_outcome.StopOnBlockMiddleware": 950,
        },
        # A full public-catalog pass is ~2,500 product pages. The global 1.5s
        # delay would put it close to the 90-minute cloud job timeout, so use
        # a shorter randomized delay (0.375-1.125s at Scrapy's 0.5-1.5x
        # randomization), still one request per slot interval with concurrency
        # 2. A block stops the run through StopOnBlockMiddleware.
        "DOWNLOAD_DELAY": 0.75,
    }
    allowed_domains = ["yahavpc.co.il"]
    # 403 must reach parse_product, not the errback: a Playwright product
    # request can carry a stale 403 challenge status (the handler captures it
    # at page.goto() time) even after the challenge JS solved and reloaded the
    # page. parse_product judges the stale response (resolved challenge carries
    # the real body under a stale 403) and retries against the shared context.
    # Same shape as tms.py / plonter.py / ksp.py, which list the block codes.
    handle_httpstatus_list = [403, 404, 410]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._expected = 0
        self._completed: set[str] = set()
        self._sitemap_ok = False
        self._had_failure = False
        self._out_of_scope = 0

    def start_requests(self):
        yield from self._build_requests()

    async def start(self):
        for request in self._build_requests():
            yield request

    def _build_requests(self):
        yield self._sitemap_request()

    def _sitemap_request(self):
        return scrapy.Request(
            url=SITEMAP_URL,
            callback=self.parse_sitemap,
            errback=self.handle_sitemap_error,
            meta=_PLAYWRIGHT_META,
            dont_filter=True,
        )

    def _product_request(self, product_id, url=None, attempt=1):
        return scrapy.Request(
            url=url or PRODUCT_URL.format(pid=product_id),
            callback=self.parse_product,
            errback=self.handle_product_error,
            meta={
                **_PLAYWRIGHT_META,
                "product_id": product_id,
                "product_attempt": attempt,
                # Wait for the Cloudflare challenge to resolve before the
                # handler reads the page (see _wait_for_challenge).
                "playwright_page_methods": [PageMethod(_wait_for_challenge)],
            },
            dont_filter=True,
        )

    def handle_sitemap_error(self, failure):
        self._sitemap_ok = False
        self._had_failure = True
        self.logger.error(
            "[yahav] sitemap request failed (%s)", type(failure.value).__name__,
        )

    def handle_product_error(self, failure):
        self._had_failure = True
        self.logger.error(
            "[yahav] product %s request failed (%s)",
            failure.request.meta.get("product_id", "?"),
            type(failure.value).__name__,
        )

    def parse_sitemap(self, response):
        if response.status != 200:
            self._sitemap_ok = False
            self._had_failure = True
            self.logger.error(
                "[yahav] sitemap answered HTTP %s — cannot discover products",
                response.status,
            )
            return

        locs = [loc.strip() for loc in
                response.xpath("//*[local-name()='loc']/text()").getall()
                if loc and loc.strip()]
        sitemap_urls = {}
        for loc in locs:
            product_id = _product_id(loc)
            if product_id and product_id not in sitemap_urls:
                sitemap_urls[product_id] = loc
        if not sitemap_urls:
            self._sitemap_ok = False
            self._had_failure = True
            self.logger.error(
                "[yahav] sitemap (%d locs) exposed no product URLs — "
                "URL shape may have changed", len(locs),
            )
        else:
            self._sitemap_ok = True

        previous = previous_product_ids()
        ids = sorted(set(sitemap_urls) | previous, key=int)
        self._expected = len(ids)
        self.logger.info(
            "[yahav] sitemap lists %d products, %d previous-snapshot-only "
            "ids, %d product pages to fetch",
            len(sitemap_urls), len(previous - set(sitemap_urls)), len(ids),
        )
        for product_id in ids:
            # Sitemap locs already carry the canonical slug (200). Only
            # previous-snapshot ids absent from the sitemap use the short
            # /product/<id> form, which redirects to the slug page.
            yield self._product_request(product_id, sitemap_urls.get(product_id))

    def _category_guess(self, hrefs):
        category_ids = set()
        for href in hrefs:
            match = _CATEGORY_PATH_RE.search(str(href or ""))
            if match:
                category_ids.add(int(match.group(1)))
        if not category_ids:
            return None
        for slot_ids, (_, guess) in SCOPED_SLOTS.items():
            if category_ids.intersection(slot_ids):
                return guess
        return None

    def parse_product(self, response):
        product_id = str(response.meta.get("product_id") or _product_id(response.url) or "")
        if not product_id:
            self._had_failure = True
            self.logger.error("[yahav] product response without a product id")
            return

        if response.status in (404, 410):
            self.logger.warning(
                "[yahav] product %s page is gone (HTTP %s)",
                product_id, response.status,
            )
            self._completed.add(product_id)
            return

        # Cloudflare JS challenge: the handler captures the stale 403 from
        # page.goto() before the challenge JavaScript resolves. The page
        # method above waits for the real breadcrumb, so a solved challenge
        # carries the real body under a stale 403 status — parse it. An
        # unsolved challenge is retried against the shared context, where the
        # solved cf_clearance cookie lives (Plonter-style bounded retries).
        challenge_resolved = False
        if response.status == 403:
            challenge_resolved = bool(response.css("ol.breadcrumb"))
            if challenge_resolved:
                # The challenge JS solved and reloaded the page; the handler
                # still carries the stale 403 status. Count it as resolved so
                # outcome() does not report the whole run as blocked.
                self.crawler.stats.inc_value("yahav/challenge_resolved")
            if not challenge_resolved:
                attempt = int(response.meta.get("product_attempt") or 1)
                if attempt < _MAX_CHALLENGE_RETRIES:
                    self.logger.info(
                        "[yahav] product %s challenge not cleared "
                        "(attempt %d/%d), retrying",
                        product_id, attempt, _MAX_CHALLENGE_RETRIES,
                    )
                    yield self._product_request(
                        product_id, response.url, attempt + 1,
                    )
                    return
                self._had_failure = True
                self.logger.error(
                    "[yahav] product %s still challenged after %d attempts",
                    product_id, _MAX_CHALLENGE_RETRIES,
                )
                return

        if response.status != 200 and not challenge_resolved:
            self._had_failure = True
            self.logger.error(
                "[yahav] product %s answered HTTP %s",
                product_id, response.status,
            )
            return

        breadcrumb = response.css("ol.breadcrumb")
        if not breadcrumb:
            self._had_failure = True
            self.logger.error(
                "[yahav] product %s page has no breadcrumb — layout changed?",
                product_id,
            )
            return

        name_text = response.css("h1[itemprop='name']").xpath(".//text()").getall()
        title = _clean_text(name_text)
        if not title:
            self._had_failure = True
            self.logger.error(
                "[yahav] product %s page has no itemprop=name title",
                product_id,
            )
            return

        guess = self._category_guess(breadcrumb.css("a::attr(href)").getall())
        if guess is None:
            self._out_of_scope += 1
            self._completed.add(product_id)
            return

        price_values = (
            response.css("span[itemprop='price']::attr(content)").getall()
            + response.css("span[itemprop='price']").xpath(".//text()").getall()
        )
        price = _parse_price(price_values)
        if price is None:
            self.logger.warning(
                "[yahav] product %s (%s) has no positive price — skipped",
                product_id, guess,
            )
            self._completed.add(product_id)
            return

        image_present = bool(
            response.css("img[itemprop='image'], div.p-img[data-src]").get()
        )
        self._completed.add(product_id)
        yield ListingItem(
            vendor_id=VENDOR_ID,
            vendor_sku=product_id,
            title_raw=title,
            url=PRODUCT_URL.format(pid=product_id),
            price_ils=price,
            in_stock=None,
            category_guess=guess,
            image_url=IMAGE_URL.format(pid=product_id) if image_present else None,
            scraped_at=datetime.now(timezone.utc).isoformat(),
        )

    def closed(self, reason):
        stats = self.crawler.stats
        assert stats is not None  # Scrapy attaches the collector before opening the spider.
        expected = self._expected if self._sitemap_ok else max(self._expected, 1)
        stats.set_value("crawl/expected_sections", expected)
        stats.set_value("crawl/completed_sections", len(self._completed))
        stats.set_value("yahav/out_of_scope", self._out_of_scope)
        if (not self._sitemap_ok or len(self._completed) != self._expected
                or self._had_failure):
            stats.set_value("crawl/incomplete", True)
