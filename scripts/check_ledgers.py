"""Ledgers point at live data (audit 2026-11-10 L).

Every hand-kept ledger entry should point at something that exists now and
changes the output. A ledger is human-edited and a listing absent for 14
days can come back, so nothing here prunes. Verified temporary absences and
expired snapshots of paused vendors are reported separately from orphaned data:

    hard    a spec override that no product reaches (exact pid, a pid alias,
            or the `mpn:`/`sku:` part-number fallback of
            `specs.resolvers.reference.overrides_for`), or one that changes
            no shipped value (rebuilt with and without it)
    warn    an override reached only through an alias or that fallback (it
            applies; rekey it to the live pid when convenient)
    budget  curated manual products none of whose listings is in the
            catalog, blocked pairs naming a key absent from the catalog and
            recent snapshots with a confirmed gone lifecycle state,
            `qa_dismissed` keys whose case is gone (after following
            pid aliases), image blocklist entries
            that match no listing image, cover files no listing uses

    python scripts/check_ledgers.py [--catalog data/catalog.json] [--qa data/site/qa.json] [--verbose]

Exit 0 = no hard failure and every budget holds; exit 1 otherwise.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timedelta, timezone
from itertools import chain
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scraper.night import STALE_LOOKBACK_DAYS, scrape_night  # noqa: E402
from scraper.make_detail_pending import _detail_key, _ivory_spec_keys_with_legacy, _usable_specs  # noqa: E402
from scraper.ops.lifecycle import replay  # noqa: E402
from scraper.ops.registry import VENDORS, VENDOR_OF_ID  # noqa: E402
from scraper.ops.report import WINDOW_DAYS  # noqa: E402
from scraper.ops.snapshots import DAY_RE, load_crawls, read_rows, split_crawls  # noqa: E402
from scraper.site_data import _image_vendor_key, _safe_image_stem, follow_aliases  # noqa: E402
from scraper.specs.resolvers import reference  # noqa: E402

MATCHING = ROOT / "data" / "matching"
IMAGES = ROOT / "data" / "images"
RAW = ROOT / "data" / "raw"

# Counts at the 2026-11-11 baseline plus headroom; raise them only with a
# decisions.md line saying why the entries are kept.
BUDGETS = {
    "manual products with no live listing": 6,
    # 2026-11-15: CI counted 15 pairs (5 keys, 10 on ksp:480433, absent from the
    # 11-15 crawl only) and 9 dismissals (pids re-keyed or merged). Both causes
    # are now handled in check_budgets (a key seen in the last 14 days is not
    # gone; a dismissal follows its pid alias), which leaves 2 and 5.
    "blocked pairs naming a gone key": 8,
    "qa_dismissed keys with no case": 10,
    "image blocklist entries matching nothing": 3,
    "cover files no listing uses": 900,
    # 2026-11-12 baseline: 1549 (993 SilverStone, 276 Antec maker pages for
    # products no Israeli vendor lists) and 19.
    "enrichment entries no listing reaches": 1700,
    "detail ledger drift": 40,
}


def _read(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def check_overrides(catalog: dict, paused: PausedListings | None = None) -> tuple[list[str], list[str]]:
    overrides = reference.load_overrides()
    live = {str(p.get("product_id")): p for p in catalog.get("products") or []}
    aliases = catalog.get("pid_aliases") or {}
    reached: dict[str, str] = {}
    for pid, product in live.items():
        if pid in overrides:
            reached[pid] = "exact"
    for old_pid, target in aliases.items():
        if old_pid in overrides and target in live:
            reached.setdefault(old_pid, f"alias -> {target}")
    # The part-number fallback: which entry each product without an exact
    # entry would pick (same lookup as `overrides_for`).
    by_entry = {id(entry): key for key, entry in overrides.items()}
    for pid, product in live.items():
        if pid in overrides:
            continue
        entry = _entry_of(product)
        key = by_entry.get(id(entry)) if entry is not None else None
        if key and key not in reached:
            reached[key] = f"part number -> {pid}"
    hard = []
    warn = [f"override {key} applies via {how}" for key, how in sorted(reached.items())
            if how != "exact"]
    anchors = _read(reference.OVERRIDES_PATH, {}).get("listing_keys", {})
    unreached = sorted(overrides.keys() - reached.keys())
    paused_keys = paused.keys if paused else set()
    held = {key for key in unreached if anchors.get(key) and paused_keys.issuperset(anchors[key])}
    missing = _temporarily_missing_entries(catalog,
                                           {key: anchors[key] for key in unreached
                                            if key not in held and anchors.get(key)}, RAW)
    for key in unreached:
        if key in held:
            warn.append(f"override {key} retained for a paused source ({', '.join(anchors[key])})")
        elif key in missing:
            warn.append(f"override {key} retained for a temporarily missing listing ({', '.join(missing[key])})")
        else:
            hard.append(f"override {key} reaches no product")
    return hard, warn


def _rebuilt(product: dict, listings: list[dict], overrides: dict) -> dict:
    """The product's merged specs rebuilt with `overrides` as the ledger."""
    import copy

    from scraper.matching import merge_offer_attributes
    from scraper.specs import build

    saved = reference._OVERRIDES_CACHE
    reference._OVERRIDES_CACHE = overrides
    try:
        clone = copy.deepcopy(product)
        # The shipped product `attributes` are the previous build's output
        # (they echo an override's value back in as a vendor fact); rebuild
        # from the listings' own attributes, as matching does.
        clone["attributes"] = merge_offer_attributes(copy.deepcopy(listings))[0]
        build.build_product_specs([clone], copy.deepcopy(listings), verbose=False)
    finally:
        reference._OVERRIDES_CACHE = saved
    return clone.get("specs") or {}


