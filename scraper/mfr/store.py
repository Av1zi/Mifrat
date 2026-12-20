"""
mfr/store.py - reads data/mfr/<brand>.json for the spec merge (Tier 0.5).

A fetcher writes one entry per manufacturer page:

    {"url": ..., "fetched": "2026-10-17", "category": "case",
     "keys": ["CO9050111WW", "0761345800501"],      # normalised MPN / UPC
     "names": ["p10flux"],                           # brand-stripped names
     "specs": {"max_gpu_length_mm": 405, ...}}       # schema fields, typed

A product matches an entry when one of its normalised part numbers equals a key
or its brand-stripped name equals a recorded name. Matching is exact on purpose:
a wrong manufacturer row would outrank the retailer's correct one.
"""

from __future__ import annotations

import json
import hashlib
import re
from functools import lru_cache
from pathlib import Path

from ..specs import schema
from ..specs.merge import TIER_MANUFACTURER, Fact
from .common import base_mpn, norm_mpn, norm_upc, strict_name

DATA_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "mfr"
SOURCE = "manufacturer"
SCOPES_PATH = DATA_DIR.parent / "matching/manufacturer_variant_scopes.json"


def alt_key(value) -> str:
    """Order-insensitive MPN key: letters and digits kept as two runs.

    Pages keyed by URL slug spell the part as the marketing name reads
    ("csk-dc-750w") while the retailer MPN puts the wattage in the middle
    ("CSK750DC-W"); both become "CSKDCW#750". Looser than `norm_mpn`, so the
    index drops an alt key two pages share and the join only uses it after
    the exact keys missed. Empty unless the value mixes 2+ letters and digits.
    """
    text = norm_mpn(value)
    letters = re.sub(r"[^A-Z]", "", text)
    digits = re.sub(r"\D", "", text)
    if len(letters) < 2 or not digits or len(text) < 5:
        return ""
    return f"{letters}#{digits}"


@lru_cache(maxsize=1)
def _index() -> dict:
    """{(brand_lower, key): entry} over every data/mfr/*.json."""
    return load_index(DATA_DIR)


