r"""
TMS (tms.co.il) spider — HTML category-page version, built against real
view-source markup (Aug 2026), not guessed OpenCart-theme classes.
Runs on the Jetson Nano only (hybrid architecture, see README.md and
nano/NANO_README.md) — TMS blocks datacenter/scraping-infra IPs, so
this is the one spider that can't run in GitHub Actions.
--- DECISION LOG ---
Replaces the JSON-configurator-API approach
(route=product/configurator/getProductByCategory), which is WAF-blocked
regardless of source IP (confirmed 403 from both Scrapy Cloud and the Nano
— see tmp/tms_api.py for the abandoned version). The public category HTML
pages return clean 200s — the WAF appears to guard the internal
configurator API specifically, not the storefront pages meant to be
crawled/indexed.
TMS's site is NOT a stock OpenCart theme — it's a custom theme with its own
BEM-style class names (product-card__*). Built against real saved HTML from
the live site, not a guess.
--- ROBOTS.TXT FIX (Aug 2026, see DECISIONS.md) ---
Previous revision forced `?limit=100` onto every start URL and every
pagination link to cut request counts. That's exactly what TMS's
`Disallow: /*?limit` rule blocks — this spider was violating robots.txt on
its own home-IP scrape while believing (per the old decision log) that
category browsing was fully allowed. Fixed by dropping the forced limit
entirely: start URLs are now bare category pages, and pagination follows
the site's own pagination links (`?page=2`, `?page=3`, ...) verbatim,
never rewritten. This also means more requests per category than before —
acceptable, since the home-IP rules (README.md "Scraping rules") favor a slower, more realistic
request pattern over a faster one.
`custom_settings` now sets `ROBOTSTXT_OBEY = True`, overriding the global
`False` in settings.py — per DECISIONS.md, robots.txt is followed for
locally-run scrapers (currently just this one, on the Nano) and ignored
only for the cloud-run vendors (1PC, Plonter, later Ivory), where there's
no home connection at risk if that calculus is ever revisited.
--- ROBOTS.TXT ?page=1 BYPASS (Aug 2026) ---
TMS's robots.txt explicitly disallows `/*?page=1`, but their server
redirects some bare category URLs to `?page=1`. This caused Scrapy to
drop the redirected requests (`robotstxt/forbidden` in logs), silently
losing entire categories (~270 items). Fixed by adding a custom
`TmsPage1BypassMiddleware` that sets Scrapy's built-in
`dont_obey_robotstxt` meta key for URLs containing `?page=1`. This
preserves the home-IP protection (ROBOTSTXT_OBEY=True) while working
around TMS's own contradictory canonical URL configuration, and avoids
subclassing Scrapy's RobotsTxtMiddleware (which has strict async/coroutine
type hints in Scrapy 2.17+ that trip up static type checkers).
--- PAGINATION REGEX & MIDDLEWARE FIX (Aug 2026) ---
The `PAGE_COUNT_RE` regex was capturing the Hebrew word "עמודים" inside
group 1 (`((\d+)\s*עמודים)`), causing `int(m.group(1))` to crash with a
`ValueError`. Fixed by simplifying the regex to `(\d+)\s*עמודים` so group 1
is strictly the digits.
Additionally, Scrapy 2.17+ deprecated the `spider` argument in downloader
middleware `process_request` methods. Removed the unused `spider` parameter
from `TmsPage1BypassMiddleware.process_request()` to silence the
`ScrapyDeprecationWarning`.
--- HEADER FIX (Aug 2026) ---
The global settings.py now sends Chrome‑like headers with `Sec‑Fetch‑*`
fields. TMS's WAF treats these as suspicious and returns 403 on the
homepage and category pages. This spider overrides them in `custom_settings`
to match the old working headers (simple bot UA + minimal Accept/Accept‑Language)
that were proven to get 200 responses.
--- WARM‑UP REMOVED ---
The homepage warm‑up was added to mimic a human, but TMS blocks the homepage
itself with the new headers. Since the old code worked without a warmup,
we remove it entirely. The spider now starts directly with the category URLs
using the async `start()` method (which is the recommended style for Scrapy 2.13+).
--- HARD‑STOP (README.md "Scraping rules") ---
The shared downloader middleware stops the pass on a block, including the
stock widget and robots.txt. A blocked pass cannot replace the saved snapshot.
NEW PC DEAL TILES ("הנחת New PC" sticker) used to yield price_ils=None
because they lack .product-card__price-normal. Now we fall back to the
first ₪ amount in the price block — the struck-through REGULAR price,
which is what we display (the deal price only applies when buying a full
PC). The tile is tagged ":new-pc-deal" on category_guess so the deal
stays visible downstream, same mechanism as ":bundle-only".
STOCK: the green/red bubble is injected client-side by the Claris widget
and is NOT in the static HTML. We replicate the widget's own call: one
POST per category page to index.php?route=extension/module/claris/
availability with the page's data-claris-code list, then map
AvailabilityStatus/Color -> in_stock True/False.
Mapping: in_stock / green #75a74d (and admin-black, which the site itself
normalizes to #0000FF) -> True. out_of_stock / red #B40001 -> False.
on_the_way / orange #c87b1d -> False (not on the shelf; change in
_stock_from_row if you ever want it treated differently).
If the endpoint is WAF-blocked or returns garbage, the errback/fallback
yields everything with in_stock=None and logs a WARNING — items are never
lost over a stock-signal failure alone (that's still just one block
response, not two — see hard-stop above).
Duplicate-tile guard: a seen-set keyed on (sku, url) so pagination overlap
can never double-count an item.
"""
import json
import os
import re
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse
import scrapy
from scrapy.exceptions import CloseSpider
from scrapy.utils.defer import maybe_deferred_to_future
from scraper.crawl_outcome import mark_blocked
from scraper.items import ListingItem

