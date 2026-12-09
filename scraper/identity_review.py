"""Generate review-only grouping cases from own-listing evidence."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from itertools import combinations
from pathlib import Path

from scraper import identity
from scraper.matching import load_manual
from scraper.mfr import store as manufacturer_store
from scraper.specs.witness import listing_title_packaging

REVIEW_PATH = Path(__file__).resolve().parents[1] / "data/matching/identity_review.json"


_CONDITION = re.compile(r"\b(?:refurbished|renewed|used|open[ -]box)\b|מחודש|יד שנייה", re.I)
_GLASS_SIDE = re.compile(r"\b(?:tempered glass|glass side panel)\b|זכוכית מחוסמת", re.I)
_SOLID_SIDE = re.compile(r"\b(?:metal|solid|mesh)(?: side)? panel\b|דופן מתכת", re.I)


def _physical_axes(category: str | None, listing: dict) -> dict:
    axes = identity.variant_values(category, listing)
    title = str(listing.get("title_raw") or "")
    condition = _CONDITION.search(title)
    if condition:
        axes["condition"] = condition[0].casefold()
    if category == "case":
        glass, solid = bool(_GLASS_SIDE.search(title)), bool(_SOLID_SIDE.search(title))
        if glass != solid:
            axes["side_panel"] = "glass" if glass else "solid"
    if category == "cpu":
        axes["packaging"] = listing_title_packaging(title)
    return axes


def _case(review_id: str, category: str, members: list[dict], relation: str, reason: str,
          curated: dict, blocked: set, *, critical: bool = False) -> dict:
    pids = sorted({listing["product_id"] for listing in members})
    keys = [listing["listing_key"] for listing in members]
    return {
        "kind": "identity_review", "review_id": review_id, "relation": relation,
        "product_id": pids[0], "product_ids": pids, "category": category,
        "reason": reason, "critical": critical,
        "offers": [
            {"listing_key": key, "vendor_sku": row.get("vendor_sku"),
             "title": row.get("title_raw"), "price": row.get("price_ils"),
             "listed_mpn": row.get("mpn"), "printed_model_code": row.get("model_code"),
             "axes": _physical_axes(category, row),
             "curated_product": curated.get(key)}
            for key, row in zip(keys, members)
        ],
        "blocked_pairs": [list(pair) for pair in combinations(keys, 2)
                          if frozenset(pair) in blocked],
    }


def candidates(listings: list[dict], manual_path: Path | None,
               watched: list[dict] | None = None) -> list[dict]:
    """Surface current pairs without changing their assignments or ledgers."""
    if watched is None and REVIEW_PATH.is_file():
        watched = json.loads(REVIEW_PATH.read_text(encoding="utf-8"))["reviews"]
    curated, _, blocked = load_manual(manual_path)
    by_key = {row["listing_key"]: row for row in listings
              if row.get("listing_key") and row.get("product_id")}
    review = []
    watched_keys = set()
    for watch in watched or []:
        evidence_rows = watch["listings"]
        if not evidence_rows or any(evidence["key"] not in by_key for evidence in evidence_rows):
            continue
        members = [by_key[evidence["key"]] for evidence in evidence_rows]
        category = watch["category"]
        if any(row.get("category_normalized") != category
               or evidence["title_has"].casefold() not in str(row.get("title_raw") or "").casefold()
               or (evidence.get("mpn") and identity.part_number_key(row.get("mpn")) !=
                   identity.part_number_key(evidence["mpn"]))
               for row, evidence in zip(members, evidence_rows)):
            continue
        mixed = watch["relation"] == "mixed_group"
        if mixed != (len({row["product_id"] for row in members}) == 1):
            continue
        watched_keys.update(row["listing_key"] for row in members)
        review.append(_case(watch["id"], category, members, watch["relation"], watch["reason"],
                            curated, blocked, critical=watch.get("critical", False)))

    shared = identity.shared_part_numbers(by_key.values())
    makers = manufacturer_store._index()
    by_number = defaultdict(list)
    for row in by_key.values():
        if row.get("alias_of") or row.get("bundle_only") or row.get("listing_key") in watched_keys:
            continue
        category = row.get("category_normalized")
        brand = identity.listing_brand_family(category, row)
        if not category or not brand:
            continue
        raw = row.get("mpn")
        number = identity.part_number_key(raw)
        digits = str(raw or "").strip()
        barcode = digits if digits.isascii() and digits.isdecimal() and len(digits) in (12, 13, 14) else ""
        printed = str(row.get("brand") or "").lower()
        if barcode and barcode.isdecimal():
            # A barcode only qualifies when it also appears on a manufacturer sheet.
            entry = makers.get((printed, "k:" + barcode))
            number = barcode if entry and entry.get("category") == category else ""
        elif identity.part_number_class(raw, row, shared.get(category, ())) != "manufacturer":
            number = ""
        if number:
            by_number[category, brand, number].append(row)
    for (category, brand, number), members in sorted(by_number.items()):
        for left, right in combinations(sorted(members, key=lambda r: r["listing_key"]), 2):
            if left["product_id"] == right["product_id"] or left["vendor_id"] == right["vendor_id"]:
                continue
            if identity.variant_conflict(category, left, right) or identity.title_axis_differs(category, left, right):
                continue
            left_axes, right_axes = _physical_axes(category, left), _physical_axes(category, right)
            if any(left_axes.get(axis) and right_axes.get(axis)
                   and left_axes[axis] != right_axes[axis]
                   for axis in left_axes.keys() & right_axes.keys()):
                continue
            if left_axes.get("condition") != right_axes.get("condition"):
                continue
            if category == "cpu" and not (
                    left.get("model_code") and left.get("model_code") == right.get("model_code")
                    and listing_title_packaging(left.get("title_raw") or "")
                    == listing_title_packaging(right.get("title_raw") or "") in {"boxed", "tray"}):
                continue
            ids = sorted((left["product_id"], right["product_id"]))
            review_id = f"{category}:{brand}:{number}:{ids[0]}:{ids[1]}"
            review.append(_case(review_id, category, [left, right], "possible_duplicate",
                                f"Separate products carry the same scoped identifier {number}.",
                                curated, blocked))
    distinct = {case["review_id"]: case for case in review}
    return [distinct[key] for key in sorted(distinct)]
