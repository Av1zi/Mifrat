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

## Disguise (curl_cffi Chrome TLS)

YahavPC sits behind Cloudflare. The cloud crawler's plain-HTTP TLS
fingerprint was answered with repeated 403s (see decisions.md), while the
same pages load from a residential IP. Every request now runs through
`scrapy_curl_cffi` with a pinned Chrome TLS profile (`IMPERSONATE`), so the
handshake looks like a real Chrome browser. One profile per run, no
rotation: a 403 is a stop signal (StopOnBlockMiddleware), not a cue to
probe other fingerprints. The browser-shaped UA and client hints below keep
the request coherent with that TLS profile.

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

from scraper.items import ListingItem

VENDOR_ID = "yahav"
SITE_BASE = "https://yahavpc.co.il"
SITEMAP_URL = f"{SITE_BASE}/sitemap.xml"
PRODUCT_URL = f"{SITE_BASE}/product/{{pid}}"
IMAGE_URL = f"{SITE_BASE}/img/p/{{pid}}/g1.png"

# Pin the TLS profile instead of the moving "chrome" alias (same discipline
# as ksp.py). The cloud crawler's plain-HTTP fingerprint drew repeated 403s
# while the same pages load from a residential IP; a pinned Chrome TLS
# profile is the disguise lever. One profile per run, no rotation: a 403 is
# a stop signal (StopOnBlockMiddleware), not a cue to probe other profiles.
IMPERSONATE = "chrome146"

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


class YahavFingerprintMiddleware:
    """Attach the pinned Chrome TLS profile to every YahavPC request.

    One profile per run: rotating fingerprints on a 403 would be probing the
    WAF, which the home-IP exception forbids. A 403 is a stop signal
    (StopOnBlockMiddleware), not a retry cue. The middleware is the right
    place because scrapy_curl_cffi only engages curl_cffi when
    ``curl_cffi_options`` is present in ``request.meta``, so every request
    needs it (same pattern as ksp.py). The browser-shaped UA and headers
    come from the global settings (Chrome/128, he-IL); an explicit UA
    overrides the impersonate profile's default, keeping the request
    coherent without inventing an unobserved browser build.
    """

    IMPERSONATE = IMPERSONATE

    def __init__(self, crawler):
        self.crawler = crawler

    @classmethod
    def from_crawler(cls, crawler):
        return cls(crawler)

    def process_request(self, request):
        spider = self.crawler.spider
        # yahav_detail shares the one fingerprint: same site, same edge.
        if spider is None or not spider.name.startswith(VENDOR_ID):
            return None
        request.meta["curl_cffi_options"] = {"impersonate": self.IMPERSONATE}
        return None


class YahavSpider(scrapy.Spider):
    name = "yahav"
    custom_settings = {
        # Keep Playwright out of this spider and route both schemes through
        # curl_cffi so no plain TLS handshake can leak (same as ksp.py).
        "DOWNLOAD_HANDLERS": {
            "http": "scrapy_curl_cffi.handlers.CurlCffiDownloadHandler",
            "https": "scrapy_curl_cffi.handlers.CurlCffiDownloadHandler",
        },
        "DOWNLOADER_MIDDLEWARES": {
            "scraper.spiders.yahav.YahavFingerprintMiddleware": 543,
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
    handle_httpstatus_list = [404, 410]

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
            dont_filter=True,
        )

    def _product_request(self, product_id, url=None):
        return scrapy.Request(
            url=url or PRODUCT_URL.format(pid=product_id),
            callback=self.parse_product,
            errback=self.handle_product_error,
            meta={"product_id": product_id},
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

        if response.status != 200:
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