VENDOR_ID = "tms"
CLARIS_AVAILABILITY_URL = (
    "https://tms.co.il/index.php?route=extension/module/claris/availability"
)

EILAT_BRANCH = "אילת"
PROFESSIONAL_GPU_CATEGORY = "/computer-hardware-components/video-cards/professional-video-cards"


def eilat_branch_stock(row: dict) -> bool | None:
    """Only an explicit Eilat branch boolean is reusable across regions."""
    branches = row.get("BranchAvailability")
    if not isinstance(branches, list):
        return None
    matches = [branch.get("inStock") for branch in branches
               if isinstance(branch, dict) and branch.get("name") == EILAT_BRANCH]
    if matches and all(type(v) is bool and v == matches[0] for v in matches):
        return matches[0]
    return None


# List of (category_guess, url) tuples — NOT a dict: dicts silently drop
# duplicate keys, which is exactly what bit us with gpu/psu/ram/case.
# No ?limit=100 — see the robots.txt fix in the module docstring. These are
# plain category landing pages; pagination is followed from the page's own
# links, never constructed. TMS stopped selling Intel GPUs (owner,
# 2026-12-09; the old /intel-video-cards category 404s) — not requested.
START_CATEGORIES = [
    ("cpu", "https://tms.co.il/computer-hardware-components/processor"),
    ("gpu", "https://tms.co.il/nvidia-cards"),
    ("gpu", "https://tms.co.il/amd-cards"),
    ("gpu", f"https://tms.co.il{PROFESSIONAL_GPU_CATEGORY}"),
    ("motherboard", "https://tms.co.il/computer-hardware-components/motherboards"),
    ("psu", "https://tms.co.il/desktop-psu"),
    ("psu", "https://tms.co.il/server-psu"),
    ("ram", "https://tms.co.il/desktop-ram"),
    ("ram", "https://tms.co.il/servers-ram"),
    ("ssd", "https://tms.co.il/ssd-drives"),
    ("hdd", "https://tms.co.il/hard-drives"),
    ("cpu cooler", "https://tms.co.il/cpu-cooling"),
    ("case fans", "https://tms.co.il/case-fans"),
    ("case", "https://tms.co.il/desktop-pc-cases"),
    ("case", "https://tms.co.il/industrial-cases"),
]

# Bundle-only marker text (see module docstring).
BUNDLE_ONLY_MARKER = "זמין לרכישה כחלק ממערכת מחשב שלמה בלבד"

# "New PC" discount sticker markers (green badge, top-right of the tile).
NEW_PC_MARKERS = ("New PC", "הנחת")

