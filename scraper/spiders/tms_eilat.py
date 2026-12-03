"""
TMS Eilat prices (scraper/eilat.py): the same category pages in Eilat mode.

TMS's site has an Eilat mode (the "לאתר אילת" switch, verified 2026-11-16):
`?eilat=1` on any page sets it for the session (body class `eilat`), and every
tile price then is the Eilat price (C2130T-P: 84 regular, 71 Eilat). The Eilat
listing is not the regular one: 3 of 30 processor tiles were Eilat-only and 3
regular items were missing. So this spider reuses the TMS listing parser
(spiders/tms.py) over Eilat-mode pages, and a tile here is "sold in Eilat".

Stock: the Claris availability call TMS's own widget makes lists every
branch; the Eilat branch's `inStock` is the Eilat stock (the regular spider
reads the network-wide status). Reuse explicit Eilat branch stock already
observed in this night's regular pass; ask the widget only for missing codes.

Home IP, same rules and headers as spiders/tms.py (robots obeyed; `?eilat=1`
and `&page=N` are allowed). The first page of each category carries
`?eilat=1`; later pages follow with the session cookie still in Eilat mode,
and every page is checked to really be in Eilat mode: a regular-mode page is
never written as Eilat prices.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

from scraper.eilat import EILAT_CHANNEL
from scraper.items import ListingItem
from scraper.night import scrape_night, tonight
from scraper.spiders.tms import START_CATEGORIES, TmsSpider, eilat_branch_stock as eilat_branch_stock

import scrapy
from scrapy.exceptions import CloseSpider

REGULAR_DATA = Path(__file__).resolve().parents[2] / "data" / "raw"
MAX_STOCK_AGE = timedelta(hours=6)


def eilat_url(url: str) -> str:
    """`url` with eilat=1 added to its query (kept on every page)."""
    parsed = urlparse(url)
    query = parse_qs(parsed.query)
    query["eilat"] = ["1"]
    return urlunparse(parsed._replace(query=urlencode(query, doseq=True)))


def load_regular_eilat_stock(path: Path, night: str, now: datetime) -> dict[str, bool]:
    """Reuse branch-specific stock from the same short run window, if present.

    No network request is needed for those codes. Missing, malformed or
    conflicting metadata leaves the original regional availability lookup on.
    """
    known: dict[str, bool] = {}
    conflicts: set[str] = set()
    try:
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                try:
                    row = json.loads(line)
                    if (row.get("vendor_id") != "tms" or
                            (row.get("channel") or "main") != "main"):
                        continue
                    stamp = datetime.fromisoformat(row["scraped_at"])
                    if (stamp.tzinfo is None or scrape_night(stamp).isoformat() != night or
                            not timedelta() <= now - stamp <= MAX_STOCK_AGE):
                        continue
                    observation = (row.get("vendor_meta") or {}).get("claris_eilat_stock") or {}
                    code = TmsSpider._claris_key(observation.get("code"))
                    stock = observation.get("in_stock")
                except (AttributeError, KeyError, ValueError, TypeError):
                    continue
                if not code or type(stock) is not bool:
                    continue
                if code in known and known[code] != stock:
                    conflicts.add(code)
                known[code] = stock
    except (OSError, UnicodeError):
        return {}
    return {code: stock for code, stock in known.items() if code not in conflicts}


def in_eilat_mode(response) -> bool:
    classes = (response.css("body::attr(class)").get() or "").split()
    return "eilat" in classes


class TmsEilatSpider(TmsSpider):
    name = "tms_eilat"
    capture_eilat_stock = False

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._regular_stock: dict[str, bool] = {}

    def _cached_availability(self) -> dict[str, bool]:
        return self._regular_stock

    def _partition_availability(self, pending):
        cached, remaining = super()._partition_availability(pending)
        if pending:
            # Each category page previously scheduled exactly one widget POST.
            # Carry counters on one existing row, even when no stock was cached.
            representative = next(iter((cached or remaining).values()))[0]
            representative.setdefault("vendor_meta", {})["eilat_stock_lookup"] = {
                "codes_reused": len(cached),
                "codes_requested": len(remaining),
                "posts_avoided": int(not remaining),
                "posts_planned": int(bool(remaining)),
            }
        return cached, remaining

    async def start(self):
        night = tonight()
        self._regular_stock = load_regular_eilat_stock(
            REGULAR_DATA / night / "tms.jsonl", night, datetime.now(timezone.utc),
        )
        if self._regular_stock:
            self.logger.info("[tms_eilat] reusing %d observed branch stock results",
                             len(self._regular_stock))
        for category_guess, url in START_CATEGORIES:
            yield scrapy.Request(
                eilat_url(url),
                callback=self.parse,
                cb_kwargs={"category_guess": category_guess},
            )

    def parse(self, response, category_guess):
        if response.status not in (403, 429) and not in_eilat_mode(response):
            self.logger.error("[tms_eilat] %s is not in Eilat mode - stopping", response.url)
            raise CloseSpider("tms_eilat: page not in Eilat mode")
        for out in super().parse(response, category_guess):
            if isinstance(out, scrapy.Request) and out.callback == self.parse:
                out = out.replace(url=eilat_url(out.url))
            elif isinstance(out, ListingItem):
                out["channel"] = EILAT_CHANNEL
            yield out

    def _yield_pending(self, pending, stock_by_code):
        for item in super()._yield_pending(pending, stock_by_code):
            item["channel"] = EILAT_CHANNEL
            yield item

    @staticmethod
    def _stock_from_row(row):
        return eilat_branch_stock(row)
