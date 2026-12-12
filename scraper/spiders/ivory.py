"""
Ivory (ivory.co.il) spider.

## robots.txt CONFIRMED: remarkably permissive — only two rules for
User-agent: * — Disallow: /files/banners/ and Disallow: /catalog_compare.php.
Nothing this spider hits is disallowed; the project's robots.txt-disregard
decision isn't even needed here.

## The API (Aug 2026, see IvoryFindings.md + owner confirmation)

Ivory's PC-builder tool exposes an internal JSON API, same pattern as
TMS's configurator and 1PC's CategoryViewData — CONFIRMED as a plain GET
with query params (not POST form data as originally assumed):

  GET https://www.ivory.co.il/computer/{platform}/ws/get
      ?source_parent={id}&selectedProds=%5B%5D

  platform: "intel" or "amd" — BOTH confirmed directly (Intel from the
  original recon, AMD confirmed by owner: source_parent=2675 works at
  computer/amd/ws/get exactly like the Intel endpoint).

`selectedProds=[]` CONFIRMED (owner tested) to return the full unfiltered
category on both Ivory and 1PC — not a narrowed default view. No more
guessing on that front.

Response is JSON: `Build.categories[]` includes unrequested category metadata.
Only the entry matching `source_parent` has the requested `products` map,
keyed `"itm-<id>"`, e.g.:

  {
    "id": 43970, "title": "מעבד Intel® Core™ i3-12100...",
    "barcode": "I3-12100", "parent": 2674, "price": 499,
    "picture": "files/catalog/reg/....webp", "cuts": [...], ...
  }

`barcode` CONFIRMED to just be the vendor SKU (owner checked — not some
separate internal code). `id` is the numeric product id, and CONFIRMED
(owner checked view-source) to be exactly what resolves the product page:

  https://www.ivory.co.il/catalog.php?id={id}

## Shared categories — only request once, not per platform

Cooling, RAM, storage, GPU, PSU, case, and case fans use the SAME
source_parent regardless of platform and CONFIRMED (owner checked) to
return the identical full set either way — no need to hit them under both
intel and amd. Only CPU and motherboard are genuinely platform-specific
(different socket, different source_parent). CATEGORIES below reflects
this: shared categories appear once, arbitrarily under the "intel" URL
since that's just where they happen to live, not because they're
Intel-specific data.

## Stock status

The API payload does not contain an explicit stock field. However,
products that appear in the response are available for purchase.
Therefore we set `in_stock = True` for every yielded item.
"""
import json
from datetime import datetime, timezone
from urllib.parse import urlencode, urljoin
import re

import scrapy

from scraper.items import ListingItem
from scraper.settings import PLAIN_HTTP_SETTINGS

VENDOR_ID = "ivory"

WS_GET_URL = "https://www.ivory.co.il/computer/{platform}/ws/get"
PRODUCT_URL_TEMPLATE = "https://www.ivory.co.il/catalog.php?id={id}"

# (category_guess, platform, source_parent)
# CPU/motherboard are genuinely platform-specific (different socket).
# Everything else is shared across platforms — requested once, not twice.
CATEGORIES = [
    ("cpu", "intel", 2674),
    ("cpu", "amd", 2675),
    ("motherboard", "intel", 2653),
    ("motherboard", "amd", 2676),
    ("cpu_cooler_air", "intel", 6083),
    ("cpu_cooler_aio", "intel", 11656),
    ("ram", "intel", 2649),
    ("ssd", "intel", 2672),
    ("hdd", "intel", 2720),
    ("gpu", "intel", 2652),
    ("psu", "intel", 5347),
    ("case", "intel", 2628),
    ("case_fans", "intel", 6084),
]


