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
reads the network-wide status). The regular pass already returns that Eilat
branch stock, so fully covered pages skip the POST (default since 2026-12-30:
41,891 comparisons over 18 nights, none differed). About a quarter of pages
still ask directly as a control; MIFRAT_TMS_STOCK_MODE=compare asks for all.

Home IP, same rules and headers as spiders/tms.py (robots obeyed; `?eilat=1`
and `&page=N` are allowed). The first page of each category carries
`?eilat=1`; later pages follow with the session cookie still in Eilat mode,
and every page is checked to really be in Eilat mode: a regular-mode page is
never written as Eilat prices.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

from scraper.night import scrape_night, tonight
from scraper.spiders.tms import TmsSpider, eilat_branch_stock as eilat_branch_stock

REGULAR_DATA = Path(__file__).resolve().parents[2] / "data" / "raw"
MAX_STOCK_AGE = timedelta(minutes=30)


def eilat_url(url: str) -> str:
    """`url` with eilat=1 added to its query (kept on every page)."""
    parsed = urlparse(url)
    query = parse_qs(parsed.query)
    query["eilat"] = ["1"]
    return urlunparse(parsed._replace(query=urlencode(query, doseq=True)))


def load_regular_eilat_stock(
    path: Path, night: str, now: datetime, run_id: str | None,
) -> dict[str, tuple[bool, datetime, str]]:
    """Reuse branch-specific stock from the same short run window, if present.

    No network request is needed for those codes. Missing, malformed or
    conflicting metadata leaves the original regional availability lookup on.
    """
    if not run_id:
        return {}
    known: dict[str, tuple[bool, datetime, str]] = {}
    conflicts: set[str] = set()
    try:
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                try:
                    row = json.loads(line)
                    if (row.get("vendor_id") != "tms" or
                            (row.get("channel") or "main") != "main"):
                        continue
                    meta = row.get("vendor_meta") or {}
                    if meta.get("tms_run") != run_id:
                        return {}
                    observation = meta.get("claris_eilat_stock") or {}
                    stamp = datetime.fromisoformat(observation["observed_at"])
                    if (stamp.tzinfo is None or scrape_night(stamp).isoformat() != night or
                            not timedelta() <= now - stamp <= MAX_STOCK_AGE):
                        continue
                    code = TmsSpider._claris_key(observation.get("code"))
                    stock = observation.get("in_stock")
                    sku = row.get("vendor_sku")
                except (AttributeError, KeyError, ValueError, TypeError):
                    continue
                if not code or not isinstance(sku, str) or not sku:
                    continue
                if stock is None:
                    conflicts.add(code)
                if type(stock) is not bool:
                    continue
                if code in known:
                    if known[code][0] != stock or known[code][2] != sku:
                        conflicts.add(code)
                    if known[code][1] >= stamp:
                        continue
                known[code] = stock, stamp, sku
    except (OSError, UnicodeError):
        return {}
    return {code: stock for code, stock in known.items() if code not in conflicts}


def in_eilat_mode(response) -> bool:
    classes = (response.css("body::attr(class)").get() or "").split()
    return "eilat" in classes


class TmsEilatSpider(TmsSpider):
    name = "tms_eilat"
    capture_eilat_stock = False
    region = "eilat"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._regular_stock: dict[str, tuple[bool, datetime, str]] = {}
        self._reuse = os.environ.get("MIFRAT_TMS_STOCK_MODE", "reuse") == "reuse"
        self._reused_pages = 0

    def _cached_availability(self, pending) -> dict[str, bool]:
        now = datetime.now(timezone.utc)
        known = {}
        for code, items in pending.items():
            if code in self._regular_stock:
                stock, stamp, sku = self._regular_stock[code]
                if timedelta() <= now - stamp <= MAX_STOCK_AGE and all(
                    item.get("vendor_sku") == sku for item in items
                ):
                    known[code] = stock
        return known

    def _partition_availability(self, pending, page_url):
        if not pending:
            return {}, pending, {}
        cached = self._cached_availability(pending)
        eligible = pending.keys() <= cached.keys()
        # Rotate direct controls by night. They replace an ordinary page POST
        # within the original budget, including on wholly reusable pages.
        control = sha256(f"{tonight()}|{page_url}".encode()).digest()[0] < 64
        reuse = self._reuse and eligible and not control
        self._reused_pages += int(reuse)
        representative = next(iter(pending.values()))[0]
        representative.setdefault("vendor_meta", {})["eilat_stock_lookup"] = {
            "codes_reused": len(pending) if reuse else 0,
            "codes_requested": 0 if reuse else len(pending),
            "posts_avoided": int(reuse),
            "posts_planned": int(not reuse),
            "eligible_posts": int(eligible),
            "control_posts": int(eligible and not reuse),
        }
        return (pending, {}, cached) if reuse else ({}, pending, {})

    def start_requests(self):
        night = tonight()
        self._regular_stock = load_regular_eilat_stock(
            REGULAR_DATA / night / "tms.jsonl", night, datetime.now(timezone.utc), self._run_id,
        )
        if self._regular_stock:
            self.logger.info("[tms_eilat] reusing %d observed branch stock results",
                             len(self._regular_stock))
        yield from super().start_requests()

    def _mode_url(self, url):
        return eilat_url(url)

    def _record_direct_stock(self, pending, stock_by_code):
        metrics = next(iter(pending.values()))[0].get("vendor_meta", {}).get("eilat_stock_lookup")
        if metrics is None:
            return
        cached = self._cached_availability(pending)
        shared = pending.keys() & cached.keys()
        metrics["compared"] = sum(type(stock_by_code.get(code)) is bool for code in shared)
        metrics["disagreed"] = sum(code in stock_by_code and type(stock_by_code[code]) is bool
                                   and stock_by_code[code] != cached[code] for code in shared)
        metrics["direct_unknown"] = sum(stock_by_code.get(code) is None for code in shared)
        if metrics["disagreed"]:
            crawler = getattr(self, "crawler", None)
            if crawler is not None and crawler.stats is not None:
                crawler.stats.inc_value("tms/stock_disagreements", metrics["disagreed"])
            self._reuse = False
            if self._reused_pages:
                # Earlier reused results no longer have sufficient evidence
                # for this run. The runner keeps the last validated snapshot.
                self._incomplete = True

    @staticmethod
    def _stock_from_row(row):
        return eilat_branch_stock(row)