def check_override_effect(catalog: dict, overrides: dict | None = None) -> list[str]:
    """Overrides that change nothing (audit 2026-11-10 L).

    Each reached product is rebuilt with and without its entry. An entry is
    dead weight when every field it sets ships the same value either way
    (the sources already say it) or ships a value other than the override's
    (a validator or invariant refused it). Either way it changes no output.
    """
    overrides = reference.load_overrides() if overrides is None else overrides
    if not overrides:
        return []
    live = {str(p.get("product_id")): p for p in catalog.get("products") or []}
    by_pid: dict[str, list[dict]] = {}
    for listing in catalog.get("listings") or []:
        by_pid.setdefault(str(listing.get("product_id")), []).append(listing)
    aliases = catalog.get("pid_aliases") or {}
    out = []
    for key, entry in overrides.items():
        if not isinstance(entry, dict):
            continue
        pid = key if key in live else aliases.get(key)
        if pid not in live:
            continue
        with_entry = _rebuilt(live[pid], by_pid.get(pid, []), overrides)
        without = _rebuilt(live[pid], by_pid.get(pid, []),
                           {k: v for k, v in overrides.items() if k != key})
        changed = [field for field in entry
                   if with_entry.get(field) != without.get(field)]
        if not changed:
            out.append(f"override {key} changes no output on {pid} "
                       f"(fields {sorted(entry)}: {[with_entry.get(f) for f in sorted(entry)]})")
    return out


def self_test() -> int:
    """The no-op check flags an override equal to the sourced value and
    passes one that changes it (live catalog product, synthetic ledger)."""
    catalog = json.loads((ROOT / "data" / "catalog.json").read_text(encoding="utf-8"))
    product = next(p for p in catalog["products"]
                   if p.get("category") == "gpu"
                   and (p.get("spec_sources") or {}).get("memory_type") == "vendor")
    pid, value = product["product_id"], product["specs"]["memory_type"]
    other = "GDDR6" if value != "GDDR6" else "GDDR7"
    fails = 0
    for label, entry, want in (("same value", {"memory_type": value}, 1),
                               ("new value", {"memory_type": other}, 0)):
        got = len(check_override_effect(catalog, {pid: entry}))
        ok = got == want
        fails += not ok
        print(f"  [{'ok' if ok else 'FAIL'}] override effect, {label}: {got} flag(s), want {want}")
    # overrides_for follows pid aliases (the gate's "reached via alias" must
    # be how the code applies it, review 2 2026-11-12).
    from scraper.extract import store
    saved = reference._OVERRIDES_CACHE
    store.set_run_aliases({"model:gpu:retired-pid": pid})
    reference._OVERRIDES_CACHE = {"model:gpu:retired-pid": {"memory_type": other}}
    try:
        got = reference.overrides_for(dict(product, offers=[]))
    finally:
        reference._OVERRIDES_CACHE = saved
        store.set_run_aliases({})
    ok = [f.value for f in got.get("memory_type") or []] == [other]
    fails += not ok
    print(f"  [{'ok' if ok else 'FAIL'}] overrides_for reaches an alias-keyed entry: {got}")
    fails += _self_test_churn()
    fails += _self_test_paused()
    fails += _self_test_missing_override()
    print("[check-ledgers] self-test %s" % ("passed" if not fails else "FAILED"))
    return 1 if fails else 0


