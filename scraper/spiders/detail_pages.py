"""
Detail-page spiders — spec + cover image scrape, run ONCE per vendor_sku.

Design:
- Each spider reads its pending-work list from
  data/detail_pending/<vendor>.json — a JSON list of
  {"vendor_sku": "...", "url": "..."} objects. Something upstream
  (a small script comparing the listing spiders' output against
  data/detail_scraped/<vendor>.json) is responsible for producing
  that pending list; these spiders don't do that comparison
  themselves, to keep "what's already scraped" logic in one place
  rather than duplicated per-spider.
- Output: one DetailItem per product (see below), written to
   data/raw/detail/<vendor>.jsonl via append-only `-o <path>:jsonlines` (Scrapy's
  modern colon syntax) — simpler and less quoting-fragile than the
  `-s "FEEDS={...}"` form used elsewhere in this project, e.g.:
       scrapy crawl tms_detail -o tms_detail_test.jsonl:jsonlines
- Image download is deliberately NOT done inside these spiders.
  At ~5 new items/day, a plain `requests`-based downloader
  (download_images.py, same folder) run once after the spider
  finishes is simpler than wiring up Scrapy's ImagesPipeline for
  this low a volume, and keeps retry/resize logic in one place
  shared across all 4 vendors.
- After a successful run, append the scraped vendor_sku values to
  data/detail_scraped/<vendor>.json — NOT done here either; that's
  the same upstream script's job, run after this spider AND the
  image downloader both succeed, so a crash partway through doesn't
  mark a product "done" without its image.

Rate limiting: TMS runs from the Nano (home IP, datacenter-blocked
per README.md "Scraping rules") — this spider inherits whatever
DOWNLOAD_DELAY/AUTOTHROTTLE settings are already in settings.py for
that context. At ~5 new items/day total across all vendors this is a
non-issue, but do NOT batch-request the full existing catalog through
these spiders on the very first big run — see the note in
decisions.md addendum below.
"""
import html as _html
import json
import re
import scrapy
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse
from scrapy.exceptions import CloseSpider
from scraper.eilat import IVORY_PAGE_ID_SOURCE, NO_EILAT_PRICE, ivory_catalog_id, ivory_product_slug, plausible
from scraper.items import DetailItem  # add this to items.py — shape shown at bottom of file
from scraper.image_urls import candidate_urls, is_probably_not_a_photo, photo_key
from scraper.settings import PLAIN_HTTP_SETTINGS as NON_PLAYWRIGHT_DOWNLOAD_HANDLERS

# Same Scraping rules, rule 6 threshold as spiders/tms.py: two block responses in one
# run closes the spider. Detail-page volume is tiny (~5/day) but it's the
# same home IP and the same site, so the same protection applies.
MAX_BLOCKS_PER_RUN = 2
BLOCK_STATUS_CODES = {403, 429}

# Cloud detail phases stop at the first block, including robots/redirect
# responses, before retry/HTTP-error middleware can hide the verdict.
CLOUD_DETAIL_SETTINGS = {
    **NON_PLAYWRIGHT_DOWNLOAD_HANDLERS,
    "DOWNLOADER_MIDDLEWARES": {"scraper.crawl_outcome.StopOnBlockMiddleware": 950},
    "CONCURRENT_REQUESTS": 1,
    "CONCURRENT_REQUESTS_PER_DOMAIN": 1,
    "RETRY_HTTP_CODES": [408, 425, 500, 502, 503, 504, 522, 524],
}


def _load_pending(vendor: str) -> list:
    path = Path(f"data/detail_pending/{vendor}.json")
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as f:
        return json.load(f)


def _og_image(response) -> str | None:
    """Cover image from meta tags. Vendors disagree on the exact property
    name — Plonter uses og:image:url (not plain og:image), so try the
    common variants plus link[rel=image_src] and twitter:image before
    giving up. Returns an absolute URL as-is (may be relative on some
    templates — callers urljoin it).

    Rejects URLs with an empty basename: Plonter emits a bare
    ".../product_images/full/" directory URL for products without photos,
    and accepting it made the downloader fetch a directory listing as if
    it were a JPEG (Sep 2026: ~100 FAILED lines per run). No basename —
    no image, full stop."""
    candidates: list[str] = []
    for prop in ("og:image", "og:image:url", "og:image:secure_url"):
        url = response.css(f'meta[property="{prop}"]::attr(content)').get()
        if url:
            candidates.append(url.strip())
    for sel in (
        'link[rel="image_src"]::attr(href)',
        'meta[name="twitter:image"]::attr(content)',
        'meta[property="twitter:image"]::attr(content)',
    ):
        url = response.css(sel).get()
        if url:
            candidates.append(url.strip())
    for url in candidates:
        if not url:
            continue
        absolute = response.urljoin(url)
        basename = urlparse(absolute).path.rsplit("/", 1)[-1]
        if basename:
            return absolute
    return None


