"""
specs/resolvers/vendor_struct.py — Tier 1: structured vendor payloads.

Sources handled here:
- `vendor_meta` scalar fields (TMS/Ivory builder payloads);
- `detail_specs` rows from the detail-enrichment spiders (Ivory/1PC/Plonter
  spec tables) — keys go through schema.field_for_key(), which owns the
  vendor spelling aliases, so the old 70-entry key table is gone;
- Ivory's opaque builder `cuts` ids, decoded from the committed ground-truth
  table data/ivory_cut_labels.json (never inferred at runtime);
- the post-match bridge: `specs.ingest_computed_attributes()` promotes keys
  matching.py computes from the listing (brand, model, mpn, accessory_type)
  into Tier-1 facts so they are part of the spec sheet instead of a parallel
  blob. This is the ONLY place matching feeds the spec system.

Guards kept from the old code (they prevented real, visible bugs):
- Hebrew / mojibake keys or values are dropped (validate.py enforces this a
  second time) — Plonter's poisoned nav tables and Ivory promo paragraphs;
- Ivory promo/marketing labels ("לחץ/י לרכישה...") are never a spec;
- opaque parent ids / category ids are never exposed as specs.
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path

from .. import canon, labels, measurements, ports, schema
from .. import text as text_module
from ..merge import TIER_VENDOR, Fact, add_fact, same_value
from ..values import (InvalidValue, coerce, first_number, m2_slot_count, memory_kit_dimensions,
                      parse_range, to_int)

SOURCE_DETAIL = "vendor:detail"
SOURCE_META = "vendor:meta"
SOURCE_CUTS = "ivory:cut-label"
SOURCE_COMPUTED = "matching:computed"

# The scoped reader is ready for isolated replay. Enable after reviewing the
# unresolved positional rows and checking picker coverage against both runs.
GPU_DIMENSIONS_MODE = "off"

# Detail rows nobody filters on / that merely echo the title.
DETAIL_KEY_BLACKLIST = frozenset({
    "name", "sku", "segment", "scalability", "remote_management",
    "remote_manageability", "not_available", "warranty", "upc",
})

_HEBREW_RE = re.compile(r"[\u0590-\u05FF]")
_MOJIBAKE_RE = re.compile(r"[\ufffd\u05f3]")
_PROMO_RE = re.compile(r"\u05dc\u05d7\u05e5/\u05d9|\u05dc\u05e8\u05db\u05d9\u05e9\u05d4|"
                       r"\u05de\u05d5\u05de\u05dc\u05e5|\u05dc\u05e7\u05e8\u05e8")
_CLOCK_RANGE_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*ghz\s*-\s*(\d+(?:\.\d+)?)\s*ghz?", re.I)

_ROOT = Path(__file__).resolve().parent.parent.parent.parent
CUT_LABELS_PATH = _ROOT / "data" / "ivory_cut_labels.json"

_LABELS_CACHE: dict | None = None


def is_junk_text(value) -> bool:
    """Hebrew prose, mojibake or Ivory promo copy — never a spec value."""
    if not isinstance(value, str):
        return False
    if _HEBREW_RE.search(value) or _MOJIBAKE_RE.search(value):
        return True
    return bool(_PROMO_RE.search(value))


def is_promo_label(value) -> bool:
    """Ivory occasionally uses a whole marketing paragraph as a filter label."""
    if not isinstance(value, str):
        return False
    stripped = value.strip()
    return len(stripped) > 40 or bool(_PROMO_RE.search(stripped))


#: (category, field, vendor value) -> count of vendor values an enum refused
#: this run (audit 2026-11-10 M). `build_product_specs` resets it and puts it
#: in the report, so a new real value fails a gate instead of vanishing.
SCHEMA_MISSES: dict[tuple[str, str, str], int] = {}


def _emit(facts: dict, category: str, name: str, value, source: str,
          confidence: float = 0.9, *, evidence: dict | None = None) -> None:
    field = schema.field_map(category).get(name)
    if field is None or value is None:
        return
    if name == "ecc" and text_module.ON_DIE_ECC_RE.search(str(value)):
        return
    try:
        typed = coerce(field, value, category)
    except InvalidValue as error:
        if field.type == "enum" and "not in enum" in str(error):
            key = (str(category), name, str(value).strip()[:60])
            SCHEMA_MISSES[key] = SCHEMA_MISSES.get(key, 0) + 1
        return
    if name == "front_usb" and category == "case" and source == SOURCE_DETAIL and isinstance(typed, list):
        # Some vendor I/O summaries append the separate lighting controller.
        typed = [port for port in typed if port.casefold() != "rgb controller"]
        if not typed:
            return
    if name == "storage_interface" and category == "motherboard" and source == SOURCE_DETAIL and isinstance(typed, list):
        # Validate the original claim when no internal interface survives, so
        # a wrongly marked I/O row is still visible as rejected evidence.
        typed = ports.internal_storage_ports(typed)
    add_fact(facts, name, Fact(value=typed, tier=TIER_VENDOR, source=source,
                               confidence=confidence, evidence=evidence))


def _emit_by_key(facts: dict, category: str, key: str, value, source: str,
                 confidence: float = 0.9, gaps=None, original_label=None) -> None:
    """Emit one vendor (key, value) row through the schema alias map.

    A key that resolves to no field is recorded in `gaps` (coverage evidence)
    instead of vanishing silently.
    """
    if key is None or value is None:
        return
    normalized = schema.normalize_key(key)
    if not normalized or normalized in DETAIL_KEY_BLACKLIST:
        return
    # Hebrew unit words / color words / "ללא" are cleaned here; a value that is
    # still Hebrew prose afterwards is dropped (never half-read).
    raw_value = value
    value = labels.clean_detail_value(value)
    if value is None:
        return
    field = schema.field_for_key(category, key)
    if is_junk_text(str(value)) and (field is None or field.name != "m2_slots"):
        return
    if field is None:
        _record_gap(gaps, key)
        return
    if category == "psu" and field.name == "type":
        revision = re.fullmatch(r"ATX\s*(\d+\.\d+)", str(value), re.I)
        if revision:
            _emit(facts, category, "atx_version", f"ATX {revision[1]}", source, confidence)
            return
    if category == "memory" and field.name == "total_gb":
        if _read_memory_family(facts, category, value, source):
            return
        try:
            kit = memory_kit_dimensions(value)
        except InvalidValue:
            return
        if kit is not None:
            # Capacity-labelled rows also carry whole kits (Ivory "נפח:
            # 2x16GB"). A scalar first-number read would call that 2GB.
            _emit_memory_kit(facts, category, value, source)
            return
    if field.type == "list_str" and isinstance(value, str) and "|" in value:
        # "DDR5 ECC REG | DDR5 ECC REG 3DS" / "USB Type-C | USB 3.2": a list
        # field keeps every token, a scalar field keeps the whole string and
        # lets canon pick the meaningful part.
        value = [part.strip() for part in value.split("|") if part.strip()]
    if field.name == "thread_count":
        groups = measurements.thread_groups(str(raw_value))
        if groups is not None:
            if groups:
                _emit(facts, category, field.name, sum(groups.values()), source, confidence,
                      evidence={"label": str(original_label or key), "raw": raw_value,
                                "metric": "total_threads", "components": groups})
            return
    if category == "memory" and field.name in {"speed_mhz", "voltage_v"}:
        label = str(original_label or key)
        profiles = measurements.memory_profiles(field.name, label, str(raw_value))
        if profiles is not None:
            components, rated = profiles
            if rated is not None:
                _emit(facts, category, field.name, rated, source, confidence,
                      evidence={"label": label, "raw": raw_value, "metric": "tested_profile",
                                "components": components})
            return
    if category == "cpu" and field.name in {"base_clock_ghz", "boost_clock_ghz"}:
        label = str(original_label or key)
        hybrid = measurements.hybrid_clocks(f"{label}: {raw_value}")
        if hybrid is not None:
            _emit_hybrid_clocks(facts, category, hybrid, raw_value, source, label, only=field.name)
            return
    if field.name == "m2_slots":
        count = m2_slot_count(value)
        _emit(facts, category, field.name, value if count is None else count,
              source, confidence, evidence={"label": str(original_label or key), "raw": raw_value})
        return
    if field.name in {"height_mm", "max_cooler_height_mm", "max_gpu_length_mm",
                      "external_power", "efficiency", "lighting", "led"}:
        unit = "mm" if field.name.endswith("_mm") else field.unit
        _emit(facts, category, field.name, value, source, confidence,
              evidence={"label": str(original_label or key), "raw": raw_value, "unit": unit})
        return
    if category == "motherboard" and field.name == "onboard_video" and source == SOURCE_DETAIL:
        label = labels.normalize_label(original_label or key)
        if label == "חיבור גרפי":
            _emit(facts, category, field.name, value, source, 0.7,
                  evidence={"label": label, "raw": raw_value, "metric": "video_port_presence"})
            return
        if label in {"כרטיס מסך", "גרפיקה משולבת"} and not ports.video_outputs(str(value)):
            _emit(facts, category, field.name, value, source, 0.65,
                  evidence={"label": label, "raw": raw_value, "metric": "graphics_device"})
            return
    if field.name.endswith("_w"):
        value = _range_max(value)
    _emit(facts, category, field.name, value, source, confidence)


def _record_gap(gaps, raw_key) -> None:
    """Count one vendor label that mapped to no schema field.

    Unmapped labels are coverage evidence, not errors: the frequency table
    (`spec_report.json` -> `label_gaps`) is how the vocabulary in
    `specs/labels.py` grows from real pages instead of guesses.
    """
    if gaps is None:
        return
    key = str(raw_key or "").strip()
    if key:
        gaps[key] = gaps.get(key, 0) + 1


# A vendor power figure printed as a range ("450-500W") is stored as the
# upper bound: peaks are what a cooler or a PSU has to survive.
_W_RANGE_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(?:-|–|—|to)\s*(\d+(?:[.,]\d+)?)",
                         re.IGNORECASE)

# "Base 2.7GHz | Max. 4.1GHz", "600MHz - 1200MHz"
_NAMED_BASE_RE = re.compile(r"(?i)base[^0-9]{0,12}(\d+(?:[.,]\d+)?)\s*g?hz")
_NAMED_BOOST_RE = re.compile(
    r"(?i)(?:max|boost|turbo)[^0-9]{0,12}(\d+(?:[.,]\d+)?)\s*g?hz")
_ANY_GHZ_RE = re.compile(r"(?i)(\d+(?:[.,]\d+)?)\s*g?hz")
_TIER_RE = re.compile(r"(?i)\bL\s?([123])\b")
# One tier of a combined CPU cache cell: "L2 16MB", "L3 - 128MB",
# "L1 Cache 512KB", "Total L3 96MB". The tier token is mandatory — a bare
# number is read by the fallback in _emit_cache_tier, never tiered here.
_CACHE_SEGMENT_RE = re.compile(
    r"(?i)\bL\s?([123])\b\s*(?:Cache\s*)?[-:]?\s*(\d+(?:[.,]\d+)?)\s*(KB|MB|GB)?\b"
)
# Intel's name for its shared L3 bucket ('6 MB SmartCache',
# '36MB ... Intel Smart Cache'). Only consulted when no L3 segment
# printed, so 'SmartCache 36MB | L2 32MB' still fills both tiers.
_SMART_CACHE_RE = re.compile(r"(?i)smart\s*cache")
_LENGTH_RE = re.compile(r"(?i)\bL\s*=\s*(\d+(?:[.,]\d+)?)")

# SATA port counts as vendor cells print them: '4x SATA 6Gb/s ports' (TMS /
# Gigabyte) and '4 חיבורי SATA' (Ivory's Hebrew spelling, 116 rows on disk).
# The count always LEADS the word 'SATA' — 'SATA 6Gb/s' has the number after
# it and a junk-drawer cell prints 'PCIe 4.0 x4 / SATA mode', so neither is
# guessed. Both patterns are searched in order of specificity.
_SATA_PORTS_RE = re.compile(r"(?<![\d.])(\d{1,2})\s*[x×]\s*SATA", re.I)
_SATA_PORTS_HE_RE = re.compile(r"(?<![\d.])(\d{1,2})\s*(?:x\s*)?(?:חיבורי|יציאות)\s*SATA")
# (display label, regex the vendor spelling must match, field). The regex
# form lets "DisplayPort"/"Display Port"/"Mini DisplayPort" all resolve to
# the one port type (see _emit_gpu_outputs).
_GPU_OUTPUTS = (("DisplayPort", r"display\s?port", "dp_outputs"),
                ("HDMI", r"hdmi", "hdmi_outputs"))


def _sata_port_count(text) -> int | None:
    """'4x SATA 6Gb/s ports' / '4 חיבורי SATA' -> 4, else None."""
    for pattern in (_SATA_PORTS_RE, _SATA_PORTS_HE_RE):
        match = pattern.search(str(text or ""))
        if match:
            return int(match.group(1))
    return None


def _range_max(value):
    """"450-500W" -> 500.0, everything else unchanged."""
    if not isinstance(value, str):
        return value
    match = _W_RANGE_RE.search(value)
    if not match:
        return value
    try:
        return max(float(match.group(1).replace(",", ".")),
                   float(match.group(2).replace(",", ".")))
    except ValueError:
        return value


def _emit_hybrid_clocks(facts: dict, category: str, clocks: dict, raw, source: str,
                        label: str, *, only: str | None = None) -> None:
    for field, choices in (("base_clock_ghz", ("overall_base", "performance_core_base")),
                           ("boost_clock_ghz", ("overall_turbo", "performance_core_turbo"))):
        if only is not None and only != field:
            continue
        metric = next((role for role in choices if role in clocks), None)
        if metric is not None:
            _emit(facts, category, field, clocks[metric], source, 0.85,
                  evidence={"label": label, "raw": raw, "metric": metric, "unit": "GHz",
                            "components": clocks})


def _emit_clock_range(facts: dict, category: str, value, source: str) -> None:
    """'Base 2.7GHz | Max. 4.1GHz' / '3.6GHz - 4GHz' -> base + boost."""
    text = str(value or "")
    hybrid = measurements.hybrid_clocks(text)
    if hybrid is not None:
        _emit_hybrid_clocks(facts, category, hybrid, value, source, "clock range")
        return
    base = _NAMED_BASE_RE.search(text)
    boost = _NAMED_BOOST_RE.search(text)
    if base:
        _emit(facts, category, "base_clock_ghz",
              float(base.group(1).replace(",", ".")), source, 0.85)
    if boost:
        _emit(facts, category, "boost_clock_ghz",
              float(boost.group(1).replace(",", ".")), source, 0.85)
    if base or boost:
        return
    dashed = _CLOCK_RANGE_RE.search(text)
    numbers = ([dashed.group(1), dashed.group(2)] if dashed
               else _ANY_GHZ_RE.findall(text))
    if not numbers:
        return
    if len(numbers) == 1:
        _emit(facts, category, "base_clock_ghz",
              float(numbers[0].replace(",", ".")), source, 0.8)
        return
    # No keywords to anchor on (Ivory's '5.7GHz ~ 4.3GHz' prints MAX
    # first): base is definitionally the smaller figure, boost the
    # larger, whatever order the vendor printed them in. Reading them
    # positionally shipped swapped clocks (9950X3D showed base 5.7).
    ordered = sorted(float(n.replace(",", ".")) for n in numbers[:2])
    _emit(facts, category, "base_clock_ghz", ordered[0], source, 0.8)
    _emit(facts, category, "boost_clock_ghz", ordered[1], source, 0.8)


def _cache_mb(number_text, unit_text):
    """'16' + 'MB' -> 16.0; KB/GB units are converted, unitless stays MB."""
    try:
        size = float(str(number_text).replace(",", "."))
    except (TypeError, ValueError):
        return None
    unit = str(unit_text or "MB").upper()
    if unit == "KB":
        size /= 1024
    elif unit == "GB":
        size *= 1024
    return round(size, 3)


# ECC / registered hide inside memory_type strings. POS before NEG is
# wrong here — "Non-ECC" contains "ECC", so negatives are tested first
# and an explicit positive anywhere beats a negative (a server kit never
# un-prints its ECC because one generic row exists).
_ECC_POS_RE = re.compile(r"\bECC\b|ECC\s*REG|R-DIMM|RDIMM|LRDIMM|LR-DIMM", re.I)
_ECC_NEG_RE = re.compile(r"Non[-\s]?ECC|ללא\s*ECC|\bNO\s*ECC\b", re.I)
_REG_POS_RE = re.compile(r"\bREG\b|RDIMM|LRDIMM|LR-DIMM|R-DIMM\b|Registered", re.I)
_REG_NEG_RE = re.compile(r"Unbuffered|UDIMM|Non[-\s]?ECC|Unregistered|Not[-\s]?Registered|Non[-\s]?Registered", re.I)


def _emit_memory_ecc(facts: dict, category: str, value, source: str) -> None:
    """ECC/registered hide inside memory value strings ("DDR5 ECC REG",
    "Non-ECC Unbuffered") — no vendor prints them as standalone rows.

    Runs on the RAW row value (not the merged memory_type fact, which
    coercion already trimmed to the generation): one row, one vote, so a
    generic "DDR5" row never cancels an explicit one. Genuine vendor
    self-contradictions surface as merge conflicts, as they should.
    """
    text = text_module.ON_DIE_ECC_RE.sub(" ", str(value or ""))
    if _ECC_NEG_RE.search(text):
        _emit(facts, category, "ecc", False, source, 0.8)
    elif _ECC_POS_RE.search(text):
        _emit(facts, category, "ecc", True, source, 0.8)
    if _REG_NEG_RE.search(text):
        _emit(facts, category, "registered", False, source, 0.8)
    elif _REG_POS_RE.search(text):
        _emit(facts, category, "registered", True, source, 0.8)


def _emit_cache_tier(facts: dict, category: str, value, source: str) -> None:
    """'L1 1280KB | L2 16MB | L3 128MB' -> l2_cache_mb + l3_cache_mb.

    Every tier segment is read independently. The old code read only the
    FIRST tier token in the cell, so a combined cell either lost all three
    tiers ('L1 ...' fell through to cache_mb, which cpu has no field for)
    or kept only L2 (Ivory's 'L2 - 16MB L3 - 128MB' never reached L3).
    L1 segments are skipped, not misfiled — the schema has no L1 field.

    A bare number with no tier ('36MB') stays on the old fallback path:
    vendors mix L3-only and L2+L3-total figures there (144MB total vs
    128MB L3 on the same X3D class), so tiering it would invent facts.
    """
    text = str(value or "")
    l3_done = False
    for match in _CACHE_SEGMENT_RE.finditer(text):
        if match.group(1) not in ("2", "3"):
            continue
        size = _cache_mb(match.group(2), match.group(3))
        if size is None:
            continue
        _emit(facts, category,
              "l2_cache_mb" if match.group(1) == "2" else "l3_cache_mb",
              size, source, 0.85)
        if match.group(1) == "3":
            l3_done = True
    if l3_done:
        return
    if _SMART_CACHE_RE.search(text):
        number = re.search(r"(\d+(?:[.,]\d+)?)\s*(KB|MB|GB)?\b", text)
        if number:
            size = _cache_mb(number.group(1), number.group(2))
            if size is not None:
                _emit(facts, category, "l3_cache_mb", size, source, 0.85)
                return
    # No tier printed: only a category that HAS a plain cache_mb field (a
    # storage buffer) can take this without guessing which CPU cache it is.
    number = first_number(_TIER_RE.sub(" ", text))
    if number is None:
        return
    _emit(facts, category, "cache_mb", number, source, 0.8)


def _emit_psu_conn_string(facts: dict, category: str, value, source: str) -> None:
    """'350W with Power Connector 3x8-pin' -> external_power ['3x8-pin'].

    Only connector mentions are read; the wattage is a PSU recommendation
    for the buyer's power supply, never the card's draw. Spacing variants
    ("3 x 8-pin") render into the canonical "NxM-pin" shape the direct
    rows already ship; 12VHPWR/12V-2x6 render as "1x16-pin" (same).
    """
    text = str(value or "")
    conns: list[str] = []
    for match in re.finditer(r"(?<![\d.])(\d+)\s*x\s*(\d+)\s*-?pin", text, re.I):
        rendered = f"{int(match.group(1))}x{int(match.group(2))}-pin"
        if rendered not in conns:
            conns.append(rendered)
    if re.search(r"12VHPWR|12V-2x6", text, re.I) and "1x16-pin" not in conns:
        conns.append("1x16-pin")
    if conns:
        _emit(facts, category, "external_power", conns, source, 0.75)
    # The wattage IS the PSU recommendation, which has its own column since
    # the Oct 2026 completeness pass (recommended_psu_w).
    watts = re.search(r"(\d{3,4})\s*W\b", text, re.I)
    if watts:
        _emit(facts, category, "recommended_psu_w", int(watts.group(1)), source, 0.7)


def _read_memory_family(facts: dict, category: str, value, source: str) -> bool:
    """A type in a capacity-labelled cell does not turn DDR5 into 5 GB."""
    text = str(value or "").strip()
    match = re.fullmatch(r"(DDR[345])(?:[ ,]+(\d+)\s*GB)?", text, re.I)
    if not match:
        return False
    _emit(facts, category, "memory_type", match[1], source, 0.8)
    if match[2]:
        _emit(facts, category, "total_gb", int(match[2]), source, 0.8)
    return True


def _emit_memory_kit(facts: dict, category: str, value, source: str) -> None:
    """'2x16GB' -> module_count 2 + module_size_gb 16 + total_gb 32."""
    if _read_memory_family(facts, category, value, source):
        return
    try:
        kit = memory_kit_dimensions(value)
    except InvalidValue:
        return
    if kit is None:
        _emit(facts, category, "total_gb", value, source, 0.8)
        return
    count, module = kit
    _emit(facts, category, "module_count", count, source, 0.85)
    _emit(facts, category, "module_size_gb", module, source, 0.85)
    _emit(facts, category, "total_gb", count * module, source, 0.85)


def _emit_rpm_range(facts: dict, category: str, value, source: str) -> None:
    """'600-1500 RPM' -> the fan speed fields; '_emit' skips what the
    category does not have (cooler vs case fan spell them differently).

    A degenerate span ('2200 RPM', which parse_range reports as
    (2200, 2200)) is a lone maximum, not a min==max part — filing it as
    min shipped inverted pairs once a second source supplied the real
    max (be quiet! BL070: min 2200 over reference max 1500). Same lone-
    as-max convention as _emit_fan_rpm_cell below.

    A tolerance ('900RPM ~ 1800RPM(±10%)', '2000RPM ±10%') is no endpoint:
    read as one it shipped min 10 and the low end as the max (audit
    2026-11-12 RC-001, 27 products).
    """
    if isinstance(value, str):
        value = _RPM_TOLERANCE_RE.sub(" ", value)
    span = parse_range(value)
    if not span:
        return
    low, high = span
    if low == high:
        for name in ("fan_rpm_max", "rpm_max"):
            _emit(facts, category, name, high, source, 0.75)
        return
    for name in ("fan_rpm_min", "rpm_min"):
        _emit(facts, category, name, low, source, 0.85)
    for name in ("fan_rpm_max", "rpm_max"):
        _emit(facts, category, name, high, source, 0.85)


_GPU_AXIS_MM_RE = re.compile(
    r"(?<![\d.A-WYZa-wyz])(?:(?P<axis>[WHD])\s*[=:]\s*)?(?P<mm>\d{2,3}(?:[.,]\d+)?)\s*(?:mm|מ\"מ|ממ)?"
    r"(?=\s*(?:$|[,x×*|/]|[WHD]\s*[=:]))", re.I)


_LONGEST_CARD_MM = 380


def _gpu_length_mm(text: str) -> float | None:
    """A card's length from its dimensions cell.

    An explicit L wins. TMS and 1PC also print cards on the shelf's W/H/D
    axes ("W=132 H=50 D=288mm") or as a bare vector ("120x52x297mm"), and
    taking the first number published the 132 mm WIDTH as the length on 45
    cards (Dec 2026), which let a 288 mm card pass a 200 mm case. A graphics
    card is longest along its length, so with several axes the largest is
    the length; a slot count ("W=2-slot") is not a dimension.
    """
    if match := _LENGTH_RE.search(text):
        return float(match.group(1).replace(",", "."))
    if re.search(r"\b(?:cm|inch(?:es)?|in)\b|ס\"מ|[\"″]\s*(?:x|×|$)", text, re.I):
        return first_number(text)
    found = list(_GPU_AXIS_MM_RE.finditer(text))
    named = [match["axis"].upper() for match in found if match["axis"]]
    if len(named) != len(set(named)):
        # "D=292 H=117 D=413mm": one axis printed twice, so the largest may be
        # the box. The first figure is the one the shop leads with.
        return first_number(text)
    axes = [float(match["mm"].replace(",", ".")) for match in found]
    if len(axes) > 1:
        # "290x124x490mm" is a 49.0 mm thick card with a lost point: nothing
        # on sale is longer than the 360 mm flagships.
        return max((mm for mm in axes if mm <= _LONGEST_CARD_MM), default=None)
    return None if re.search(r"(?<!\w)[WHD]\s*[=:]", text, re.I) else first_number(text)


def _emit_gpu_dimensions(facts: dict, category: str, value, source: str) -> None:
    number = _gpu_length_mm(str(value or ""))
    if number is not None:
        # Whole millimetres, rounded up: "262.1" used to be dropped as not an
        # integer, and a card must never look shorter than it is.
        _emit(facts, category, "length_mm", math.ceil(number), source, 0.8)


def _emit_scoped_gpu_length(facts: dict, label, raw, *, scalar: bool, gaps) -> None:
    axes = measurements.gpu_dimension_axes(str(raw or ""), length_label=str(label) if scalar else None)
    before = len(facts.get("length_mm", []))
    for axis in axes:
        if (axis["axis"] != "length" or axis["object"] not in {"card", "board"}
                or axis["configuration"] is not None or axis["mm"] is None):
            continue
        # The picker compares an integer to case clearance. Round fractional
        # millimetres up to avoid accepting a card beyond the available space.
        _emit(facts, "gpu", "length_mm", math.ceil(axis["mm"]), SOURCE_DETAIL,
              0.9 if scalar else 0.8,
              evidence={"label": str(label), "raw": raw, "unit": "mm",
                        "object": axis["object"], "configuration": axis["configuration"],
                        "metric": "card_length",
                        "measurement": axis, "axes": axes})
    if raw and len(facts.get("length_mm", [])) == before:
        _record_gap(gaps, f"{label} [GPU length axis or unit unverified]")


def _emit_gpu_outputs(facts: dict, category: str, value, source: str) -> None:
    """'DisplayPort | HDMI' -> dp_outputs / hdmi_outputs (VGA and DVI have no field).

    Counts are read only when the vendor prints them ('1x HDMI 2.1b 3x
    DisplayPort 2.1b' is three DisplayPorts). A bare kind list ('HDMI |
    DisplayPort', 1PC / TMS) names the port types, not one of each: read as
    counts it disagreed with the board partners' own sheets on 52 of 56 cards
    (Open Icecat comparison, Oct 2026), so it yields nothing. In a cell that
    does count ('3X Display Port, HDMI') an uncounted kind is the single one.
    """
    text = str(value or "")
    counted_cell = bool(re.search(r"\d{1,2}\s*[x×]", text, re.I))
    tokens = [part.strip() for part in re.split(r"[|,;]", text) if part.strip()]
    for display, needle, field in _GPU_OUTPUTS:
        # `needle` is a regex now: YahavPC spells the same port "Display
        # Port" and prefixes it ("4X Mini Display Port"), which a literal
        # "displayport" substring match never saw (Oct 2026).
        counts: dict[str, int] = {}
        port = r"(?:(mini|micro)\s+)?" + needle
        for match in re.finditer(r"(?<![\d.])(\d{1,2})\s*[x×]?\s*" + port, text, re.I):
            label = f"{match[2].title()} {display}" if match[2] else display
            counts[label] = counts.get(label, 0) + int(match[1])
        if not counts and counted_cell:
            for token in tokens:
                if match := re.search(port, token, re.I):
                    label = f"{match[1].title()} {display}" if match[1] else display
                    counts[label] = counts.get(label, 0) + 1
        if counts and sum(counts.values()):
            _emit(facts, category, field, counts, source, 0.7)


def _emit_raid(facts: dict, category: str, value, source: str) -> None:
    """'0,1,10' -> True, 'No' -> False. Levels mean the board supports it."""
    text = str(value or "").strip()
    if not text:
        return
    low = text.lower()
    if re.search(r"\d", text) or "yes" in low:
        _emit(facts, category, "raid_support", True, source, 0.8)
    elif low in ("no", "none", "n/a", "not supported"):
        _emit(facts, category, "raid_support", False, source, 0.8)


_LAN_RE = re.compile(r"\bLAN\s*([\d.]+)\s*Gb/s", re.I)
_WIFI_RE = re.compile(r"\bWi-?Fi\s*([67])\s?(E)?\b", re.I)
_WIFI_6_OR_6E = re.compile(r"\bWi-?Fi\s*6\s*/\s*6E\b", re.I)
_BT_RE = re.compile(r"\bBluetooth(?:®)?\s*(?:v(?:ersion)?\s*)?(\d(?:\.\d)?)\b", re.I)
_BT_SHORT_RE = re.compile(r"\bBT\s?(\d\.\d)\b", re.I)


def _emit_connectivity(facts: dict, category: str, value, source: str) -> None:
    """Split a combined networking cell into its radios.

    TMS prints one cell per board: 'Bluetooth 5.4 | Wi-Fi 7 (802.11be) |
    LAN 5 Gb/s'. Emitting that string into `ethernet` whole is a mis-mapping
    the validator then rejects (935 facts/run in Sep 2026); each radio gets
    its own field instead. Bluetooth has no schema field (a board's Bluetooth
    version is not a compatibility fact) so it is noted only.
    """
    text = str(value or "").strip()
    if not text:
        return
    lan = _LAN_RE.search(text)
    wifi = _WIFI_RE.search(text)
    if lan:
        # Keep the vendor's own "LAN 5 Gb/s" token: other paths (title parse,
        # raw cells) ship the same shape, so the field stays uniform.
        _emit(facts, category, "ethernet", lan.group(0), source, 0.85)
    if wifi:
        wireless = ("Yes" if _WIFI_6_OR_6E.search(text)
                    else f"Wi-Fi {wifi[1]}{(wifi[2] or '').upper()}")
        _emit(facts, category, "wireless", wireless, source, 0.85)
    bluetooth = _BT_RE.search(text)
    if bluetooth:
        _emit(facts, category, "bluetooth", f"Bluetooth {bluetooth.group(1)}",
              source, 0.85)
    if not lan and not wifi and not bluetooth:
        # Nothing recognized: keep the raw row so it is not silently lost.
        _emit(facts, category, "ethernet", text, source, 0.6)


def _emit_bluetooth_note(state: dict, value) -> None:
    """Record the Bluetooth version from a split connectivity row (evidence)."""
    match = _BT_RE.search(str(value or ""))
    if match:
        state["bluetooth"] = match.group(1)


# --------------------------------------------------------------------------
# Oct 2026 coverage pass — cells the exact vocabulary could not reach
#
# Every emitter here fills fields that ALREADY exist in the schema; none of
# them invents a fact. The vendor prints the value inside a prose cell or in
# a unit the field does not carry ("12 ס\"מ" for a mm field), which is a
# parsing/shape problem, not a new spec. Unparseable cells emit nothing and
# stay visible in the coverage report.
# --------------------------------------------------------------------------

_HE_NUMBERS = {
    "אחד": 1, "אחת": 1, "שני": 2, "שניים": 2, "שתי": 2, "שתיים": 2,
    "שלושה": 3, "שלוש": 3, "ארבעה": 4, "ארבע": 4, "חמישה": 5, "חמש": 5,
    "שישה": 6, "שש": 6, "שבעה": 7, "שבע": 7, "שמונה": 8, "תשעה": 9,
    "עשרה": 10, "עשר": 10,
}
_CM_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(?:ס\"מ|סמ|cm)", re.I)
_MM_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(?:מ\"מ|ממ|mm)", re.I)
_RPM_RANGE_RE = re.compile(r"(\d{2,5})\s*(?:rpm)?\s*(?:~|-|–|—|to)\s*(\d{2,5})", re.I)
_RPM_TOLERANCE_RE = re.compile(r"[±+]\s*\d{1,3}\s*%|\b\d{1,3}\s*%\b")
_FAN_WORD_RE = re.compile(r"(?<![\d.])(\d{1,2})\s*[x×]?\s*מאוורר|מאווררים?\s*(\d{1,2})|(?<![\d.])(\d{1,2})\s*[-\s]?pack\b", re.I)


def _number_to_mm(number, unit: str | None = None) -> int | None:
    """A measuring cell in cm/mm -> int mm (the schema's unit)."""
    try:
        value = float(str(number).replace(",", "."))
    except (TypeError, ValueError):
        return None
    if unit and unit.lower() in ("ס\"מ", "סמ", "cm"):
        value *= 10
    if not (1 <= value <= 2000):
        return None
    return int(round(value))


def _mm_from_text(text, lo: int = 40, hi: int = 300) -> int | None:
    """'12 ס"מ' -> 120, '160 מ"מ' -> 160, '120mm' -> 120; bare '120' -> 120.

    The default window fits fans; length fields (GPU / cooler clearance,
    up to ~600mm) pass their own window. A bare number outside the window
    is not a measurement in this field — never a guess.
    """
    raw = str(text or "")
    match = _MM_RE.search(raw)
    if match:
        size = _number_to_mm(match.group(1), "mm")
        return size if size is not None and lo <= size <= hi else None
    match = _CM_RE.search(raw)
    if match:
        size = _number_to_mm(match.group(1), "cm")
        return size if size is not None and lo <= size <= hi else None
    number = first_number(raw)
    if number is not None and lo <= number <= hi:
        return int(round(number))
    return None


def _fan_count_from_text(text) -> int | None:
    """'2 מאווררי 16 ס"מ' -> 2, 'מאוורר אחד' -> 1, '3-Pack' -> 3."""
    raw = str(text or "")
    match = _FAN_WORD_RE.search(raw)
    if match:
        number = next((g for g in match.groups() if g), None)
        if number:
            return int(number)
    # "3x 140mm" is three fans (the mount convention is count x size); the
    # leading digit must be small or a dimension like "120x120" would read
    # as 120 fans. No trailing word boundary: the size may glue straight
    # onto its unit ("140mm").
    match = re.search(r"\b([1-9])\s*[x×]\s*\d{2,3}(?!\d)", raw)
    if match:
        return int(match.group(1))
    for word in re.split(r"[\s,;:.()]+", raw):
        if word in _HE_NUMBERS:
            return _HE_NUMBERS[word]
    return None


def _emit_sockets_cell(facts: dict, category: str, value, source: str,
                       state: dict) -> None:
    """Accumulate cooler socket rows; the union is emitted after the loop.

    Ivory splits Intel and AMD compatibility into two rows; merging them at
    emit time is the product's real socket list, while a plain mapping would
    let the merge keep one row and drop the other.
    """
    sockets = canon.canon_socket_list(value)
    if not sockets:
        return
    current = state.setdefault("sockets", [])
    for socket in sockets:
        if socket and socket not in current:
            current.append(socket)


def _emit_fan_size(facts: dict, category: str, value, source: str,
                   state: dict | None = None) -> None:
    """'12 ס\"מ' / '120' / 'שני מאווררי 14 ס\"מ' -> fan_size_mm (+count)."""
    size = _mm_from_text(value)
    if size is not None:
        _emit(facts, category, "fan_size_mm", size, source, 0.85)
        _emit(facts, category, "size_mm", size, source, 0.85)
        if state is not None:
            state["aio_fan_size"] = size
    count = _fan_count_from_text(value)
    if count is not None:
        _emit(facts, category, "fan_count", count, source, 0.8)


def _emit_aio_radiator_count(facts: dict, category: str, value, source: str,
                             state: dict) -> None:
    """'3' radiators of 120mm -> fan_count, plus the size arithmetic later."""
    number = first_number(value)
    if number is None:
        return
    count = int(number)
    if not 1 <= count <= 4:
        return
    state["aio_radiator_count"] = count
    _emit(facts, category, "fan_count", count, source, 0.8)


def _emit_cooling_medium(facts: dict, category: str, value, source: str) -> None:
    """'קירור מים' / 'קירור אוויר' -> water_cooled."""
    text = str(value or "")
    if re.search(r"מים|נוזל|liquid|water", text, re.I):
        _emit(facts, category, "water_cooled", True, source, 0.85)
    elif re.search(r"אוויר|\bair\b", text, re.I):
        _emit(facts, category, "water_cooled", False, source, 0.85)


def _emit_fan_rpm_cell(facts: dict, category: str, value, source: str) -> None:
    """'400RPM ~ 1850RPM ±10%' / 'עד 1500RPM' -> the fan speed fields.

    Tolerances are stripped FIRST: reading '1500 ± 10%' as a range would
    ship min=10, which the schema happily accepts and no human would.
    """
    text = _RPM_TOLERANCE_RE.sub(" ", str(value or ""))
    span = _RPM_RANGE_RE.search(text)
    if span:
        low, high = float(span.group(1)), float(span.group(2))
        if low <= high:
            for name in ("fan_rpm_min", "rpm_min"):
                _emit(facts, category, name, low, source, 0.8)
            for name in ("fan_rpm_max", "rpm_max"):
                _emit(facts, category, name, high, source, 0.8)
            return
    number = first_number(text)
    if number is not None and 100 <= number <= 20000:
        for name in ("fan_rpm_max", "rpm_max"):
            _emit(facts, category, name, number, source, 0.75)


def _dims_from_text(text) -> dict[str, int]:
    """Height/width/depth from Hebrew or 'W=220 H=486 D=467mm' cells."""
    raw = str(text or "")
    out: dict[str, int] = {}
    words = (("גובה", "H"), ("height", "H"), ("רוחב", "W"), ("width", "W"),
             ("עומק", "D"), ("depth", "D"), ("אורך", "D"), ("length", "D"))
    for word, axis in words:
        match = re.search(re.escape(word) + r"\s*[:=]?\s*(\d+(?:[.,]\d+)?)\s*(ס\"מ|cm|מ\"מ|mm)?",
                          raw, re.I)
        if match and axis not in out:
            mm = _number_to_mm(match.group(1), match.group(2))
            if mm:
                out[axis] = mm
    for match in re.finditer(r"\b([WHD])\s*=\s*(\d+(?:[.,]\d+)?)\s*(mm|cm)?", raw):
        axis = match.group(1)
        mm = _number_to_mm(match.group(2), match.group(3) or "mm")
        if mm and axis not in out:
            out[axis] = mm
    return out


def _emit_dims_cell(facts: dict, category: str, value, source: str) -> None:
    """Case cells -> 'W=.. H=.. D=..mm'; cooler cells -> height_mm."""
    dims = _dims_from_text(value)
    if not dims:
        return
    if category == "case":
        parts = [f"{axis}={dims[axis]}" for axis in ("W", "H", "D") if axis in dims]
        if parts:
            _emit(facts, category, "dimensions_mm", " ".join(parts) + "mm", source, 0.8)
        return
    if "H" in dims:
        _emit(facts, category, "height_mm", dims["H"], source, 0.8,
              evidence={"label": "dimensions (height)", "raw": value, "unit": "mm"})


def _emit_length_mm(facts: dict, category: str, field: str, value, source: str) -> None:
    """'31 ס"מ' / '160 מ"מ' / '400' -> int mm in the named field."""
    size = _mm_from_text(value, lo=50, hi=800)
    if size is not None:
        _emit(facts, category, field, size, source, 0.85,
              evidence={"label": field, "raw": value, "unit": "mm"})


def _emit_fan_mount_cell(facts: dict, category: str, field: str, value, source: str) -> None:
    """'2 מאווררי 12 ס\"מ ARGB' -> '2 x 120 mm'; 'ללא' -> 'None'."""
    text = str(value or "").strip()
    if not text:
        return
    if (re.search(r"\b(?:pre[ -]?installed|included|supplied)\b|מותקנ(?:ים|ות)|כלול(?:ים|ות)", text, re.I)
            and not re.search(r"\b(?:support(?:s|ed)?|mounts?)\b|ניתן להוסיף|תמיכה", text, re.I)):
        return
    count = _fan_count_from_text(text)
    size = _mm_from_text(text)
    if re.search(r"ללא|אין|not supported|no fans?", text, re.I):
        # "ללא - ניתן להוסיף 2 מאווררי 12 ס\"מ" still names the mount
        # capacity, so it is read as 2 x 120 mm; a flat "none, cannot add"
        # is recorded as None rather than dropped.
        if count is None or size is None:
            _emit(facts, category, field, "None", source, 0.75)
            return
    if count is None and size is None:
        return
    if count and size:
        rendered = f"{count} x {size} mm"
    elif size:
        rendered = f"{size} mm"
    else:
        rendered = f"{count} fans"
    if re.search(r"ARGB|RGB", text, re.I) and "RGB" not in rendered:
        rendered += " ARGB" if "argb" in text.lower() else " RGB"
    _emit(facts, category, field, rendered, source, 0.75)


def _emit_radiator_support(facts: dict, category: str, value, source: str) -> None:
    """'עליון: 120 / 240 מ\"מ' -> {'120 mm': 1, '240 mm': 1} (sizes only)."""
    text = str(value or "")
    if re.fullmatch(r"\s*(?:ללא|אין|לא נתמך|none|אינו תומך קירור נוזלי)\s*\.?\s*", text, re.I):
        # The page says no radiator fits. That is a fact the builder can warn
        # on, unlike an empty field.
        _emit(facts, category, "radiator_support", {"None": 1}, source, 0.7)
        return
    if re.search(r"לא נתמך|none", text, re.I):
        return
    sizes = []
    for match in re.finditer(r"(\d{2,3})\s*(?:מ\"מ|mm)?", text):
        size = int(match.group(1))
        if 90 <= size <= 480 and size not in sizes:
            sizes.append(size)
    if sizes:
        _emit(facts, category, "radiator_support",
              {f"{size} mm": 1 for size in sorted(sizes)}, source, 0.7)


def _emit_drive_bays(facts: dict, category: str, value, source: str) -> None:
    """'• כונן אחד HDD (3.5\") • כונן אחד SSD (2.5\")' -> 35/25 counts."""
    text = str(value or "")
    for pattern, field in ((r"3\.5", "drive_bays_35"), (r"2\.5", "drive_bays_25")):
        total = 0
        found = False
        for match in re.finditer(r"(?<![\d.])(\d{1,2})\s*(?:[x×]\s*)?[^0-9\n]{0,16}?" + pattern, text, re.I):
            total += int(match.group(1))
            found = True
        if not found:
            mentions = len(re.findall(pattern, text))
            if mentions:
                total = mentions
                found = True
        if found and 0 <= total <= 20:
            _emit(facts, category, field, total, source, 0.75)


_FRONT_USB_PORT = re.compile(
    r"(?:(?<![\w.])(?P<count>[1-9]\d?)\s*(?:[x×]|חיבור(?:ים|י)?|כניסות)\s*)?"
    r"\bUSB(?=\b|4\b)\s*"
    r"(?:(?P<gbps>\d{1,3})\s*Gbps\b|(?P<version>[1-4](?:\.\d)?)(?![\w.]))?"
    r"(?:\s*\(?\s*Gen\s*(?P<gen>\d(?:x\d)?)\b\s*\)?)?"
    r"(?:\s*(?:\(\s*)?(?:-?\s*Type\s*[- ]\s*|-)\s*(?P<kind>[AC])\b\s*\)?)?",
    re.I,
)
_FRONT_COMBO_AUDIO = re.compile(r"מיקרופון\s*/\s*אוזניות\s+מאוחד|\bAudio\s+in/out\b", re.I)


def _emit_front_io(facts: dict, category: str, value, source: str) -> None:
    """Case front-panel cell -> front_usb list of port tokens."""
    text = str(value or "")
    ports: list[str] = []
    for match in _FRONT_USB_PORT.finditer(text):
        count, gbps, version, generation, kind = match.groups()
        label = f"{count} x USB" if count else "USB"
        if gbps:
            label += f" {gbps}Gbps"
        elif version:
            label += f" {version}"
        if generation:
            label += f" Gen {generation.lower()}"
        if kind:
            label += f" (Type-{kind.upper()})"
        if label not in ports:
            ports.append(label)
    audio_text, combo = _FRONT_COMBO_AUDIO.subn("", text)
    if combo:
        ports.append("Earphone/Mic")
    for pattern, label in ((r"מיקרופון|microphone", "Microphone"),
                           (r"אוזניות|headphone", "Headphone"),
                           (r"קורא כרטיסים|card reader", "Card Reader"),
                           (r"כפתור|power button", "Power Button")):
        if re.search(pattern, audio_text, re.I) and label not in ports:
            ports.append(label)
    if ports:
        _emit(facts, category, "front_usb", ports, source, 0.75)


def _emit_side_window(facts: dict, category: str, value, source: str) -> None:
    """'כולל' -> side_panel 'Windowed' (material unknown, presence is the fact)."""
    text = str(value or "")
    if re.search(r"כולל|כן|\byes\b|included", text, re.I) and not re.search(r"ללא|\bno\b", text, re.I):
        _emit(facts, category, "side_panel", "Windowed", source, 0.7)


def _emit_psu_included_cell(facts: dict, category: str, value, source: str) -> None:
    """'PS2 (ATX) / Mini Redundant (לא כלול)' -> psu_included string."""
    text = str(value or "").strip()
    if not text:
        return
    # A bare "ללא" is the vendor's shorthand for "none": YahavPC's case slot
    # ("וואט / WATT / אמפר") prints it for the many cases sold without a unit
    # (Oct 2026). Anchored to the whole cell on purpose — "ללא" inside a
    # longer phrase ("ללא הגבלה") must not read as "no PSU".
    if re.fullmatch(r"ללא", text):
        _emit(facts, category, "psu_included", "Not included", source, 0.8)
        return
    if re.search(r"לא כלול|לא נכלל|אינו כלול|not included", text, re.I):
        _emit(facts, category, "psu_included", "Not included", source, 0.8)
        return
    if re.search(r"כלול|מובנה|included|redundant|\d{3,4}\s?W", text, re.I):
        _emit(facts, category, "psu_included", "Included", source, 0.7)


def _emit_mb_form_factors(facts: dict, category: str, value, source: str) -> None:
    """'Mini ITX Micro ATX' -> ['Mini ITX', 'Micro ATX'] (concatenated)."""
    text = str(value or "")
    found: list[str] = []
    # One alternation, longest form first: "Micro ATX" must be consumed as a
    # whole so the trailing "ATX" is not counted as a second form factor.
    pattern = re.compile(r"E-?ATX|Micro-?\s?ATX|Mini-?\s?ITX|Mini-?\s?DTX|"
                         r"\bmATX\b|\bATX\b|\bITX\b", re.I)
    for match in pattern.finditer(text):
        # Keep the vendor/registry spelling ("Micro ATX"): the filter
        # values already in the catalog are printed this way, and a
        # canonical rewrite would fork the same board into two options.
        form = re.sub(r"\s+", " ", match.group(0)).strip()
        if form and form.upper() not in {f.upper() for f in found}:
            found.append(form)
    if found:
        _emit(facts, category, "mb_form_factors", found, source, 0.75)


def _emit_gpu_vram(facts: dict, category: str, value, source: str) -> None:
    """'12GB GDDR7' -> memory_gb + memory_type.

    The size is read ONLY with an explicit GB unit: 1PC grouped rows share
    this token across labels, and a bus-width cell ("512-bit") must not
    become 512 GB of VRAM. A type-only cell ("GDDR7") fills just the type.
    """
    text = str(value or "")
    match = re.search(r"(\d+(?:[.,]\d+)?)\s*GB\b", text, re.I)
    if match:
        try:
            number = float(match.group(1).replace(",", "."))
        except ValueError:
            number = None
        if number is not None:
            _emit(facts, category, "memory_gb", number, source, 0.85)
    type_match = re.search(r"\b(GDDR\d+X?|HBM\d?|LPDDR\d+X?)\b", text, re.I)
    if type_match:
        _emit(facts, category, "memory_type", type_match.group(1).upper(), source, 0.8)


def _emit_expansion_slots(facts: dict, category: str, value, source: str) -> None:
    """'8 חריצי הרחבה אופקיים…' -> expansion_slots 8 (leading count).

    The plain field mapping dies in prose cleaning (Hebrew text returns
    None), so the counted variant takes this token. Only a LEADING number
    counts — anything else stays null.
    """
    match = re.match(r"\s*(\d{1,2})\b", str(value or ""))
    if match and 1 <= int(match.group(1)) <= 20:
        _emit(facts, category, "expansion_slots", int(match.group(1)),
              source, 0.8)


def _emit_memory_speeds(facts: dict, category: str, value, source: str) -> None:
    """Support-list speeds -> memory_speeds ["4800", "8200"].

    Reads 4-digit MHz/MT/s figures plus bare 4-digit numbers — but ONLY
    inside explicitly speeds-labeled cells (the token is only mapped on
    such labels). A bare number elsewhere (model codes, voltages, years)
    never reaches this function.
    """
    speeds: list[str] = []
    for match in re.finditer(r"(\d{4,5})\s*(?:MHz|MT/s)?", str(value or ""), re.I):
        num = int(match.group(1))
        if 800 <= num <= 12000 and str(num) not in speeds:
            speeds.append(str(num))
    if speeds:
        _emit(facts, category, "memory_speeds", speeds, source, 0.7)


def _emit_thermal_design(facts: dict, category: str, value, source: str) -> None:
    """Case thermal-design prose -> per-position fan mounts.

    'Front Fans 2x80x25mm | Rear 1x120mm' -> fan_front '2 fans',
    fan_rear '1 x 120 mm'. Only segments that name a position are read;
    anything else in the cell (dimensions, "Fans Included" totals without
    a position, cooler brand lines) is skipped, never guessed. The whole
    cell must carry a fan word (checked once, not per segment — "Rear
    1x120mm" inherits its fan-ness from "Front Fans"). Count/size come
    from the same helpers as the dedicated mount rows so both row kinds
    render identically and never conflict with each other; the lower
    confidence lets real mount rows win ties.
    """
    text = str(value or "")
    if not re.search(r"fan|מאוורר", text, re.I):
        return
    positions = (("fan_front", r"front"), ("fan_rear", r"rear"),
                 ("fan_top", r"\btop\b"), ("fan_bottom", r"bottom"))
    marks = []
    for field, word in positions:
        for match in re.finditer(word, text, re.I):
            marks.append((match.start(), field))
    marks.sort()
    for i, (start, field) in enumerate(marks):
        end = marks[i + 1][0] if i + 1 < len(marks) else len(text)
        segment = text[start:end]
        count = _fan_count_from_text(segment)
        size = _mm_from_text(segment)
        if count is None and size is None:
            continue
        if count and size:
            rendered = f"{count} x {size} mm"
        elif size:
            rendered = f"{size} mm"
        else:
            rendered = f"{count} fans"
        _emit(facts, category, field, rendered, source, 0.7)


def _emit_gpu_cooling(facts: dict, category: str, value, source: str) -> None:
    """'צלעות קירור בלבד (קירור פסיבי)' -> Passive, 'מאווררים...' -> Air."""
    text = str(value or "")
    if re.search(r"פסיבי|צלעות קירור בלבד|passive", text, re.I):
        _emit(facts, category, "cooling", "Passive", source, 0.85)
    elif re.search(r"נוזל|liquid|water", text, re.I):
        _emit(facts, category, "cooling", "Liquid", source, 0.85)
    elif re.search(r"מאוורר|fan|blower|windforce", text, re.I):
        # WINDFORCE is Gigabyte's air-cooler brand (41 rows, all Gigabyte
        # cards) — same reading as an explicit fan mention.
        _emit(facts, category, "cooling", "Air", source, 0.85)


def _emit_memory_support(facts: dict, category: str, value, source: str) -> None:
    """Ivory RAM cell -> slots / type / max / supported speeds."""
    text = str(value or "")
    # The slot count is the number heading the slot word — but never the
    # DDR generation ("2 DDR5 slots" holds two slots, not five). Up to two
    # words may intervene for English word order ("2 DDR5 slots"); Hebrew
    # cells ("4 סלוטים DDR5") match directly.
    match = re.search(
        r"(?<!DDR)(?<![\d.xX])(\d{1,2})(?![.\d])\s*(?:[A-Za-z0-9.]+\s+){0,2}(?:חריצי|סלוטי|slots?)",
        text)
    if match:
        _emit(facts, category, "memory_slots", int(match.group(1)), source, 0.8)
    match = re.search(r"\b(DDR[45])\b", text, re.I)
    if match:
        _emit(facts, category, "memory_type", match.group(1).upper(), source, 0.8)
    match = re.search(r"(?:עד|up to)\s*(\d{2,4})\s*GB", text)
    if match:
        _emit(facts, category, "memory_max_gb", int(match.group(1)), source, 0.75)
    speeds: list[str] = []
    for match in re.finditer(r"(\d{4,5})\s*MT/s", text, re.I):
        if match.group(1) not in speeds:
            speeds.append(match.group(1))
    if speeds:
        _emit(facts, category, "memory_speeds", speeds, source, 0.7)


# Hebrew connector words Ivory wraps around the CPU families it lists:
# "מעבדי AMD: … מסדרות AMD Ryzen 9000 / 8000" ("processors", "from series").
_CPU_SUPPORT_WORDS = (
    "\u05de\u05e2\u05d1\u05d3\u05d9\u05dd",   # מעבדים
    "\u05de\u05e2\u05d1\u05d3\u05d9",         # מעבדי
    "\u05de\u05e2\u05d1\u05d3",               # מעבד
    "\u05de\u05e1\u05d3\u05e8\u05d5\u05ea",   # מסדרות
    "\u05e1\u05d3\u05e8\u05d5\u05ea",         # סדרות
    "\u05e1\u05d3\u05e8\u05d4",               # סדרה
)


def _emit_cpu_support(facts: dict, category: str, value, source: str) -> None:
    """Ivory's "תמיכה במעבדים (CPU)" prose -> a compact token string.

    The cell names whole CPU families in Hebrew prose ("מעבדי AMD: Ryzen 3 /
    Ryzen 5 / Ryzen 7 / Ryzen 9 מסדרות AMD Ryzen 9000 / 8000 / 7000",
    "Intel Core Ultra 5 / 7 / 9 סדרה Intel Core Ultra Processors (Series 2)
    - Arrow Lake"). Everything factual in it is Latin + digits, so the
    Hebrew connector words are stripped and the remaining tokens are
    compacted ("AMD Ryzen 3 / Ryzen 5 / Ryzen 9 / Ryzen 9000 / 8000 /
    7000"). Nothing is translated or invented — a cell with no Latin/digit
    content at all is refused rather than guessed.
    """
    if category != "motherboard":
        return
    text = str(value or "")
    if not text:
        return
    for word in _CPU_SUPPORT_WORDS:
        text = text.replace(word, " ")
    text = re.sub(r"[\u0590-\u05FF]+", " ", text)   # any leftover Hebrew run
    text = text.replace(":", " ").replace("\ufffd", " ")
    text = re.sub(r"\s+", " ", text).strip(" -/|")
    if not text:
        return

    # The family name repeats mid-cell in two shapes: with no separators at
    # all ("AMD Ryzen 3 AMD Ryzen 5 …") and inside one slot ("Ryzen 9 AMD
    # Ryzen 9000"). Turn every repeat after the first into a separator so
    # each chip/series lands in its own slot.
    for family in ("AMD Ryzen", "Intel Core Ultra"):
        text = re.sub(r"(?<=\S)\s+" + family + r"\s+", f" / {family} ", text)

    parts = [part.strip()
             for part in re.split(r"\s*(?:/|,|\u2022|\||\u00b7)\s*", text)
             if part.strip()]
    out: list[str] = []
    for part in parts:
        if part and part not in out:
            out.append(part)
    text = " / ".join(out)

    # "AMD Ryzen" re-states the family in the series list ("AMD Ryzen 3 /
    # Ryzen 9 / AMD Ryzen 9000"): keep the word, drop the brand repeat.
    if text.count("AMD Ryzen") > 1:
        first = text.find("AMD Ryzen")
        head = text[:first + len("AMD Ryzen")]
        text = head + text[first + len("AMD Ryzen"):].replace("AMD Ryzen", "Ryzen")
    # "(Series 2)" restates "Intel Core Ultra" — keep the first mention.
    while text.count("Intel Core Ultra") > 1:
        first = text.find("Intel Core Ultra")
        second = text.find("Intel Core Ultra", first + len("Intel Core Ultra"))
        before = text[:second].rstrip(" /")
        after = text[second + len("Intel Core Ultra"):].lstrip(" /")
        text = (before + " " + after).strip()

    text = re.sub(r"\bProcessors?\b", " ", text, flags=re.I)
    text = re.sub(r"\s*/\s*", " / ", text).strip(" -/")
    text = re.sub(r"\s+", " ", text)
    if not text:
        return
    _emit(facts, category, "cpu_support", text, source, 0.75)


def _emit_cpu_memory_support(facts: dict, category: str, value, source: str) -> None:
    """CPU "אפשרויות הרחבה וקישוריות" cell -> supported memory capacity.

    "• תומך עד 192GB זכרון DDR5 • תומך PCI Express דור 5.0 • סה"כ 24 PCI
    Express Lane" — only the capacity has a schema field; the PCIe lanes are
    left to the label-gap evidence.
    """
    if category != "cpu":
        return
    match = re.search(r"(?:עד|up to)\s*(\d{2,4})\s*GB", str(value or ""))
    if match:
        _emit(facts, category, "max_memory_gb", int(match.group(1)), source, 0.7)


def _emit_storage_support(facts: dict, category: str, value, source: str) -> None:
    """Ivory storage cell -> M.2 count / SATA ports / RAID."""
    text = str(value or "")
    m2 = 0
    match = re.search(r"(?<![\d.])(\d{1,2})\s*(?:[x×]|חיבורי|חריצי)\s*M\.2", text, re.I)
    if match:
        m2 = int(match.group(1))
    slots = {slot for slot in re.findall(r"M\.2_(\d{1,2})\b", text)}
    if slots:
        m2 = max(m2, len(slots))
    if m2:
        _emit(facts, category, "m2_slots", m2, source, 0.75)
    sata = _sata_port_count(text)
    if sata is not None:
        _emit(facts, category, "sata_ports", sata, source, 0.75)
    if re.search(r"RAID", text, re.I):
        _emit(facts, category, "raid_support", True, source, 0.7)


def _emit_usb_summary(facts: dict, category: str, value, source: str) -> None:
    """Rear-panel USB cell -> one usb_ports summary string.

    '2 חיבורי USB 10Gbps (Type-A) • חיבור USB 20Gbps (Type-C)' ->
    'USB 10Gbps (Type-A) x2, USB 20Gbps (Type-C) x1'
    """
    text = str(value or "")
    parts: list[str] = []
    for match in re.finditer(
            r"(?:(?<![\d.])(\d{1,2}))?\s*(?:×|x)?\s*חיבורי?\s*USB\s*"
            r"([\d.]+\s*(?:Gbps|Gen\s*\d)?)?\s*(?:\((Type-[AC])\))?",
            text, re.I):
        count = int(match.group(1)) if match.group(1) else 1
        speed = (match.group(2) or "").strip()
        kind = match.group(3)
        label = "USB" + (f" {speed}" if speed else "")
        if kind:
            label += f" ({kind})"
        entry = f"{label} x{count}"
        if entry not in parts:
            parts.append(entry)
    if not parts:
        for match in re.finditer(r"USB\s*([\d.]+)?\s*(?:Gen\s*(\d))?\s*(?:\((Type-[AC])\))?",
                                 text, re.I):
            label = "USB" + (f" {match.group(1)}" if match.group(1) else "")
            if match.group(2):
                label += f" Gen{match.group(2)}"
            if match.group(3):
                label += f" ({match.group(3)})"
            if label not in parts:
                parts.append(label)
    if parts:
        _emit(facts, category, "usb_ports", ", ".join(parts), source, 0.75)


def _emit_rear_outputs(facts: dict, category: str, value, source: str) -> None:
    """Read dedicated video and explicitly video-capable USB-C ports."""
    out = ports.video_outputs(str(value or ""))
    if out:
        _emit(facts, category, "onboard_video", " | ".join(out), source, 0.75,
              evidence={"label": "rear outputs", "raw": value, "metric": "video_ports"})


def _emit_internal_headers(facts: dict, category: str, value, source: str) -> None:
    """Internal header cell -> sata_ports (fan / USB header counts were pruned
    2026-10-18: 8.5% / 11.2% fill)."""
    sata = _sata_port_count(str(value or ""))
    if sata is not None:
        _emit(facts, category, "sata_ports", sata, source, 0.7)


def _emit_quantity_words(facts: dict, category: str, value, source: str) -> None:
    """'מאוורר אחד' / '3-Pack' -> quantity."""
    count = _fan_count_from_text(value)
    if count is not None and 1 <= count <= 20:
        _emit(facts, category, "quantity", count, source, 0.8)


def _emit_fan_connector(facts: dict, category: str, value, source: str) -> None:
    """'4pin PWM' -> connector '4-pin' + pwm True."""
    text = str(value or "")
    match = re.search(r"(\d)\s*-?\s*pin", text, re.I)
    if match:
        _emit(facts, category, "connector", f"{match.group(1)}-pin", source, 0.75)
    if re.search(r"PWM", text, re.I):
        _emit(facts, category, "pwm", True, source, 0.75)


def _emit_nand(facts: dict, category: str, value, source: str) -> None:
    """'TLC | 3D/V NAND' -> nand '3D NAND' (the most specific token)."""
    text = str(value or "")
    tokens = [token.strip() for token in re.split(r"[|,]", text) if token.strip()]
    if not tokens:
        return
    specific = [token for token in tokens if "nand" in token.lower() and token.lower() != "nand"]
    chosen = (specific[-1] if specific else tokens[0])
    chosen = re.sub(r"3D\s*/\s*V", "3D", chosen, flags=re.I)
    _emit(facts, category, "nand", chosen, source, 0.7)


def _emit_storage_form_factor(facts: dict, category: str, value, source: str) -> None:
    """'M.2 2280' -> form_factor; a dimensions cell is not a form factor."""
    text = str(value or "")
    if re.search(r"M\.2", text, re.I):
        match = re.search(r"M\.2\s*(\d{4})", text, re.I)
        rendered = f"M.2 {match.group(1)}" if match else "M.2"
    elif re.search(r"2\.5", text):
        rendered = '2.5"'
    elif re.search(r"3\.5", text):
        rendered = '3.5"'
    elif re.search(r"1\.8", text):
        rendered = '1.8"'
    elif re.search(r"\bU\.2\b", text, re.I):
        rendered = "U.2"
    else:
        return
    _emit(facts, category, "form_factor", rendered, source, 0.7)


def _emit_network_card(facts: dict, category: str, value, source: str) -> None:
    """1PC's "Spec / Network Card" cell, routed to its radio.

    The schema alias map sends this label to `ethernet` whole, so a
    Wi-Fi-only cell ("Wi-Fi 6") used to ship as the board's LAN at 0.9 and
    beat the vendor-detail ethernet in the merge. Each radio gets its own
    field instead, at 0.85 so a detailed vendor cell still wins ties.
    """
    text = str(value or "").strip()
    if not text:
        return
    wifi = re.search(r"Wi-?Fi\s*([67])\s?(E)?", text, re.I)
    if wifi:
        _emit(facts, category, "wireless", f"Wi-Fi {wifi.group(1)}"
              f"{(wifi.group(2) or '').upper()}", source, 0.85)
    elif re.search(r"Wi-?Fi", text, re.I):
        # A board that names Wi-Fi without a generation (YahavPC's
        # "Wired LAN, Bluetooth, Wi-Fi", Oct 2026). canon_wireless turns
        # the bare name into "Yes", so the board still reads as wireless
        # instead of the whole cell being dropped into `ethernet`.
        _emit(facts, category, "wireless", "Wi-Fi", source, 0.7)
    lan = re.search(r"\b(?:Ethernet|LAN)\b\s*([\d.]+)?\s*(?:Gb?)?", text, re.I)
    if lan:
        if lan.group(1):
            _emit(facts, category, "ethernet", f"LAN {lan.group(1)} Gb/s",
                  source, 0.85)
        else:
            _emit(facts, category, "ethernet", "Ethernet", source, 0.7)


def _emit_interface_connectivity(facts: dict, category: str, value, source: str) -> None:
    """1PC's grouped cell, routed per category (never guessed across one).

    Motherboard: 'USB 2.0, USB 3.2, USB Type-C, Thunderbolt' -> usb_ports (+
    wireless / ethernet when the cell names them). Storage: 'PCIe Gen 4.0 x4'
    -> interface + pcie_gen. GPU: 'PCIe 4.0 x16, HDMI 2.1' -> interface +
    outputs. Case: 'USB 3.2, USB-C' -> front_usb (front-panel ports).
    Fans and coolers: 'iCUE LINK' / 'ARGB' -> connector + led, '4PIN PWM' ->
    the cooler's connector list. PSU / memory / CPU cells ('Modular.',
    '262-pin', 'PCIe 3.0') name no schema field and stay unmapped on purpose.
    """
    text = str(value or "").strip()
    if not text:
        return
    if category == "case":
        parts = [part.strip() for part in re.split(r"[,;]+", text) if part.strip()]
        usb = [part for part in parts
               if re.search(r"USB|Type-[AC]\b", part, re.I)]
        if usb:
            _emit(facts, category, "front_usb", usb[:8], source, 0.7)
        return
    if category == "motherboard":
        parts = [part.strip() for part in re.split(r"[,;]+", text) if part.strip()]
        usb = [part for part in parts if re.search(r"USB|Thunderbolt", part, re.I)]
        if usb:
            _emit(facts, category, "usb_ports", ", ".join(usb[:8]), source, 0.7)
        wifi = re.search(r"Wi-?Fi\s*([67])\s?(E)?", text, re.I)
        if wifi:
            _emit(facts, category, "wireless", f"Wi-Fi {wifi.group(1)}"
                  f"{(wifi.group(2) or '').upper()}", source, 0.75)
        lan = re.search(r"(?:Ethernet|LAN)\s*([\d.]+)?\s*(?:Gb)?", text, re.I)
        if lan and lan.group(1):
            _emit(facts, category, "ethernet", f"LAN {lan.group(1)} Gb/s", source, 0.75)
        return
    if category == "storage":
        match = re.search(r"(PCIe|PCI-?E|SATA|NVMe)[^,;|]*", text, re.I)
        if match:
            _emit(facts, category, "interface", match.group(0).strip(), source, 0.7)
        gen = re.search(r"(?:PCIe|PCI-?E)\s*(?:Gen)?\s*([3-6])(?:\.0)?\b", text, re.I)
        if gen:
            _emit(facts, category, "pcie_gen", int(gen.group(1)), source, 0.7)
        return
    if category in ("aio", "cooler_air", "cooling_other"):
        parts = [part.strip() for part in re.split(r"[,;]+", text) if part.strip()]
        parts = [part for part in parts
                 if re.search(r"pin|PWM|iCUE|USB|ARGB|SATA", part, re.I)]
        if parts:
            _emit(facts, category, "connectors", parts[:8], source, 0.7)
        return
    if category == "case_fan":
        if re.search(r"ARGB", text, re.I):
            _emit(facts, category, "led", "ARGB", source, 0.7)
        elif re.search(r"\bRGB\b", text, re.I):
            _emit(facts, category, "led", "RGB", source, 0.7)
        link = re.search(r"iCUE LINK(?:\s+System\s+Hub)?|4\s*-?\s*pin\s*PWM|3\s*-?\s*pin",
                         text, re.I)
        if link:
            _emit(facts, category, "connector", link.group(0), source, 0.7)
        return
    if category == "gpu":
        _emit_gpu_outputs(facts, category, text, source)
        bus = ports.gpu_bus(text)
        if bus:
            _emit(facts, category, "interface", bus, source, 0.7,
                  evidence={"label": "interface/connectivity", "raw": value})
        return


def _emit_slot_count(facts: dict, category: str, field: str, value, source: str,
                     state: dict) -> None:
    """Accumulate x16 / x1 slot counts across rows (TMS prints them per type).

    Two shapes: a bare count ("2") and a lane-annotated list ("1xPCIe 4.0 x8
    | 2xPCIe 4.0 x8" is three slots, not one and not eight — the digit
    before the `x` counts slots, the digit after it counts lanes).
    """
    text = str(value or "")
    counts = [int(m.group(1)) for m in re.finditer(r"(?<![\d.])(\d{1,2})\s*x(?=\s*[A-Za-z])", text)]
    if counts and sum(counts) <= 12:
        key = f"slot_count_{field}"
        state[key] = state.get(key, 0) + sum(counts)
        return
    if counts:
        return
    number = first_number(text)
    if number is None or not 0 <= number <= 12:
        return
    key = f"slot_count_{field}"
    state[key] = state.get(key, 0) + int(number)


def _emit_connector_count(facts: dict, category: str, field: str, value, source: str) -> None:
    """'2 חיבורי CPU 4+4-pin' -> eps8_connectors 2; 'ללא' -> 0.

    The count is read ONLY in leading position: pin-type digits inside the
    cell ("4+4-pin", "12VHPWR", "24-pin") are the connector SHAPE, and an
    earlier revision shipped them as counts (a single "4+4-pin" CPU cable
    read as 4 EPS connectors). A singular "חיבור ..." with no leading
    number is one connector; a bare number above 24 is not a count.
    """
    text = str(value or "").strip()
    if not text:
        return
    if re.match(r"^(?:ללא|אין|none|no)\b", text, re.I):
        _emit(facts, category, field, 0, source, 0.75)
        return
    evidence = {"label": field, "raw": value, "unit": "connectors"}
    # Ivory lists each cable shape on its own ("1 חיבור CPU 8-pin, 1 חיבור CPU
    # 4+4-pin", or one bullet per cable). The unit is the whole cell: reading
    # only its head published half of the connectors.
    parts = [part.strip() for part in re.split(r"[,•;\n]+", text) if part.strip()]
    if len(parts) > 1 and all(re.search(r"חיבור", part) for part in parts):
        counts = []
        for part in parts:
            if lead := re.match(r"(\d{1,2})\s*[x×]?\s*חיבור", part):
                counts.append(int(lead[1]))
            elif re.match(r"חיבור(?!י)", part):
                counts.append(1)
        if len(counts) == len(parts) and sum(counts) <= 24:
            _emit(facts, category, field, sum(counts), source, 0.8, evidence=evidence)
        return
    match = re.match(r"^(\d{1,2})(?:$|\s*[x×]\s*|\s+(?!VHPWR|V[- ]?2x6)(?=[A-Za-zא-ת]))",
                     text, re.I)
    if match and int(match.group(1)) <= 24:
        _emit(facts, category, field, int(match.group(1)), source, 0.8,
              evidence=evidence)
        return
    if re.search(r"חיבור\b|\bone connector\b", text, re.I):
        _emit(facts, category, field, 1, source, 0.7, evidence=evidence)



# --------------------------------------------------------------------------
# Oct 2026 completeness pass
# --------------------------------------------------------------------------

_GBPS_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*gbps", re.I)
_BUS_BIT_RE = re.compile(r"(\d{2,4})\s*bits?\b", re.I)
_THICKNESS_RE = re.compile(
    r"(?:עובי|thickness)\s*[:=]?\s*(\d+(?:[.,]\d+)?)\s*(ס\"מ|סמ|cm|מ\"מ|ממ|mm)?",
    re.I)
_SPEED_RE = re.compile(r"(\d[\d,.]*)\s*(gb|mb)", re.I)


def _plain_number(token) -> float | None:
    """'10,000' -> 10000.0, '1.5' -> 1.5. The comma is a thousands mark in a
    vendor table, never a decimal point (first_number would read "10,000" as
    10.0 and ship a 10,000MB/s drive as 10MB/s)."""
    try:
        return float(str(token).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def _emit_memory_speed(facts: dict, category: str, value, source: str) -> None:
    """'28Gbps' -> memory_speed_gbps.

    Deliberately narrow: the sibling row prints bandwidth in GB/s
    ("224GB/s") and legacy cards print a clock in MHz, neither of which is a
    GDDR data rate — a value without the Gbps unit stays unmapped.
    """
    match = _GBPS_RE.search(str(value or ""))
    if not match:
        return
    number = _plain_number(match.group(1))
    if number is not None:
        _emit(facts, category, "memory_speed_gbps", round(number), source, 0.8)


def _emit_memory_bus(facts: dict, category: str, value, source: str) -> None:
    """'128bit' / '256bits' -> memory_bus_bit."""
    match = _BUS_BIT_RE.search(str(value or ""))
    if match:
        _emit(facts, category, "memory_bus_bit", int(match.group(1)), source, 0.8)


def _emit_radiator_dims(facts: dict, category: str, value, source: str) -> None:
    """Ivory's radiator block: 'אורך: 403 מ\"מ רוחב: 120 מ\"מ עובי: 27 מ\"מ'.

    The size class (360) is already on the sheet; these are the real
    dimensions that decide whether the radiator clears a tight case.
    """
    text = str(value or "")
    dims = _dims_from_text(text)
    if "D" in dims:
        _emit(facts, category, "radiator_length_mm", dims["D"], source, 0.8)
    match = _THICKNESS_RE.search(text)
    if match:
        mm = _number_to_mm(match.group(1), match.group(2))
        if mm is not None:
            _emit(facts, category, "radiator_thickness_mm", mm, source, 0.8)


def _emit_speed_mbs(facts: dict, category: str, field: str, value, source: str) -> None:
    """'7450MB/s' / '10,000MB לשניה' / '1.5GB/s' -> int MB/s in `field`."""
    match = _SPEED_RE.search(str(value or ""))
    if not match:
        return
    number = _plain_number(match.group(1))
    if number is None:
        return
    if match.group(2).lower() == "gb":
        number *= 1000
    _emit(facts, category, field, round(number), source, 0.8)


def _speed_mbs(number_text, unit: str) -> int | None:
    number = _plain_number(number_text)
    if number is None:
        return None
    if str(unit).lower() == "gb":
        number *= 1000
    result = round(number)
    return result if 1 <= result <= 30000 else None


_COMBINED_READ_RE = re.compile(r"(?i)read[^0-9]{0,24}(\d[\d.,]*)\s*(gb|mb)")
_COMBINED_WRITE_RE = re.compile(r"(?i)write[^0-9]{0,24}(\d[\d.,]*)\s*(gb|mb)")


def _emit_combined_speed(facts: dict, category: str, value, source: str) -> None:
    """One cell holding both sequential figures -> read + write MB/s.

    1PC prints 'Read up to 500MB/s , Write up to 450MB/s' as a single row (and
    Yahav's SSD pages print a combined 'קריאה/כתיבה' cell). The plain speed
    mapping could only ever read the first number, so the write figure was
    lost. When the words are absent a two-number cell is read positionally
    (read, then write), which is the order every vendor prints them in.
    """
    text = str(value or "")
    read = _COMBINED_READ_RE.search(text)
    write = _COMBINED_WRITE_RE.search(text)
    emitted = False
    if read:
        speed = _speed_mbs(read.group(1), read.group(2))
        if speed:
            _emit(facts, category, "read_speed_mbs", speed, source, 0.8)
            emitted = True
    if write:
        speed = _speed_mbs(write.group(1), write.group(2))
        if speed:
            _emit(facts, category, "write_speed_mbs", speed, source, 0.8)
            emitted = True
    if emitted:
        return
    numbers = _SPEED_RE.findall(text)
    for field, (number_text, unit) in zip(("read_speed_mbs", "write_speed_mbs"), numbers):
        speed = _speed_mbs(number_text, unit)
        if speed:
            _emit(facts, category, field, speed, source, 0.7)


def _emit_mtbf(facts: dict, category: str, value, source: str) -> None:
    """'hours 2,000,000' / '2,000,000 hours' -> mtbf_hours.

    `first_number` reads a thousands-separated figure as its first group
    ("2,000,000" -> 2), so the commas are stripped before the number is taken.
    """
    text = str(value or "").replace(",", "").replace("\u00a0", " ")
    match = re.search(r"\d+", text)
    if not match:
        return
    hours = int(match.group(0))
    if 100 <= hours <= 10_000_000:
        _emit(facts, category, "mtbf_hours", hours, source, 0.8)


# \u200f: 1PC pastes right-to-left marks between the colon and the digit.
_PSU_PCIE_PART_RE = re.compile(
    r"(?<![\d.])(\d{1,2})\s*[x×]\s*(12\s*VHPWR|12\s*V[\s-]*2\s*[x×]\s*6|16[\s-]*pin|"
    r"PCI-?e\s*6\s*\+\s*2|\(?6\s*\+\s*2|8[\s-]*pin(?:\s*\(6\s*\+\s*2\))?|PCI-?e\s*8(?:[\s-]*pin)?|PCI-?e\s*6(?:[\s-]*pin)?)", re.I)


def _emit_psu_pcie_cell(facts: dict, category: str, value, source: str) -> None:
    """'1x 12VHPWR' / '2x PCIe 6+2' -> per-plug connector counts.

    Each part names its count and its plug; a cell naming one kind says
    nothing about the others (a filter-bucket label, not the full list)."""
    counts: dict[str, int] = {}
    for match in _PSU_PCIE_PART_RE.finditer(str(value or "")):
        kind = re.sub(r"\s+", "", match.group(2)).lower()
        if "12" in kind or "16" in kind:
            field = "pcie16_connectors"
        elif "+" in kind:
            field = "pcie62_connectors"
        elif "8" in kind:
            field = "pcie8_connectors"
        else:
            field = "pcie6_connectors"
        counts[field] = counts.get(field, 0) + int(match.group(1))
    for field, count in counts.items():
        _emit(facts, category, field, count, source, 0.8)


_M2_SPEC_LABEL = re.compile(r"\bm\.?2(?:\s*(?:pcie|nvme))?\s*:[\s\u200e\u200f]*([^;|\n]+)", re.I)


def _emit_m2_spec_cell(facts: dict, category: str, value, source: str) -> None:
    """1PC board "מפרט" cell: require a quantity under the M.2 label."""
    matches = _M2_SPEC_LABEL.findall(str(value or ""))
    if matches:
        count = m2_slot_count(matches)
        _emit(facts, category, "m2_slots", matches if count is None else count, source, 0.8,
              evidence={"label": "מפרט", "raw": value})


def _emit_memory_slot_cell(facts: dict, category: str, value, source: str) -> None:
    """'4' / '2 חריצי DDR5 UDIMM' / '2× DDR5 DIMM' -> memory_slots."""
    match = re.match(r"\s*(\d{1,2})\s*(?:$|[x×*]?\s*(?:חריצי\s+)?DDR\d)", str(value or ""), re.I)
    if match and 1 <= int(match[1]) <= 32:
        _emit(facts, category, "memory_slots", int(match[1]), source, 0.8)


def _emit_board_memory(facts: dict, category: str, value, source: str) -> None:
    """'2x DDR5 UDIMM, Maximum 128GB' -> slots and the board's maximum."""
    text = str(value or "")
    _emit_memory_slot_cell(facts, category, text, source)
    match = re.search(r"(?:max(?:imum)?(?:\s+memory)?(?:\s+capacity)?|מרבי|מקסימום|עד)\s*:?\s*(\d{2,4})\s*GB",
                      text, re.I)
    if match:
        _emit(facts, category, "memory_max_gb", int(match[1]), source, 0.75)


def _emit_psu_dims(facts: dict, category: str, value, source: str) -> None:
    """'182 x 86 x 150mm' -> length 182.

    Shops print the three sides in any order. An ATX unit is always 150 mm
    wide and 86 mm high, so the third side is the length; any other size
    (SFX, or a side that is neither) is left empty rather than guessed."""
    sides = re.findall(r"\d+(?:\.\d+)?", str(value or ""))[:3]
    if len(sides) == 3 and "150" in sides and "86" in sides:
        sides.remove("150")
        sides.remove("86")
        length = float(sides[0])
        if 120 <= length <= 250:
            _emit(facts, category, "length_mm", int(round(length)), source, 0.8)


def _emit_case_clearances(facts: dict, category: str, value, source: str) -> None:
    """'גובה קירור CPU: 165 מ״מ אורך כרטיס גרפי (VGA): 400 מ״מ …'."""
    for field, pattern in (
            ("max_cooler_height_mm", r"גובה קירור[^:\d]*:\s*(?:עד\s*)?(\d{2,3})(?!\d)"),
            ("max_gpu_length_mm", r"אורך כרטיס[^:\d]*:\s*(?:עד\s*)?(\d{3})(?!\d)")):
        match = re.search(pattern, str(value or ""))
        if match:
            _emit(facts, category, field, int(match[1]), source, 0.8)


_DISPLAY_COUNT_RE = re.compile(r"(?<![\d.])(\d{1,2})(?![.\d])")


def _emit_display_count(facts: dict, category: str, value, source: str) -> None:
    """'4' / 'עד 4 מסכים' -> max_displays 4. The number is the whole fact; the
    Hebrew framing around it made the plain-value path drop the cell."""
    match = _DISPLAY_COUNT_RE.search(str(value or ""))
    if not match:
        return
    count = int(match.group(1))
    if 1 <= count <= 8:
        _emit(facts, category, "max_displays", count, source, 0.8)


_PACKAGING_WORD_RE = re.compile(r"\b(retail|boxed|box|bulk|tray|oem|mpk)\b", re.I)


def _emit_packaging_cell(facts: dict, category: str, value, source: str) -> None:
    """'Retail - קופסה' / 'Bulk - בשקית' / 'גרסת OEM Tray ללא מאוורר' -> packaging.

    The English word is the fact and the Hebrew half is the vendor's gloss;
    as a plain value the whole cell was dropped by the Hebrew-prose rule
    (that is why 126 packing rows on boards, drives, memory and PSUs were
    empty while the CPU's own row was already mapped).
    """
    text = str(value or "")
    # "OEM Tray" is a tray, not an OEM bulk part (canon_packaging's rule).
    if re.search(r"\btray\b", text, re.I):
        word = "tray"
    else:
        match = _PACKAGING_WORD_RE.search(text)
        if not match:
            return
        word = match.group(1)
    _emit(facts, category, "packaging", word, source, 0.8)


_CONNECTORS_CELL = (
    (re.compile(r"(\d)\s*pin\s*pwm", re.I), "{0}-pin PWM"),
    (re.compile(r"(\d)\s*pin\s*argb", re.I), "{0}-pin ARGB"),
    (re.compile(r"(\d)\s*pin\s*rgb", re.I), "{0}-pin RGB"),
    (re.compile(r"(\d)\s*pin\s*usb", re.I), "{0}-pin USB"),
    (re.compile(r"(\d)\s*pin\s*(?:pcie|pci-e)", re.I), "{0}-pin PCIe"),
    (re.compile(r"(\d)\s*pin\s*sata", re.I), "{0}-pin SATA"),
)
_USB_TOKEN_RES = (
    (re.compile(r"usb\s*2\.0", re.I), "USB 2.0"),
    (re.compile(r"usb\s*3\.0", re.I), "USB 3.0"),
    (re.compile(r"usb\s*3\.2", re.I), "USB 3.2"),
    (re.compile(r"\bsata\b", re.I), "SATA"),
)


def _emit_connectors_cell(facts: dict, category: str, value, source: str) -> None:
    """Ivory's cooler wiring cell -> the connector list, not the sentence.

    '• חיבור 4pin PWM ללוח אם או בקר מאווררים • חיבור 3pin ARGB ללוח אם •
    חיבור USB2.0 פנימי' -> ['4-pin PWM', '3-pin ARGB', 'USB 2.0']. The
    plain-prose cell would have been dropped as Hebrew text; what a fitter
    needs is the pins.
    """
    text = str(value or "")
    out: list[str] = []
    for pattern, template in _CONNECTORS_CELL:
        for match in pattern.finditer(text):
            item = template.format(match.group(1))
            if item not in out:
                out.append(item)
    for pattern, label in _USB_TOKEN_RES:
        if pattern.search(text) and label not in out:
            out.append(label)
    if out:
        _emit(facts, category, "connectors", out, source, 0.7)


def _emit_generation(facts: dict, category: str, value, source: str) -> None:
    """'דור 14' / 'Series 2' -> `generation` ('Gen 14' / 'Series 2').

    The vendor's own word is what makes the cell a generation: a bare number
    is left alone, so the column never holds an unexplained digit.
    """
    text = str(value or "").strip()
    if not re.search(r"(?:\u05d3\u05d5\u05e8|generation|gen|series)\s*\d", text, re.I):
        return
    _emit(facts, category, "generation", text, source, 0.8)


def _emit_storage_type_cell(facts: dict, category: str, value, source: str) -> None:
    """1PC's "Storage / Storage Type" cell, read per category.

    The same English label prints a different fact on each kind of page: a
    board's drive interfaces ("M.2, SATA III"), a drive's type ("NVMe",
    "SSD NVMe") and a GPU's memory ("GDDR6", "512-bit"). Each category keeps
    only the fact its own schema has a column for.
    """
    text = str(value or "").strip()
    if not text:
        return
    if category == "motherboard":
        parts = [part.strip() for part in re.split(r"[,;|]+", text) if part.strip()]
        parts = [part for part in parts
                 if re.search(r"M\.2|SATA|PCI-?e|NVMe|U\.2|SlimSAS", part, re.I)]
        if parts:
            _emit(facts, category, "storage_interface", parts[:6], source, 0.7)
        return
    if category == "storage":
        match = re.search(r"SSHD|Hybrid|HDD|SSD|NVMe", text, re.I)
        if match:
            _emit(facts, category, "type", match.group(0), source, 0.7)
        return
    if category == "gpu":
        # The same cell has carried a VRAM string on some pages ("12GB
        # GDDR7"); GPU_VRAM owns that shape and the type-only one ("GDDR7"),
        # and deliberately ignores the bus-width shape — which is read here.
        _emit_gpu_vram(facts, category, text, source)
        match = re.search(r"(\d{2,4})\s*-?\s*bits?\b", text, re.I)
        if match:
            _emit(facts, category, "memory_bus_bit", int(match.group(1)), source, 0.8)
        return


def _apply_special(facts: dict, category: str, token: str, value, source: str,
                   state: dict) -> bool:
    """One vendor row that expands into several schema fields. True = handled."""
    if token == labels.GENERATION_CELL:
        _emit_generation(facts, category, value, source)
        return True
    if token == labels.STORAGE_TYPE_CELL:
        _emit_storage_type_cell(facts, category, value, source)
        return True
    if token == labels.MEMORY_SPEED_GBPS:
        _emit_memory_speed(facts, category, value, source)
        return True
    if token == labels.MEMORY_BUS_BIT:
        _emit_memory_bus(facts, category, value, source)
        return True
    if token == labels.RADIATOR_DIMS:
        _emit_radiator_dims(facts, category, value, source)
        return True
    if token == labels.CONNECTORS_CELL:
        _emit_connectors_cell(facts, category, value, source)
        return True
    if token == labels.PACKAGING_CELL:
        _emit_packaging_cell(facts, category, value, source)
        return True
    if token == labels.DISPLAY_COUNT:
        _emit_display_count(facts, category, value, source)
        return True
    if token == labels.PSU_PCIE_CELL:
        _emit_psu_pcie_cell(facts, category, value, source)
        return True
    for cell, emit in ((labels.MEMORY_SLOT_CELL, _emit_memory_slot_cell),
                       (labels.BOARD_MEMORY_CELL, _emit_board_memory),
                       (labels.PSU_DIMS, _emit_psu_dims),
                       (labels.CASE_CLEARANCES, _emit_case_clearances)):
        if token == cell:
            emit(facts, category, value, source)
            return
    if token == labels.M2_SPEC_CELL:
        _emit_m2_spec_cell(facts, category, value, source)
        return True
    if token == labels.COMBINED_SPEED:
        _emit_combined_speed(facts, category, value, source)
        return True
    if token == labels.MTBF_CELL:
        _emit_mtbf(facts, category, value, source)
        return True
    if token.startswith(labels.SPEED_MBS_PREFIX):
        _emit_speed_mbs(facts, category, token[len(labels.SPEED_MBS_PREFIX):],
                        value, source)
        return True
    if token == labels.CLOCK_RANGE:
        _emit_clock_range(facts, category, value, source)
        return True
    if token == labels.CACHE_TIER:
        _emit_cache_tier(facts, category, value, source)
        return True
    if token == labels.MEMORY_KIT:
        _emit_memory_kit(facts, category, value, source)
        return True
    if token == labels.RPM_RANGE:
        _emit_rpm_range(facts, category, value, source)
        return True
    if token == labels.GPU_DIMENSIONS:
        _emit_gpu_dimensions(facts, category, value, source)
        return True
    if token == labels.GPU_OUTPUTS:
        _emit_gpu_outputs(facts, category, value, source)
        return True
    if token == labels.RAID:
        _emit_raid(facts, category, value, source)
        return True
    if token == labels.CONNECTIVITY_SPLIT:
        _emit_connectivity(facts, category, value, source)
        _emit_bluetooth_note(state, value)
        return True
    if token.startswith(labels.USB_COUNT_PREFIX):
        standard = token[len(labels.USB_COUNT_PREFIX):]
        try:
            count = to_int(value, 0, 24)
        except InvalidValue:
            return True
        state.setdefault("usb", {})[standard] = count
        return True
    if token == labels.SOCKETS_CELL:
        _emit_sockets_cell(facts, category, value, source, state)
        return True
    if token == labels.FAN_SIZE:
        _emit_fan_size(facts, category, value, source, state)
        return True
    if token == labels.AIO_RADIATOR_COUNT:
        _emit_aio_radiator_count(facts, category, value, source, state)
        return True
    if token == labels.COOLING_MEDIUM:
        _emit_cooling_medium(facts, category, value, source)
        return True
    if token == labels.FAN_RPM_CELL:
        _emit_fan_rpm_cell(facts, category, value, source)
        return True
    if token == labels.DIMS_CELL:
        _emit_dims_cell(facts, category, value, source)
        return True
    if token.startswith(labels.LENGTH_MM_PREFIX):
        _emit_length_mm(facts, category, token[len(labels.LENGTH_MM_PREFIX):],
                        value, source)
        return True
    if token.startswith(labels.FAN_MOUNT_PREFIX):
        _emit_fan_mount_cell(facts, category, token[len(labels.FAN_MOUNT_PREFIX):],
                             value, source)
        return True
    if token == labels.RADIATOR_SUPPORT:
        _emit_radiator_support(facts, category, value, source)
        return True
    if token == labels.DRIVE_BAYS:
        _emit_drive_bays(facts, category, value, source)
        return True
    if token == labels.FRONT_IO:
        _emit_front_io(facts, category, value, source)
        return True
    if token == labels.SIDE_WINDOW:
        _emit_side_window(facts, category, value, source)
        return True
    if token == labels.PSU_INCLUDED_CELL:
        _emit_psu_included_cell(facts, category, value, source)
        return True
    if token == labels.MB_FORM_FACTORS:
        _emit_mb_form_factors(facts, category, value, source)
        return True
    if token == labels.GPU_VRAM:
        _emit_gpu_vram(facts, category, value, source)
        return True
    if token == labels.GPU_COOLING:
        _emit_gpu_cooling(facts, category, value, source)
        return True
    if token == labels.MEMORY_SUPPORT:
        _emit_memory_support(facts, category, value, source)
        return True
    if token == labels.CPU_SUPPORT:
        _emit_cpu_support(facts, category, value, source)
        return True
    if token == labels.CPU_MEMORY_SUPPORT:
        _emit_cpu_memory_support(facts, category, value, source)
        return True
    if token == labels.STORAGE_SUPPORT:
        _emit_storage_support(facts, category, value, source)
        return True
    if token == labels.USB_SUMMARY:
        _emit_usb_summary(facts, category, value, source)
        return True
    if token == labels.REAR_OUTPUTS:
        _emit_rear_outputs(facts, category, value, source)
        return True
    if token == labels.INTERNAL_HEADERS:
        _emit_internal_headers(facts, category, value, source)
        return True
    if token == labels.QUANTITY_WORDS:
        _emit_quantity_words(facts, category, value, source)
        return True
    if token == labels.FAN_CONNECTOR:
        _emit_fan_connector(facts, category, value, source)
        return True
    if token == labels.NAND_CELL:
        _emit_nand(facts, category, value, source)
        return True
    if token == labels.STORAGE_FORM_FACTOR:
        _emit_storage_form_factor(facts, category, value, source)
        return True
    if token == labels.MEMORY_MODULE_CELL:
        # The module word inside a Hebrew cell; CSODIMM/CUDIMM are clocked
        # SO-DIMM/DIMM.
        match = re.search(r"\b(C?SO-?DIMM|C?U-?DIMM|DIMM)\b", str(value or ""), re.I)
        if match:
            word = match.group(1).upper()
            _emit(facts, category, "form_factor",
                  "SO-DIMM" if "SO" in word else "DIMM", source, 0.9)
        return True
    if token == labels.INTERFACE_CONNECTIVITY:
        _emit_interface_connectivity(facts, category, value, source)
        return True
    if token == labels.NETWORK_CARD:
        _emit_network_card(facts, category, value, source)
        return True
    if token == labels.PSU_CONN_STRING:
        _emit_psu_conn_string(facts, category, value, source)
        return True
    if token == labels.THERMAL_DESIGN:
        _emit_thermal_design(facts, category, value, source)
        return True
    if token == labels.MEMORY_SPEEDS:
        _emit_memory_speeds(facts, category, value, source)
        return True
    if token == labels.EXPANSION_SLOTS:
        _emit_expansion_slots(facts, category, value, source)
        return True
    if token.startswith(labels.SLOT_COUNT_PREFIX):
        _emit_slot_count(facts, category, token[len(labels.SLOT_COUNT_PREFIX):],
                         value, source, state)
        return True
    if token.startswith(labels.CONNECTOR_COUNT_PREFIX):
        _emit_connector_count(facts, category, token[len(labels.CONNECTOR_COUNT_PREFIX):],
                              value, source)
        return True
    return False


# --------------------------------------------------------------------------
# Detail-spec rows (data/raw/detail/<vendor>.jsonl -> vendor_meta.detail_specs)
# --------------------------------------------------------------------------

_PROSE_KEYS = frozenset({
    "overview_text_raw", "overview", "description", "title", "name",
    "specs_table_raw", "image_url",
})


def _detail_rows(detail_specs):
    """(key, value) pairs from a list payload (vendor-specific row shapes)."""
    for row in detail_specs:
        if not isinstance(row, dict):
            continue
        key = row.get("key") or row.get("label") or row.get("name")
        value = row.get("value") or row.get("spec") or row.get("data")
        yield key, value


def _bluetooth_sweep(facts: dict, category: str, detail_specs) -> None:
    """Bluetooth version from any row of a board page.

    The version rides inside combined cells ("Wi-Fi 7, Bluetooth 5.3",
    "Wi-Fi 6 BT5.2") and in 1PC's one-row-per-claim keys ("Communication
    connections: Bluetooth 5.4 (unpaired)"), so the row KEY is searched too.
    A bare "Bluetooth" mention with no version is deliberately not a value.
    """
    if "bluetooth" in facts:
        return
    rows = (detail_specs.items() if isinstance(detail_specs, dict)
            else _detail_rows(detail_specs))
    for key, value in rows:
        for blob in (str(key or ""), str(value or "")):
            match = _BT_RE.search(blob) or _BT_SHORT_RE.search(blob)
            if match:
                _emit(facts, category, "bluetooth", f"Bluetooth {match.group(1)}",
                      SOURCE_DETAIL, 0.75)
                return


_UNPAIRED_SUFFIX_RE = re.compile(r"\s*\(unpaired\)\s*$", re.I)


def _repair_unpaired_rows(rows):
    """Split old 1PC rows whose value was glued into the key.

    Before the detail spider learned the "Label: value" shape it stored such a
    line as key "Spec / Specifications / MTBF: hours 2,000,000 (unpaired)" with
    an empty value, so ~half of the 1PC records lost these facts. The label is
    everything after the last " / " group path and before the first colon.
    """
    for key, value in rows:
        text = str(key) if key is not None else ""
        if (not value) and _UNPAIRED_SUFFIX_RE.search(text) and ":" in text:
            body = _UNPAIRED_SUFFIX_RE.sub("", text)
            head, _, tail = body.partition(":")
            if tail.strip():
                yield head.strip(), tail.strip()
                continue
        yield key, value


# "Max GPU Length ≤ 408mm", "GPU Max Length 320mm", "Max VGA length ≤ 420mm",
# "Max Graphics Length 453mm", "Card Length max 360mm", "Msx GPU Length 490mm",
# "GPU Length Clearance Max 320mm", 'תאימות לכרטיס מסך 415 מ"מ'. A note that
# splits the figure ("Length Top ≤ 410mm / Side ≤ 270mm") does not match.
_CASE_NOTE_GPU_RE = re.compile(
    r"\b(?:GPU|VGA|Graphics|Card)\s+(?:Max\s+)?Length(?:\s+Clearance)?(?:\s+Max)?"
    r"\s*[-:≤<]*\s*(\d{3})\s*mm|כרטיס מסך\s*[≤<]?\s*(\d{3})\s*מ[\"״]מ", re.I)


def parse_detail_specs(category: str | None, detail_specs,
                       gaps: dict[str, int] | None = None) -> dict[str, list[Fact]]:
    """Structured spec rows from a vendor product page.

    `gaps` (optional) counts the labels that mapped to no schema field, which
    is how the vocabulary in specs/labels.py grows from real vendor pages.
    """
    facts: dict[str, list[Fact]] = {}
    if not detail_specs:
        return facts
    cat = category or ""
    state: dict = {}

    rows = (detail_specs.items() if isinstance(detail_specs, dict)
            else _detail_rows(detail_specs))
    for key, value in _repair_unpaired_rows(rows):
        if str(key) == "הערות":
            if cat == "case":
                # The notes junk-drawer sometimes carries the one clearance
                # figure ("Max GPU Length ≤ 408mm", 130 rows) — the ONLY
                # thing ever read out of this label. Pattern-gated and lower
                # confidence than a dedicated row, so a real row still wins;
                # the label otherwise stays ignored as before.
                match = _CASE_NOTE_GPU_RE.search(str(value or ""))
                if match:
                    _emit(facts, cat, "max_gpu_length_mm",
                          int(match.group(1) or match.group(2)), SOURCE_DETAIL, 0.7)
        if key is None or str(key) in _PROSE_KEYS or labels.is_ignored_label(key):
            continue
        if cat == "memory":
            _emit_memory_ecc(facts, cat, value, SOURCE_DETAIL)
        token = labels.translate_vendor_label(key, cat)
        if cat == "gpu" and key == "יציאות HDMI" and token == "hdmi_outputs":
            if not isinstance(value, str):
                continue
            match = re.fullmatch(
                r"[ ]*([1-9])(?:[ ]*[xX×][ ]*HDMI(?:[ ][0-9]+(?:\.[0-9]+)?[a-z]?)?)?[ ]*",
                value,
                re.ASCII,
            )
            if match is None:
                continue
            value = {"HDMI": int(match.group(1))}
        if (cat == "psu" and labels.normalize_label(key) == "watt"
                and isinstance(value, str)
                and re.fullmatch(r"\s*[1-9][0-9]{2,3}\s*[Ww]\s*", value)):
            # PSU-only exact label: a broad alias would also capture "WATT (peak)".
            token = "wattage_w"
        if cat == "gpu" and GPU_DIMENSIONS_MODE == "enabled":
            explicit_length = token == "length_mm" or labels.normalize_label(key) == "אורך"
            if token == labels.GPU_DIMENSIONS or explicit_length:
                _emit_scoped_gpu_length(facts, key, value, scalar=explicit_length, gaps=gaps)
                continue
        if token is None and cat == "memory":
            key_text = str(key).strip()
            for label_test, field_name in ((r"\b(?:speed|frequency|data rate)\b", "speed_mhz"),
                                           (r"\bvoltage\b", "voltage_v")):
                if re.search(label_test, key_text, re.I) and measurements.memory_profiles(
                        field_name, key_text, str(value)) is not None:
                    token = field_name
                    break
        if token is None:
            # Unknown Hebrew label: reported, never guessed at (the old code
            # passed it through as a key, where it silently mapped to nothing).
            _record_gap(gaps, key)
            continue
        if _apply_special(facts, cat, token, value, SOURCE_DETAIL, state):
            continue
        _emit_by_key(facts, cat, token, value, SOURCE_DETAIL, gaps=gaps, original_label=key)

    usb = state.get("usb")
    if usb and "usb_ports" not in facts:
        # Per-standard rear-port counts are one spec on the PDP, not four.
        summary = ", ".join(f"{standard} x{count}" for standard, count in usb.items())
        _emit(facts, cat, "usb_ports", summary, SOURCE_DETAIL, 0.75)

    if cat == "motherboard":
        _bluetooth_sweep(facts, cat, detail_specs)

    # Row-crossing arithmetic for the Oct 2026 coverage pass.
    # 0. Cooler sockets: one union regardless of how many rows printed them.
    sockets = state.get("sockets")
    if sockets:
        _emit(facts, cat, "sockets", sockets, SOURCE_DETAIL, 0.85)
    # 1. Slot rows: TMS prints one row per x16 variant (plain, x4-wired,
    #    x8-wired); the field is the total number of x16 slots, so the rows
    #    are summed rather than raced.
    for slot, field in (("x16", "pcie_x16_slots"), ("x4", "pcie_x4_slots"),
                        ("x1", "pcie_x1_slots")):
        total = state.get(f"slot_count_{slot}")
        if total:
            _emit(facts, cat, field, total, SOURCE_DETAIL, 0.75)
    # 2. AIO radiators: 'רדיאטורים: 3' means three 120mm fans, so the size
    #    class is the count x the printed fan size (240/360/420...).
    count = state.get("aio_radiator_count")
    size = state.get("aio_fan_size")
    if (cat in ("aio", "cooling_other") and count and size
            and size in (120, 140) and 1 <= count <= 4):
        _emit(facts, cat, "radiator_size_mm", int(count * size),
              SOURCE_DETAIL, 0.8)
    # 2b. The reverse division: a known radiator + fan size implies the fan
    #    count (360/120 = 3x120mm). Only exact divisions — odd fan/radiator
    #    pairings stay null rather than guessed.
    for fact in facts.get("radiator_size_mm", []):
        try:
            rad = int(float(str(fact.value).split()[0]))
        except (TypeError, ValueError):
            continue
        for fsize in facts.get("fan_size_mm", []):
            try:
                fansz = int(float(str(fsize.value).split()[0]))
            except (TypeError, ValueError):
                continue
            if (fansz in (120, 140) and rad % fansz == 0
                    and 1 <= rad // fansz <= 4):
                _emit(facts, cat, "fan_count", rad // fansz,
                      SOURCE_DETAIL, 0.7)
                break
        else:
            continue
        break
    # 2c. Case volume from full dimensions (W=220 H=486 D=467mm).
    #    Pure arithmetic on three validated numbers.
    dims = facts.get("dimensions_mm", [])
    if cat == "case" and dims:
        whd = re.findall(r"([WHD])=(\d+)", str(dims[0].value))
        axes = {axis: int(num) for axis, num in whd}
        if all(a in axes for a in "WHD"):
            _emit(facts, cat, "volume_l",
                  round(axes["W"] * axes["H"] * axes["D"] / 1e6, 1),
                  SOURCE_DETAIL, 0.8,
                  evidence={"metric": "bounding_box_volume", "dimensions_mm": axes})
    return facts


# --------------------------------------------------------------------------
# vendor_meta scalars + Ivory cuts
# --------------------------------------------------------------------------


def parse_meta_scalars(category: str | None, meta) -> dict[str, list[Fact]]:
    """Scalar keys in the vendor payload (TMS/Ivory builder dicts)."""
    facts: dict[str, list[Fact]] = {}
    if not isinstance(meta, dict):
        return facts
    for key, value in meta.items():
        if key in ("detail_specs", "cuts", "tree", "description", "title",
                   "images", "image_url", "parent_id", "category_id"):
            continue
        if isinstance(value, (dict, list)) or value is None:
            continue
        _emit_by_key(facts, category or "", key, value, SOURCE_META, 0.8)
    return facts


def load_cut_labels() -> dict:
    """Ivory builder cut-id -> spec mapping (committed ground truth)."""
    global _LABELS_CACHE
    if _LABELS_CACHE is None:
        try:
            _LABELS_CACHE = json.loads(CUT_LABELS_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _LABELS_CACHE = {}
    return _LABELS_CACHE or {}


def parse_cuts(category: str | None, cuts) -> dict[str, list[Fact]]:
    """Decode Ivory's opaque builder filter ids into schema fields."""
    facts: dict[str, list[Fact]] = {}
    if not isinstance(cuts, list):
        return facts
    labels = load_cut_labels().get("cuts") or {}
    for cut in cuts:
        mapping = labels.get(str(cut))
        if not isinstance(mapping, dict):
            continue
        for key, value in mapping.items():
            if is_promo_label(value):
                continue
            if key == "cpu_power_connectors" and (counts := re.findall(r"(\d+)\s*x\s*CPU", str(value), re.I)):
                # "1x CPU 8-pin ,1x CPU 4+4-pin" is two connectors.
                value = sum(map(int, counts))
            _emit_by_key(facts, category or "", key, value, SOURCE_CUTS, 0.8)
    if category == "gpu":
        for field in ("dp_outputs", "hdmi_outputs"):
            claims = facts.get(field, [])
            if claims and any(not same_value(claims[0].value, claim.value, field=field) for claim in claims[1:]):
                # A listing can belong to several count filters at once.
                # Their exact values stay in its raw cuts, not in the sheet.
                facts.pop(field)
    if category == "motherboard":
        for field in ("usb_ports", "onboard_video"):
            claims = facts.get(field, [])
            if len(claims) > 1:
                # Filter chips enumerate included kinds, unlike competing
                # product-page tables that describe the same panel.
                value = " | ".join(dict.fromkeys(str(claim.value) for claim in claims))
                facts[field] = [Fact(value, TIER_VENDOR, SOURCE_CUTS, 0.8)]
    if category == "case" and len(claims := facts.get("front_usb", [])) > 1:
        by_kind: dict[str, set[str]] = {}
        for claim in claims:
            for port in claim.value:
                kind = re.sub(r"^\d+\s*[x×]\s*", "", port.casefold())
                by_kind.setdefault(kind, set()).add(port)
        observed = [next(iter(options)) for options in by_kind.values() if len(options) == 1]
        if observed:
            facts["front_usb"] = [Fact(observed, TIER_VENDOR, SOURCE_CUTS, 0.8)]
        else:
            facts.pop("front_usb")
    return facts


# --------------------------------------------------------------------------
# Post-match bridge (matching.py computed attributes -> Tier 1 facts)
# --------------------------------------------------------------------------


def ingest_computed_attributes(category: str | None, attributes) -> dict[str, list[Fact]]:
    """Promote `attributes` keys computed outside the spec system.

    After this overhaul `attributes` is a *derived* view of `specs`
    (specs/legacy.py), so the only genuinely new information in it is what
    matching.py computes from the listing dict itself: canonical `brand`,
    `model`, `mpn`, `accessory_type` and the like. Those enter here as Tier-1
    facts so the same fact stops existing twice in two shapes.

    Idempotent: re-ingesting the legacy view yields identical values.
    """
    facts: dict[str, list[Fact]] = {}
    if not isinstance(attributes, dict):
        return facts
    for key, value in attributes.items():
        if value in (None, "", [], {}):
            continue
        field = schema.field_for_key(category or "", key)
        if field is None:
            continue
        if field.type == "list_str" and not isinstance(value, (list, tuple)):
            value = [value]
        _emit(facts, category or "", field.name, value, SOURCE_COMPUTED, 0.9)
    return facts


_MODEL_FROM_TITLE_CATEGORIES = frozenset(
    {"storage", "psu", "case", "motherboard", "gpu", "memory", "case_fan",
     "aio", "cooler_air"})
# Words that describe the product class or finish rather than name the model.
# A token inside a dotted model (chromax.black) is not standalone finish
# prose. Preserve the compound instead of corrupting it to "chromax.".
_MODEL_NOISE_RE = re.compile(
    r"(?<!\.)\b(?:\d+(?:\.\d+)?\s?(?:GB|TB|MB|W|MM|MHZ|CFM|\"|INCH)|"
    r"SSD|HDD|NVME|M\.2|SATA(?:\s*III|\d*)|PCIE(?:X\d+)?|GEN\d?|2\.5|3\.5|\d+\s?RPM|"
    r"5400|7200|10000|15000|"
    r"BLACK|WHITE|SILVER|GREY|GRAY|RED|BLUE|PINK|RGB|ARGB|"
    r"ATX|MATX|MICRO|MINI|ITX|DDR\d|80\+?|PLUS|BRONZE|GOLD|PLATINUM|"
    r"TEMPERED|GLASS|ONLY|KIT|PACK|OF|UNKNOWN|OEM|PSU)\b",
    re.I,
)
_HEBREW_RE = re.compile(r"[֐-׿][֐-׿\"'״׳]*")
# '80+' / '80 PLUS': the noise pattern's trailing \b cannot follow a '+', so
# it used to strip only the '80' and leave a lone '+' behind.
_EIGHTY_PLUS_RE = re.compile(r"\b80\s?(?:\+|PLUS\b)", re.I)
_LONE_PUNCT_RE = re.compile(r"(?<!\S)[+\-–—&|:.]+(?!\S)")


def _model_from_title(title: str, brand: str | None) -> str | None:
    """The product name minus brand and generic descriptors, or None.

    A title is the vendor's own words, so this is a low-confidence fact (any
    detail-row or MPN-derived model outranks it). It only fires when what is
    left looks like a model designation (has a digit), never as a guess.
    """
    text = re.sub(r"\s+", " ", title or "").strip()
    if not text or text.lower() == "unknown":
        return None
    # Hebrew is the product-class prefix ("ספק כוח", "לוח אם") or a colour
    # suffix, never the model, and the brand sits after it - so strip both
    # anywhere (Oct 2026: ~1,000 products showed "ספק כוח Antec CSK 750 DC +"
    # as their SKU line).
    text = _HEBREW_RE.sub(" ", text)
    if brand:
        text = re.sub(rf"(?<!\w){re.escape(brand)}(?!\w)", " ", text, flags=re.I)
    text = _EIGHTY_PLUS_RE.sub(" ", text)
    text = _MODEL_NOISE_RE.sub(" ", text)
    text = re.sub(r"[()\[\],/\"”″]+", " ", text)
    text = _LONE_PUNCT_RE.sub(" ", text)
    text = re.sub(r"\s+", " ", text).strip(" -")
    if not (3 <= len(text) <= 40) or not re.search(r"\d", text):
        return None
    return text


def parse_listing_identity(category: str | None, listing: dict) -> dict[str, list[Fact]]:
    """Listing-level identity fields matching.py maintains (mpn/brand)."""
    facts: dict[str, list[Fact]] = {}
    if category in _MODEL_FROM_TITLE_CATEGORIES:
        title_model = _model_from_title(str(listing.get("title_raw") or ""),
                                        listing.get("brand"))
        if title_model:
            _emit(facts, category or "", "model", title_model, SOURCE_COMPUTED, 0.35)
    mpn = listing.get("mpn")
    if mpn:
        _emit(facts, category or "", "part_numbers", [str(mpn)], SOURCE_COMPUTED, 0.95)
    brand = listing.get("brand")
    if brand:
        _emit(facts, category or "", "manufacturer", brand, SOURCE_COMPUTED, 0.7)
    return facts


# --------------------------------------------------------------------------
# KSP Hebrew tag table (2026-10-30)
# --------------------------------------------------------------------------
# KSP's listing payload carries `vendor_meta["tags"]`, a Hebrew label -> value
# dict (socket, chipset, capacity, wattage, ...). The detail endpoint is
# WAF-blocked, so this table is the only structured spec source for the
# vendor. Values are fed through the same coerce/canon path as every other
# vendor cell; a value that does not type never becomes a fact.

_KSP_ACCESSORY_TYPES = {
    "משחות תרמיות": "thermal_paste",
    "בקרים למאווררים": "fan_controller",
}


def _ksp_cell(tags: dict, key: str):
    value = tags.get(key)
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _ksp_lighting(features) -> str | None:
    """'A-RGB' / 'ARGB' / 'RGB Light' -> the pipeline's spelling.

    KSP writes both `A-RGB` and `ARGB`; the backtest's lighting family only
    recognises `argb`, so a raw pass-through reads as a contradiction.
    """
    text = str(features or "")
    if re.search(r"A-?RGB", text, re.I):
        return "ARGB"
    if re.search(r"\bRGB\b", text, re.I):
        return "RGB"
    return None


def _ksp_fan_size(value):
    """'120x3 מ"מ' -> (120, 3); '92 מ''מ' -> (92, None).

    For AIOs the first number is the fan diameter and the second is the fan
    count, so the radiator is 120x3 = 360 mm — not 120 mm. For air coolers
    only the fan diameter/count is meant.
    """
    text = str(value or "")
    match = re.search(r"(\d{2,3})\s*[x×]\s*(\d)\b", text)
    if match:
        return int(match.group(1)), int(match.group(2))
    match = re.search(r"(\d{2,3})", text)
    return (int(match.group(1)), None) if match else (None, None)


def _ksp_generation(value) -> str | None:
    """Explicit Core generations and Ultra series retain their own labels.

    Only an explicit generation number is read; a codename alone ("Zen 5")
    stays unknown rather than being guessed into a number.
    """
    text = str(value or "")
    ordinal = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)\s+gen\b", text, re.I)
    if ordinal:
        return f"Gen {int(ordinal.group(1))}"
    if re.search(r"\b(?:gen|generation|series)\s*\d{1,2}\b", text, re.I):
        return canon.canon_generation(text)
    return None


def _ksp_warranty_years(value) -> int | None:
    """'5 שנים' -> 5, 'שנתיים' -> 2, 'שנה' -> 1.

    'חודש' (a month), 'ללא' (none) and 'לכל חיי המוצר' (lifetime) are not a
    number of years, so they stay unknown.
    """
    text = str(value or "").strip()
    if text == "שנתיים":
        return 2
    if text in ("שנה", "שנה אחת"):
        return 1
    match = re.fullmatch(r"(\d{1,2})\s*שנים", text)
    return int(match.group(1)) if match else None


def parse_ksp_tags(category: str | None, meta) -> dict[str, list[Fact]]:
    """Map KSP's Hebrew listing tags into typed Tier-1 facts."""
    facts: dict[str, list[Fact]] = {}
    if not category or not isinstance(meta, dict):
        return facts
    tags = meta.get("tags")
    if not isinstance(tags, dict) or not tags:
        return facts

    _emit(facts, category, "manufacturer", _ksp_cell(tags, "יצרן"),
          SOURCE_META, 0.85)

    if category == "cpu":
        _emit(facts, category, "series", _ksp_cell(tags, "מעבד"), SOURCE_META, 0.7)
        _emit(facts, category, "socket", _ksp_cell(tags, "תושבת"), SOURCE_META, 0.9)
        _emit(facts, category, "core_count", _ksp_cell(tags, "כמות ליבות"),
              SOURCE_META, 0.9)
        _emit(facts, category, "l3_cache_mb", _ksp_cell(tags, "זכרון מטמון"),
              SOURCE_META, 0.85)
        _emit(facts, category, "packaging", _ksp_cell(tags, "תכונות"),
              SOURCE_META, 0.8)
        _emit(facts, category, "generation",
              _ksp_generation(_ksp_cell(tags, "דור המעבד")), SOURCE_META, 0.8)
        return facts

    if category == "motherboard":
        _emit(facts, category, "socket", _ksp_cell(tags, "תושבת"), SOURCE_META, 0.9)
        _emit(facts, category, "chipset", _ksp_cell(tags, "ערכת שבבים"),
              SOURCE_META, 0.9)
        _emit(facts, category, "memory_type", _ksp_cell(tags, "סוג זכרון"),
              SOURCE_META, 0.9)
        form = _ksp_cell(tags, "גודל")
        if form == "Extended ATX":
            form = "EATX"
        _emit(facts, category, "form_factor", form, SOURCE_META, 0.9)
        link = _ksp_cell(tags, "קישוריות") or ""
        if "WiFi" in link or "Wi-Fi" in link:
            _emit(facts, category, "wireless", "Wi-Fi", SOURCE_META, 0.7)
        if "Ethernet" in link:
            _emit(facts, category, "ethernet", "Ethernet", SOURCE_META, 0.7)
        if "Bluetooth" in (_ksp_cell(tags, "תכונות") or ""):
            _emit(facts, category, "bluetooth", "Yes", SOURCE_META, 0.7)
        return facts

    if category == "memory":
        _emit(facts, category, "memory_type", _ksp_cell(tags, "סוג זכרון"),
              SOURCE_META, 0.9)
        _emit(facts, category, "speed_mhz", _ksp_cell(tags, "קצב העברת נתונים"),
              SOURCE_META, 0.9)
        _emit(facts, category, "form_factor", _ksp_cell(tags, "סוג"),
              SOURCE_META, 0.7)
        _emit_memory_kit(facts, category, _ksp_cell(tags, "גודל זכרון"),
                         SOURCE_META)
        _emit(facts, category, "color", _ksp_cell(tags, "צבע"), SOURCE_META, 0.7)
        if "RGB" in (_ksp_cell(tags, "תכונות") or ""):
            _emit(facts, category, "lighting", "RGB", SOURCE_META, 0.7)
        return facts

    if category == "gpu":
        _emit(facts, category, "chipset", _ksp_cell(tags, "כרטיס מסך"),
              SOURCE_META, 0.85)
        _emit(facts, category, "chip_manufacturer", _ksp_cell(tags, "סוג"),
              SOURCE_META, 0.7)
        _emit(facts, category, "memory_gb",
              _ksp_cell(tags, "זיכרון כרטיס מסך"), SOURCE_META, 0.9)
        _emit(facts, category, "color", _ksp_cell(tags, "צבע"), SOURCE_META, 0.7)
        return facts

    if category == "case":
        _emit(facts, category, "model", _ksp_cell(tags, "דגם"), SOURCE_META, 0.7)
        _emit(facts, category, "color", _ksp_cell(tags, "צבע"), SOURCE_META, 0.8)
        # `סוג` here is the board size ("Micro ATX", "Mini ITX"), which is the
        # motherboard-support field — NOT the tower class. The title parser
        # already refuses to read a bare board size as `type` for exactly this
        # reason (118/123 disagreements, Oct 2026 backtest).
        _emit_mb_form_factors(facts, category, _ksp_cell(tags, "סוג"), SOURCE_META)
        if "ללא" in (_ksp_cell(tags, "ואט") or ""):
            _emit(facts, category, "psu_included", "No", SOURCE_META, 0.8)
        lighting = _ksp_lighting(_ksp_cell(tags, "תכונות"))
        if lighting:
            _emit(facts, category, "lighting", lighting, SOURCE_META, 0.7)
        _emit_front_io(facts, category, _ksp_cell(tags, "חיבורים"), SOURCE_META)
        return facts

    if category == "psu":
        _emit(facts, category, "wattage_w", _ksp_cell(tags, "ואט"), SOURCE_META, 0.9)
        _emit(facts, category, "efficiency", _ksp_cell(tags, "נצילות"),
              SOURCE_META, 0.9)
        _emit(facts, category, "type", _ksp_cell(tags, "סוג ספק"), SOURCE_META, 0.8)
        _emit(facts, category, "fan_size_mm", _ksp_cell(tags, "גודל"),
              SOURCE_META, 0.7)
        _emit(facts, category, "color", _ksp_cell(tags, "צבע"), SOURCE_META, 0.7)
        features = _ksp_cell(tags, "תכונות") or ""
        if "Modular" in features:
            _emit(facts, category, "modular", "Full", SOURCE_META, 0.7)
        return facts

    if category == "storage":
        _emit(facts, category, "capacity_gb", _ksp_cell(tags, "נפח אחסון"),
              SOURCE_META, 0.9)
        _emit(facts, category, "form_factor", _ksp_cell(tags, "גודל HDD / SSD"),
              SOURCE_META, 0.8)
        _emit(facts, category, "cache_mb", _ksp_cell(tags, "זכרון מטמון"),
              SOURCE_META, 0.8)
        sub = _ksp_cell(tags, "קטלוג משני") or ""
        if "SSD" in sub:
            _emit(facts, category, "type", "SSD", SOURCE_META, 0.7)
        elif "קשיחים" in sub:
            _emit(facts, category, "type", "HDD", SOURCE_META, 0.7)
        features = _ksp_cell(tags, "תכונות") or ""
        rpm = re.search(r"(\d{4})\s*Rpm", features, re.I)
        if rpm:
            _emit(facts, category, "rpm", rpm.group(1), SOURCE_META, 0.8)
        _emit(facts, category, "warranty_years",
              _ksp_warranty_years(_ksp_cell(tags, "משך אחריות")), SOURCE_META, 0.8)
        return facts

    if category in ("cooler_air", "aio"):
        _emit(facts, category, "model", _ksp_cell(tags, "דגם"), SOURCE_META, 0.6)
        sockets = _ksp_cell(tags, "תושבת")
        if sockets:
            _emit(facts, category, "sockets", [sockets], SOURCE_META, 0.8)
        _emit(facts, category, "color", _ksp_cell(tags, "צבע"), SOURCE_META, 0.7)
        size, fans = _ksp_fan_size(_ksp_cell(tags, "גודל"))
        if size:
            if category == "aio":
                # "120x3" names three 120 mm fans on a 360 mm radiator.
                _emit(facts, category, "radiator_size_mm",
                      size * fans if fans else size, SOURCE_META, 0.8)
            else:
                _emit(facts, category, "fan_size_mm", size, SOURCE_META, 0.8)
                if fans:
                    _emit(facts, category, "fan_count", fans, SOURCE_META, 0.8)
        lighting = _ksp_lighting(_ksp_cell(tags, "תכונות"))
        if lighting:
            _emit(facts, category, "lighting", lighting, SOURCE_META, 0.7)
        return facts

    if category == "case_fan":
        _emit(facts, category, "model", _ksp_cell(tags, "דגם"), SOURCE_META, 0.6)
        _emit(facts, category, "size_mm", _ksp_cell(tags, "גודל"), SOURCE_META, 0.9)
        _emit(facts, category, "quantity", _ksp_cell(tags, "כמות יחידות באריזה"),
              SOURCE_META, 0.8)
        _emit(facts, category, "color", _ksp_cell(tags, "צבע"), SOURCE_META, 0.8)
        features = _ksp_cell(tags, "תכונות")
        if features:
            _emit(facts, category, "led", _ksp_lighting(features) or features,
                  SOURCE_META, 0.7)
        return facts

    if category == "accessories":
        kind = _KSP_ACCESSORY_TYPES.get(_ksp_cell(tags, "סוג") or "")
        if kind:
            _emit(facts, category, "accessory_type", kind, SOURCE_META, 0.9)
        _emit(facts, category, "color", _ksp_cell(tags, "צבע"), SOURCE_META, 0.6)
        return facts

    return facts


def parse_vendor_struct(category: str | None, listing: dict,
                        gaps: dict[str, int] | None = None) -> dict[str, list[Fact]]:
    """All Tier-1 facts for one listing."""
    meta = listing.get("vendor_meta") or {}
    facts = parse_detail_specs(category, meta.get("detail_specs"), gaps=gaps)
    for key, value in parse_meta_scalars(category, meta).items():
        facts.setdefault(key, []).extend(value)
    for key, value in parse_ksp_tags(category, meta).items():
        facts.setdefault(key, []).extend(value)
    for key, value in parse_cuts(category, meta.get("cuts")).items():
        facts.setdefault(key, []).extend(value)
    return facts