def _self_test_churn() -> int:
    """Recent sightings and unconfirmed absences preserve pairs; dismissals follow aliases."""
    import tempfile

    from scraper.ops.registry import VENDORS

    fails = 0
    with tempfile.TemporaryDirectory() as tmp:
        raw = Path(tmp)
        # Newest folder 11-15: 11-01 is exactly 14 days back (in), 10-31 is 15 (out).
        for day, rows in (("2026-10-31", ["ksp:old"]), ("2026-11-01", ["ksp:edge"]),
                          ("2026-11-14", ["ksp:recent"]), ("2026-11-15", [])):
            (raw / day).mkdir()
            (raw / day / "ksp.jsonl").write_text(
                "".join(json.dumps({"vendor_id": "ksp", "vendor_sku": k.split(":")[1]}) + "\n"
                        for k in rows), encoding="utf-8")
        got = _seen_recently({"ksp:old", "ksp:edge", "ksp:recent", "ksp:never"},
                             sorted(raw.iterdir()))
        ok = got == {"ksp:edge", "ksp:recent"}
        fails += not ok
        print(f"  [{'ok' if ok else 'FAIL'}] seen in the last {ABSENT_DAYS} days only: {sorted(got)}")
    with tempfile.TemporaryDirectory() as tmp:
        raw = Path(tmp)
        floor = VENDORS["ksp"].min_rows
        for day, skus in (
            ("2026-11-14", [*range(floor), "missing", "gone"]),
            ("2026-11-15", [*range(floor), "missing"]),
            ("2026-11-16", range(floor)),
            ("2026-11-17", range(floor)),
            ("2026-11-18", [0]),
        ):
            (raw / day).mkdir()
            (raw / day / "ksp.jsonl").write_text(
                "".join(json.dumps({"vendor_id": "ksp", "vendor_sku": str(sku)}) + "\n"
                        for sku in skus), encoding="utf-8")
        # A newer folder from another vendor advances the catalog's freshness window.
        (raw / "2026-12-03").mkdir()
        got = _gone_blocked_keys({"ksp:missing", "ksp:gone", "ksp:unseen"}, raw)
        ok = got == {"ksp:gone"}
        fails += not ok
        print(f"  [{'ok' if ok else 'FAIL'}] only confirmed absences count past the freshness window: {sorted(got)}")
    keys = follow_aliases(frozenset({"variant_conflict|model:a|", "spec_conflict|model:b|color"}),
                          {"model:a": "model:a2"})
    ok = keys == {"variant_conflict|model:a|", "variant_conflict|model:a2|",
                  "spec_conflict|model:b|color"}
    fails += not ok
    print(f"  [{'ok' if ok else 'FAIL'}] dismissal follows its pid alias: {sorted(keys)}")
    cases = [{"kind": "spec_conflict", "product_id": "model:live", "field": "color"}]
    ledger = {"spec_conflict|model:old|color": True,
              "spec_conflict|model:live|color": True,
              "spec_conflict|model:live|height_mm": True,
              "fuzzy|0|": True, "spec_conflict|model:gone|color": False}
    got = stale_dismissals(ledger, cases, {"model:old": "model:live"})
    ok = got == ["spec_conflict|model:live|height_mm"]
    fails += not ok
    print(f"  [{'ok' if ok else 'FAIL'}] stale dismissals preserve live/aliased/fuzzy/inactive decisions: {got}")
    return fails