@lru_cache(maxsize=None)
def load_index(data_dir: Path) -> dict:
    """{(brand_lower, key): entry} over every <data_dir>/*.json at the current
    schema version (shared by data/mfr and data/icecat)."""
    index: dict = {}
    ambiguous: set = set()

    def put(slot: tuple, entry: dict) -> None:
        if slot in index and _entry_key(index[slot]) != _entry_key(entry):
            # First rollout: strict ambiguity refusal for fan sheets only.
            # Other categories keep their existing selection behaviour until
            # duplicate-cache/source rules pass a dedicated catalog diff.
            fan_sheet = entry.get("category") == "case_fan" or index[slot].get("category") == "case_fan"
            if fan_sheet or (not str(slot[1]).startswith("n:")
                             and index[slot].get("url") != entry.get("url")):
                ambiguous.add(slot)
        index[slot] = entry

    for path in sorted(Path(data_dir).glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if data.get("schema_version") != schema.SCHEMA_VERSION:
            continue                      # stale vs the schema: ignore, refetch
        brand = str(data.get("brand") or path.stem).lower()
        for entry in (data.get("entries") or {}).values():
            for key in entry.get("keys", []):
                slot = (brand, "k:" + key)
                # An identifier two different pages both claim (a multipack page
                # that repeats the single fan's barcode) joins nothing.
                put(slot, entry)
            for alt in {alt_key(key) for key in entry.get("keys", [])} - {""}:
                slot = (brand, "a:" + alt)
                put(slot, entry)
            for name in entry.get("names", []):
                put((brand, "n:" + name), entry)
    for slot in ambiguous:
        index.pop(slot, None)
    return index


def _entry_key(entry: dict) -> str:
    """Two variants on one URL are still different sheets; never last-wins."""
    return json.dumps({"url": entry.get("url"), "category": entry.get("category"),
                       "keys": sorted(entry.get("keys") or []), "specs": entry.get("specs")},
                      sort_keys=True, ensure_ascii=False)


@lru_cache(maxsize=1)
def _variant_scopes() -> dict:
    """Reviewed field scopes are separate from refreshable source caches."""
    try:
        data = json.loads(SCOPES_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if data.get("version") != 1:
        raise ValueError("unsupported manufacturer variant scope version")
    return data["entries"]


def facts_for(category: str | None, brand: str | None, part_numbers,
              name: str | None) -> dict[str, list[Fact]]:
    """Tier-0.5 facts for one product ({} when no manufacturer page matched)."""
    return facts_from(_index(), category, brand, part_numbers, name,
                      tier=TIER_MANUFACTURER, source=SOURCE,
                      refuse_alt=_shared_alt_keys(), scopes=_variant_scopes())


@lru_cache(maxsize=1)
def _shared_alt_keys() -> frozenset:
    """Alt keys that more than one page claims for a different part number.

    `alt_key` drops the letter/digit interleaving, so two distinct ASUS part
    numbers collapse: `90MB1I40-M0EAY0` (ROG STRIX Z890-F) and
    `90MB14I0-M0EAY0` (PRIME B550M-A) both become `MBIMEAY#9014000`. Because
    the alt key is only consulted after the exact keys miss, the Z890 board
    borrowed the B550M-A sheet (2026-12-04 QA audit: 40 bogus differences and
    a dropped `memory_type`). An alt key that two pages claim for different
    parts is not identity evidence; the exact keys still resolve each part.
    """
    claims: dict = {}
    for directory in (DATA_DIR, DATA_DIR.parent / "icecat"):
        for path in sorted(Path(directory).glob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if data.get("schema_version") != schema.SCHEMA_VERSION:
                continue
            for entry in (data.get("entries") or {}).values():
                url = str(entry.get("url") or "")
                for key in entry.get("keys") or []:
                    alt = alt_key(key)
                    if not alt:
                        continue
                    claim = claims.setdefault(alt, (set(), set()))
                    claim[0].add(norm_mpn(key))
                    claim[1].add(url)
    return frozenset(alt for alt, (mpns, urls) in claims.items()
                     if len(mpns) > 1 and len(urls) > 1)


def facts_from(index: dict, category: str | None, brand: str | None, part_numbers,
               name: str | None, *, tier: float, source: str,
               confidence: float = 0.9,
               refuse_alt: frozenset = frozenset(),
               scopes: dict | None = None) -> dict[str, list[Fact]]:
    """Facts from one entry index (data/mfr or data/icecat) for one product."""
    if not brand:
        return {}
    if not index:
        return {}
    brand_key = str(brand).lower()
    matches: dict[str, tuple[dict, str, str]] = {}
    last_match: tuple[dict, str, str] | None = None

    def collect(key: str, method: str) -> None:
        nonlocal last_match
        entry = index.get((brand_key, key))
        if entry is not None:
            last_match = (entry, method, key[2:])
            entry_id = _entry_key(entry)
            previous = matches.get(entry_id)
            if previous is None or (method == "exact_key" and previous[1] != "exact_key"):
                matches[entry_id] = (entry, method, key[2:])

    for value in part_numbers or []:
        for key, method in ((norm_mpn(value), "exact_key"),
                            (base_mpn(value), "base_key"),
                            (norm_upc(value), "barcode")):
            if key:
                collect("k:" + key, "barcode" if key.isdigit() else method)
    if not matches:
        for value in part_numbers or []:
            # ASUS board codes encode the model in the digit/letter order.
            # 90MB15J0 (B550-A) and 90MB1J50 (B850) collide even when only
            # one sheet exists, so a shared-index collision check cannot help.
            if category == "motherboard" and brand_key == "asus" and norm_mpn(value).startswith("90MB"):
                continue
            alt = alt_key(value)
            if alt and alt not in refuse_alt:
                collect("a:" + alt, "alt_key")
    if not matches and name:
        collect("n:" + strict_name(name, brand_key), "name")
    if not matches or (category == "case_fan" and len(matches) != 1):
        return {}
    if len(matches) == 1:
        entry, method, matched_key = next(iter(matches.values()))
    else:
        # Annotation-only outside the fan family; no automatic authority.
        assert last_match is not None
        entry, _, matched_key = last_match
        method = "ambiguous_legacy"
    if entry.get("category") != category:
        return {}
    scope = (scopes or {}).get(entry.get("url"))
    if scope and (len(matches) != 1 or method != "exact_key"
                  or matched_key not in scope["keys"]):
        return {}
    reviewed = _entry_key(entry)
    if scope:
        reviewed += json.dumps(scope, ensure_ascii=False, sort_keys=True)
    fingerprint = hashlib.sha256(reviewed.encode("utf-8")).hexdigest()
    fields = schema.field_map(category)
    facts: dict[str, list[Fact]] = {}
    for field, value in (entry.get("specs") or {}).items():
        shared = scope["shared_fields"].get(field) if scope else None
        if scope and (not shared or shared.get("value") != value):
            continue
        if field in fields and value is not None:
            facts.setdefault(field, []).append(Fact(
                value=value, tier=tier,
                source=f"{source}:{brand_key}", confidence=confidence,
                evidence={"match_method": method, "matched_key": matched_key,
                          "source_url": entry.get("url"), "fingerprint": fingerprint,
                          "sku_keys": sorted(entry.get("keys") or []),
                          "meaning": field, "unit": (shared or {}).get("unit", fields[field].unit),
                          "origin": f"{source}:{entry.get('url')}",
                          "complete": True,
                          **({"label": shared["label"], "raw": shared["raw"],
                              "scope": "shared_variants", "variants": scope["keys"]}
                             if scope and shared else {})}))
    return facts