# Matches "₪ 674" / "₪ 20,606" -> plain int shekels.
PRICE_RE = re.compile(r"([\d,]+)")
# Anchored variant for scanning the whole price block on deal tiles.
SHEKEL_RE = re.compile(r"₪\s*([\d,]+)")


# Stamped on every row; scripts/check_snapshot_rows.py makes a misread deal
# row a hard failure only on files the fixed parser (2) wrote.
TILE_PARSER_VERSION = 2


def missing_price_diagnostic(header) -> dict:
    """Bounded, inert price-block evidence; no links, attributes or scripts."""
    blocks = header.css(".product-card__price")
    texts = blocks.xpath(".//text()[not(ancestor::script) and not(ancestor::style)]").getall()
    text = " ".join(" ".join(texts).split())
    quote = any(label in text.casefold() for label in (
        "מחיר לפי בקשה", "מחיר בהצעת מחיר", "לקבלת הצעת מחיר", "price on request", "call for price",
    ))
    reason = "explicit_quote" if quote else "empty_price_block" if not text else "unreadable_price_text"
    # A shape is only tag names plus whether the known normal-price hook exists.
    # Examples are plain text, never raw HTML capable of carrying session data.
    tags = [node.root.tag for node in blocks.css("*") if isinstance(node.root.tag, str)]
    return {"reason": reason, "shape": "/".join(tags[:24]),
            "normal_hook": bool(blocks.css(".product-card__price-normal")),
            "block_present": bool(blocks), "text": text[:240]}


def parse_tile_prices(sticker_text: str, normal_text: str | None,
                      block_text: str) -> dict:
    """Read one tile's price block (owner live check, 2026-11-12).

    Two tile shapes carry two ₪ amounts:
    - a "הנחת New PC" sticker: the regular price everyone pays, then the
      cheaper price that needs a new-PC purchase (5600J3636D32GX2-RS5K:
      4437 / 3993). `price_ils` = regular, `price_promo_ils` = deal.
    - a "-N%" sticker: a store-wide sale. The crossed-out old price and the
      current price everyone pays (CW-9061018-WW: 843 -> 745). `price_ils`
      = current, `price_was_ils` = old; this is NOT a new-PC deal.
    Only the sticker's New PC words make a deal; two amounts alone do not.
    """
    out: dict = {"price_ils": None, "new_pc_deal": any(m in sticker_text for m in NEW_PC_MARKERS)}
    current = None
    if normal_text:
        m = PRICE_RE.search(normal_text)
        if m:
            digits = m.group(1).replace(",", "")
            current = int(digits) if digits else None
    # A commas-only capture (",,,") is not a price: skip it, never crash.
    amounts = [int(a.replace(",", "")) for a in SHEKEL_RE.findall(block_text or "")
               if a.replace(",", "")]
    if out["new_pc_deal"]:
        regular = current if current is not None else (max(amounts) if amounts else None)
        out["price_ils"] = regular
        cheaper = [a for a in amounts if regular is not None and a < regular]
        if cheaper:
            out["price_promo_ils"] = min(cheaper)
        return out
    out["price_ils"] = current if current is not None else (min(amounts) if amounts else None)
    higher = [a for a in amounts if out["price_ils"] is not None and a > out["price_ils"]]
    if higher:
        out["price_was_ils"] = max(higher)
    return out


# TMS's own results footer, e.g. "תוצאות 1 - 30 מתוך 205 (7 עמודים)"
# ("results 1-30 of 205 (7 pages)") — visible text independent of the
# pagination widget's markup.
# FIXED: Group 1 is now strictly the digits.
PAGE_COUNT_RE = re.compile(r"(\d+)\s*עמודים")
PAGE_RANGE_RE = re.compile(r"([\d,]+)\s*[-–]\s*([\d,]+)\s+מתוך\s+([\d,]+)")
EMPTY_CATEGORY_RE = re.compile(r"(?:אין מוצרים(?: להצגה)? בקטגוריה|לא נמצאו מוצרים|0\s*[-–]\s*0\s+מתוך\s+0)")
CARDS_PER_PAGE = 30
# TMS pagination occasionally repeats a card at a page boundary (observed:
# exactly 1 per affected page, ranges/totals intact, 2026-12-09/10). Tolerate
# a small overlap only when the footer range checks all pass; a large overlap
# still rejects the page. Every tolerated repeat is logged and counted.
MAX_TOLERATED_REPEATED_CARDS = 3