# Gallery selectors per live-markup verification (Sep 2026), best-first:
#
#   TMS (OpenCart)  a[href*='/image/catalog/products/']  — the popup anchor.
#                   Points at the ORIGINAL (verified 1500x1500) while the
#                   visible <img id="product-main-image"> is the cached
#                   -1000x1000 render and the thumb strip is -74x74/-222x222.
#   1PC (CS-Cart)   [data-full-image-url] / a.cloudzoom-gallery — both carry
#                   the unsuffixed /images/thumbs/<id>_<slug>.jpeg.
#   Ivory           img.product__mainImg (data-original-picture) and the zoom
#                   copy; the page repeats one image, there is no gallery.
#   Plonter         product_images anchors — UNVERIFIED markup (its detail
#                   pages need Playwright), so these are intentionally loose
#                   selectors around the known /product_images/ URL space;
#                   og:image already points at graphics/product_images/full/.
_GALLERY_SELECTORS = (
    "a[href*='/image/catalog/products/']::attr(href)",
    "[data-full-image-url]::attr(data-full-image-url)",
    "a.cloudzoom-gallery::attr(href)",
    "a.cm-image-preview::attr(href)",
    "a[href*='/files/catalog/']::attr(href)",
    "a[href*='product_images']::attr(href)",
    "#product-main-image::attr(src)",
    "img[id^='product-main-image']::attr(src)",
    # 1PC new storefront (Oct 2026): single hero <img class="pdp-hero"
    # data-orig-src="..."> — og:image already carries the same file, this
    # is belt-and-braces for pages where the meta tag is missing.
    "img.pdp-hero::attr(data-orig-src)",
    "img.pdp-hero::attr(src)",
    # YahavPC (Oct 2026): no og:image on the product page at all, so these
    # two ARE the source. The store serves one shot per product at three
    # sizes — /img/p/<id>/xs1.png (listing tile), sm1, and g1 (full) — and
    # both selectors below carry the full-size g1.
    "img[itemprop='image']::attr(src)",
    "div.p-img::attr(data-src)",
    "img.product__mainImg::attr(data-original-picture)",
    "img.product__mainImg::attr(src)",
    "img.btn-zoom::attr(src)",
    "div.picture-wrapper img::attr(src)",
    "img.ty-pict::attr(data-src)",
    "div.product-image img::attr(src)",
    "img[id^='product-image']::attr(src)",
)

# Enough to choose from (a hero shot plus its siblings) without letting a
# 20-image gallery bloat every jsonl line.
MAX_GALLERY_CANDIDATES = 8


def _gallery_images(response) -> list[str]:
    """Ordered, deduped photo candidates for one detail page.

    og:image/meta candidates come first (the vendor's declared hero shot, and
    on TMS/1PC/Ivory the *original* file), then the gallery selectors above.
    Every URL is urljoined, vetoed by image_urls.is_probably_not_a_photo
    (logos, flags, banners, svg), expanded through image_urls.candidate_urls
    (so a cached -1000x1000 URL also brings its unsuffixed original along),
    and deduped by photo identity so a page repeating one image eight times
    yields one candidate.

    Callers keep _og_image()'s return value as image_url: this list is
    additive (see the DetailItem comment in items.py).
    """
    raw: list[str] = []
    for prop in ("og:image", "og:image:url", "og:image:secure_url"):
        value = response.css(f'meta[property="{prop}"]::attr(content)').get()
        if value:
            raw.append(value.strip())
    for sel in ('meta[name="twitter:image"]::attr(content)',
                'link[rel="image_src"]::attr(href)'):
        value = response.css(sel).get()
        if value:
            raw.append(value.strip())
    for sel in _GALLERY_SELECTORS:
        raw.extend(v.strip() for v in response.css(sel).getall() if v and v.strip())

    out: list[str] = []
    seen: set[str] = set()
    for value in raw:
        absolute = response.urljoin(value)
        if is_probably_not_a_photo(absolute):
            continue
        for url in candidate_urls(absolute):
            key = photo_key(url)
            if not key or key in seen:
                continue
            seen.add(key)
            out.append(url)
            break
        if len(out) >= MAX_GALLERY_CANDIDATES:
            break
    return out


def _ivory_page_id(response) -> str | None:
    """Named product pages need agreeing Open Graph and purchase IDs.

    A redirect chain, barcode, or link to a recommended product is not
    identity evidence. A direct catalog URL still works on older templates.
    """
    direct = ivory_catalog_id(response.url)
    if not direct and not ivory_product_slug(response.url):
        return None
    graph = response.css('meta[property="og:url"]')
    purchase = response.css("#iditem")
    if not direct and (len(graph) != 1 or len(purchase) != 1):
        return None
    page_id = direct
    if graph:
        if len(graph) != 1:
            return None
        page_id = ivory_catalog_id(graph[0].attrib.get("content", ""))
        if not page_id or (direct and direct != page_id):
            return None
    if purchase:
        if (len(purchase) != 1 or purchase[0].root.tag != "input"
                or purchase[0].attrib.get("name") != "id"
                or purchase[0].attrib.get("value") != page_id):
            return None
    for href in response.css('link[rel="canonical"]::attr(href)').getall():
        canonical = ivory_catalog_id(response.urljoin(href))
        if canonical and canonical != page_id:
            return None
    return page_id


def _shekels(field) -> int | None:
    match = re.fullmatch(r"\s*([0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)\s*₪?\s*", field.xpath("string(.)").get() or "")
    return int(match[1].replace(",", "")) if match else None


def _ivory_sale_prices(tables, box) -> tuple[dict[str, int] | None, str]:
    """Read a sale page, where a table replaces the usual price box contents.

    The page repeats the table for phones and desktops, and the empty box still
    carries the sale price (seen live on 161344 and 119969, 2026-12-31). All of
    them must agree before a price is used.
    """
    mains, regionals = set(), set()
    for table in tables:
        regular = table.css("td.discount-price:not(.eilat-sale-price) .price_product_page")
        regional = table.css("td.discount-price.eilat-sale-price .price_product_page")
        names_eilat = table.css('[class*="eilat"]') or "אילת" in table.xpath("string(.)").get()
        if len(regular) != 1 or len(regional) > 1 or (names_eilat and not regional):
            return None, "missing_price_field" if not regular or not regional else "ambiguous_price_field"
        mains.add(_shekels(regular))
        regionals.add(_shekels(regional) if regional else NO_EILAT_PRICE)
    if len(mains) != 1 or len(regionals) != 1:
        return None, "ambiguous_price_field"
    main, eilat = mains.pop(), regionals.pop()
    if not main or eilat is None or box.attrib.get("data-price") != str(main):
        return None, "unreadable_price"
    if eilat == NO_EILAT_PRICE:
        return {"regular_price_ils": main}, NO_EILAT_PRICE
    return _ivory_price_pair(main, eilat)


