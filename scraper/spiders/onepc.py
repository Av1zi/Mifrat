"""
1PC (1pc.co.il) spider — rebuilt for the Oct 2026 storefront redesign.
(Rules: README.md "Scraping rules"; history in decisions.md)

## Why this file was rewritten (2026-10-13)

1PC replaced its storefront. The old spider POSTed to
`/en/PCBuilder/CategoryViewData` and parsed an HTML fragment; that endpoint
now answers 404, which is what CI reported as "1PC suspended (Oct 2026)" —
the datacenter IP was never the problem, the page was. This rewrite targets
the replacement API.

## The find: /web/builder/candidates

The new PC Builder (https://1pc.co.il/web/builder) loads each slot over:

  GET https://1pc.co.il/web/builder/candidates?slot=case&offset=12&limit=12
  Accept: application/json          (an XHR in the browser)

  {"ok":true,"slot":"case","q":"","items":[
     {"id":214748,"name":"מארז מחשב Lian-Li Vector V100 Mini","sku":"V100MIX",
      "price":206,"stock_qty":5,"image":"/media/pictures/313677.jpeg"}, ...],
   "total":339,"offset":12,"limit":12,"has_more":true,"next_offset":24}

Confirmed against the live site 2026-10-13:
- Real slots are exactly cpu, motherboard, ram, gpu, storage, psu, cooling,
  case (plus os/other/speakers/headset/keyboard/mouse, which are not PC
  parts and stay out of scope, as before). Rows per slot: motherboard 445,
  case 339, cooling 256, ram 224, storage 200, psu 184, gpu 144, cpu 100 —
  1,891 component listings, the same ballpark as the 1,986 the old endpoint
  produced.
- `limit` is clamped server-side (asking 200 returned 48), so page with
  PAGE_SIZE and follow the response's own next_offset/has_more.
- An UNKNOWN slot name silently answers with the `case` slot (probed with
  fans/hdd/monitor/software/... — every one returned the 339 cases). The
  parser therefore refuses a response whose `slot` is not the one it
  requested, instead of filing 339 cases as case fans.
- The builder carries no case-fan and no hard-drive slot: those listings
  (208 + 65 on the last old snapshot) have no equivalent here. They are
  recovered from the server-rendered category pages instead — /web/cat/428
  (case fans) and /web/cat/356 (HDDs), 24 cards/page with ?page=N
  pagination, parsed from article.pcard[data-product-id] (see CAT_PAGES).
  Measured 2026-10-13: 256 fan + 66 HDD ids with ZERO overlap against the
  builder feed, while /web/cat/358 (SSDs) overlaps builder `storage`
  200/200, so only the two gap categories are scraped and nothing is
  duplicated. The old numeric categoryIds still address the new pages
  (breadcrumb on /web/item/107265 reads /web/cat/86 > /web/cat/158, the
  pre-redesign CPU id), which is why the pre-redesign ids work unchanged.
- The builder lists only what can currently be BUILT, so sold-out products
  are absent even when their page is live. Checked 2026-10-13:
  /web/product/192587 (MSI RTX 5070 12G TRIO OC, in the last old snapshot)
  answers 200 with a price and the text "אזל מהמלאי" and no schema.org
  availability — the old CategoryViewData endpoint returned it and the old
  spider stamped it in_stock=true anyway. So this source is stricter, not
  lossier: the ~360 stale 1PC listings that fall out of the catalogue on
  the first new snapshot are sold out (plus the fan/HDD gap above), not
  data we are silently dropping.
- robots.txt explicitly ALLOWS /web/ and disallows only
  account/cart/checkout/login/register/forgot/reset/wishlist/admin, so this
  path is allowed (cloud vendors ignore robots per README.md "Scraping rules"; TMS is the
  single override).

## What the API gives us that the old fragment did not

- `id` — 1PC's numeric database key. This stays `vendor_sku`: the detail
  ledger (data/detail_pending/onepc.json), the accumulated detail corpus
  and normalize_and_match._merge_detail_specs all key on it.
- `sku` — the manufacturer part number ("V100MIX"). Not used here on
  purpose: the detail page's JSON-LD mpn is what replaces the numeric id
  downstream, and that path already reconciles truncated spellings. Wiring
  this in as a matching hint is a separate, measurable change.
- `price` — integer shekels, already exact (no floating-point noise here).
- `image` — the product photo, as a site-relative path.

## Deliberate non-decisions

`stock_qty` is NOT used as an availability signal. Every builder row carries
a quantity, but the `case` slot reports exactly 5 for 46 of 48 rows — those
are per-order caps, not stock. An unverified number baked in as truth is
worse than an honest "unknown", so `in_stock` stays True (the builder lists
only buildable items), exactly as the old spider behaved. Revisit only with
evidence from the product page.

## Gotcha hit during the first implementation (Aug 2026, still binding)
Scrapy >=2.13 moved to an `async def start(self)` entrypoint and by 2.17 the
old-style `start_requests()` override wasn't called at all — spider opened,
found nothing to crawl, closed instantly with 0 requests/0 items, no error.
Keep BOTH `start()` and `start_requests()` defined, sharing
`_build_requests()`. (Same fix in spiders/tms.py and ivory.py.)

## Price rounding (Aug 2026, kept)
The old endpoint's data-price carried floating-point noise (1148.99998400
for a real ₪1149) and the displayed ₪NNN was the charged price, so prices
are rounded half-up with Decimal (not round(), which is round-half-to-even
and disagrees exactly at .50 boundaries). The new API returns whole shekels
already; the same helper keeps any future 1148.99998400 honest.
"""
import json
import re
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from urllib.parse import parse_qs, urljoin, urlsplit

