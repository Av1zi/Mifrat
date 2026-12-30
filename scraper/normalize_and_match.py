"""
Normalizer + matcher: reads today's + recent raw per-vendor snapshots from
data/raw/YYYY-MM-DD/<vendor>.jsonl and builds data/catalog.json.

Phase 2:
- enriches listings with stable listing keys
- normalizes prices/categories
- builds canonical products
- writes optional fuzzy review queue to data/review_queue.json

Stale-forward rule:
If a vendor's raw snapshot is missing today, use the most recent snapshot
within the lookback window and mark those listings stale.

Usage (from the repo root):
python -m scraper.normalize_and_match
"""

import io
import json
import os
import re
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

# Script-path invocation (`python scraper/normalize_and_match.py`, used by
# normalize-and-deploy.yml) puts scraper/ — not the repo root — on sys.path,
# so `from scraper...` fails and the fallback below loads site_data as a
# top-level module. Insert the repo root so the absolute imports work from
# both entrypoints (`python scraper/...` and `python -m scraper....`).
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

try:
    from scraper.matching import (
        apply_bundle_mpn,
        dedupe_enriched_listings,
        enrich_listing,
        find_cross_product_twin_cases,
        find_duplicate_vendor_cases,
        find_naming_conflict_cases,
        flag_identity_collisions,
        flag_title_axis_conflicts,
        listing_key,
        match_listings,
        match_text,
        mpn_affix_related,
        name_from_attributes,
        prefer_longer_mpn,
        suggest_fuzzy_matches,
    )
    from scraper.specs import build_product_specs, extract_attributes, schema
    from scraper.site_data import _write_json_atomic, collect_qa, write_site_data
    from scraper.build_price_history import build_price_history
    from scraper.image_urls import best_of, candidate_urls
    from scraper.text_hygiene import clean_tree
    from scraper.night import STALE_LOOKBACK_DAYS, scrape_night
    from scraper import decision_memory, eilat, qa_reporting
    from scraper import identity
except ImportError:
    from matching import (
        apply_bundle_mpn,
        dedupe_enriched_listings,
        enrich_listing,
        find_cross_product_twin_cases,
        find_duplicate_vendor_cases,
        find_naming_conflict_cases,
        flag_title_axis_conflicts,
        listing_key,
        match_listings,
        match_text,
        mpn_affix_related,
        name_from_attributes,
        prefer_longer_mpn,
        suggest_fuzzy_matches,
    )
    from specs import build_product_specs, extract_attributes, schema
    from site_data import _write_json_atomic, collect_qa, write_site_data
    from image_urls import best_of, candidate_urls  # type: ignore[no-redef]
    from build_price_history import build_price_history
    from text_hygiene import clean_tree  # type: ignore[no-redef]
    from night import STALE_LOOKBACK_DAYS, scrape_night  # type: ignore[no-redef]
    import decision_memory  # type: ignore[no-redef]
    import qa_reporting  # type: ignore[no-redef]
    import eilat  # type: ignore[no-redef]
    import identity  # type: ignore[no-redef]


DATA_DIR = Path(__file__).resolve().parent.parent / "data"
RAW_DIR = DATA_DIR / "raw"
OUTPUT_PATH = DATA_DIR / "catalog.json"
REVIEW_PATH = DATA_DIR / "review_queue.json"
MANUAL_PATH = DATA_DIR / "matching" / "manual_products.json"
SITE_DIR = DATA_DIR / "site"

# KSP added 2026-10-30 (home-run vendor, listing-only; see decisions.md).
VENDOR_SPIDER_NAMES = ["tms", "onepc", "ivory", "yahav", "ksp"]

# Vendors whose listing feed exposes only an internal numeric product id
# instead of a part number, and whose product pages therefore have to hand
# the real SKU over through detail `extra` (see _merge_detail_specs).
# 1PC: /web/builder/candidates ids. YahavPC: product-page ids.
# KSP: numeric uin; its detail feed (spiders/ksp_detail.py) carries the maker
# part number as extra.mpn, which fills `mpn` but never replaces the uin.
# Matching already refuses pure-numeric MPNs, so a uin cannot merge products.
NUMERIC_ID_VENDORS = {"onepc", "yahav", "ksp"}

# Supports either onepc.jsonl or 1pc.jsonl.
VENDOR_FILE_ALIASES = {
    "onepc": ["onepc", "1pc"],
    "1pc": ["1pc", "onepc"],
}

try:
    from zoneinfo import ZoneInfo
    SHOP_TZ = ZoneInfo("Asia/Jerusalem")
except Exception:  # no tz database: fall back to the UTC snapshot day
    SHOP_TZ = None


def _date_str(d: datetime) -> str:
    return d.strftime("%Y-%m-%d")


def local_day(moment: datetime) -> str | None:
    """The Israeli calendar day of a moment (None without a tz database)."""
    if SHOP_TZ is None:
        return None
    return _date_str(moment.astimezone(SHOP_TZ))


def crawl_local_day(listings: list[dict]) -> str | None:
    """Israeli day the file's newest crawl row was scraped.

    Snapshot folders are UTC days, so the TMS night run (00:03 Israel time)
    lands in the previous day's folder; the site shows this day instead.
    """
    newest = None
    for listing in listings:
        try:
            stamp = datetime.fromisoformat(str(listing.get("scraped_at")))
        except (TypeError, ValueError):
            continue
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        if newest is None or stamp > newest:
            newest = stamp
    return local_day(newest) if newest else None


def find_latest_snapshot(vendor_spider_name: str, today: datetime):
    """
    Return (path, date_str) for the most recent available raw file for
    this vendor within the lookback window, or None if there isn't one.

    The search starts at tonight's scrape night (scraper/night.py), which is
    tomorrow's UTC date after 21:00 UTC: a crawl that started then sits in
    that folder.
    """
    base_names = VENDOR_FILE_ALIASES.get(vendor_spider_name, [vendor_spider_name])
    newest = datetime.combine(scrape_night(today), datetime.min.time(), tzinfo=timezone.utc)

    for offset in range(STALE_LOOKBACK_DAYS + 1):
        day = newest - timedelta(days=offset)
        day_str = _date_str(day)

        for name in base_names:
            candidate = RAW_DIR / day_str / f"{name}.jsonl"
            if candidate.exists():
                return candidate, day_str

    return None