def _entry_of(product: dict):
    """The override entry `overrides_for` would pick for a product (same lookup)."""
    import re

    overrides = reference.load_overrides()
    category = product.get("category")
    for offer in product.get("offers") or []:
        raws = [offer.get("mpn"), offer.get("vendor_sku")]
        attrs = offer.get("attributes") or {}
        for name in ("part_numbers", "part_number", "mpn"):
            value = attrs.get(name)
            raws += list(value) if isinstance(value, (list, tuple, set)) else [value]
        for raw in raws:
            key = re.sub(r"[^a-z0-9]+", "", str(raw or "").lower())
            if len(key) > 5 and key.startswith("gv"):
                rest = key[2:]
                if len(rest) >= 3 and re.search(r"\d", rest):
                    key = rest
            if not key:
                continue
            for prefix in ("mpn", "sku"):
                found = overrides.get(f"{prefix}:{category}:{key}")
                if isinstance(found, dict):
                    return found
    return None


def _self_test_paused() -> int:
    import tempfile
    from dataclasses import replace
    from unittest.mock import patch

    catalog = {"generated_at": "2026-12-01T01:00:00+00:00",
               "skipped_vendors": ["ksp"], "source_listing_keys": []}
    with tempfile.TemporaryDirectory() as tmp:
        raw = Path(tmp)
        day = raw / "2026-11-16"
        day.mkdir()
        snapshot = day / "ksp.jsonl"
        snapshot.write_text('{"vendor_sku":"saved"}\n', encoding="utf-8")
        with patch.dict(VENDORS, ksp=replace(VENDORS["ksp"], min_rows=1, paused="test")):
            got = _expired_paused_listings(catalog, raw)
            ok = got == PausedListings({"ksp:saved"}, {"ksp/saved.webp"})
            # A fresh file at the inclusive lookback boundary is not expiry.
            current = dict(catalog, generated_at="2026-11-30T01:00:00+00:00")
            ok &= not _expired_paused_listings(current, raw).keys
            # Contradictory loader evidence must not classify anything as paused.
            with_input = dict(catalog, source_listing_keys=["ksp:other"])
            ok &= not _expired_paused_listings(with_input, raw).keys
        with patch.dict(VENDORS, ksp=replace(VENDORS["ksp"], min_rows=1, paused=None)):
            ok &= not _expired_paused_listings(catalog, raw).keys
    print(f"  [{'ok' if ok else 'FAIL'}] only expired, skipped, reviewed pauses retain exact snapshots")
    return not ok


def _self_test_missing_override() -> int:
    import tempfile
    from dataclasses import replace
    from unittest.mock import patch

    pid = "model:cpu:example-tray"
    entry = {"generation": "Ultra Series 2"}
    with tempfile.TemporaryDirectory() as tmp:
        raw = Path(tmp)
        overrides = raw / "overrides.json"
        overrides.write_text(json.dumps({"products": {pid: entry},
                                         "listing_keys": {pid: ["tms:tray"]}}), encoding="utf-8")
        others = [f"other-{i}" for i in range(10)]
        for day, skus in (("2026-11-28", ["tray", *others]), ("2026-11-29", others),
                          ("2026-11-30", others[:1]), ("2026-12-01", others)):
            (raw / day).mkdir()
            (raw / day / "tms.jsonl").write_text(
                "".join(json.dumps({"vendor_sku": sku}) + "\n" for sku in skus), encoding="utf-8")
        before = {"generated_at": "2026-11-30T01:00:00+00:00", "source_listing_keys": ["tms:other"]}
        after = dict(before, generated_at="2026-12-01T01:00:00+00:00")
        lost_in_pipeline = dict(before, source_listing_keys=["tms:tray", "tms:other"])
        with (patch.dict(VENDORS, tms=replace(VENDORS["tms"], min_rows=1)),
              patch.object(reference, "_OVERRIDES_CACHE", {pid: entry}),
              patch.object(reference, "OVERRIDES_PATH", overrides),
              patch(f"{__name__}.RAW", raw)):
            first = check_overrides(before)[0]
            confirmed = check_overrides(after)[0]
            unmatched = check_overrides(lost_in_pipeline)[0]
            manual = [{"product_id": pid, "listing_keys": ["tms:tray"]}]
            first_manual = _unmatched_manual_products(before, manual, set())
            confirmed_manual = _unmatched_manual_products(after, manual, set())
            unmatched_manual = _unmatched_manual_products(lost_in_pipeline, manual, set())
    expected = [f"override {pid} reaches no product"]
    ok = (first == [] and confirmed == expected and unmatched == expected
          and first_manual == [] and confirmed_manual == unmatched_manual == [pid])
    print(f"  [{'ok' if ok else 'FAIL'}] a missing listing defers its override and manual group until gone; "
          "a listing still present in the raw input never defers it")
    return not ok