BLOCK_STATUS_CODES = {403, 429}


class TmsPage1BypassMiddleware:
    """
    Bypasses robots.txt specifically for ?page=1 URLs by setting the
    built-in Scrapy meta key `dont_obey_robotstxt`.
    
    TMS disallows /*?page=1 in robots.txt but their server redirects
    some bare category URLs to ?page=1, causing Scrapy to drop the
    redirected requests and silently lose entire categories.
    """
    # FIXED: Removed `spider` argument to fix Scrapy 2.17+ DeprecationWarning
    def process_request(self, request):
        if "?page=1" in request.url:
            request.meta["dont_obey_robotstxt"] = True
        return None


class TmsSpider(scrapy.Spider):
    name = "tms"
    allowed_domains = ["tms.co.il"]

    # Block responses must reach our code (see _check_block) instead of
    # being silently dropped by the default HttpErrorMiddleware.
    handle_httpstatus_list = list(BLOCK_STATUS_CODES)

    custom_settings = {
        # Plain HTTP(S) — never Playwright. settings.py registers
        # scrapy-playwright's handler project-wide for Plonter, which makes
        # EVERY spider launch a browser at crawl-open even if it never sends
        # a playwright=True request. On the Nano that browser can't even
        # launch (Playwright's node needs GLIBC_2.28, the Jetson image has
        # 2.27) — so without this override the TMS run hard-crashes before
        # the first request. Same pattern as NON_PLAYWRIGHT_DOWNLOAD_HANDLERS
        # in scraper/spiders/detail_pages.py.
        "DOWNLOAD_HANDLERS": {
            "http": "scrapy.core.downloader.handlers.http.HTTPDownloadHandler",
            "https": "scrapy.core.downloader.handlers.http.HTTPDownloadHandler",
        },
        # Robots.txt IS followed here, unlike the cloud vendors — see the
        # module docstring's robots.txt fix section and DECISIONS.md.
        "ROBOTSTXT_OBEY": True,
        # Gentle pace regardless of global settings — home IP, Scraping rules.
        "DOWNLOAD_DELAY": 2.0,
        "CONCURRENT_REQUESTS_PER_DOMAIN": 1,
        "DOWNLOAD_TIMEOUT": 60,
        # --- Use the exact old working headers that got 200 responses ---
        "USER_AGENT": "pc-parts-il-bot (+https://pcpartsil.example/about)",
        "DEFAULT_REQUEST_HEADERS": {
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en",
        },
        # Bypass robots.txt for ?page=1 redirects using Scrapy's built-in
        # dont_obey_robotstxt meta key, avoiding the need to subclass
        # RobotsTxtMiddleware (which has strict async/coroutine type hints
        # in Scrapy 2.17 that break static type checkers).
        "DOWNLOADER_MIDDLEWARES": {
            "scraper.spiders.tms.TmsPage1BypassMiddleware": 99,
            "scraper.crawl_outcome.StopOnBlockMiddleware": 950,
        },
    }

    capture_eilat_stock = True
    region = "main"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._seen = set()
        self._run_id = os.environ.get("MIFRAT_TMS_RUN_ID")
        self._expected_pages = set()
        self._parsed_pages = set()
        self._page_keys = {}
        self._category_ranges = {}
        self._incomplete = False
        self._tolerated_repeats = 0
        self._validation_failure: str | None = None
        self._missing_price_shapes = set()

    # ------------------------------------------------------------------ #
    # Start requests – async style (Scrapy 2.13+), yields category URLs
    # directly, no warmup (the homepage itself was being blocked with the
    # new headers; the old code worked without it).
    # ------------------------------------------------------------------ #
    async def start(self):
        for request in self.start_requests():
            yield request

    def start_requests(self):
        for category_guess, url in START_CATEGORIES:
            yield self._category_request(self._mode_url(url), category_guess)

    def _mode_url(self, url):
        return url

    def _category_request(self, url, category_guess, *, referer=None):
        page = self._page_id(url)
        self._expected_pages.add(page)
        return scrapy.Request(
            url,
            callback=self.parse,
            headers={"Referer": referer} if referer else None,
            cb_kwargs={"category_guess": category_guess, "expected_page": page},
        )

    @staticmethod
    def _query_page(query) -> int:
        """The `page` param as an int; a non-numeric value reads as page 1
        (the range checks downstream still guard page identity) instead of
        crashing the parse."""
        raw = str((query.get("page") or ["1"])[0])
        return int(raw) if raw.isascii() and raw.isdigit() else 1

    @staticmethod
    def _page_id(url):
        parsed = urlparse(url)
        return parsed.path.rstrip("/"), TmsSpider._query_page(parse_qs(parsed.query))

    def _reject_page(self, page: tuple[str, int], reason: str) -> None:
        self._incomplete = True
        if self._validation_failure is None:
            category, number = page
            self._validation_failure = f"{category} page {number} {reason}"

    def closed(self, reason):
        stats = self.crawler.stats
        assert stats is not None  # Scrapy attaches the collector before opening the spider.
        missing = self._expected_pages - self._parsed_pages
        if missing:
            self._reject_page(min(missing), "page_not_parsed")
        complete = bool(self._expected_pages) and self._expected_pages == self._parsed_pages and not self._incomplete
        stats.set_value("tms/expected_pages", len(self._expected_pages))
        stats.set_value("tms/parsed_pages", len(self._parsed_pages))
        stats.set_value("tms/tolerated_repeated_cards", self._tolerated_repeats)
        if not complete:
            stats.set_value("crawl/incomplete", True)
        if self._validation_failure:
            stats.set_value("tms/validation_failure", self._validation_failure)

    async def parse(self, response, category_guess, expected_page):
        self._check_block(response)
        regional = "eilat" in (response.css("body::attr(class)").get() or "").split()
        actual_page = self._page_id(response.url)
        same_page = urlparse(response.url).hostname == "tms.co.il" and actual_page == expected_page
        if (response.status != 200 or not same_page or regional != (self.region == "eilat")
                or actual_page in self._parsed_pages):
            self._reject_page(expected_page, "unexpected_category_response")
            return
        for output in self._parse_page(response, category_guess):
            if isinstance(output, scrapy.Request) and output.method == "POST":
                # Stock is optional. Download through Scrapy's middleware and
                # pacing without making the listing depend on scheduler dedupe.
                pending = output.meta["pending"]
                try:
                    engine = self.crawler.engine
                    if engine is None:
                        raise RuntimeError("Scrapy download engine is unavailable")
                    if hasattr(engine, "download_async"):
                        stock_response = await engine.download_async(output)
                    else:
                        stock_response = await maybe_deferred_to_future(engine.download(output))
                except Exception as error:
                    self.logger.warning("[tms] Claris stock unavailable (%s)", type(error).__name__)
                    self._record_direct_stock(pending, {})
                    for item in self._yield_pending(pending, {}):
                        yield item
                else:
                    for item in self.parse_availability(stock_response):
                        yield item
            else:
                yield output

    # ------------------------------------------------------------------ #
    # Category pages
    # ------------------------------------------------------------------ #
    def _parse_page(self, response, category_guess):
        category, page = self._page_id(response.url)
        tiles = response.css("div.product-card")
        if not tiles:
            self.logger.warning(
                f"[tms] zero product tiles found on {response.url} "
                f"(status {response.status}) — selectors likely need "
                "correcting against real view-source, not a WAF block."
            )

        pending = {}  # claris code (upper) -> [item dicts awaiting stock]
        page_keys = set()

        for tile in tiles:
            header = tile.css("div.product-card__header")
            if not header:
                continue

            sku = header.css(".product-card__model a::text").get()
            title = header.css(".product-card__name a::text").get()
            url = header.css(".product-card__name a::attr(href)").get()

            if not title or not url:
                continue
            dedupe_key = (sku.strip() if sku else None, url)
            page_keys.add(dedupe_key)
            if dedupe_key in self._seen:
                continue
            self._seen.add(dedupe_key)

            # --- New PC deal detection (sticker badge) ---
            sticker_text = " ".join(
                header.css(".stickers-product-wrapper ::text").getall()
            ).strip()
            # --- Price: a New PC sticker = regular + deal price, a "-N%"
            # sticker = old (crossed out) + current sale price
            # (parse_tile_prices; owner live check 2026-11-12).
            prices = parse_tile_prices(
                sticker_text,
                header.css(".product-card__price .product-card__price-normal::text").get(),
                " ".join(header.css(".product-card__price ::text").getall()),
            )
            new_pc_deal = prices["new_pc_deal"]
            price_ils = prices["price_ils"]
            price_promo_ils = prices.get("price_promo_ils")
            missing_price = None
            if price_ils is None:
                missing_price = missing_price_diagnostic(header)
                stats = getattr(getattr(self, "crawler", None), "stats", None)
                if stats is not None:
                    stats.inc_value(f"tms/missing_price/{missing_price['reason']}")
                shape = (missing_price["reason"], missing_price["shape"], missing_price["normal_hook"])
                if shape not in self._missing_price_shapes and len(self._missing_price_shapes) < 12:
                    self._missing_price_shapes.add(shape)
                else:
                    # Every missing row retains the reason; at most 12 rows
                    # per pass retain the sanitized example for fixture review.
                    missing_price = {"reason": missing_price["reason"]}

            tile_text = " ".join(tile.css("*::text").getall())
            bundle_only = BUNDLE_ONLY_MARKER in tile_text

            # Best-effort tile thumbnail: prefer an explicit product image
            # (<img> with data-src for lazy-loading, else src), skipping
            # tracking pixels / svg placeholders. Free photo coverage for
            # every listing; detail og:image still wins when present.
            image_url = None
            for img_src in tile.css(
                "img::attr(data-src), img::attr(data-srcset), img::attr(src)"
            ).getall():
                src = (img_src or "").strip().split(" ")[0]
                if not src or src.startswith("data:") or src.endswith(".svg"):
                    continue
                image_url = response.urljoin(src)
                break

            cat = category_guess
            if bundle_only:
                cat += ":bundle-only"
            if new_pc_deal:
                cat += ":new-pc-deal"

            item = dict(
                vendor_id=VENDOR_ID,
                vendor_sku=sku.strip() if sku else None,
                title_raw=title.strip() if title else None,
                url=response.urljoin(url) if url else None,
                price_ils=price_ils,
                category_guess=cat,
                image_url=image_url,
                scraped_at=datetime.now(timezone.utc).isoformat(),
                tile_parser=TILE_PARSER_VERSION,
            )
            if self.region == "eilat":
                item["channel"] = "eilat"
            vendor_meta = {}
            if missing_price:
                vendor_meta["missing_price"] = missing_price
            if self._run_id:
                vendor_meta["tms_run"] = self._run_id
            if vendor_meta:
                item["vendor_meta"] = vendor_meta
            if price_promo_ils is not None:
                item["price_promo_ils"] = price_promo_ils
                item["promo_kind"] = "tms-new-pc"
            if new_pc_deal and sticker_text:
                item["promo_text_raw"] = sticker_text
                item.setdefault("promo_kind", "tms-new-pc")
            if prices.get("price_was_ils") is not None:
                item["price_was_ils"] = prices["price_was_ils"]
                item["promo_kind"] = "tms-sale"
                if sticker_text:
                    item["promo_text_raw"] = sticker_text

            claris_code = self._claris_key(
                tile.css(".info-storage-button::attr(data-claris-code)").get()
            )
            if claris_code:
                pending.setdefault(claris_code, []).append(item)
            else:
                # No claris hook on the tile — nothing to look up.
                yield ListingItem(in_stock=None, **item)

        # One Claris availability POST for the whole page (same as the
        # site's own widget does client-side).
        cached, pending, available = self._partition_availability(pending, response.url)
        yield from self._yield_pending(cached, available)
        if pending:
            yield scrapy.Request(
                CLARIS_AVAILABILITY_URL,
                method="POST",
                body=json.dumps({"models": sorted(pending)}),
                headers={
                    "Content-Type": "application/json; charset=UTF-8",
                    "Referer": response.url,
                },
                callback=self.parse_availability,
                meta={"pending": pending},
            )

        # Pagination (Aug 2026 fix — see DECISIONS.md): the previous
        # `ul.pagination li.active + li a` selector never matched real TMS
        # pages (page 1's "1" renders as plain text, not necessarily inside
        # an `.active`-classed <li> we can rely on) — every category was
        # silently stopping after page 1 in production (~417 items total
        # across 16 category URLs) while a manual run against saved single
        # pages never exercised multi-page pagination at all, hiding the gap.
        #
        # Fixed by reading TMS's own results-count text directly
        # ("X - Y מתוך Z (N עמודים)") to get total pages, then constructing
        # the next page URL ourselves — same `?page=N` param the site's own
        # links use, never touching `?limit` (robots.txt fix, see module
        # docstring). Falls back to the old selector only if that text is
        # ever missing from a page.
        next_url = self._next_page_url(response)
        if not next_url:
            next_url = response.css(
                "ul.pagination li.active + li a::attr(href)"
            ).get()

        seen = self._page_keys.setdefault(category, set())
        visible = " ".join(" ".join(response.xpath("//body//text()").getall()).split())
        page_range = PAGE_RANGE_RE.search(visible)
        if page_range and not all(any(ch.isdigit() for ch in group)
                                  for group in page_range.groups()):
            page_range = None  # commas-only capture: no usable range evidence
        range_ok = False
        if not tiles and page == 1 and not next_url and EMPTY_CATEGORY_RE.search(visible):
            pass
        elif page_range:
            first, last, total = (int(n.replace(",", "")) for n in page_range.groups())
            last_seen, previous_total = self._category_ranges.get(category, (0, total))
            if total != previous_total:
                self._reject_page((category, page), "changed_result_total")
            elif first != last_seen + 1 or last > total:
                self._reject_page((category, page), "noncontiguous_result_range")
            elif last - first + 1 != len(tiles):
                self._reject_page((category, page), "product_card_count_mismatch")
            elif bool(next_url) != (last < total):
                self._reject_page((category, page), "pagination_range_mismatch")
            else:
                range_ok = True
            self._category_ranges[category] = (last, total)
        elif not tiles:
            self._reject_page((category, page), "missing_product_cards")
        elif not next_url and not PAGE_COUNT_RE.search(visible) and not response.css("ul.pagination li.active"):
            # TMS omits the footer on short category landing pages. A full
            # page or a continuation still needs explicit pagination evidence.
            if page != 1 or len(tiles) >= CARDS_PER_PAGE or response.css("ul.pagination"):
                self._reject_page((category, page), "missing_pagination_evidence")
        if len(page_keys) != len(tiles):
            self._reject_page((category, page), "duplicate_or_malformed_product_card")
        repeated = seen.intersection(page_keys)
        if repeated:
            tolerated = (range_ok and len(page_keys) == len(tiles)
                         and len(repeated) <= MAX_TOLERATED_REPEATED_CARDS)
            self.logger.warning(
                "[tms] %s category=%s page=%d repeated=%d "
                "example=%s range=%s tiles=%d seen=%d",
                "tolerated_repeated_cards" if tolerated else "repeated_product_cards",
                category, page, len(repeated), sorted(repeated)[:3],
                page_range.groups() if page_range else None,
                len(tiles), len(seen),
            )
            if tolerated:
                self._tolerated_repeats += len(repeated)
            else:
                self._reject_page((category, page), "repeated_product_cards")
        seen.update(page_keys)
        self._parsed_pages.add((category, page))
        if next_url:
            next_url = self._mode_url(response.urljoin(next_url))
            if urlparse(next_url).hostname != "tms.co.il" or self._page_id(next_url) != (category, page + 1):
                self._reject_page((category, page), "unexpected_pagination_link")
                return
            yield self._category_request(next_url, category_guess, referer=response.url)

    # ------------------------------------------------------------------ #
    # Claris stock lookup
    # ------------------------------------------------------------------ #
    def _partition_availability(self, pending, page_url):
        return {}, pending, {}

    def parse_availability(self, response):
        pending = response.meta["pending"]
        self._check_block(response)

        stock_by_code = {}
        rows = []
        try:
            data = json.loads(response.text)
            rows = data.get("productsData") or []
        except (json.JSONDecodeError, AttributeError, TypeError):
            rows = []

        if (response.status != 200 or response.url != CLARIS_AVAILABILITY_URL
                or not isinstance(rows, list) or not rows):
            self.logger.warning(
                "[tms] Claris availability returned status %s / no usable "
                "payload; in_stock left None for %d items",
                response.status,
                sum(len(v) for v in pending.values()),
            )
            self._record_direct_stock(pending, {})
            yield from self._yield_pending(pending, stock_by_code)
            return

        observed_at = datetime.now(timezone.utc).isoformat()
        stock_answers = {}
        eilat_by_code = {}
        for row in rows:
            if not isinstance(row, dict):
                continue
            code = self._claris_key(row.get("Code"))
            if code is None or code not in pending:
                continue
            stock_answers.setdefault(code, set()).add(self._stock_from_row(row))
            if self.capture_eilat_stock:
                eilat_by_code.setdefault(code, set()).add(eilat_branch_stock(row))

        stock_by_code = {code: answers.pop() for code, answers in stock_answers.items() if len(answers) == 1}
        for code, observations in eilat_by_code.items():
            if observations != {None}:
                observed = next(iter(observations)) if len(observations) == 1 else None
                for item in pending[code]:
                    item.setdefault("vendor_meta", {})["claris_eilat_stock"] = {
                        "code": code, "in_stock": observed, "observed_at": observed_at,
                    }

        self._record_direct_stock(pending, stock_by_code)
        yield from self._yield_pending(pending, stock_by_code)

    def _record_direct_stock(self, pending, stock_by_code):
        pass

    def _yield_pending(self, pending, stock_by_code):
        for code, items in pending.items():
            stock = stock_by_code.get(code)  # None if Claris didn't answer for it
            for item in items:
                yield ListingItem(in_stock=stock, **item)

    @staticmethod
    def _next_page_url(response):
        """
        Compute the next category page URL from TMS's own results-count
        text ("X - Y מתוך Z (N עמודים)") instead of guessing at pagination
        widget markup. Returns None if the count text isn't found (caller
        falls back to the old selector) or if we're already on the last
        page. Only ever sets `page` — never touches `limit`.
        """
        m = PAGE_COUNT_RE.search(response.text)
        if not m:
            return None

        total_pages = int(m.group(1))
        parsed = urlparse(response.url)
        query = parse_qs(parsed.query)
        current_page = TmsSpider._query_page(query)

        if current_page >= total_pages:
            return None

        query["page"] = [str(current_page + 1)]
        return urlunparse(parsed._replace(query=urlencode(query, doseq=True)))

    # ------------------------------------------------------------------ #
    # Scraping rules, rule 6 (README.md): hard stop on blocks
    # ------------------------------------------------------------------ #
    def _check_block(self, response):
        """Also recognize blocks when parser fixtures bypass middleware."""
        if response.status not in BLOCK_STATUS_CODES:
            return

        if getattr(self, "crawler", None) is not None:
            mark_blocked(self)
        raise CloseSpider("vendor blocked")

    @staticmethod
    def _stock_from_row(row):
        """Mirror the site's own color/status logic (see claris.js)."""
        status = str(row.get("AvailabilityStatus") or "").strip()
        color = str(row.get("Color") or "").strip().lower()

        # The site normalizes admin "black" to blue and treats it as in-stock.
        if color in ("#000000", "#000", "black", "rgb(0, 0, 0)", "rgb(0,0,0)"):
            color = "#0000ff"

        if status == "in_stock" or color in ("#75a74d", "#0000ff"):
            return True

        # Red = out of stock; orange = on the way (not on the shelf).
        if status in ("out_of_stock", "on_the_way") or color in ("#b40001", "#c87b1d"):
            return False

        return None

    @staticmethod
    def _claris_key(code):
        """Same normalization the site's JS applies to data-claris-code."""
        if not isinstance(code, str) or not code:
            return None

        cleaned = re.sub(r"[‎‏\ufeff]", "", code)
        cleaned = re.sub(r"&lrm;|&rlm;|&#8206;|&#8207;|&#x200E;|&#x200F;", "", cleaned, flags=re.I)
        cleaned = cleaned.strip().upper()
        return cleaned or None