import scrapy
from scraper.crawl_outcome import StopOnBlockMiddleware
from scraper.items import ListingItem

VENDOR_ID = "1pc"

CANDIDATES_URL = "https://1pc.co.il/web/builder/candidates"
CAT_URL = "https://1pc.co.il/web/cat/{cid}"
SITE_BASE = "https://1pc.co.il"
PRODUCT_URL = "https://1pc.co.il/web/product/{pid}"

# A real browser UA: the candidates endpoint served the Scrapy default UA
# fine on 2026-10-13, but a storefront that just replaced its frontend is
# exactly the kind of site that starts filtering bot UAs next. Cheap
# insurance, same as the TMS browser-headers rule.
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/126.0.0.0 Safari/537.36"
)

# The endpoint clamps `limit` to 48 (asking for 200 served 48), so page at
# the observed maximum and trust the response's next_offset.
PAGE_SIZE = 48

# --- Oct 2026 DDOS-protection stop signal (binding, see decisions.md §Never break) ---
# Starting 2026-10-23 1PC fronts the whole /web/ storefront (listing AND detail
# pages) with a self-hosted "DDOS protection page" / zhCAPTCHA v0.2 checkbox
# challenge. Cloud (and, after enough volume, home) clients get HTTP 403/423
# with that HTML instead of the product data, so the crawl yields zero items
# and the cloud job fails. Per README.md "Scraping rules" this is a stop signal,
# NOT something to work around: no retries, no cookie-jar games, no browser
# automation to tick the box. The vendor was moved to the Nano (home IP, next
# to TMS) on 2026-10-24; this spider's job is only to recognise the block
# loudly and stop before it hammers the home connection.
BLOCK_STATUS_CODES = {403, 423, 429}
_BLOCK_MARKERS = (
    "ddos protection",
    "zhcaptcha",
    "captcha",
    "i'm not a robot",
    "challenge-platform",
    "cf-chl",
    "_incapsula_",
)

# builder slot -> category_guess. The guesses use the vocabulary
# matching.CATEGORY_ALIASES already knows, kept identical to the
# pre-redesign spider for snapshot continuity ("memory", "cpu_cooling",
# "storage" rather than the slot names).
SLOTS = {
    "cpu": "cpu",
    "motherboard": "motherboard",
    "ram": "memory",
    "gpu": "gpu",
    "storage": "storage",
    "psu": "psu",
    "cooling": "cpu_cooling",
    "case": "case",
}

# Category pages (/web/cat/<id>, server-rendered HTML, 24 cards/page,
# `?page=N` pagination) for the two PC-part categories the builder has no
# slot for. Verified 2026-10-13: cat 428 (case fans, 256 products) and cat
# 356 (internal HDDs, 66 products) have ZERO id overlap with the builder
# feed, while cat 358 (SSDs, 200 products) overlaps the builder `storage`
# slot 200/200 — so only these two are scraped, and nothing is duplicated.
# Labels reuse the pre-redesign spider's exact strings ("case_fans",
# "harddrive") so matching.CATEGORY_ALIASES resolves them as before.
CAT_PAGES = {
    428: "case_fans",
    356: "harddrive",
}
CARDS_PER_PAGE = 24
CARD_PRICE_RE = re.compile(r"(?:₪\s*)?((?:\d{1,3}(?:[,\s]\d{3})+|\d+)(?:\.\d{1,2})?)(?:\s*₪)?")