def _ivory_price_pair(main: int | None, eilat: int | None) -> tuple[dict[str, int] | None, str]:
    if main is None or eilat is None or not (0 < eilat <= main):
        return None, "unreadable_price"
    if not plausible(eilat, main):
        return None, "implausible_price"
    return {"price_ils": eilat, "regular_price_ils": main}, "price_observed"


def _ivory_prices(response) -> tuple[dict[str, int] | None, str]:
    """Read the two actual checkout prices from the product's own price box.

    Some items show only a regular price (seen live on 85512, 2026-12-30).
    That is an answer, not a missed field.
    """
    box = response.css("#pricetotalitemjs")
    if len(box) != 1:
        return None, "missing_price_box" if not box else "ambiguous_price_box"
    sale_tables = response.css("#productInfo table.sale-price-tbl")
    if sale_tables and not box.css(".print-actual-price"):
        return _ivory_sale_prices(sale_tables, box)
    regional = box.css(".eilatprice_product #priceforeilat")
    regular = box.css(".print-actual-price")
    if len(regular) == 1 and not box.css('[id*="eilat"], [class*="eilatprice"]'):
        main = _shekels(regular)
        return ({"regular_price_ils": main}, NO_EILAT_PRICE) if main else (None, "unreadable_price")
    if len(regional) != 1 or len(regular) != 1:
        return None, "missing_price_field" if not regional or not regular else "ambiguous_price_field"

    return _ivory_price_pair(_shekels(regular), _shekels(regional))


def ivory_detail_eilat_price(response, catalog_id: str | None) -> dict[str, int] | None:
    if not catalog_id or _ivory_page_id(response) != catalog_id:
        return None
    prices, outcome = _ivory_prices(response)
    return prices if outcome == "price_observed" else None


def _ivory_check(meta, outcome, response_id=None):
    check = {"outcome": outcome, "requested_catalog_id": meta.get("ivory_catalog_id")}
    if response_id:
        check["page_catalog_id"] = response_id
    if meta.get("listing_regular_price_ils") is not None:
        check["listing_regular_price_ils"] = meta["listing_regular_price_ils"]
    return check