ABSENT_DAYS = STALE_LOOKBACK_DAYS


class PausedListings(NamedTuple):
    keys: set[str]
    covers: set[str]


def _expired_paused_listings(catalog: dict, raw: Path) -> PausedListings:
    """Positive sightings in the last snapshot of a skipped, paused vendor."""
    result = PausedListings(set(), set())
    candidates = {name for name in catalog.get("skipped_vendors") or []
                  if name in VENDORS and VENDORS[name].paused}
    source_keys = catalog.get("source_listing_keys")
    if not candidates or not isinstance(source_keys, list) or not raw.is_dir():
        return result
    try:
        night = scrape_night(datetime.fromisoformat(catalog["generated_at"]))
    except (KeyError, TypeError, ValueError):
        return result
    live_keys = (row.get("listing_key") or "" for row in catalog.get("listings") or [])
    for key in chain(source_keys, live_keys):
        vendor = key.split(":", 1)[0]
        candidates.discard(VENDOR_OF_ID.get(vendor, vendor))
    days = sorted((p for p in raw.iterdir() if p.is_dir() and DAY_RE.fullmatch(p.name)
                   and p.name <= night.isoformat()), reverse=True)
    cutoff = night - timedelta(days=ABSENT_DAYS)
    for vendor in candidates:
        path = next((day / f"{vendor}.jsonl" for day in days
                     if (day / f"{vendor}.jsonl").is_file()), None)
        if path is None or path.parent.name >= cutoff.isoformat():
            continue
        crawls = split_crawls(vendor, path.parent.name, read_rows(path))
        if not crawls:
            continue
        latest = crawls[-1]
        if latest.keys < VENDORS[vendor].min_rows or scrape_night(latest.start) >= cutoff:
            continue
        for key, row in latest.items.items():
            result.keys.add(key)
            if row.sku:
                result.covers.add(f"{_image_vendor_key(vendor)}/{_safe_image_stem(row.sku)}.webp")
    return result


def _temporarily_missing_entries(catalog: dict, anchors: dict[str, list[str]], raw: Path) -> dict[str, list[str]]:
    """Find entries whose exact listings are missing but not yet gone."""
    source_keys = catalog.get("source_listing_keys")
    if not anchors or not isinstance(source_keys, list):
        return {}
    try:
        at = datetime.fromisoformat(catalog["generated_at"])
    except (KeyError, TypeError, ValueError):
        return {}
    if at.tzinfo is None:
        return {}
    seen = set(source_keys) | {row.get("listing_key") for row in catalog.get("listings") or []}
    candidates = {key: keys for key, keys in anchors.items() if seen.isdisjoint(keys)}
    if not candidates:
        return {}
    crawls = load_crawls(raw, at, WINDOW_DAYS)
    vendor_ids = {key.split(":", 1)[0] for keys in candidates.values() for key in keys}
    vendors = {VENDOR_OF_ID.get(vendor, vendor) for vendor in vendor_ids}
    states = replay({vendor: [crawl for crawl in crawls[vendor] if crawl.end <= at]
                     for vendor in vendors if vendor in crawls}, {}, None, set()).listings
    cutoff = scrape_night(at) - timedelta(days=ABSENT_DAYS)
    missing = {}
    for key, keys in candidates.items():
        if not all(k in states and states[k].state in {"missing", "gone"} for k in keys):
            continue
        recent = [k for k in keys if states[k].state == "missing" and scrape_night(states[k].last) >= cutoff]
        if recent:
            missing[key] = recent
    return missing