def _round_price(raw_price):
    """Whole shekels, round-half-up (see the module docstring)."""
    if raw_price is None or raw_price == "":
        return None
    try:
        return int(Decimal(str(raw_price)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    except (InvalidOperation, ValueError):
        return None


def _positive_price(price):
    """A shekel price is positive by definition: 0/negative vendor junk is
    no price (matching.normalize_price enforces the same rule downstream)."""
    return price if price is not None and price > 0 else None


class OnePcStopOnBlockMiddleware(StopOnBlockMiddleware):
    def is_blocked(self, response):
        if response.status in BLOCK_STATUS_CODES or super().is_blocked(response):
            return True
        head = response.body[:4000].lstrip()
        return head.startswith(b"<") and any(
            marker in head.decode("utf-8", "replace").lower() for marker in _BLOCK_MARKERS
        )


class OnePcSpider(scrapy.Spider):
    name = "onepc"
    allowed_domains = ["1pc.co.il"]

    # Runs on the Nano from the home IP since 2026-10-24 (the cloud leg met
    # a CAPTCHA page, see decisions.md), so the TMS home-IP rules apply:
    # sequential, throttled, robots.txt obeyed (it allows /web/), and a hard
    # stop at the first block. No retries against blocks.
    custom_settings = {
        # Plain HTTP(S), never Playwright: settings.py registers the
        # scrapy-playwright handler project-wide for Plonter, which launches a
        # browser at crawl-open that the Nano cannot run. Same override as
        # TmsSpider and NON_PLAYWRIGHT_DOWNLOAD_HANDLERS in detail_pages.py.
        "DOWNLOAD_HANDLERS": {
            "http": "scrapy.core.downloader.handlers.http.HTTPDownloadHandler",
            "https": "scrapy.core.downloader.handlers.http.HTTPDownloadHandler",
        },
        "ROBOTSTXT_OBEY": True,
        "CONCURRENT_REQUESTS": 1,
        "DOWNLOAD_DELAY": 2,
        "RETRY_HTTP_CODES": [500, 502, 503, 504],
        "DOWNLOADER_MIDDLEWARES": {"scraper.spiders.onepc.OnePcStopOnBlockMiddleware": 950},
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._completed_slots = set()
        self._completed_categories = set()
        self._builder_totals = {}
        self._seen = {}

    def start_requests(self):
        yield from self._build_requests()

    async def start(self):
        for request in self._build_requests():
            yield request

    def _build_requests(self):
        for slot in SLOTS:
            yield self._slot_request(slot, 0)
        for cid in CAT_PAGES:
            yield self._cat_request(cid, 1)

    def _base_headers(self):
        return {
            "User-Agent": USER_AGENT,
            "Accept-Language": "he-IL,he;q=0.9",
        }

    def _slot_request(self, slot, offset):
        return scrapy.Request(
            url=f"{CANDIDATES_URL}?slot={slot}&offset={offset}&limit={PAGE_SIZE}",
            headers={
                **self._base_headers(),
                "Accept": "application/json",
                "X-Requested-With": "XMLHttpRequest",
            },
            callback=self.parse_candidates,
            errback=self.handle_error,
            meta={"slot": slot, "offset": offset},
        )

    def _cat_request(self, cid, page):
        url = CAT_URL.format(cid=cid)
        if page > 1:
            url += f"?page={page}"
        return scrapy.Request(
            url=url,
            headers=self._base_headers(),
            callback=self.parse_category,
            errback=self.handle_error,
            meta={"cid": cid, "page": page},
        )

    def handle_error(self, failure):
        self.logger.error(
            "[1pc] listing request failed (%s)", type(failure.value).__name__,
        )

    def closed(self, reason):
        stats = self.crawler.stats
        assert stats is not None  # Scrapy attaches the collector before opening the spider.
        stats.set_value("crawl/expected_sections", len(SLOTS) + len(CAT_PAGES))
        stats.set_value("crawl/completed_sections", len(self._completed_slots) + len(self._completed_categories))
        if self._completed_slots != SLOTS.keys() or self._completed_categories != CAT_PAGES.keys():
            stats.set_value("crawl/incomplete", True)

    def _record_page(self, section, listings):
        if any(item is None for item in listings):
            return False
        keys = {item["vendor_sku"] for item in listings}
        previous = self._seen.setdefault(section, set())
        if len(keys) != len(listings) or keys & previous:
            return False
        previous.update(keys)
        return True

    def parse_candidates(self, response):
        slot = response.meta["slot"]
        offset = response.meta["offset"]

        try:
            data = json.loads(response.text)
        except ValueError:
            data = None
        if (response.status != 200 or not isinstance(data, dict) or data.get("ok") is not True
                or data.get("slot") != slot or type(data.get("offset")) is not int
                or data["offset"] != offset or not isinstance(data.get("items"), list)
                or type(data.get("total")) is not int or type(data.get("has_more")) is not bool):
            self.logger.error("[1pc] invalid payload for slot=%s offset=%s", slot, offset)
            return

        items = data["items"]
        end, total, more = offset + len(items), data["total"], data["has_more"]
        if (total != self._builder_totals.setdefault(slot, total) or end > total
                or more != (end < total)
                or (more and (not items or type(data.get("next_offset")) is not int
                              or data["next_offset"] != end))):
            self.logger.error("[1pc] inconsistent pagination for slot=%s offset=%s", slot, offset)
            return
        listings = [self._to_listing(raw, slot) for raw in items]
        if not self._record_page(slot, listings):
            self.logger.error("[1pc] malformed or repeated listing for slot=%s offset=%s", slot, offset)
            return
        yield from listings
        if more:
            yield self._slot_request(slot, end)
        else:
            self._completed_slots.add(slot)

    @staticmethod
    def _category_page(url, cid):
        parsed = urlsplit(url)
        if parsed.hostname not in {"1pc.co.il", "www.1pc.co.il"} or parsed.path.rstrip("/") != f"/web/cat/{cid}":
            return None
        value = parse_qs(parsed.query).get("page", ["1"])
        return int(value[0]) if len(value) == 1 and re.fullmatch(r"[0-9]+", value[0]) else None

    def parse_category(self, response):
        cid = response.meta["cid"]
        page = response.meta["page"]
        guess = CAT_PAGES[cid]

        if response.status != 200 or self._category_page(response.url, cid) != page:
            self.logger.error("[1pc] wrong category or page for cat=%s page=%s", cid, page)
            return
        cards = response.css("article.pcard")
        self.logger.info(
            "[1pc] cat=%s page=%s: %d cards", cid, page, len(cards),
        )
        listings = [self._to_card_listing(card, guess) for card in cards]
        if not cards or not self._record_page(cid, listings):
            self.logger.error("[1pc] missing, malformed or repeated cards for cat=%s page=%s", cid, page)
            return
        yield from listings

        following = response.css('a[rel~="next"]::attr(href), link[rel~="next"]::attr(href)').get()
        if following:
            if self._category_page(response.urljoin(following), cid) != page + 1:
                self.logger.error("[1pc] unexpected next page for cat=%s page=%s", cid, page)
                return
            yield self._cat_request(cid, page + 1)
        else:
            last = response.css('a[rel~="last"]::attr(href), link[rel~="last"]::attr(href)').get()
            terminal = (self._category_page(response.urljoin(last), cid) == page
                        if last else len(cards) < CARDS_PER_PAGE)
            if terminal:
                self._completed_categories.add(cid)
            else:
                self.logger.warning("[1pc] no terminal page evidence for cat=%s page=%s", cid, page)

    def _to_card_listing(self, card, guess):
        try:
            product_id = int(card.attrib["data-product-id"])
        except (KeyError, ValueError, TypeError):
            return None
        title = (card.css(".pcard-name::text").get() or "").strip()
        if not title:
            return None
        price = self._card_price(card)
        image = card.css("img.thumb::attr(src)").get()
        return ListingItem(
            vendor_id=VENDOR_ID,
            vendor_sku=str(product_id),
            title_raw=title,
            url=PRODUCT_URL.format(pid=product_id),
            price_ils=price,
            in_stock=True,
            category_guess=guess,
            image_url=urljoin(SITE_BASE + "/", image) if image else None,
            scraped_at=datetime.now(timezone.utc).isoformat(),
        )

    @staticmethod
    def _card_price(card):
        prices = card.css(".pcard-prices")
        current = prices.css(".current-price, .price-current, [itemprop=price]")
        if len(current) == 1 and current.attrib.get("content"):
            return _positive_price(_round_price(current.attrib["content"]))
        texts = (current or prices).xpath(
            ".//text()[not(ancestor::del or ancestor::s or ancestor::strike or "
            "ancestor::*[contains(concat(' ',normalize-space(@class),' '),' old-price ') or "
            "contains(concat(' ',normalize-space(@class),' '),' price-old ')])]"
        ).getall()
        match = CARD_PRICE_RE.fullmatch(" ".join(text.strip() for text in texts if text.strip()))
        return _positive_price(_round_price(re.sub(r"[,\s]", "", match[1]))) if match else None

    def _to_listing(self, raw, slot):
        if not isinstance(raw, dict):
            return None
        product_id = raw.get("id")
        title = raw.get("name")
        if not re.fullmatch(r"[0-9]+", str(product_id or "")) or not isinstance(title, str) or not title.strip():
            return None
        image = raw.get("image")
        return ListingItem(
            vendor_id=VENDOR_ID,
            # 1PC's numeric database id (see the module docstring).
            vendor_sku=str(product_id),
            title_raw=title.strip(),
            url=PRODUCT_URL.format(pid=product_id),
            price_ils=_positive_price(_round_price(raw.get("price"))),
            in_stock=True,
            category_guess=SLOTS[slot],
            image_url=urljoin(SITE_BASE + "/", image) if image else None,
            scraped_at=datetime.now(timezone.utc).isoformat(),
        )