class IvorySpider(scrapy.Spider):
    name = "ivory"
    custom_settings = {
        **PLAIN_HTTP_SETTINGS,
        "DOWNLOADER_MIDDLEWARES": {"scraper.crawl_outcome.StopOnBlockMiddleware": 950},
    }
    allowed_domains = ["ivory.co.il"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._seen_ids = set()  # defensive — categories shouldn't overlap now, but cheap to keep
        self._completed = set()

    async def start(self):
        for request in self._build_requests():
            yield request

    def start_requests(self):
        # Fallback for Scrapy <2.13 — see onepc.py/tms.py for why both
        # entrypoints are defined; the async start() one is what actually
        # runs on 2.17.
        yield from self._build_requests()

    def _build_requests(self):
        for category_guess, platform, source_parent in CATEGORIES:
            qs = urlencode({"source_parent": source_parent, "selectedProds": "[]"})
            url = f"{WS_GET_URL.format(platform=platform)}?{qs}"
            yield scrapy.Request(
                url,
                callback=self.parse,
                cb_kwargs={"category_guess": category_guess, "source_parent": source_parent},
                errback=self._request_failed,
            )

    def parse(self, response, category_guess, source_parent):
        try:
            data = json.loads(response.text)
        except ValueError:
            data = None
        build = data.get("Build") if isinstance(data, dict) else None
        categories = build.get("categories") if isinstance(build, dict) else None
        if response.status != 200 or not isinstance(categories, list) or not categories:
            self.logger.warning("[ivory] invalid builder response for category %s", source_parent)
            return

        # The response lists the whole builder menu. Only the requested
        # category is populated; null maps elsewhere are normal metadata.
        selected = [
            cat for cat in categories
            if isinstance(cat, dict) and str(cat.get("source_parent")) == str(source_parent)
        ]
        if len(selected) != 1:
            self.logger.warning("[ivory] expected one entry for category %s, found %s",
                                source_parent, len(selected))
            return
        products = selected[0].get("products")
        if not isinstance(products, dict) and products != []:
            self.logger.warning("[ivory] missing or invalid product map for category %s", source_parent)
            return
        # PHP may serialize an explicitly empty map as an array.
        rows = products.values() if isinstance(products, dict) else ()
        if any(not isinstance(prod, dict) or not re.fullmatch(r"[0-9]+", str(prod.get("id") or ""))
               or not isinstance(prod.get("title"), str) or not prod["title"].strip()
               or str(prod.get("parent")) != str(source_parent) for prod in rows):
            self.logger.warning("[ivory] invalid product or mismatched parent for category %s", source_parent)
            return
        self._completed.add(source_parent)
        for prod in rows:
            pid = str(prod["id"])
            if pid in self._seen_ids:
                continue
            self._seen_ids.add(pid)
            # Inspect already-fetched fields without promoting an unverified
            # builder amount into the catalog. Values stay diagnostic until
            # exact product-page pairs establish the field's meaning.
            regional_fields = sorted(key for key in prod if re.search(r"eilat|אילת", key, re.I))[:8]
            stats = getattr(getattr(self, "crawler", None), "stats", None)
            if stats is not None:
                stats.inc_value("ivory/builder_regional_fields/present" if regional_fields
                                else "ivory/builder_regional_fields/absent")

            # The builder API returns a per-product `picture` path
            # (e.g. "files/catalog/reg/....webp") — free photo coverage
            # for every listing without opening the detail page. Detail
            # og:image still wins when present (see _merge_detail_specs).
            picture = prod.get("picture")
            picture_path = str(picture or "").lstrip("/")
            # The builder API returns its request mount point as part of
            # the image path; public images live at the Ivory root.
            picture_path = re.sub(r"^computer/[^/]+/ws/", "", picture_path)
            image_url = (
                urljoin("https://www.ivory.co.il/", picture_path)
                if picture
                else None
            )

            yield ListingItem(
                vendor_id=VENDOR_ID,
                vendor_sku=prod.get("barcode"),
                title_raw=prod.get("title"),
                url=PRODUCT_URL_TEMPLATE.format(id=pid),
                price_ils=prod.get("price"),
                # All products returned are available for sale
                in_stock=True,
                category_guess=category_guess,
                image_url=image_url,
                vendor_meta={
                    "description": prod.get("description"),
                    "parent": prod.get("parent"),
                    # Builder's per-product compatibility/feature tags —
                    # decoded downstream via data/ivory_cut_labels.json
                    # (the table is committed; it is not inferred at runtime).
                    "cuts": prod.get("cuts"),
                    **({"regional_field_candidates": {
                        key: prod[key] for key in regional_fields
                        if type(prod[key]) in (int, float, bool) or prod[key] is None
                    }} if regional_fields else {}),
                },
                scraped_at=datetime.now(timezone.utc).isoformat(),
            )

    def _request_failed(self, failure):
        self.logger.warning(
            "[ivory] category request failed (%s)", type(failure.value).__name__,
        )

    def closed(self, reason):
        stats = self.crawler.stats
        assert stats is not None  # Scrapy attaches the collector before opening the spider.
        expected = {parent for _, _, parent in CATEGORIES}
        stats.set_value("crawl/expected_sections", len(expected))
        stats.set_value("crawl/completed_sections", len(self._completed))
        if self._completed != expected:
            stats.set_value("crawl/incomplete", True)