def _seen_recently(keys: set[str], days: list[Path]) -> set[str]:
    """The `keys` some crawl in the last ABSENT_DAYS day folders carried.

    A listing absent for under 14 days can come back (the stale-forward
    window, `decisions.md`), so a blocked pair naming one is not dead yet.
    Days count back from the newest folder, not the clock, so the verdict is
    the same on any machine for the same data."""
    if not days or not keys:
        return set()
    newest = date.fromisoformat(days[-1].name)
    cutoff = (newest - timedelta(days=ABSENT_DAYS)).isoformat()
    seen: set[str] = set()
    for day in days:
        if day.name < cutoff:
            continue
        for path in day.glob("*.jsonl"):
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                key = f"{row.get('vendor_id') or path.stem}:{row.get('vendor_sku')}"
                if key in keys:
                    seen.add(key)
    return seen


def _gone_blocked_keys(absent: set[str], raw: Path) -> set[str]:
    """Find expired keys the vendor lifecycle also confirms are gone."""
    if not absent or not raw.is_dir():
        return set()
    days = sorted(p for p in raw.iterdir() if p.is_dir() and DAY_RE.fullmatch(p.name))
    candidates = absent - _seen_recently(absent, days)
    if not days or not candidates:
        return set()
    newest = datetime.fromisoformat(days[-1].name).replace(tzinfo=timezone.utc)
    states = replay(load_crawls(raw, newest, WINDOW_DAYS), {}, None, set()).listings
    return {key for key in candidates if key in states and states[key].state == "gone"}


def stale_dismissals(ledger: dict, cases: list[dict], aliases: dict | None) -> list[str]:
    """Historical active decisions no current case reaches, without pruning."""
    from scraper.specs.report import case_id

    case_ids = {case_id(case) for case in cases}
    return [key for key, value in sorted(ledger.items())
            if value and not key.startswith("fuzzy|")
            and not (follow_aliases(frozenset({key}), aliases) & case_ids)]


def _unmatched_manual_products(catalog: dict, products: list[dict], retained: set[str]) -> list[str]:
    unmatched = {str(p.get("product_id")): p.get("listing_keys") or [] for p in products
                 if retained.isdisjoint(p.get("listing_keys") or [])}
    missing = _temporarily_missing_entries(catalog, {pid: keys for pid, keys in unmatched.items() if keys}, RAW)
    return [pid for pid in unmatched if pid not in missing]