def load_listings(path: Path) -> list[dict]:
    """
    Load JSONL listings.

    This also tries to recover from concatenated JSON objects on one line,
    which can happen when copy/pasting raw output.
    """
    listings: list[dict] = []
    decoder = json.JSONDecoder()

    def append_listing(value) -> None:
        if isinstance(value, dict):
            listings.append(value)

    with open(path, encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue

            try:
                append_listing(json.loads(line))
                continue
            except json.JSONDecodeError:
                idx = 0

                while idx < len(line):
                    while idx < len(line) and line[idx] not in "{[":
                        idx += 1

                    if idx >= len(line):
                        break

                    try:
                        obj, end = decoder.raw_decode(line[idx:])
                        append_listing(obj)
                        idx += end
                    except json.JSONDecodeError:
                        break

    # Entities, bidi marks and NBSP decoded/stripped once, here (audit J).
    return [clean_tree(listing) for listing in listings]


def _has_image_basename(url: str) -> bool:
    """True when a (possibly relative) image URL points at an actual file,
    not a bare directory. Shared guard with the detail spiders' _og_image
    and the image downloader — keep the three in sync."""
    try:
        if not url:
            return False
        return bool(urlparse(str(url)).path.rsplit("/", 1)[-1])
    except Exception:
        return False


def _reextract_attributes(e: dict) -> None:
    """Re-run attribute extraction, preserving enrich-time accessory_type.

    extract_attributes() knows nothing about the umbrella `accessories`
    category, so a plain re-extract would drop the subtype enrich_listing()
    assigned — carry it across instead.
    """
    kept = (e.get("attributes") or {}).get("accessory_type")
    e["attributes"] = extract_attributes(e)
    if kept:
        e["attributes"].setdefault("accessory_type", kept)


def _collapse_doubled(value: str) -> str:
    """Collapse page-side doubled text nodes ("Acer Acer", "10GB 10GB").

    1PC detail pages render the spec table twice (mobile + desktop layout)
    and the scraper concatenates both copies into one cell — 59 values
    across the Sep 2026 snapshot ("Black. Black.", "AN B570 10G OC AN B570
    10G OC"). Only exactly equal halves are collapsed; anything else is
    returned untouched.
    """
    text = value.strip()
    tokens = text.split()
    if len(tokens) >= 2 and len(tokens) % 2 == 0:
        half = len(tokens) // 2
        if tokens[:half] == tokens[half:]:
            return " ".join(tokens[:half])
    if " " not in text and len(text) >= 4 and len(text) % 2 == 0:
        half = len(text) // 2
        if text[:half] == text[half:]:
            return text[:half]
    return value


def _recompute_canonical_names(products: list[dict], enriched: list[dict], *, quiet: bool = False) -> None:
    """Rebuild generated canonical names from the VALIDATED spec attributes.

    Names are built inside match_listings from raw merged attributes; the
    spec build (build_product_specs) then re-derives `attributes` from the
    validated sheet and may have corrected or dropped wrong values — e.g. a
    title-bled "H610" chipset once baked "ARKTEK H610 H81M EL VS" for an
    H81 board. Recompute so what the user reads matches what the spec sheet
    proves. Manual canonical names always win; builders return None when
    their inputs are missing, which keeps the old name.
    """
    groups: dict[str, list[dict]] = {}
    for e in enriched:
        pid = e.get("product_id")
        if pid:
            groups.setdefault(pid, []).append(e)
    updated = 0
    for product in products:
        # CPU names are fully derived from model + packaging, and the
        # manual entries carry stale generated names ("... series Ryzen 5
        # Tray"), so only the other categories keep manual names.
        if product.get("matched_by") == "manual" and product.get("category") not in (
                "cpu", "gpu"):
            continue
        pid = str(product.get("product_id") or "")
        group = groups.get(pid, [])
        if not group:
            continue
        # GPU names must carry the board partner, not the chip vendor: a
        # vendor row said "NVIDIA" for an ASUS card and the rebuilt name
        # read "NVIDIA GeForce RTX 5060 …". Overlay the product brand ONLY
        # when it actually corrects that case — the attrs brand is a chip
        # vendor (NVIDIA/AMD/Intel) while the merged listing brand is not.
        # A blanket overlay is wrong in BOTH directions: it turned
        # "Lian Li Lancool 216" into "LanCool 216" and "PNY GeForce RTX
        # 5060" into "NVIDIA GeForce RTX 5060" (product["brand"] picked the
        # chip vendor from "PNY NVIDIA …" titles).
        attrs = dict(product.get("attributes") or {})
        brand = str(product.get("brand") or "").strip()
        chip_vendors = {"nvidia", "amd", "intel", "ati"}
        if (
            brand
            and product.get("category") == "gpu"
            and str(attrs.get("brand") or "").strip().lower() in chip_vendors
            and brand.lower() not in chip_vendors
        ):
            attrs["brand"] = brand
            attrs["manufacturer"] = brand
        # Same confusion one level up: a GPU whose spec `manufacturer` is a
        # copyable of `chip_manufacturer` ("NVIDIA" for an ASUS card) also
        # pollutes the spec sheet and the manufacturer facet. When the
        # listing-derived brand disagrees, it IS the board partner — correct
        # specs, source and attribute view together.
        specs = product.get("specs") or {}
        specs_mfr = str(specs.get("manufacturer") or "").strip()
        chip_mfr = str(specs.get("chip_manufacturer") or "").strip()
        if (
            brand
            and specs_mfr
            and chip_mfr
            and specs_mfr.lower() == chip_mfr.lower()
            and brand.lower() != specs_mfr.lower()
        ):
            specs["manufacturer"] = brand
            sources = product.get("spec_sources")
            if isinstance(sources, dict):
                sources["manufacturer"] = "derived:gpu.board_partner_from_brand"
            product_attrs = product.get("attributes")
            if isinstance(product_attrs, dict):
                product_attrs["manufacturer"] = brand
        rebuilt = name_from_attributes(
            product.get("category", ""),
            attrs,
            group,
        )
        if rebuilt and rebuilt != product.get("canonical_name"):
            product["canonical_name"] = rebuilt
            updated += 1
    if updated and not quiet:
        print(f"  recomputed {updated} canonical names from validated specs")


def _disambiguate_duplicate_names(products: list[dict]) -> None:
    """Two different products must never read the same: append the part
    number to every product that shares a name with another one in its
    category ("Gigabyte GeForce RTX 5060 8GB" x3 -> "... (GV-N5060GAMING OC-8GD)").
    Products with no part number keep their name."""
    by_name: dict[tuple, list[dict]] = {}
    for product in products:
        name = str(product.get("canonical_name") or "").strip().lower()
        if name:
            by_name.setdefault((product.get("category"), name), []).append(product)
    changed = 0
    for group in by_name.values():
        if len(group) < 2:
            continue
        for product in group:
            parts = (product.get("specs") or {}).get("part_numbers") or []
            part = next((str(p) for p in parts if p), "")
            if not part:
                pid = str(product.get("product_id") or "")
                if pid.startswith("mpn:"):
                    part = pid.rsplit(":", 1)[-1].upper()
            name = str(product["canonical_name"])
            if part and part.lower() not in name.lower():
                product["canonical_name"] = f"{name} ({part})"
                changed += 1
    if changed:
        print(f"  disambiguated {changed} duplicate canonical names")


def _fill_empty_brands(products: list[dict]) -> None:
    """A product with no brand takes its maker (audit 2026-11-10 N).

    First the merged `specs.manufacturer`, written the way the catalog
    already spells that brand ("Team Group" -> "TeamGroup"). Without one,
    the one catalog brand (on >=2 products, >=3 characters, whole word) its
    canonical name holds; a name holding two stays empty rather than guess.
    The name is the weaker reader: a TeamGroup kit's name can say "Crucial".
    """
    spellings: dict[str, Counter] = {}
    for product in products:
        brand = str(product.get("brand") or "").strip()
        if brand:
            key = re.sub(r"[^a-z0-9]", "", brand.lower())
            spellings.setdefault(key, Counter())[brand] += 1
    catalog = {key: counts.most_common(1)[0][0] for key, counts in spellings.items()}
    vocabulary = [(key, brand) for key, brand in catalog.items()
                  if sum(spellings[key].values()) >= 2 and len(brand) >= 3]
    from_maker = from_name = ambiguous = partner = 0

    def names(text: str) -> set[str]:
        return {brand for _, brand in vocabulary
                if re.search(rf"(?<![A-Za-z0-9]){re.escape(brand)}(?![A-Za-z0-9])", text, re.I)}

    for product in products:
        brand = str(product.get("brand") or "").strip()
        if (brand and product.get("category") in identity.BOARD_PARTNER_CATEGORIES
                and identity.brand_family(brand) in identity.CHIP_MAKERS):
            # A chip maker builds the chip, not the card (review 2, 2026-11-12:
            # "PNY NVIDIA RTX 5060" is a PNY card). One partner brand in the
            # titles wins; none (NVIDIA RTX PRO, AMD FirePro) keeps it.
            found: set[str] = set()
            for offer in product.get("offers") or []:
                found |= names(str(offer.get("title_raw") or ""))
            partners = {b for b in found if identity.brand_family(b) not in identity.CHIP_MAKERS}
            if len(partners) == 1:
                product["brand"] = partners.pop()
                partner += 1
            continue
        if brand:
            continue
        maker = str((product.get("specs") or {}).get("manufacturer") or "").strip()
        # A chip maker builds the chip, not the board or card (review 2,
        # 2026-11-12: a "manufacturer AMD" X870E board is an ASUS board).
        # It stays the brand only when the name holds no other catalog brand.
        if (maker and product.get("category") in identity.BOARD_PARTNER_CATEGORIES
                and identity.brand_family(maker) in identity.CHIP_MAKERS):
            maker_raw, maker = maker, ""
            name = str(product.get("canonical_name") or "")
            found = names(name)
            partners = {b for b in found if identity.brand_family(b) not in identity.CHIP_MAKERS}
            if len(partners) == 1:
                product["brand"] = partners.pop()
                from_name += 1
            elif not partners and re.match(
                    rf"\s*{re.escape(maker_raw)}(?![A-Za-z0-9])", name, re.I):
                # The chip maker's own card (NVIDIA RTX PRO, AMD FirePro).
                product["brand"] = catalog.get(re.sub(r"[^a-z0-9]", "", maker_raw.lower()), maker_raw)
                from_maker += 1
            elif partners:
                ambiguous += 1
            continue
        if maker:
            product["brand"] = catalog.get(re.sub(r"[^a-z0-9]", "", maker.lower()), maker)
            from_maker += 1
            continue
        name = str(product.get("canonical_name") or "")
        found = {brand for _, brand in vocabulary
                 if re.search(rf"(?<![A-Za-z0-9]){re.escape(brand)}(?![A-Za-z0-9])", name, re.I)}
        if len(found) == 1:
            product["brand"] = found.pop()
            from_name += 1
        elif found:
            ambiguous += 1
    if from_maker or from_name or ambiguous:
        print(f"  empty brand: {from_maker} from manufacturer, {from_name} from name, "
              f"{ambiguous} left (name holds two brands)")
    if partner:
        print(f"  chip-maker brand: {partner} board/card product(s) take the partner their titles name")


def _unify_spelling_variants(products: list[dict]) -> None:
    """One filter value per spelling (NVIDIA / nVidia, GAMDIAS / Gamdias).

    Within a category, filterable text values (and product brands, which share
    the `manufacturer` vocabulary) that differ only by case, spaces, hyphens or
    underscores take the spelling most products use. Dots and digits stay in the
    key, so "LAN 2.5 Gb/s" and "LAN 25 Gb/s" remain two values.
    """
    def key(text: str) -> str:
        return re.sub(r"[\s\-_]+", "", text.lower())

    by_category: dict[str, list[dict]] = {}
    for product in products:
        by_category.setdefault(str(product.get("category") or ""), []).append(product)

    changed = 0
    for category, group in by_category.items():
        fields = [name for name in schema.filterable_fields(category)
                  if schema.field_map(category)[name].type in ("str", "list_str")]
        counts: dict[str, dict[str, Counter]] = {}

        def vocabulary(field: str) -> dict[str, Counter]:
            return counts.setdefault("manufacturer" if field == "brand" else field, {})

        def strings(value):
            if isinstance(value, str):
                return [value]
            if isinstance(value, list):
                return [item for item in value if isinstance(item, str)]
            return []

        for product in group:
            specs = product.get("specs") or {}
            for field in fields + ["brand"]:
                source = product if field == "brand" else specs
                for text in strings(source.get(field)):
                    if text.strip():
                        vocabulary(field).setdefault(key(text), Counter())[text] += 1

        winners = {
            field: {k: sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
                    for k, c in vocab.items() if len(c) > 1}
            for field, vocab in counts.items()
        }

        def fix(value, field: str):
            table = winners.get("manufacturer" if field == "brand" else field) or {}
            if isinstance(value, str):
                return table.get(key(value), value) if value.strip() else value
            if isinstance(value, list):
                fixed = []
                for item in value:
                    item = fix(item, field)
                    if item not in fixed:
                        fixed.append(item)
                return fixed
            return value

        for product in group:
            specs = product.get("specs") or {}
            for field in fields + ["brand"]:
                holder = product if field == "brand" else specs
                before = holder.get(field)
                after = fix(before, field)
                if after != before:
                    holder[field] = after
                    changed += 1
    if changed:
        print(f"  unified {changed} spelling-only filter value variant(s)")


def _sync_partner_manufacturer(products: list[dict], enriched: list[dict], *, quiet: bool = False) -> None:
    """A board/card whose brand is now its partner drops the chip maker from
    its spec, attributes and name (audit 2026-11-12 RC-002).

    `_fill_empty_brands` repairs `product.brand` AFTER the spec sheet and the
    canonical name were built from a chip-maker `manufacturer` (an MSI X870E
    board read "AMD X870E ...", PNY cards "NVIDIA GeForce ..."). A product
    still branded with the chip maker (NVIDIA RTX PRO, AMD FirePro) keeps it.
    """
    groups: dict[str, list[dict]] = {}
    for e in enriched:
        if e.get("product_id"):
            groups.setdefault(str(e["product_id"]), []).append(e)
    synced = 0
    for product in products:
        if product.get("category") not in identity.BOARD_PARTNER_CATEGORIES:
            continue
        brand = str(product.get("brand") or "").strip()
        if not brand or identity.brand_family(brand) in identity.CHIP_MAKERS:
            continue
        specs = product.get("specs") or {}
        attrs = product.get("attributes") or {}
        stale = {str(specs.get("manufacturer") or ""), str(attrs.get("brand") or "")}
        if not any(identity.brand_family(value) in identity.CHIP_MAKERS for value in stale if value):
            continue
        if identity.brand_family(specs.get("manufacturer")) in identity.CHIP_MAKERS:
            specs["manufacturer"] = brand
            sources = product.get("spec_sources")
            if isinstance(sources, dict):
                sources["manufacturer"] = "derived:board_partner_from_brand"
        for key in ("manufacturer", "brand", "maker", "vendor_brand"):
            if identity.brand_family(attrs.get(key)) in identity.CHIP_MAKERS:
                attrs[key] = brand
        if product.get("matched_by") != "manual" or product.get("category") == "gpu":
            rebuilt = name_from_attributes(product["category"], dict(attrs),
                                           groups.get(str(product.get("product_id")), []))
            if rebuilt:
                product["canonical_name"] = rebuilt
        synced += 1
    if synced and not quiet:
        print(f"  partner brand: {synced} board/card spec manufacturer(s) and names synced")


def _merge_detail_specs(enriched: list[dict]) -> list[dict]:
    """Load detail-scraped specs from data/raw/detail/<vendor>.jsonl and
    merge into each enriched listing's vendor_meta under a 'detail_specs'
    key.  The extractors consume this via _from_vendor_meta() so the
    structured specs from vendor product pages feed into the attributes
    blob alongside title-parsed and vendor_meta-parsed attributes.

    Also merges:
    - `extra` (real MPN/brand surfaced by the 1PC detail spider — the
      listing spider only knows 1PC's internal numeric id, so without
      this offers display meaningless ids like "126902"),
    - `image_url`, where the full-resolution detail og:image wins but a
      listing-level thumbnail (captured by every listing spider) is kept
      as fallback so photo coverage doesn't depend on the detail scrape.
    """
    vendors = set(str(e.get("vendor_id") or "") for e in enriched)
    # SKUs are vendor-scoped.  The same manufacturer SKU can legitimately
    # occur on multiple sites; indexing by SKU alone lets whichever detail
    # file is read last overwrite another vendor's specs/image/extra.
    detail_index: dict[tuple[str, str], dict] = {}
    # Values are best-first candidate URL lists (a detail page yields several:
    # og:image, the gallery, and the unsuffixed original derived from a cached
    # render). The old shape was a single URL, which forced "og:image wins"
    # even when it was a 74x74 gallery thumb.
    image_index: dict[tuple[str, str], list[str]] = {}
    extra_index: dict[tuple[str, str], dict] = {}
    ivory_skus = Counter(str(e.get("vendor_sku") or "").strip() for e in enriched
                         if e.get("vendor_id") == "ivory")
    for vendor in vendors:
        norm = "onepc" if vendor in ("1pc", "onepc") else vendor
        vendor_key = norm
        path = RAW_DIR / "detail" / f"{norm}.jsonl"
        if not path.exists():
            continue
        with path.open(encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                # Detail specs and the Yahav/1PC real_sku carry the same
                # entities and bidi marks as titles (audit J).
                item = clean_tree(json.loads(line))
                if not isinstance(item, dict) or item.get("price_refresh"):
                    continue
                sku = str(item.get("vendor_sku") or "").strip()
                if vendor_key == "ivory":
                    catalog_id = eilat.ivory_catalog_id(str(item.get("url") or ""))
                    if catalog_id:
                        sku = f"ivory:{catalog_id}"
                specs = item.get("specs")
                image_url = item.get("image_url")
                extra = item.get("extra")
                if sku and isinstance(specs, dict):
                    detail_index[(vendor_key, sku)] = {
                        key: _collapse_doubled(value)
                        if isinstance(value, str) else value
                        for key, value in specs.items()
                    }
                # Basename-less image URLs (a bare ".../full/" directory —
                # Plonter emits these for imageless products) must never
                # reach the index: the listing-level thumbnail would be
                # overwritten with an unfetchable directory URL (Sep 2026:
                # 116 products showed broken images this way).
                candidates: list[str] = []
                image_urls = item.get("image_urls")
                if not isinstance(image_urls, list):
                    image_urls = []
                for url in [*image_urls, image_url]:
                    if not url or not _has_image_basename(str(url)):
                        continue
                    for expanded in candidate_urls(str(url)) or [str(url)]:
                        if expanded not in candidates:
                            candidates.append(expanded)
                if sku and candidates:
                    image_index[(vendor_key, sku)] = candidates
                if sku and isinstance(extra, dict) and extra:
                    extra_index[(vendor_key, sku)] = extra

    merged_specs = 0
    merged_images = 0
    merged_extra = 0
    for e in enriched:
        # NOTE: listing-level image_url thumbnails (captured by every
        # listing spider) already ride along on the enriched dict — the
        # detail image below overwrites them only when present.
        sku = str(e.get("vendor_sku") or "").strip()
        if not sku:
            continue
        vendor_id = e.get("vendor_id")
        vendor_key = "onepc" if vendor_id in ("1pc", "onepc") else str(vendor_id or "")
        key = (vendor_key, sku)
        if vendor_key == "ivory":
            catalog_id = eilat.ivory_catalog_id(str(e.get("url") or ""))
            if catalog_id:
                exact_key = (vendor_key, f"ivory:{catalog_id}")
                if ivory_skus[sku] != 1 or any(
                    exact_key in index for index in (detail_index, image_index, extra_index)
                ):
                    key = exact_key
        detail_extra = extra_index.get(key)
        # KSP's uin is its listing key (history, saved builds); its detail
        # part number goes to `mpn` below, never over the uin.
        if (vendor_key in NUMERIC_ID_VENDORS and vendor_key != "ksp"
                and isinstance(detail_extra, dict)):
            real_sku = str(
                detail_extra.get("real_sku") or detail_extra.get("mpn") or ""
            ).strip()
            # 1PC and YahavPC listing IDs are numeric database keys. Replace
            # them with the manufacturer SKU found on the product page before
            # matching so exact SKU/MPN matching can join the same item
            # across vendors.
            if real_sku and not real_sku.isdigit() and real_sku != sku:
                e["vendor_sku"] = real_sku
                cur_mpn = e.get("mpn")
                if not cur_mpn or not mpn_affix_related(cur_mpn, real_sku):
                    # Nothing to reconcile, or the two are different parts:
                    # the vendor's own product page is authoritative.
                    e["mpn"] = real_sku
                else:
                    # Same part at different truncation levels — page code
                    # truncated ("R9070XTGAMINGOC16") vs the full pattern MPN
                    # from the title ("GV-R9070XTGAMING-OC-16GD"): keep the
                    # longer full part number so the cross-vendor match lands,
                    # and the printed spelling when the two agree on the code
                    # (prefer_longer_mpn).
                    e["mpn"] = prefer_longer_mpn(cur_mpn, real_sku)
                sku = real_sku
                # The pre-detail match_text was built from the numeric id
                # ("189654 Intel…") so packaging codes in the real SKU
                # (C225FT=Tray) were invisible to the parsers. Rebuild the
                # match text and re-extract so _packaging_from_codes sees it.
                try:
                    e["match_text"] = match_text(e)
                    _reextract_attributes(e)
                except Exception:
                    pass
        if key in detail_index:
            meta = e.setdefault("vendor_meta", {})
            meta["detail_specs"] = detail_index[key]
            # Re-extract attributes so the newly-merged detail specs feed
            # into the attributes blob (enrich_listing already ran before
            # this point, so without this the detail specs would never make
            # it out of vendor_meta into parsed attributes).
            _reextract_attributes(e)
            merged_specs += 1
        if detail_extra:
            extra = detail_extra
            meta = e.setdefault("vendor_meta", {})
            real_mpn = extra.get("mpn") or extra.get("real_sku")
            if real_mpn and (vendor_key not in NUMERIC_ID_VENDORS or not e.get("mpn")):
                # Reconcile, don't blindly overwrite: detail rows sometimes
                # carry only the tail ("KFGX" for "WD161KFGX") while enrich
                # holds the full code — keep the longer on affix relations.
                # On true conflicts the detail value wins (status quo: the
                # vendor's own product page is authoritative).
                cur_mpn = e.get("mpn")
                new_mpn = str(real_mpn).strip()
                if not cur_mpn or not mpn_affix_related(cur_mpn, new_mpn):
                    # Nothing to reconcile, or a true conflict (status quo:
                    # the vendor's own product page is authoritative).
                    if new_mpn != cur_mpn:
                        e["mpn"] = new_mpn
                        merged_extra += 1
                else:
                    # Affix relation (detail rows sometimes carry only the
                    # tail, "KFGX" for "WD161KFGX") or the same code spelled
                    # differently — prefer_longer_mpn keeps the fuller code
                    # and the printed spelling.
                    reconciled = prefer_longer_mpn(cur_mpn, new_mpn)
                    if reconciled != cur_mpn:
                        e["mpn"] = reconciled
                        merged_extra += 1
            if extra.get("brand") and not e.get("brand"):
                e["brand"] = str(extra["brand"]).strip()
        if key in image_index:
            # Detail candidates + the listing tile compete on URL shape: the
            # vendor's original (TMS /image/catalog/products/<sku>/<hash>.jpg)
            # beats a cached render (-1000x1000) which beats the 228px listing
            # tile, whichever order they arrived in. The listing tile stays in
            # the list as the last resort so photo coverage never drops.
            merged: list[str] = []
            for url in [*(e.get("image_url") and [e["image_url"]] or []),
                        *image_index[key]]:
                if url and str(url) not in merged:
                    merged.append(str(url))
            e["image_url"] = best_of(merged)
            merged_images += 1

    if merged_specs:
        print(f"  merged detail specs for {merged_specs} listings")
    if merged_images:
        print(f"  merged detail images for {merged_images} listings")
    if merged_extra:
        print(f"  merged real MPNs for {merged_extra} listings")
    adopted = _adopt_ksp_model_rows(enriched, extra_index)
    if adopted:
        print(f"  KSP detail part numbers confirmed by another vendor: {adopted}")
    # The detail page can restore a retailer's "-PC" bundle tail after
    # enrich_listing already dropped it; re-apply once the MPN is final.
    for e in enriched:
        apply_bundle_mpn(e)
    return enriched


def _adopt_ksp_model_rows(enriched: list[dict],
                          extra_index: dict[tuple[str, str], dict]) -> int:
    """A KSP detail `דגם` row becomes the listing's `mpn` when another vendor
    of the same category prints that exact code as its `mpn`.

    The row is the maker part number on a Kingston kit ("KF556C40BBK2-32")
    but only the model name on an Intel CPU ("i5-14600K"), and the two have
    the same shape; another vendor printing the code is what tells them
    apart (identity.shared_part_numbers uses the same corroboration).
    """
    printed: set[tuple[str, str]] = set()
    for e in enriched:
        if e.get("vendor_id") != "ksp" and e.get("mpn"):
            printed.add((str(e.get("category_normalized") or ""),
                         identity.part_number_key(e["mpn"])))
    adopted = 0
    for e in enriched:
        if e.get("vendor_id") != "ksp" or e.get("mpn"):
            continue
        # The saved spec table is the source (rows scraped before the spider
        # wrote `model_row` count too); `extra.model_row` is the fallback.
        specs = (e.get("vendor_meta") or {}).get("detail_specs")
        # An explicit manufacturer's P/N is stronger evidence than a generic
        # model row; preserve retailer uin and read the printed PN verbatim.
        explicit_pn = str((specs or {}).get("P/N") or "").strip()
        pn_key = identity.part_number_key(explicit_pn)
        if (len(pn_key) >= 7 and re.search(r"[A-Z]", pn_key)
                and re.search(r"\d", pn_key)):
            e["mpn"] = explicit_pn
            adopted += 1
            continue
        row = str((specs or {}).get("דגם") or "").strip()
        if not row:
            extra = extra_index.get(("ksp", str(e.get("vendor_sku") or "").strip())) or {}
            row = str(extra.get("model_row") or "").strip()
        key = identity.part_number_key(row)
        # Letters and digits, long enough to name something. The shape is no
        # judge of "model name" vs "part number" ("GV-R907GREGAMING OC-12GD"
        # has a space); another vendor printing the same code is.
        if (len(key) >= 7 and re.search(r"[A-Z]", key) and re.search(r"\d", key)
                and (str(e.get("category_normalized") or ""), key) in printed):
            e["mpn"] = row
            adopted += 1
    return adopted


def _drop_included_builder_options(listings: list[dict]) -> list[dict]:
    """Drop YahavPC's historic "included in ..." builder slots.

    The retired BuildSearch API returned the PC-builder's zero-price options as
    if they were products (the product-page spider skips them directly now):
    BIC-GPU ("integrated graphics in the CPU"), BIC-CPU ("boxed
    cooler"), BIC-CASE-YPC ("case + cooler bundle") and WITHPSU ("included
    PSU"). They have no real price, no vendor page worth linking and a
    generic stamp image, yet they used to surface as products in gpu,
    cooler_air, case_fan and psu. The spider now filters them at the source;
    this also scrubs snapshots taken before that fix (and any stale-forwarded
    copies of them).

    Deliberately scoped to yahav: TMS legitimately lists "price on request"
    parts without a price, and dropping those would lose real products.
    """
    kept = []
    dropped = 0
    for listing in listings:
        if listing.get("vendor_id") == "yahav" and listing.get("price_ils") == 0:
            dropped += 1
            continue
        kept.append(listing)
    if dropped:
        print(f"  dropped {dropped} YahavPC included-in-... builder options")
    return kept


def _remap_identity_cases(cases, aliases: dict[str, str],
                          product_pids: set[str]) -> list[dict]:
    """Point every case at the pid that survived, and drop the orphans.

    A pid can be absorbed more than once (reconciliation, then the
    code-merge tier), so follow the alias chain instead of one hop.
    """
    kept: list[dict] = []
    for case in cases:
        pid = case.get("product_id")
        if pid:
            seen: set[str] = set()
            while pid in aliases and pid not in seen:
                seen.add(pid)
                pid = aliases[pid]
            if pid not in product_pids:
                continue
            case = dict(case)
            case["product_id"] = pid
        kept.append(case)
    return kept


def _snapshot_freshness(listings: list[dict], snapshot_date: str,
                        today: datetime) -> tuple[str, bool]:
    """(seen_day, is_stale) of one loaded snapshot."""
    # A snapshot in today's UTC folder (before the 2026-11-15 switch) or in
    # tonight's scrape-night folder is this build's.
    current_folders = {_date_str(today), scrape_night(today).isoformat()}
    seen_day = crawl_local_day(listings) or snapshot_date
    # Fresh if it sits in this build's folder, or was crawled today in
    # Israel (an old TMS night run is in yesterday's UTC folder).
    return seen_day, snapshot_date not in current_folders and seen_day != local_day(today)


def _tms_partial_rows(spider: str, after: str | None, today: datetime) -> list[dict]:
    """Positive observations after the latest complete snapshot in this mode."""
    night = scrape_night(today)
    regional = spider == "tms_eilat"
    channel = "eilat" if regional else "main"
    observations = []
    for offset in range(STALE_LOOKBACK_DAYS, -1, -1):
        date = (night - timedelta(days=offset)).isoformat()
        if after is not None and date <= after:
            continue
        path = RAW_DIR / date / f"{spider}_partial.jsonl"
        if not path.is_file():
            continue
        rows = [row for row in load_listings(path) if row.get("vendor_id") == "tms"
                and (row.get("channel") or "main") == channel]
        seen_day, stale = _snapshot_freshness(rows, date, today)
        disagreed = regional and eilat.tms_lookup_counts(rows).get("disagreed", 0)
        for row in rows:
            if regional:
                row.update(_eilat_stale=date != night.isoformat(), _eilat_snapshot_night=date,
                           _eilat_seen_day=seen_day)
                if disagreed:
                    row["in_stock"] = None
            else:
                row.update(last_seen=date, seen_day=seen_day, stale=stale)
        observations.extend(rows)
    return observations


def _attach_eilat(enriched: list[dict], main_state: dict[str, dict],
                  today: datetime) -> tuple[list[dict], dict[str, dict]]:
    """Attach observed inline or separately captured Eilat prices.

    Returns the Eilat-only raw rows (to enrich like any listing) and the
    per-vendor Eilat state for meta.json (scraper/eilat.py).
    """
    by_vendor: dict[str, list[dict]] = {}
    for e in enriched:
        by_vendor.setdefault(str(e.get("vendor_id") or ""), []).append(e)
    eilat_only: list[dict] = []
    states: dict[str, dict] = {}
    for vendor, source in eilat.SOURCES.items():
        vendor_listings = by_vendor.get(vendor, [])
        inline = eilat.inline_rows(vendor, vendor_listings)
        attempted_ids: set[str] = set()
        checked_ids: set[str] = set()
        detail = (eilat.ivory_detail_rows(RAW_DIR / "detail" / "ivory.jsonl",
                                          vendor_listings, today,
                                          attempted_ids=attempted_ids, checked_ids=checked_ids)
                  if vendor == "ivory" else {})
        found = find_latest_snapshot(source.spider, today)
        partial = _tms_partial_rows(source.spider, found[1] if found else None, today) if vendor == "tms" else []
        if found is None and not (inline or detail or partial):
            states[vendor] = {"state": eilat.MISSING, "last_seen": None}
            if vendor == "ivory":
                if attempted_ids or checked_ids:
                    states[vendor]["state"] = eilat.PARTIAL
                states[vendor]["measurements"] = {
                    "listing_count": len(vendor_listings), "attempted_count": len(attempted_ids),
                    "checked_count": len(checked_ids), "priced_count": 0,
                    "fresh_price_count": 0, "detail_matches": 0,
                }
            print(f"[info] {source.spider}: no Eilat snapshot in the last "
                  f"{STALE_LOOKBACK_DAYS} days", file=sys.stderr)
            continue
        main = main_state.get(vendor) or {}
        if found:
            path, snapshot_date = found
            rows = [r for r in load_listings(path) if r.get("channel") == eilat.EILAT_CHANNEL]
        else:
            snapshot_date = main.get("snapshot_date") or scrape_night(today).isoformat()
            rows = []
        for row in rows:
            row.setdefault("vendor_id", vendor)
        if vendor == "tms":
            separate_stale = snapshot_date != scrape_night(today).isoformat()
            separate_seen_day = crawl_local_day(rows) or snapshot_date
        else:
            _, separate_stale = _snapshot_freshness(rows, snapshot_date, today)
        for row in rows:
            row["_eilat_stale"] = separate_stale
            if vendor == "tms":
                row["_eilat_snapshot_night"] = snapshot_date
                row["_eilat_seen_day"] = separate_seen_day
        latest = eilat.newest_rows([*detail.values(), *rows, *inline.values(), *partial],
                                  lambda row: row.get("listing_key") or listing_key(row))
        selected = list(latest.values())
        seen_day, _ = _snapshot_freshness(selected, snapshot_date, today)
        # Mixed-age observations must not label old prices/unknown absences
        # fresh just because some inline prices were captured tonight.
        is_stale = any(row.get("_eilat_stale", True) for row in selected)
        run_id = eilat.tms_run_id(rows) if vendor == "tms" else None
        paired = bool(not partial and run_id and run_id == main.get("tms_run")
                      and snapshot_date == main.get("snapshot_date"))
        result = eilat.attach(
            vendor, vendor_listings, latest,
            eilat_stale=is_stale, main_stale=bool(main.get("stale", True)),
            seen_day=seen_day, snapshot_day=snapshot_date, paired=paired)
        # Detail prices count only after joining. Inline feeds can also
        # explicitly report absence, which is a complete observation.
        # An Ivory page that shows no Eilat price is likewise an answer.
        observed = len(checked_ids) if vendor == "ivory" else result.matched if detail else len(inline)
        if partial or (not rows and (detail or inline) and observed < len(vendor_listings)):
            # Inline null/missing fields are unknown, unlike an explicitly
            # absent item in a verified separate Eilat catalog crawl.
            result.state = eilat.PARTIAL
        states[vendor] = {"state": result.state, "last_seen": seen_day}
        if vendor == "ivory":
            priced = [listing for listing in vendor_listings if listing.get("eilat_price_ils") is not None]
            states[vendor]["measurements"] = {
                "listing_count": len(vendor_listings), "priced_count": len(priced),
                "attempted_count": len(attempted_ids), "checked_count": len(checked_ids),
                "fresh_price_count": sum(not listing.get("eilat_stale") for listing in priced),
                "detail_matches": sum(latest.get(key) is row for key, row in detail.items()),
            }
        elif vendor == "tms" and rows:
            counts = eilat.tms_lookup_counts(rows)
            if counts:
                states[vendor]["measurements"] = {**counts, "snapshot_night": snapshot_date}
        eilat_only.extend(result.eilat_only)
        level = "warn" if result.state != eilat.FRESH else "ok"
        print(f"[{level}] {vendor} Eilat: {len(latest)} observations (inline={len(inline)}) "
              f"({result.state}, detail={len(detail)}); {result.matched} on regular listings, "
              f"{len(result.eilat_only)} unmatched regional listings, "
              f"{result.implausible} dropped as implausible")
    return eilat_only, states


def build_catalog(today: datetime, *, override_audit=None, overrides: dict | None = None):
    all_listings = []
    source_listing_keys = set()
    skipped_vendors = []
    main_state: dict[str, dict] = {}

    for vendor_spider_name in VENDOR_SPIDER_NAMES:
        found = find_latest_snapshot(vendor_spider_name, today)
        partial = (_tms_partial_rows("tms", found[1] if found else None, today)
                   if vendor_spider_name == "tms" else [])
        all_listings.extend(partial)
        source_listing_keys.update(listing_key(row) for row in partial)

        if found is None:
            if partial:
                continue
            skipped_vendors.append(vendor_spider_name)
            print(
                f"[info] {vendor_spider_name}: no snapshot in the last "
                f"{STALE_LOOKBACK_DAYS} days — not onboarded yet or down "
                "for longer than the lookback window",
                file=sys.stderr,
            )
            continue

        path, snapshot_date = found
        listings = load_listings(path)
        source_listing_keys.update(listing_key(row) for row in listings
                                   if row.get("channel") in (None, "main"))
        listings = _drop_included_builder_options(listings)
        # A regular snapshot carries no Eilat rows; a stray one would be read
        # as the regular price.
        listings = [r for r in listings if r.get("channel") in (None, "main")]

        seen_day, is_stale = _snapshot_freshness(listings, snapshot_date, today)
        main_state["1pc" if vendor_spider_name == "onepc" else vendor_spider_name] = {
            "stale": is_stale, "snapshot_date": snapshot_date}
        if vendor_spider_name == "tms":
            main_state["tms"]["tms_run"] = eilat.tms_run_id(listings)
            if partial:
                refreshed = {listing_key(row) for row in partial}
                listings = [listing for listing in listings if listing_key(listing) not in refreshed]

        for listing in listings:
            listing["last_seen"] = snapshot_date
            listing["seen_day"] = seen_day
            listing["stale"] = is_stale

            if not listing.get("vendor_id"):
                listing["vendor_id"] = (
                    "1pc" if vendor_spider_name == "onepc" else vendor_spider_name
                )

        level = "warn" if is_stale else "ok"
        print(
            f"[{level}] {vendor_spider_name}: {len(listings)} listings from {snapshot_date}"
            + (" (stale)" if is_stale else "")
        )

        all_listings.extend(listings)

    enriched = [enrich_listing(listing) for listing in all_listings]
    enriched = dedupe_enriched_listings(enriched)
    # Eilat prices ride on the regular listing of the same key; only an item
    # the vendor sells in Eilat alone becomes a listing of its own.
    eilat_only, eilat_states = _attach_eilat(enriched, main_state, today)
    enriched.extend(enrich_listing(row) for row in eilat_only)
    enriched = _merge_detail_specs(enriched)

    # Stable output ordering.
    enriched.sort(key=lambda e: (e.get("vendor_id", ""), e.get("listing_key", "")))

    # The last build's listing -> pid map, so a split keeps the bare pid on
    # the part that held it (pid stability, review 2 2026-11-12).
    previous_assignments: dict[str, str] = {}
    previous_catalog = None
    try:
        with open(OUTPUT_PATH, encoding="utf-8") as previous_file:
            previous_catalog = json.load(previous_file)
            for row in previous_catalog.get("listings") or []:
                if row.get("listing_key") and row.get("product_id"):
                    previous_assignments[str(row["listing_key"])] = str(row["product_id"])
    except (OSError, ValueError):
        previous_assignments = {}
        previous_catalog = None
    match_result = match_listings(enriched, manual_path=MANUAL_PATH,
                                  previous_assignments=previous_assignments)

    assignments = match_result["assignments"]
    product_sizes = match_result["product_sizes"]

    for e in enriched:
        e["product_id"] = assignments.get(e["listing_key"])

    # Matching's internal aliases omit model-key renames between builds.
    # Resolve previous listing holders now, not only in main() after specs:
    # an old-pid override/extraction must reach its renamed product on the
    # first build. The same resolver still refuses ambiguous split holders.
    alias_catalog = {"products": match_result["products"], "listings": enriched,
                     "pid_aliases": match_result.get("pid_aliases") or {}}
    _carry_pid_aliases(alias_catalog, previous_catalog)
    match_result["pid_aliases"] = alias_catalog["pid_aliases"]
    previous_catalog = None

    # Specs: merge every offer's typed facts with the Tier-0 reference data,
    # manual overrides and cross-field validation, then re-derive the legacy
    # `attributes` view from the merged sheet (scraper/specs/). Products end
    # up with `specs` (fixed key set, nulls included) + `spec_sources`.
    # Pid-keyed stores read THIS run's renames too (audit K follow-up).
    try:
        from scraper.extract import store as extract_store
    except ImportError:  # script-path run
        from extract import store as extract_store  # type: ignore[no-redef]
    extract_store.set_run_aliases(match_result.get("pid_aliases"))
    spec_report = build_product_specs(match_result["products"], enriched, overrides=overrides,
                                      capture=override_audit.capture if override_audit is not None else None)
    original_identity = match_result.get("identity_cases") or []
    alias_map = dict(match_result.get("pid_aliases") or {})
    if override_audit is not None and override_audit.withhold:
        override_audit.prepare_group(
            match_result["products"], spec_report,
            lambda products: _finalize_products(products, enriched),
            lambda products: _collect_identity_cases(products, enriched, original_identity, alias_map),
        )
    _finalize_products(match_result["products"], enriched)

    exclude_multi_keys = {
        listing_key_value
        for listing_key_value, pid in assignments.items()
        if product_sizes.get(pid, 0) > 1
    }

    review_queue = suggest_fuzzy_matches(
        enriched,
        manual_path=MANUAL_PATH,
        threshold=88,
        exclude_multi_keys=exclude_multi_keys,
        assignments=assignments,
    )
    # Public duplicate-vendor QA cases ride along in the same queue file
    # (local review tool) and are also emitted as data/site/qa.json for the
    # public #/qa page (see site_data.write_site_data). Naming-conflict
    # cases (tier-4c flags) ride along the same way, as do the identity
    # decisions from the identity tier (plan §3.5).
    try:
        review_queue = list(review_queue) + find_duplicate_vendor_cases(
            match_result["products"]
        ) + find_naming_conflict_cases(match_result["products"])
    except Exception:
        pass

    identity_cases = _collect_identity_cases(match_result["products"], enriched, original_identity, alias_map)
    review_queue = list(review_queue) + identity_cases

    catalog = {
        "generated_at": today.isoformat(),
        "listings": enriched,
        "products": match_result["products"],
        # §3.6: old pid -> surviving pid. Kept in the catalog (and in
        # data/site/meta.json, see site_data) so saved builds, bookmarks and
        # the price-history series keep resolving after a rework.
        "pid_aliases": dict(match_result.get("pid_aliases") or {}),
        # §3.5: identity decisions for the public QA page (site_data caps
        # each kind); also mirrored into the local review_queue.
        "identity_cases": identity_cases,
        "review_queue_count": len(review_queue),
        "skipped_vendors": skipped_vendors,
        # Per-vendor Eilat data state (scraper/eilat.py), shipped in meta.json.
        "eilat": eilat.site_meta(eilat_states),
    }

    catalog["source_listing_keys"] = sorted(source_listing_keys)
    source_revision = os.environ.get("MIFRAT_CATALOG_SOURCE_REV")
    if source_revision:
        catalog["source_revision"] = source_revision
    from scraper.site_data import _load_qa_dismissed, follow_aliases
    from scraper.specs.resolution import reopen_uncertain
    dismissed = follow_aliases(_load_qa_dismissed(), catalog.get("pid_aliases"))
    settled = qa_reporting.settled_identity(identity_cases, catalog, qa_reporting.read_decisions())
    reopen_uncertain(spec_report, [case for case in identity_cases if id(case) not in settled], dismissed)
    return catalog, review_queue, spec_report


def _finalize_products(products: list[dict], listings: list[dict]) -> None:
    _recompute_canonical_names(products, listings)
    _disambiguate_duplicate_names(products)
    _fill_empty_brands(products)
    _sync_partner_manufacturer(products, listings)
    _unify_spelling_variants(products)


def _collect_identity_cases(products: list[dict], enriched: list[dict], original: list[dict],
                            aliases: dict) -> list[dict]:
    # Identity cases are emitted while pids are still moving (reconciliation
    # and the code-merge tier absorb pids), so a case can name one the
    # catalog no longer ships: point it at the survivor, and keep it only
    # when that survivor exists.
    product_pids = {str(p.get("product_id"))
                    for p in products}
    identity_cases = _remap_identity_cases(
        original,
        aliases,
        product_pids,
    )
    # The shipped grouping is the final word on which products share one
    # identity; this is the pass `scripts/check_identity_merge.py` (I2)
    # replays, and it runs after the spec merge so both read the same
    # offer attributes.
    identity_cases += flag_identity_collisions(
        products, identity_cases)
    # One vendor's decorated twin (`-PC`, clearance) in another product.
    identity_cases += find_cross_product_twin_cases(products)
    # Titles of one product stating two colours / lighting / GPU chips (A2).
    identity_cases += flag_title_axis_conflicts(products, identity_cases)
    from scraper.identity_review import candidates as identity_review_candidates
    identity_cases += identity_review_candidates(enriched, MANUAL_PATH)
    return identity_cases


def _carry_pid_aliases(catalog: dict, previous: dict | None) -> None:
    """Turn the previous build's product ids into today's ids (§3.6).

    The run's own alias map only knows the pids it retired *today* (an `mpn:`
    product absorbed by a `model:` one, a label-corrected leftover). The site
    also has to resolve ids from earlier builds — saved build rows are
    insert-only and a bookmark can be months old — so each previous product
    is followed through its listings to the pid that now holds them. A pid
    that split into several products has no single successor and is left
    out (the bookmark falls back to the category page); chains from older
    builds are carried forward and fully resolved, and a pid that is still
    in use is never aliased.
    """
    aliases = dict(catalog.get("pid_aliases") or {})
    if previous:
        new_of = {e.get("listing_key"): e.get("product_id")
                  for e in catalog.get("listings") or []}
        moves: dict[str, set[str]] = {}
        for enriched in previous.get("listings") or []:
            old_pid = enriched.get("product_id")
            new_pid = new_of.get(enriched.get("listing_key"))
            if old_pid and new_pid:
                moves.setdefault(str(old_pid), set()).add(str(new_pid))
        for old_pid, targets in moves.items():
            if len(targets) == 1:
                # The previous listings themselves are ground truth for their
                # successor; a stale intermediate run alias must not cross
                # black/white (or Box/Tray) successors.
                aliases[old_pid] = next(iter(targets))
        live = {str(p.get("product_id")) for p in catalog.get("products") or []}
        for old_pid, target in (previous.get("pid_aliases") or {}).items():
            # A pid that ships again is no longer retired: its old alias
            # would loop back through the pid it replaced (2026-11-12).
            if str(old_pid) not in live:
                aliases.setdefault(str(old_pid), str(target))

    current = {str(p.get("product_id")) for p in catalog.get("products") or []}
    resolved: dict[str, str] = {}
    for old_pid in aliases:
        target = aliases[old_pid]
        seen = {old_pid}
        while target in aliases and target not in seen:
            seen.add(target)
            target = aliases[target]
        # The last hop can be a pid that was itself retired later in the run
        # (an `_absorb` target that a later tier merged away), so a chain is
        # only a redirect when it lands on a product this catalog ships.
        if target != old_pid and target in current:
            resolved[old_pid] = target
    catalog["pid_aliases"] = {
        old_pid: target for old_pid, target in resolved.items()
        if old_pid not in current
    }
    # A reviewed decision outlives a product that vanished for a while: when
    # its listings are back under another id, the decision follows them.
    catalog["pid_aliases"].update(decision_memory.reattach(
        decision_memory.load(previous), catalog.get("products") or [], catalog["pid_aliases"]))


def main():
    # The coverage summary prints vendor labels, which are Hebrew on local
    # (non-UTF-8) consoles — and a UnicodeEncodeError there would abort the
    # build right before the outputs are written. Degrade to replacement
    # characters instead; CI (utf-8) is unaffected.
    try:
        if isinstance(sys.stdout, io.TextIOWrapper):
            sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    today = datetime.now(timezone.utc)

    from scraper.specs.override_audit import OverrideAudit
    from scraper.site_data import _load_qa_dismissed, follow_aliases
    input_hashes = qa_reporting.input_hashes()
    override_audit = OverrideAudit()
    catalog, review_queue, spec_report = build_catalog(today, override_audit=override_audit)

    # Resolve earlier builds' product ids before anything is written: the
    # previous catalog is still on disk at this point (§3.6).
    previous = None
    if OUTPUT_PATH.exists():
        try:
            with open(OUTPUT_PATH, encoding="utf-8") as previous_file:
                previous = json.load(previous_file)
        except (OSError, json.JSONDecodeError):
            previous = None
    _carry_pid_aliases(catalog, previous)

    catalog["source_revision"] = qa_reporting.source_revision()
    decisions = qa_reporting.read_decisions()
    dismissed = follow_aliases(_load_qa_dismissed(), catalog["pid_aliases"])
    memory = catalog["decision_memory"] = decision_memory.load(previous)
    qa_result = collect_qa(catalog, spec_report, decisions=decisions)
    catalog["decision_memory"] = decision_memory.update(memory, catalog, qa_result["cases"],
                                                        dismissed=_load_qa_dismissed())
    override_effects = override_audit.compare(catalog, qa_result, spec_report, dismissed,
                                              decisions, _finalize_override_candidate)
    from scraper.qa_metrics import add_metrics
    trend_baseline = qa_reporting.published_trend_baseline(previous, catalog["source_revision"])
    add_metrics(qa_result, catalog, trend_baseline, spec_report, override_effects=override_effects)
    catalog["qa_summary"] = qa_result["summary"]

    DATA_DIR.mkdir(exist_ok=True)
    MANUAL_PATH.parent.mkdir(parents=True, exist_ok=True)

    with open(OUTPUT_PATH, "w", encoding="utf-8") as f:
        json.dump(catalog, f, ensure_ascii=False, indent=2)

    with open(REVIEW_PATH, "w", encoding="utf-8") as f:
        json.dump(review_queue, f, ensure_ascii=False, indent=2)

    # Visible evidence queue for scraper/specs/labels.py: every vendor detail
    # label that mapped to no schema field, grouped by category with a count
    # and sample product ids. Read by `python -m scraper.specs.report_gaps`.
    with open(DATA_DIR / "spec_gaps.json", "w", encoding="utf-8") as f:
        gaps = (spec_report or {}).get("label_gaps") or []
        json.dump(
            {
                "generated_at": today.isoformat(),
                "gaps": [
                    {
                        "category": gap.get("category"),
                        "label": gap.get("label"),
                        "count": gap.get("count"),
                        "products": (gap.get("products") or [])[:3],
                    }
                    for gap in gaps
                ],
            },
            f,
            ensure_ascii=False,
            indent=2,
        )

    # Count-check: zero listings across every vendor means the whole
    # pipeline is broken, so fail loudly rather than commit an empty catalog.
    if not catalog["listings"]:
        print("[error] zero listings across all vendors — failing the job", file=sys.stderr)
        sys.exit(1)

    print(
        f"[ok] wrote {len(catalog['listings'])} listings, "
        f"{len(catalog['products'])} products, "
        f"{len(review_queue)} review candidates "
        f"to {OUTPUT_PATH}"
    )

    # Sharded, client-optimized data for the static site (data/site/*.json)
    # — see scraper/site_data.py for why this is separate from catalog.json.
    site_meta = write_site_data(catalog, SITE_DIR, spec_report=spec_report, qa_result=qa_result)
    print(
        f"[ok] wrote site data: {len(site_meta['categories'])} category files "
        f"to {SITE_DIR}"
    )

    # Per-category price history for the product pages' charts
    # (data/site/history/*.json) — see scraper/build_price_history.py.
    build_price_history(catalog)
    qa_reporting.write_artifact(catalog, spec_report, qa_result, input_hashes, _write_json_atomic,
                                override_effects=override_effects, catalog_path=OUTPUT_PATH)


def _finalize_override_candidate(product: dict, listings: list[dict]) -> None:
    _recompute_canonical_names([product], listings, quiet=True)
    _sync_partner_manufacturer([product], listings, quiet=True)



if __name__ == "__main__":
    main()