class IvoryDetailSpider(scrapy.Spider):
    name = "ivory_detail"
    allowed_domains = ["ivory.co.il"]
    custom_settings = {**CLOUD_DETAIL_SETTINGS}

    def __init__(self, *args, entries=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.entries = _load_pending("ivory") if entries is None else entries

    def start_requests(self):
        yield from self._build_requests()

    async def start(self):
        for request in self._build_requests():
            yield request

    def _build_requests(self):
        for entry in self.entries:
            refresh = bool(entry.get("price_refresh"))
            yield scrapy.Request(
                url=entry.get("visit_url") or entry["url"],
                dont_filter="visit_url" in entry,
                callback=self.parse_detail,
                errback=self.price_failed,
                priority=-1 if refresh else 0,
                meta={"vendor_sku": entry["vendor_sku"], "ivory_catalog_id": ivory_catalog_id(entry["url"]),
                      "price_refresh": refresh,
                      "listing_regular_price_ils": entry.get("listing_regular_price_ils")},
            )

    def parse_detail(self, response):
        catalog_id = response.meta.get("ivory_catalog_id")
        response_id = _ivory_page_id(response)
        sku = str(response.meta["vendor_sku"])
        verified = catalog_id is not None and response_id == catalog_id
        observed, outcome = _ivory_prices(response) if verified else (None, "redirect_unverified")
        if observed and response.meta.get("listing_regular_price_ils") not in (None, observed["regular_price_ils"]):
            outcome = "regular_price_mismatch"
        check = _ivory_check(response.meta, outcome, response_id)
        seo_product_url = ivory_product_slug(response.url)
        if verified and seo_product_url:
            check["page_id_source"] = IVORY_PAGE_ID_SOURCE
        extra = {"ivory_eilat_check": check}
        if observed and "price_ils" in observed:
            extra["eilat_listing_price"] = observed
        # Older named pages can still supply specs without price evidence.
        specs_allowed = verified or (seo_product_url and response_id is None)
        if response.meta.get("price_refresh") or not specs_allowed:
            # Keep the destination and requested ID even for rejected visits.
            yield DetailItem(
                vendor_id="ivory", vendor_sku=sku, url=response.url,
                scraped_at=datetime.now(timezone.utc).isoformat(), price_refresh=True,
                extra=extra,
            )
            return
        specs = {}
        # Real structure (verified against catalog.php?id=30398, Ryzen 3
        # 3200G): the "מפרט המוצר" tab is div#panel2 inside
        # div.contentproducttable; each spec is
        #   <li class="col-md-12 col-12">
        #     <div ...><b>LABEL</b></div>
        #     <div ...>VALUE</div>
        # Labels are Hebrew, usually with an English hint in parens —
        # e.g. "ליבות (Cores)", "תושבת (Socket)", "מהירות שעון (Clock)".
        # The old selectors (div.item-properties li / div.specification
        # li) matched nothing on real pages, so every Ivory detail item
        # came back with empty specs. Keys stay raw here (Hebrew
        # included); extractors.py's IVORY_HEBREW_LABELS translates them
        # to canonical keys at normalize time.
        spec_rows = response.css("div#panel2 li, div.contentproducttable li")
        if not spec_rows:
            # Fallback: some templates render the same content as a plain
            # list under a heading containing "מפרט".
            spec_rows = response.xpath(
                "//*[contains(text(), 'מפרט המוצר')]/following::ul[1]/li"
            )
        for row in spec_rows:
            divs = row.css("div")
            if len(divs) < 2:
                continue
            label = (divs[0].css("b::text").get() or divs[0].css("::text").get() or "").strip()
            value = " ".join(
                t.strip() for t in divs[1].css("::text").getall() if t.strip()
            )
            if label and value:
                specs[label] = value

        yield DetailItem(
            vendor_id="ivory",
            vendor_sku=sku,
            url=response.url,
            specs=specs,
            image_url=_og_image(response),
            image_urls=_gallery_images(response),
            scraped_at=datetime.now(timezone.utc).isoformat(),
            **({"extra": extra} if extra else {}),
        )

    def price_failed(self, failure):
        # The block middleware owns the stop. Do not invent checks for queued
        # requests it refused after the first block.
        if getattr(self, "_blocked", False):
            return
        request = failure.request
        if self.crawler.stats is not None:
            self.crawler.stats.set_value("crawl/failed", True)
        yield DetailItem(
            vendor_id="ivory", vendor_sku=str(request.meta["vendor_sku"]),
            url=request.url, price_refresh=True,
            scraped_at=datetime.now(timezone.utc).isoformat(),
            extra={"ivory_eilat_check": _ivory_check(request.meta, "request_failed")},
        )


class TmsDetailSpider(scrapy.Spider):
    name = "tms_detail"
    allowed_domains = ["tms.co.il"]

    # Mirrors spiders/tms.py exactly — same site, same home IP, same
    # Scraping rules apply to detail pages as to category pages. Block responses
    # must reach parse_detail (not be silently dropped) so _register_block
    # can count them.
    handle_httpstatus_list = list(BLOCK_STATUS_CODES)

    custom_settings = {
        **NON_PLAYWRIGHT_DOWNLOAD_HANDLERS,
        "ROBOTSTXT_OBEY": True,
        "DOWNLOAD_DELAY": 2.0,
        "CONCURRENT_REQUESTS_PER_DOMAIN": 1,
        "DOWNLOAD_TIMEOUT": 60,
        "USER_AGENT": "pc-parts-il-bot (+https://pcpartsil.example/about)",
        "DEFAULT_REQUEST_HEADERS": {
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en",
        },
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._block_count = 0

    def start_requests(self):
        yield from self._build_requests()

    async def start(self):
        for request in self._build_requests():
            yield request

    def _build_requests(self):
        for entry in _load_pending("tms"):
            yield scrapy.Request(
                url=entry["url"],
                callback=self.parse_detail,
                meta={"vendor_sku": entry["vendor_sku"]},
            )

    def parse_detail(self, response):
        if self._register_block(response):
            return

        # Every spec row of a TMS product page, plus which selector matched and
        # how many rows it saw (see _parse_specs: the previous selector set
        # matched nothing on any page, which is why every TMS product shipped
        # with an empty spec sheet).
        specs, selector, row_count = self._parse_specs(response)
        # Bonus: TMS puts brand/availability/price directly in meta
        # tags too — free, cheap-to-grab confirmation fields.
        meta_extra = {
            "brand": response.css('meta[property="product:brand"]::attr(content)').get(),
            "availability": response.css('meta[property="product:availability"]::attr(content)').get(),
        }

        # מק"ט (SKU) shown on-page — useful as a cross-check that the
        # vendor_sku we requested actually matches this page.
        sku_on_page = response.xpath(
            "//*[contains(text(), 'מק\"ט')]/following-sibling::text()[1]"
        ).get()

        yield DetailItem(
            vendor_id="tms",
            vendor_sku=response.meta["vendor_sku"],
            url=response.url,
            specs=specs,
            image_url=_og_image(response),
            image_urls=_gallery_images(response),
            scraped_at=datetime.now(timezone.utc).isoformat(),
            extra={**meta_extra, "sku_on_page": (sku_on_page or "").strip(),
                   "spec_selector": selector, "spec_rows": row_count},
        )

    # TMS renders the "מפרט" block as one element per spec row:
    #
    #   <div class="product-attribute-item" itemprop="additionalProperty"
    #        itemscope itemtype="https://schema.org/PropertyValue">
    #     <h3 class="specification-title" itemprop="name">תושבת מעבד</h3>
    #     <div class="specification-data" itemprop="value">sTR5</div>
    #   </div>
    #
    # Verified against live pages (Sep 2026). This is the fix for the empty TMS
    # spec sheets: every earlier selector set here (dl/dt/dd, two-column
    # tables, [data-spec-name], JSON-LD additionalProperty) matches NOTHING on
    # these pages — all 1,051 pages scraped before this produced specs={}, the
    # ledger correctly refused them, and the pending queue never drained. The
    # itemprop names are the durable part of the row; the class names are kept
    # as the fast path.
    _SPEC_ROW = ("div.product-attribute-item, "
                 "[itemprop='additionalProperty'][itemtype*='PropertyValue'], "
                 "[itemprop='additionalProperty']")
    _SPEC_LABEL = "h3.specification-title, [itemprop='name']"
    _SPEC_VALUE = "div.specification-data, [itemprop='value']"

    @staticmethod
    def _row_text(node) -> str:
        # The theme indents value divs heavily; collapse the whitespace here so
        # the stored row reads like the page and the JSONL stays small.
        raw = " ".join(t.strip() for t in node.css("::text").getall() if t.strip())
        return re.sub(r"\s+", " ", raw).strip()

    def _parse_specs(self, response):
        """(specs, selector_name, row_count) for one TMS product page.

        `selector_name` and `row_count` ride along in `extra`, so a page that
        yielded no rows is distinguishable from a page whose rows are all
        unmappable — that difference is what tells a template change apart from
        an incomplete label vocabulary.
        """
        rows = response.css(self._SPEC_ROW)
        if rows:
            specs = {}
            for row in rows:
                label = self._row_text(row.css(self._SPEC_LABEL))
                value = self._row_text(row.css(self._SPEC_VALUE))
                if not value:
                    # Fallback to the whole row, minus the label itself: the
                    # raw row text starts with the label, so an unmissed value
                    # selector must not store "Socket AM5" (or a bare label).
                    whole = self._row_text(row)
                    if whole.lower().startswith(label.lower()) and label:
                        value = whole[len(label):].strip(" :|-")
                    else:
                        value = whole
                if label and value:
                    specs[label] = value
            if specs:
                return specs, "attribute-item", len(rows)

        # Older templates: definition lists.
        dt_nodes = response.css(
            "div.product-specification dt, div#tab-specification dt")
        dd_nodes = response.css(
            "div.product-specification dd, div#tab-specification dd")
        if dt_nodes and dd_nodes:
            specs = {}
            for dt, dd in zip(dt_nodes, dd_nodes):
                label = (dt.css("::text").get() or "").strip()
                value = " | ".join(t.strip() for t in dd.css("::text").getall()
                                   if t.strip())
                if label and value:
                    specs[label] = value
            if specs:
                return specs, "definition-list", len(dt_nodes)

        # Two-column tables. Accept a row only when it has exactly one
        # plausible label/value pair so navigation tables cannot flood the
        # catalog with unrelated text.
        table_rows = response.css(
            "table.product-specification tr, table#tab-specification tr, "
            "div.product-specification tr")
        specs = {}
        for row in table_rows:
            cells = row.css("th, td")
            if len(cells) != 2:
                continue
            label = self._row_text(cells[0])
            value = self._row_text(cells[1])
            if label and value and len(label) <= 80:
                specs[label] = value
        if specs:
            return specs, "table", len(table_rows)

        # Data attributes.
        data_rows = response.css("[data-spec-name], [data-spec-key]")
        specs = {}
        for row in data_rows:
            label = (row.attrib.get("data-spec-name")
                     or row.attrib.get("data-spec-key") or "").strip()
            value = self._row_text(row)
            if label and value:
                specs[label] = value
        if specs:
            return specs, "data-attr", len(data_rows)

        # Last resort: a JSON-LD Product carrying additionalProperty rows.
        specs = self._parse_json_ld_specs(response)
        if specs:
            return specs, "json-ld", len(specs)
        return {}, "none", len(rows)

    @staticmethod
    def _parse_json_ld_specs(response) -> dict:
        specs = {}
        for blob in response.css('script[type="application/ld+json"]::text').getall():
            try:
                data = json.loads(blob.strip())
            except (json.JSONDecodeError, ValueError):
                continue
            objects = data if isinstance(data, list) else [data]
            for obj in objects:
                if not isinstance(obj, dict):
                    continue
                # "@graph"-wrapped documents carry the Product one level down.
                graph = obj.get("@graph")
                candidates: list = graph if isinstance(graph, list) else [obj]
                for cand in candidates:
                    if not isinstance(cand, dict):
                        continue
                    props = cand.get("additionalProperty") or []
                    if isinstance(props, dict):
                        props = [props]
                    for row in props:
                        if not isinstance(row, dict):
                            continue
                        label = str(row.get("name") or "").strip()
                        raw_value = row.get("value")
                        value = "" if raw_value is None else str(raw_value).strip()
                        if label and value:
                            specs[label] = value
        return specs

    def _register_block(self, response) -> bool:
        """Same choke point as spiders/tms.py's _register_block — returns
        True (caller should stop processing this response) once a block
        is seen, and hard-closes the spider after MAX_BLOCKS_PER_RUN."""
        if response.status not in BLOCK_STATUS_CODES:
            return False

        self._block_count += 1
        self.logger.error(
            "[tms_detail] blocked (status %s) on %s — block %d/%d this run",
            response.status, response.url, self._block_count, MAX_BLOCKS_PER_RUN,
        )
        if self._block_count >= MAX_BLOCKS_PER_RUN:
            self.logger.error(
                "[tms_detail] %d block responses this run — stopping per Scraping "
                "rules, rule 6. Whatever SKUs didn't get scraped stay pending for "
                "tomorrow's run.",
                self._block_count,
            )
            raise CloseSpider(f"blocked_{self._block_count}x")
        return True


class OnePcDetailSpider(scrapy.Spider):
    name = "onepc_detail"
    allowed_domains = ["1pc.co.il"]
    custom_settings = {**CLOUD_DETAIL_SETTINGS}

    # A line counts as a bare sub-group heading (like "מפרט זיכרון" /
    # "מאפייני גרפיקה" inside the packed "Specifications" cell — see
    # detail below) only if it's ALL Hebrew letters/whitespace, no
    # Latin letters or digits. Every real label/value we've seen
    # (including Hebrew-adjacent ones like "Max Memory Size...") has
    # at least one Latin letter or digit in it, so this is a safe
    # split condition rather than a guess.
    _HEBREW_ONLY_RE = re.compile(r"^[\u0590-\u05FF\s]+$")

    def start_requests(self):
        yield from self._build_requests()

    async def start(self):
        for request in self._build_requests():
            yield request

    def _build_requests(self):
        # NOTE: the pending file is data/detail_pending/onepc.json
        # (make_detail_pending normalizes "1pc" -> "onepc"). A previous
        # version read _load_pending("1pc") which matched no file, so the
        # spider silently crawled zero pages and wrote a 0-byte output.
        for entry in _load_pending("onepc"):
            yield scrapy.Request(
                url=entry["url"],
                callback=self.parse_detail,
                meta={"vendor_sku": entry["vendor_sku"]},
            )

    def _real_sku_and_brand(self, response) -> dict:
        """The listing spider only knows 1PC's internal numeric product id
        (e.g. 126902) — not a real SKU. The detail page carries the actual
        manufacturer part number twice: as
        <div class="sku"><span class="value" id="sku-NNN">REAL-SKU</span>
        and inside the JSON-LD Product block ("mpn", plus "brand"). Grab
        both so normalize_and_match can surface the real MPN on offers
        instead of the internal numeric id.

        New storefront (Oct 2026, verified on /web/item/107265): the old
        div.sku/meta[itemprop] markup is gone; the JSON-LD Product block
        carries BOTH "mpn" and "sku" ("A10-9700T") plus brand
        ({"@type": "Brand", "name": "AMD"}), and the buy form repeats it as
        <form class="js-add-cart ... buy-row" data-sku="...">. The "sku"
        key and the form attribute are fallbacks only — mpn wins."""
        extra: dict = {}
        sku = response.css('meta[itemprop="sku"]::attr(content)').get()
        if not sku:
            sku = response.css('meta[itemprop="mpn"]::attr(content)').get()
        if not sku:
            sku = response.css("div.sku span.value::text").get()
        if not sku:
            sku = response.css("form.js-add-cart::attr(data-sku)").get()
        if sku and sku.strip():
            extra["real_sku"] = sku.strip()
        for blob in response.css('script[type="application/ld+json"]::text').getall():
            try:
                data = json.loads(blob.strip())
            except (json.JSONDecodeError, ValueError):
                continue
            items = data if isinstance(data, list) else [data]
            for item in items:
                if not isinstance(item, dict):
                    continue
                mpn = item.get("mpn") or item.get("sku")
                if mpn and not extra.get("mpn"):
                    extra["mpn"] = str(mpn).strip()
                brand = item.get("brand")
                if isinstance(brand, dict):
                    brand = brand.get("name")
                if brand and not extra.get("brand"):
                    extra["brand"] = str(brand).strip()
        return extra

    def parse_detail(self, response):
        specs = self._parse_spec_table(response)
        if not specs:
            # Fallback for products where the specs tab is empty/
            # missing: the flat comma-separated string still shows
            # on the main Overview panel, worse data but better than
            # nothing.
            overview_text = " ".join(
                t.strip()
                for t in response.css("div.product-overview ::text, div.short-description ::text").getall()
                if t.strip()
            )
            specs = self._parse_overview_text(overview_text)

        yield DetailItem(
            vendor_id="1pc",
            vendor_sku=response.meta["vendor_sku"],
            url=response.url,
            specs=specs,
            image_url=_og_image(response),
            image_urls=_gallery_images(response),
            scraped_at=datetime.now(timezone.utc).isoformat(),
            extra=self._real_sku_and_brand(response),
        )

    @staticmethod
    def _parse_overview_text(text: str) -> dict:
        """Parse 1PC's comma-packed English overview into label/value rows."""
        if not text:
            return {}
        text = _html.unescape(re.sub(r"\s+", " ", text)).strip()
        parts = re.split(r",\s+(?=[A-Za-z][A-Za-z0-9 /()-]{1,48}:)", text)
        specs = {"overview_text_raw": text}
        for part in parts:
            match = re.match(r"^\s*([^:]{2,48}):\s*(.+?)\s*$", part)
            if not match:
                continue
            label, value = match.groups()
            label = re.sub(r"\s+", " ", label).strip()
            value = re.sub(r"\s+", " ", value).strip(" ,")
            if label and value:
                key = label
                if key in specs:
                    suffix = 2
                    while f"{key} {suffix}" in specs:
                        suffix += 1
                    key = f"{key} {suffix}"
                specs[key] = value
        return specs

    @classmethod
    def _parse_spec_table(cls, response) -> dict:
        """Parses the real 'Products specifications' table:
        table.data-table, rows are either a full-width
        tr.spec-header (group name, e.g. 'CPU', 'hardware', 'Spec')
        or a td.spec-name / td.spec-value pair. Some spec-value cells
        (seen on the 'Specifications' row) pack an entire secondary
        table's worth of label/value pairs into one <p> as
        alternating text separated by <br> tags, WITH bare Hebrew
        sub-group headings (e.g. 'מפרט זיכרון' before the memory
        fields) interleaved into that same stream — those headings
        must be detected and pulled out, not paired as a label.
        """
        # New storefront (Oct 2026): a flat table.spec-table of
        # <th scope="row">label</th><td class="spec-html">value</td> rows.
        # The table.data-table markup below is gone from the live site but
        # stays parsed, so archived pages that still serve it stay readable.
        plain_rows = response.css("table.spec-table tr")
        if plain_rows:
            return cls._parse_plain_spec_table(plain_rows)

        specs = {}
        current_group = "General"
        for row in response.css("table.data-table tr"):
            group_name = row.css("td.spec-group-name::text").get()
            if group_name:
                current_group = group_name.strip()
                continue

            label = " ".join(
                t.strip() for t in row.css("td.spec-name ::text").getall() if t.strip()
            )
            value_cell = row.css("td.spec-value")
            if not label or not value_cell:
                continue

            nested_p = value_cell.css("p")
            if nested_p:
                specs.update(cls._parse_packed_cell(nested_p.get(), current_group, label))
            else:
                value = " ".join(t.strip() for t in value_cell.css("::text").getall() if t.strip())
                if value:
                    specs[f"{current_group} / {label}"] = value
        return specs

    @classmethod
    def _parse_plain_spec_table(cls, rows) -> dict:
        """New-storefront spec table -> {label: value}.

        The old table prefixed every label with its group ("Spec / Interface
        Connectivity"); the new one prints the bare Hebrew label the TMS and
        Ivory tables already use ('תושבת מעבד', 'סוג תאורה', 'ממשק אחסון'), so
        the same vocabulary covers it.

        Multi-token values are separated by a padded backslash ("USB 2.0 \\
        USB 3.0", "1155 \\ 1150 \\ ...") where the old markup used '|'. That
        is translated to '|' so the label layer's list splitting
        (labels._emit_by_key, canon_socket_list) keeps working on the same
        contract instead of learning a second separator.
        """
        specs = {}
        for row in rows:
            label = " ".join(
                t.strip() for t in row.css("th ::text").getall() if t.strip()
            )
            value = " ".join(
                t.strip() for t in row.css("td ::text").getall() if t.strip()
            )
            if not label or not value:
                continue
            value = re.sub(r"\s*\\\s*", " | ", value)
            specs[label] = re.sub(r"\s+", " ", value).strip()
        return specs

    @classmethod
    def _parse_packed_cell(cls, html_fragment: str, group: str, label: str) -> dict:
        # Split the cell's inner HTML on <br> tags, strip remaining
        # tags from each piece, drop empties.
        raw_parts = re.split(r"<br\s*/?>", html_fragment)
        lines = []
        for part in raw_parts:
            text = re.sub(r"<[^>]+>", "", part).strip()
            if text:
                lines.append(text)

        result = {}
        subgroup = None
        i = 0
        while i < len(lines):
            line = lines[i]
            if cls._HEBREW_ONLY_RE.match(line):
                # It's a bare sub-heading, not a label — attach it as
                # a subgroup prefix for what follows and do NOT
                # consume the next line as its "value".
                subgroup = line
                i += 1
                continue
            # A line that already carries its value ("MTBF: hours 2,000,000")
            # is a complete label/value pair, not a label awaiting the next
            # line. Without this split the pair was emitted as one malformed
            # key ("Spec / Specifications / MTBF: hours 2,000,000 (unpaired)")
            # with an empty value, losing both the label and the fact.
            colon = re.match(r"^([^:]{1,60}?):\s*(\S.*)$", line)
            if colon:
                key_parts = [group, label, subgroup, colon.group(1).strip()]
                result[" / ".join(p for p in key_parts if p)] = colon.group(2).strip()
                i += 1
                continue
            if i + 1 >= len(lines):
                # Trailing unpaired line — nothing to pair it with,
                # keep it visible rather than silently dropping it.
                key_parts = [group, label, subgroup, f"{line} (unpaired)"]
                result[" / ".join(p for p in key_parts if p)] = ""
                i += 1
                continue
            sub_label, value = line, lines[i + 1]
            key_parts = [group, label, subgroup, sub_label]
            result[" / ".join(p for p in key_parts if p)] = value
            i += 2
        return result


class YahavDetailSpider(scrapy.Spider):
    """YahavPC product pages: the store's only structured spec source.

    Verified against the live markup 2026-10-14 (/product/11270, an MSI
    SPATIUM S270 SSD):

      <h2 class=p-sn>מק"ט: SPATIUM-S270-480GB</h2>
      <span itemprop=price content=400>400 ₪</span>
      <div class=p-attr><h3>מאפיינים:</h3>
        <span class=p-key>יצרן :</span> MSI
        <span class=p-key>נפח אחסון :</span> 480GB-512GB
        <span class=p-key>ממשק :</span> SATA III
        ...
      </div>

    The p-attr block is a flat run of `span.p-key` labels each followed by
    a bare text node holding its value — no table, no JSON-LD, no
    meta[itemprop=mpn]. It is also the ONLY place the real manufacturer
    part number appears; the listing feed knows just the numeric product
    id. That number travels in `extra.real_sku` (and the raw part numbers
    it carries are exact identifiers other vendors also print — GV-
    N5080AORUSX-W-16GD, MZ-VAP8T0BW, BL066, 90DA0020-B08000), so it is
    what lets this vendor match across the catalogue at all.

    Two further differences from the other vendors, both deliberate:
    - There is no availability signal anywhere on the page (no schema.org
      availability, no "אזל מהמלאי" marker), and the listing feed only
      lists buildable items, so nothing here downgrades `in_stock`.
    - Spec labels and values are plain Hebrew, e.g. "חלון צד: כולל" /
      "תאורה: ללא". Values are stored verbatim; translating them is
      labels.py's job, same as every other vendor's.
    """

    name = "yahav_detail"
    allowed_domains = ["yahavpc.co.il"]
    custom_settings = {**CLOUD_DETAIL_SETTINGS}

    # "מק"ט" — the Hebrew catalogue-number label, printed as
    # "מק"ט: <SKU>". The gershayim between ק and ט is U+05F4.
    _SN_PREFIX_RE = re.compile(r'^\s*מק"ט\s*:\s*')

    def start_requests(self):
        yield from self._build_requests()

    async def start(self):
        for request in self._build_requests():
            yield request

    def _build_requests(self):
        for entry in _load_pending("yahav"):
            yield scrapy.Request(
                url=entry["url"],
                callback=self.parse_detail,
                meta={"vendor_sku": entry["vendor_sku"]},
            )

    @classmethod
    def _parse_attributes(cls, response) -> dict:
        """The p-attr block as {label: value}.

        The value is whatever node follows the label — a bare text node on
        every page seen so far, but `following-sibling::node()[1]` plus
        descendant-or-self::text() also reads an element-wrapped value
        instead of silently producing an empty one.
        """
        specs: dict[str, str] = {}
        keys = response.xpath(
            "//div[contains(@class,'p-attr')]"
            "//span[contains(@class,'p-key')]"
        )
        for key in keys:
            label = " ".join(key.xpath(".//text()").getall())
            label = re.sub(r"\s+", " ", label).strip().rstrip(":").strip()
            if not label:
                continue
            value = ""
            # The value is the next sibling carrying text: a <br> between the
            # label and its value must not swallow the row (the text then
            # sits in the <br>'s tail). Per sibling, in document order:
            # text-node siblings are their own text, elements contribute
            # descendant text, then their tail.
            for sibling in key.xpath("following-sibling::node()[position() <= 3]"):
                root = sibling.root
                if root is None:
                    continue
                if isinstance(root, str):
                    text = str(root)
                else:
                    text = "".join(root.itertext()) or (root.tail or "")
                text = re.sub(r"\s+", " ", _html.unescape(text)).strip()
                if text:
                    value = text
                    break
            if not value:
                continue
            # The same label can legitimately repeat (a board listing two
            # memory types as separate rows); keep each occurrence under its
            # own suffix — " 2" for every repeat would lose the middle rows.
            if label in specs and specs[label] != value:
                n = 2
                while f"{label} {n}" in specs:
                    n += 1
                label = f"{label} {n}"
            specs[label] = value
        return specs

    def _extra(self, response, specs: dict) -> dict:
        extra: dict = {}
        sn = " ".join(response.css("h2.p-sn ::text").getall())
        sn = re.sub(r"\s+", " ", _html.unescape(sn)).strip()
        sku = self._SN_PREFIX_RE.sub("", sn).strip()
        if sku:
            extra["real_sku"] = sku
            extra["mpn"] = sku
        brand = specs.get("יצרן")
        if brand:
            extra["brand"] = brand
        # Lets make_detail_pending tell "the page had no spec rows at all"
        # (a broken selector) from "it had rows whose labels we cannot map
        # yet" (an incomplete vocabulary).
        extra["spec_rows"] = len(specs)
        return extra

    def parse_detail(self, response):
        specs = self._parse_attributes(response)
        image = response.css("img[itemprop='image']::attr(src)").get()
        if not image:
            image = response.css("div.p-img::attr(data-src)").get()
        yield DetailItem(
            vendor_id="yahav",
            vendor_sku=response.meta["vendor_sku"],
            url=response.url,
            specs=specs,
            image_url=response.urljoin(image) if image else _og_image(response),
            image_urls=_gallery_images(response),
            scraped_at=datetime.now(timezone.utc).isoformat(),
            extra=self._extra(response, specs),
        )


class PlonterDetailSpider(scrapy.Spider):
    name = "plonter_detail"
    allowed_domains = ["plonter.co.il"]

    def start_requests(self):
        yield from self._build_requests()

    async def start(self):
        for request in self._build_requests():
            yield request

    def _build_requests(self):
        # Plonter needs Playwright to get past its WAF — same as
        # plonter.py's alon.tmpl fetch. Plain scrapy.Request almost
        # certainly 403s or gets a challenge page here.
        for entry in _load_pending("plonter"):
            yield scrapy.Request(
                url=entry["url"],
                callback=self.parse_detail,
                meta={
                    "vendor_sku": entry["vendor_sku"],
                    "playwright": True,
                    "playwright_include_page": False,
                    "playwright_context": "default",
                },
            )

    def parse_detail(self, response):
        # Do NOT force windows-1255 here. The listing feed (alon.tmpl) is
        # raw windows-1255 bytes, but THESE pages arrive via Playwright:
        # Chromium already decoded the declared windows-1255 charset into
        # Unicode and page.content() re-serializes as UTF-8. Forcing
        # windows-1255 re-interprets those UTF-8 bytes and every Hebrew
        # string turns into GERESH-run mojibake
        # ('יצרן' -> '׳™׳¦׳¨׳�'). Scrapy's own charset handling is correct
        # as-is. (This mojibake poisoned data/raw/detail/plonter.jsonl
        # before the fix; the normalize-time sanitizer in extractors.py
        # drops those rows so a catalog rebuild stays clean even before
        # a full re-scrape.)
        specs = {}

        # The REAL spec table is the only one whose rows carry
        # onmouseover="ChangeBackgroundColor(this)". The page is full of
        # other 3-cell tables (search box, mega-menu, footer nav like
        # "מעבדים קונים בפלונטר / AMD Socket - AM4 קונים בפלונטר") that the
        # old bare `table > tbody > tr` selector also matched — that's where
        # junk keys like `amd_socket_am4` with Hebrew values came from.
        # Row shape: cell 0 = Hebrew label, cell 1 = value in
        # <td dir="ltr"> (sometimes an <a> with attcode=/att= params, most
        # reliable), cell 2 = English key in <td align="left">.
        for row in response.css("tr[onmouseover]"):
            cells = row.css("td")
            if len(cells) < 3:
                continue

            value_cell = cells[1]
            key_cell = cells[2]

            key = (key_cell.css("::text").get() or "").strip()
            if not key:
                continue

            # Prefer the att= URL param from the value link (machine-readable,
            # never mangled by encoding). Fall back to plain cell text.
            link = value_cell.css("a[href*='stores_word/mainatt.tmpl']")
            if link:
                href = link.attrib.get("href", "")
                att_match = re.search(r"att=([^&]+)", href)
                value = (
                    _html.unescape(att_match.group(1)).strip()
                    if att_match
                    else " ".join(
                        t.strip()
                        for t in link.css("::text").getall()
                        if t.strip()
                    )
                )
            else:
                value = " ".join(
                    t.strip()
                    for t in value_cell.css("::text").getall()
                    if t.strip()
                )

            if key and value:
                specs[key] = value

        yield DetailItem(
            vendor_id="plonter",
            vendor_sku=response.meta["vendor_sku"],
            url=response.url,
            specs=specs,
            image_url=_og_image(response),
            image_urls=_gallery_images(response),
            scraped_at=datetime.now(timezone.utc).isoformat(),
        )


"""
Add to scraper/items.py:

class DetailItem(scrapy.Item):
    vendor_id = scrapy.Field()
    vendor_sku = scrapy.Field()
    url = scrapy.Field()
    specs = scrapy.Field()       # dict[str, str]
    image_url = scrapy.Field()   # source URL, downloaded separately
    scraped_at = scrapy.Field()
    extra = scrapy.Field()       # optional, vendor-specific bonus fields
"""