def check_budgets(catalog: dict, paused: PausedListings | None = None, *,
                  qa: dict | None = None) -> dict[str, list[str]]:
    listing_keys = {str(e.get("listing_key")) for e in catalog.get("listings") or []}
    paused = paused if paused is not None else _expired_paused_listings(catalog, RAW)
    manual = _read(MATCHING / "manual_products.json", {})
    out: dict[str, list[str]] = {}

    out["manual products with no live listing"] = _unmatched_manual_products(
        catalog, manual.get("products") or [], listing_keys | paused.keys)
    absent = {k for pair in manual.get("blocked_pairs") or [] for k in pair
              if k not in listing_keys}
    dead = _gone_blocked_keys(absent, RAW)
    out["blocked pairs naming a gone key"] = [
        " / ".join(pair) for pair in manual.get("blocked_pairs") or []
        if any(k in dead for k in pair)
    ]

    if qa is None:
        qa = _read(ROOT / "data" / "site" / "qa.json", {})
    # Same rule as the site build: a dismissal follows its product's pid alias.
    out["qa_dismissed keys with no case"] = stale_dismissals(
        _read(MATCHING / "qa_dismissed.json", {}) or {},
        (qa or {}).get("cases") or [], catalog.get("pid_aliases"))

    images = [(_image_vendor_key(e.get("vendor_id")), str(e.get("image_url") or ""))
              for e in catalog.get("listings") or []]
    out["image blocklist entries matching nothing"] = [
        item for item in (_read(MATCHING / "image_blocklist.json", {}).get("blocked") or [])
        if isinstance(item, str) and "/" in item
        and not any(vendor == item.split("/", 1)[0] and item.split("/", 1)[1] in url
                    for vendor, url in images)
    ]

    # Audit F10: enrichment entries (manufacturer pages, Icecat sheets) whose
    # keys no listing's part number, SKU or EAN carries.
    import re as _re
    codes: set[str] = set()
    for e in catalog.get("listings") or []:
        for value in (e.get("mpn"), e.get("vendor_sku"), (e.get("attributes") or {}).get("ean")):
            key = _re.sub(r"[^A-Z0-9]", "", str(value or "").upper())
            if key:
                codes.add(key)
                codes.add(key.lstrip("0"))
    orphans = []
    for folder in ("mfr", "icecat"):
        for path in sorted((ROOT / "data" / folder).glob("*.json")):
            for url, entry in ((_read(path, {}).get("entries")) or {}).items():
                keys = {_re.sub(r"[^A-Z0-9]", "", str(k).upper()) for k in entry.get("keys") or []}
                if keys and not any(k in codes or k.lstrip("0") in codes for k in keys):
                    orphans.append(f"{folder}/{path.stem}: {url}")
    out["enrichment entries no listing reaches"] = orphans

    # Audit F12: detail ledgers out of step - a SKU both pending and scraped,
    # or a raw detail row its vendor's scraped ledger does not list.
    drift = []
    for vendor in ("tms", "onepc", "ivory", "yahav", "ksp"):
        pending = _read(ROOT / "data" / "detail_pending" / f"{vendor}.json", [])
        scraped = {str(s) for s in _read(ROOT / "data" / "detail_scraped" / f"{vendor}.json", [])}
        raw = ROOT / "data" / "raw" / "detail" / f"{vendor}.jsonl"
        observed = read_rows(raw) if raw.exists() and scraped else []
        if vendor == "ivory":
            ivory_done = _ivory_spec_keys_with_legacy(
                [row for row in catalog.get("listings", []) if row.get("vendor_id") == "ivory"],
                {_detail_key(vendor, row) for row in observed if _usable_specs(row.get("specs"))},
            )
        for row in pending if isinstance(pending, list) else []:
            sku = str((row or {}).get("vendor_sku") or "")
            if sku and sku in scraped:
                if vendor == "ivory" and _detail_key(vendor, row) not in ivory_done:
                    continue
                drift.append(f"{vendor}: pending and scraped {sku}")
        seen = set()
        for row in observed:
            sku = str(row.get("vendor_sku") or "")
            if sku and sku not in scraped and sku not in seen:
                seen.add(sku)
                drift.append(f"{vendor}: raw detail row not in scraped ledger {sku}")
    out["detail ledger drift"] = drift

    used = paused.covers | {
        f"{_image_vendor_key(e.get('vendor_id'))}/{_safe_image_stem(str(e['vendor_sku']))}.webp"
        for e in catalog.get("listings") or [] if e.get("vendor_sku")
    }
    out["cover files no listing uses"] = sorted(
        f"{path.parent.name}/{path.name}"
        for path in IMAGES.glob("*/*.webp")
        if f"{path.parent.name}/{path.name}" not in used
    )
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", default=str(ROOT / "data" / "catalog.json"))
    parser.add_argument("--qa", type=Path, default=ROOT / "data" / "site" / "qa.json",
                        help="QA output from the same normalize run as the catalog")
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        return self_test()
    path = Path(args.catalog)
    if not path.exists():
        print("[check-ledgers] %s not found, run the normalizer first" % path,
              file=sys.stderr)
        return 1
    catalog = json.loads(path.read_text(encoding="utf-8"))
    qa = _read(args.qa, {})
    if (not isinstance(qa, dict) or not catalog.get("generated_at")
            or qa.get("generated_at") != catalog["generated_at"]):
        print("[check-ledgers] catalog and QA must come from the same normalize run", file=sys.stderr)
        return 1

    paused = _expired_paused_listings(catalog, RAW)
    hard, warn = check_overrides(catalog, paused)
    hard += check_override_effect(catalog)
    for line in warn:
        print("  [warn] " + line)
    if paused.keys:
        print(f"  [info] last expired snapshot of paused sources: {len(paused.keys)} listings; "
              "matching manual groups and covers retained")
    failed = list(hard)
    for label, items in check_budgets(catalog, paused, qa=qa).items():
        budget = BUDGETS[label]
        print("  %-42s %4d (budget %d)" % (label, len(items), budget))
        if args.verbose or len(items) > budget:
            for item in items[:40]:
                print("      " + item)
        if len(items) > budget:
            failed.append(f"{label}: {len(items)} > budget {budget}")
    if failed:
        for line in failed:
            print("  [fail] " + line)
        print("[check-ledgers] %d failure(s)" % len(failed))
        return 1
    print("[check-ledgers] every ledger points at live data (or is within budget)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
