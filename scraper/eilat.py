"""
Eilat prices: the VAT-free price a vendor charges at its Eilat stores.

Scraped, never calculated: some vendors have no Eilat store, some items are
sold only in Eilat (TMS) and some only outside it, and the discount is not a
flat 1/1.18 (Ivory: no exemption on monitors over 25").

Prefer an Eilat price observed alongside the regular listing; KSP's current
price response contains both. A separate spider is needed only where the
regular source lacks that price or a separate view discovers Eilat-only items.
Legacy snapshots remain supported: data/raw/<night>/<vendor>_eilat.jsonl, with
`channel: "eilat"` on every row and the Eilat price in `price_ils`:

  tms_eilat    TMS category pages in the site's Eilat mode (`?eilat=1`); stock
               from the Claris widget's Eilat branch. Lists Eilat-only items.
  ivory_eilat  Ivory category pages, whose tiles print the Eilat price next to
               the regular one. Only items with an Eilat price get a row.
               Retired 2026-11-25 after the pages returned 13x403 and never
               produced a snapshot; parser and spider stay for a future
               permitted source.
  ksp_eilat    KSP's live-price call (/m_action/api/bms/<uins>) for the uins of
               tonight's KSP snapshot. Only items sold in Eilat get a row.

Eilat rows never enter matching as ordinary listings: they are joined onto the
regular listing with the same listing key (`attach`), and become an offer of
their own only when the vendor sells the item in Eilat alone (`eilat_only`,
no regular price). A row with no regular twin is only trusted that far when
both of the vendor's snapshots are fresh and the Eilat crawl looks complete.
Price history reads the regular files only (build_price_history), so an
Eilat price never draws a line or a price-drop badge.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
import json
import math
import re
from pathlib import Path
from urllib.parse import parse_qs, urlparse

try:
    from scraper.night import NIGHT_START_UTC_HOUR, scrape_night
except ImportError:
    from night import NIGHT_START_UTC_HOUR, scrape_night  # type: ignore[no-redef]

EILAT_CHANNEL = "eilat"
DETAIL_MAX_AGE = timedelta(days=3)
IVORY_NO_PRICE_RETRY = timedelta(days=7)
IVORY_SAMPLE_LIMIT = 20


@dataclass(frozen=True)
class EilatSource:
    vendor: str          # canonical vendor id ("tms", "ivory", "ksp")
    main_spider: str     # regular snapshot file stem
    spider: str          # Eilat snapshot file stem
    min_rows: int        # run_spider warning floor (~75% of a normal night)
    # A row with no regular twin is an Eilat-only item. Only TMS's Eilat
    # crawl covers the same category pages as its regular one; Ivory's
    # catalog pages list more than its PC-builder API, so a missing twin
    # there says nothing.
    discovers_eilat_only: bool


SOURCES: dict[str, EilatSource] = {
    s.vendor: s
    for s in (
        EilatSource("tms", "tms", "tms_eilat", 1400, True),
        EilatSource("ivory", "ivory", "ivory_eilat", 350, False),
        EilatSource("ksp", "ksp", "ksp_eilat", 600, False),
    )
}

# An Eilat crawl matching fewer of the vendor's regular listings than this is
# treated as partial: its prices are still used, but its absences are not read
# as "not sold in Eilat" and it creates no Eilat-only items.
MIN_COVERAGE = 0.5

# The Eilat price is the regular price without VAT (1/1.18 = 0.847), or the
# same price where no exemption applies. Outside this band the row is a
# misread (a tile's other price, a stray digit) and is dropped.
MIN_RATIO = 0.75
MAX_RATIO = 1.0

# Vendor freshness states shipped to the site (meta.json `eilat_vendors`).
FRESH, STALE, PARTIAL, MISSING = "fresh", "stale", "partial", "missing"
# Channels retired after an observed block or a missing source. The dated reason
# is shipped for transparency but no longer raises a daily warning; legacy
# prices stay eligible for stale-forwarding, and the spider/parser stay for a
# future permitted path. This is not a "no Eilat store" claim.
DROPPED = {
    "ivory": "The legacy Eilat category crawl was retired on 2026-11-25 after 13 HTTP 403 responses. "
             "The normal Ivory job collects observed Eilat prices from product pages.",
}


def spider_names() -> list[str]:
    return [s.spider for s in SOURCES.values()]


def min_counts() -> dict[str, int]:
    return {s.spider: s.min_rows for s in SOURCES.values()}


def _price(value) -> int | None:
    """A positive whole-shekel price, else None."""
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(str(value).replace(",", "").strip())
        if not math.isfinite(number):
            return None
        price = round(number)
    except (ValueError, OverflowError, TypeError):
        return None
    return price if price > 0 else None


def _stamp(row: dict) -> datetime:
    try:
        at = datetime.fromisoformat(str(row.get("scraped_at") or "").replace("Z", "+00:00"))
    except ValueError:
        return datetime.min.replace(tzinfo=timezone.utc)
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def ivory_catalog_id(url: str) -> str | None:
    try:
        parsed = urlparse(url)
    except ValueError:
        return None
    if parsed.hostname not in {"ivory.co.il", "www.ivory.co.il"} or parsed.path != "/catalog.php":
        return None
    values = parse_qs(parsed.query).get("id", [])
    return values[0] if len(values) == 1 and re.fullmatch(r"[0-9]+", values[0]) else None


def ivory_requested_id(row: dict) -> str | None:
    """Attempt identity, distinct from a page identity that can verify prices."""
    extra = row.get("extra")
    check = extra.get("ivory_eilat_check") if isinstance(extra, dict) else None
    requested = check.get("requested_catalog_id") if isinstance(check, dict) else None
    if isinstance(requested, str) and re.fullmatch(r"[0-9]+", requested):
        return requested
    return ivory_catalog_id(str(row.get("url") or ""))


def ivory_price_refresh_queue(
    listings: list[dict], detail_rows: list[dict], pending: list[dict],
    now: datetime, limit: int, *, metrics: dict | None = None,
) -> list[dict]:
    """Protect prices due before the next nightly slot, then fund first checks.

    Use the next night's hard cutoff as the refresh deadline, so an early
    queue does not spend slots sampling prices that expire before a late run.
    Metrics count all eligible work, including overflow when no slots remain.
    """
    oldest = datetime.min.replace(tzinfo=timezone.utc)
    latest_visit: dict[str, dict] = {}
    latest_check: dict[str, dict] = {}
    latest_verified: dict[str, dict] = {}

    def record(row):
        extra = row.get("extra")
        return extra if isinstance(extra, dict) else {}

    def check_of(row):
        check = record(row).get("ivory_eilat_check")
        return check if isinstance(check, dict) else {}

    for row in detail_rows:
        catalog_id = ivory_requested_id(row)
        stamp = _stamp(row)
        if row.get("vendor_id") != "ivory" or not catalog_id or not (oldest < stamp <= now):
            continue
        for table in (latest_visit, latest_check, latest_verified):
            check = check_of(row)
            if table is latest_check and not (check or record(row).get("eilat_listing_price")
                                              or row.get("price_refresh")):
                continue
            if table is latest_verified and (
                    ivory_catalog_id(str(row.get("url") or "")) != catalog_id
                    or check.get("outcome") in {"redirect_unverified", "request_failed"}):
                continue
            if stamp >= _stamp(table.get(catalog_id, {})):
                table[catalog_id] = row

    night = scrape_night(now)
    from zoneinfo import ZoneInfo
    next_cutoff = datetime.combine(night + timedelta(days=1), time(9), ZoneInfo("Asia/Jerusalem"))
    seen = {ivory_catalog_id(entry["url"]) for entry in pending}
    candidates = []
    for row in listings:
        url = str(row.get("url") or "")
        catalog_id = ivory_catalog_id(url)
        sku = row.get("vendor_sku")
        regular = _price(row.get("price_ils"))
        if not catalog_id or catalog_id in seen or not sku or regular is None:
            continue
        seen.add(catalog_id)
        visit = latest_visit.get(catalog_id, {})
        if visit and scrape_night(_stamp(visit)) == night:
            continue
        attempt = latest_check.get(catalog_id, {})
        checked = _stamp(attempt)

        verified = latest_verified.get(catalog_id, {})
        obs = record(verified).get("eilat_listing_price")
        obs = obs if isinstance(obs, dict) else {}
        old_regular = _price(obs.get("regular_price_ils"))
        old_eilat = _price(obs.get("price_ils"))
        check = check_of(attempt)
        attempted_regular = _price(check.get("listing_regular_price_ils"))
        valid_price = old_eilat is not None and old_regular is not None and plausible(old_eilat, old_regular)

        if check.get("outcome") in {"redirect_unverified", "request_failed"}:
            # Leave time before repeating an unverifiable response.
            if now - checked < IVORY_NO_PRICE_RETRY:
                continue
            rank, reason = 3, "retry_unverified_redirect" if check["outcome"] == "redirect_unverified" else "retry_no_price"
        elif (attempted_regular or old_regular) not in (None, regular):
            rank, reason = 0, "regular_price_changed"
        elif valid_price and now - _stamp(verified) >= DETAIL_MAX_AGE:
            rank, reason = 0, "expired_price"
        elif valid_price and _stamp(verified) + DETAIL_MAX_AGE <= next_cutoff:
            rank, reason = 1, "expiring_price"
        elif not attempt:
            rank, reason = 2, "first_price_check"
        elif not valid_price:
            # Legacy attempts had no explicit verdict. Let old ones get one
            # bounded backfill attempt, then use the longer recorded cooldown.
            cooldown = IVORY_NO_PRICE_RETRY if check else DETAIL_MAX_AGE
            if now - checked < cooldown:
                continue
            rank, reason = 3, "retry_no_price"
        else:
            if old_regular != regular:
                continue
            rank, reason = 4, "unchanged_sample"

        entry = {"vendor_sku": sku, "url": url, "price_refresh": True,
                 "ivory_refresh_reason": reason, "listing_regular_price_ils": regular}
        if reason == "unchanged_sample":
            entry["previous_eilat_price_ils"] = old_eilat
        deadline = _stamp(verified) + DETAIL_MAX_AGE if valid_price else _stamp(visit)
        candidates.append((rank, deadline, catalog_id, entry))

    result = []
    sampled = 0
    for rank, _, _, entry in sorted(candidates, key=lambda x: x[:3]):
        if len(result) >= max(0, limit):
            break
        if rank == 4:
            if sampled >= IVORY_SAMPLE_LIMIT:
                break
            sampled += 1
        result.append(entry)
    if metrics is not None:
        from collections import Counter
        due = Counter(entry["ivory_refresh_reason"] for rank, _, _, entry in candidates if rank <= 1)
        selected = Counter(entry["ivory_refresh_reason"] for entry in result)
        metrics.update(eligible=len(candidates), selected=dict(selected), due=dict(due),
                       due_overflow=sum(due.values()) - sum(selected[reason] for reason in due),
                       first_check_count=sum(entry["ivory_refresh_reason"] == "first_price_check"
                                             for _, _, _, entry in candidates),
                       refresh_deadline=next_cutoff.isoformat())
    return result


def tms_run_id(rows: list[dict]) -> str | None:
    run_id = None
    for row in rows:
        meta = row.get("vendor_meta")
        candidate = meta.get("tms_run") if isinstance(meta, dict) else None
        if not isinstance(candidate, str) or not candidate or (run_id and candidate != run_id):
            return None
        run_id = candidate
    return run_id


def _fresh_until(row: dict) -> int | None:
    stamp = _stamp(row)
    if stamp.year == datetime.min.year:
        return None
    night = row.get("_eilat_snapshot_night")
    day = date.fromisoformat(night) if night else scrape_night(stamp)
    return int(datetime.combine(day, time(NIGHT_START_UTC_HOUR, tzinfo=timezone.utc)).timestamp())


def newest_rows(rows: list[dict], key_of) -> dict[str, dict]:
    """One row per listing key: the newest `scraped_at` wins."""
    out: dict[str, dict] = {}
    for row in rows:
        key = key_of(row)
        if key not in out or _stamp(row) >= _stamp(out[key]):
            out[key] = row
    return out


def inline_rows(vendor: str, listings: list[dict]) -> dict[str, dict]:
    """Observed prices at the listing seam, not VAT arithmetic or null guesses.

    The canonical vendor_meta.eilat observation carries price_ils and a
    boolean availability verdict. Read KSP's older positive metadata too;
    its missing/null fields never establish that an item is not sold there.
    Rows retain the listing's crawl stamp so newer separate observations win.
    """
    out = {}
    for listing in listings:
        meta = listing.get("vendor_meta") or {}
        observation = meta.get("eilat")
        available = None
        if isinstance(observation, dict):
            price = _price(observation.get("price_ils"))
            available = observation.get("available")
        elif vendor == "ksp":
            price = _price(meta.get("stream_eilat_price")) or _price(meta.get("eilat_price"))
        else:
            continue
        if available is False:
            # Explicit negative beats an older positive observation; an
            # unknown/malformed field does not erase a valid old price.
            price = None
        elif price is None or not plausible(price, listing.get("price_ils")):
            continue
        out[str(listing["listing_key"])] = {
            **listing, "price_ils": price, "in_stock": listing.get("in_stock"),
            "eilat_available": available, "_eilat_stale": bool(listing.get("stale")),
        }
    return out


def ivory_detail_rows(
    path: Path, listings: list[dict], now: datetime,
) -> dict[str, dict]:
    """Join recent Eilat prices from ordinary Ivory product pages.

    Only join the exact current catalog ID at the same regular price.
    A newer detail response lacking a price doesn't prove Eilat unavailability,
    but must not silently keep an older displayed amount. No stock is asserted.
    """
    by_id = {catalog_id: row for row in listings if row.get("listing_key")
             and (catalog_id := ivory_catalog_id(str(row.get("url") or "")))}
    if not by_id or not path.exists():
        return {}
    newest: dict[str, dict] = {}
    with path.open(encoding="utf-8") as src:
        for line in src:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not isinstance(row, dict) or row.get("vendor_id") != "ivory":
                continue
            catalog_id = ivory_catalog_id(str(row.get("url") or ""))
            if catalog_id not in by_id:
                continue
            extra = row.get("extra")
            check = extra.get("ivory_eilat_check") if isinstance(extra, dict) else None
            if isinstance(check, dict) and (check.get("outcome") in {"redirect_unverified", "request_failed"}
                                           or ivory_requested_id(row) != catalog_id):
                continue
            stamp = _stamp(row)
            if not (now - DETAIL_MAX_AGE <= stamp <= now):
                continue
            if catalog_id not in newest or stamp >= _stamp(newest[catalog_id]):
                newest[catalog_id] = row
    out = {}
    for catalog_id, detail in newest.items():
        listing = by_id[catalog_id]
        extra = detail.get("extra")
        obs = extra.get("eilat_listing_price") if isinstance(extra, dict) else None
        if not isinstance(obs, dict):
            continue
        regular = _price(listing.get("price_ils"))
        price = _price(obs.get("price_ils"))
        if (regular is None or regular != _price(obs.get("regular_price_ils"))
                or price is None or not plausible(price, regular)):
            continue
        key = str(listing["listing_key"])
        out[key] = {
            "listing_key": key, "price_ils": price, "in_stock": None,
            "scraped_at": detail["scraped_at"], "_eilat_stock_unobserved": True,
            "_eilat_stale": bool(listing.get("stale")) or scrape_night(_stamp(detail)) != scrape_night(now),
        }
    return out


def plausible(eilat: int, regular) -> bool:
    regular = _price(regular)
    if regular is None:
        return True
    return MIN_RATIO * regular <= eilat <= MAX_RATIO * regular


@dataclass
class Attached:
    state: str
    matched: int = 0
    implausible: int = 0
    eilat_only: list[dict] = field(default_factory=list)


def attach(vendor: str, listings: list[dict], eilat_rows: dict[str, dict], *,
           eilat_stale: bool, main_stale: bool, seen_day: str | None,
           snapshot_day: str | None, paired: bool = False) -> Attached:
    """Join one vendor's Eilat rows onto its enriched regular listings.

    `listings` are the vendor's regular listings (mutated in place: each twin
    gets `eilat_price_ils`, `eilat_in_stock`, `eilat_stale`); `eilat_rows`
    maps listing key -> raw Eilat row. Returns the vendor's freshness state
    and the raw rows that should become Eilat-only listings.
    """
    source = SOURCES[vendor]
    by_key = {str(e.get("listing_key")): e for e in listings}
    out = Attached(state=STALE if eilat_stale else FRESH)
    observed_absences = 0
    orphans: list[dict] = []
    for key, row in eilat_rows.items():
        listing = by_key.get(key)
        if row.get("eilat_available") is False:
            if listing is not None:
                for name in ("eilat_price_ils", "eilat_in_stock"):
                    listing.pop(name, None)
                listing["eilat_presence"] = False
                listing["eilat_stale"] = row.get("_eilat_stale", eilat_stale)
                listing["eilat_fresh_until"] = _fresh_until(row)
                observed_absences += 1
            continue
        price = _price(row.get("price_ils"))
        if price is None and vendor != "tms":
            continue
        if listing is None:
            orphans.append(row)
            continue
        listing["eilat_presence"] = True
        listing["eilat_stale"] = row.get("_eilat_stale", eilat_stale)
        listing["eilat_fresh_until"] = _fresh_until(row)
        stamp = _stamp(row)
        if stamp.year != datetime.min.year:
            listing["eilat_last_seen"] = (row.get("_eilat_seen_day", seen_day) if vendor == "tms"
                                          else stamp.date().isoformat())
        if vendor == "tms":
            listing["eilat_url"] = row.get("url")
            listing["eilat_bundle_only"] = "bundle-only" in str(row.get("category_guess") or "")
        stock = row.get("in_stock")
        if vendor in {"tms", "ivory"} or row.get("_eilat_stock_unobserved"):
            listing["eilat_in_stock"] = stock if type(stock) is bool else None
        else:
            listing["eilat_in_stock"] = stock if type(stock) is bool else listing.get("in_stock")
        if price is not None and not plausible(price, listing.get("price_ils")):
            out.implausible += 1
            continue
        if price is not None:
            listing["eilat_price_ils"] = price
            out.matched += 1

    if vendor == "tms" and not eilat_stale and not paired:
        out.state = PARTIAL
    elif vendor != "tms" and listings and out.matched + observed_absences < MIN_COVERAGE * len(listings):
        out.state = PARTIAL
    if paired and eilat_rows and not eilat_stale and not main_stale:
        fresh_until = _fresh_until(next(iter(eilat_rows.values())))
        for key in by_key.keys() - eilat_rows.keys():
            by_key[key]["eilat_presence"] = False
            by_key[key]["eilat_fresh_until"] = fresh_until
    if source.discovers_eilat_only:
        for row in orphans:
            only = dict(row)
            only.pop("channel", None)
            only["eilat_price_ils"] = _price(row.get("price_ils"))
            stock = row.get("in_stock")
            only["eilat_in_stock"] = stock if isinstance(stock, bool) else None
            only["eilat_stale"] = row.get("_eilat_stale", eilat_stale)
            only["eilat_fresh_until"] = _fresh_until(row)
            only["eilat_last_seen"] = row.get("_eilat_seen_day") or seen_day or snapshot_day
            only["eilat_presence"] = True
            only["eilat_only"] = paired
            only["regional_listing"] = True
            # No regular price: the offer never sets a regular minimum,
            # sort or total, and draws no history line.
            only["price_ils"] = None
            only["in_stock"] = False
            for field in ("price_promo_ils", "price_was_ils", "promo_kind", "promo_text_raw"):
                only.pop(field, None)
            only["last_seen"] = row.get("_eilat_snapshot_night") or snapshot_day
            only["seen_day"] = only["eilat_last_seen"]
            only["stale"] = only["eilat_stale"]
            out.eilat_only.append(only)
    return out


# Vendors with no Eilat store (checked 2026-11-16: neither site nor branch
# list names one). Their offers are "no Eilat store", never "not sold there".
NO_EILAT_STORE = ("1pc", "yahav")


def tms_lookup_counts(rows: list[dict]) -> dict[str, int]:
    fields = ("codes_reused", "codes_requested", "posts_avoided", "posts_planned")
    counts = {}
    for row in rows:
        meta = row.get("vendor_meta") or {}
        r = meta.get("eilat_stock_lookup") if isinstance(meta, dict) else None
        if not isinstance(r, dict) or not all(type(r.get(key)) is int and r[key] >= 0 for key in fields):
            continue
        if r["posts_avoided"] + r["posts_planned"] != 1:
            continue
        if (r["posts_avoided"] != int(r["codes_requested"] == 0)
                or r["codes_reused"] + r["codes_requested"] == 0):
            continue
        for key in (*fields, "eligible_posts", "control_posts", "compared", "disagreed", "direct_unknown"):
            if type(r.get(key)) is int and r[key] >= 0:
                counts[key] = counts.get(key, 0) + r[key]
    return counts


def site_meta(states: dict[str, dict]) -> dict:
    """meta.json `eilat`: per-vendor Eilat data state for the site."""
    vendors = {vendor: {"state": s.get("state", MISSING), "last_seen": s.get("last_seen")}
               for vendor, s in sorted(states.items())}
    for vendor, state in states.items():
        if "measurements" in state:
            vendors[vendor]["measurements"] = state["measurements"]
    for vendor, reason in DROPPED.items():
        source = vendors.setdefault(vendor, {"state": MISSING, "last_seen": None})
        if source["state"] == MISSING:
            source["dropped"] = reason
    for vendor in NO_EILAT_STORE:
        vendors[vendor] = {"state": "no_store", "last_seen": None}
    return {"vendors": vendors}
