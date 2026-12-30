"""
specs/values.py — typed coercion at the resolver boundary.

Every resolver returns *typed* values (int/float/bool/str/list/dict) in the
schema's canonical unit. This module is the one place that knows how to turn
vendor text ("155 mm", "25.6 dB", "1.4V", "2 x 16GB", "yes") into those
values, and it never guesses: text with no number is invalid, not zero.

Anything that cannot be coerced to the field's declared type is DROPPED
(InvalidValue) — validators then check ranges/enums. Contract:

    coerce(field, raw) -> typed value      (raises InvalidValue)
    parse_* helpers are unit-aware flavours resolvers use directly.
"""

from __future__ import annotations

import math
import re

from .schema import FieldSpec, field_map


class InvalidValue(ValueError):
    """Raised when a raw value cannot be represented as the field's type."""


# Vendor placeholders meaning "no data" — never a spec value.
PLACEHOLDERS = frozenset({
    "", "-", "--", "---", "—", "...", "n/a", "na", "none", "null", "unknown",
    "not available", "no info", "no information", "not applicable",
    "לא ידוע", "לא זמין", "אין מידע",
})

_TRUE = frozenset({"yes", "y", "true", "1", "included", "with", "ja", "כן", "יש"})
_FALSE = frozenset({"no", "n", "false", "0", "not included", "without", "nein", "לא", "אין"})

# Strip a trailing unit token glued to a number ("155mm", "1.4V", "25.6 dB",
# "6000MT/s", "2.5\""). The number itself comes first.
_UNIT_TAIL = re.compile(
    r"(?i)(mm|cm|kg|gb|tb|mb|kb|ghz|mhz|khz|hz|rpm|dba|db|volts?|v|watts?|w|"
    r"amps?|a|cfm|mmh2o|liters?|litres?|l|inch(es)?|in|ns|ms|mt/s|bps|gb/s|"
    r"dimm|slots?|pins?|ס[\"״]?מ|מ[\"״]?מ)\b\.?$"
)
_NUM = re.compile(r"\d+(?:[.,]\d+)?")
_PURE_NUMBER = re.compile(r"\s*\d+(?:[.,]\d+)?\s*")
# Placeholder cells also arrive dressed up: "None.", "N/A.", "‏None" (RLM).
_PLACEHOLDER_STRIP_RE = re.compile(r"[\u200b-\u200f\ufeff]")
_THOUSANDS_RE = re.compile(r"(?<=\d),(?=\d{3}(?!\d))")
_RANGE_RE = re.compile(r"\d\s*[-–—]\s*-?\d")
_SIGNED_NUM = re.compile(r"(?<![\d.,])-?\d+(?:[.,]\d+)?")


def _de_thousands(text: str) -> str:
    """'10,000' / '2,000,000' -> '10000' / '2000000' (comma = thousands mark,
    the vendor_struct convention); a lone decimal comma ('1,5') is untouched."""
    return _THOUSANDS_RE.sub("", text)


def _placeholder_key(text: str) -> str:
    return _PLACEHOLDER_STRIP_RE.sub("", text).strip().strip(" ,;.").lower()


def is_placeholder(value) -> bool:
    """True for vendor 'no data' cells and empty values."""
    if value is None:
        return True
    if isinstance(value, str):
        return _placeholder_key(value) in PLACEHOLDERS
    return False


def strip_unit(text: str) -> str:
    """Remove trailing unit tokens and 'Label: ' prefixes from a value.

    Units are declared in the field NAME, so a unit suffix is noise here.
    """
    text = str(text).strip().replace("\u00a0", " ")
    head, sep, tail = text.partition(":")
    if sep and tail.strip():
        text = tail.strip()
    elif sep and head.strip():
        text = head.strip()
    for _ in range(3):
        stripped = _UNIT_TAIL.sub("", text).strip()
        if stripped == text:
            break
        text = stripped
    return text


def first_number(value) -> float | None:
    """First numeric token in `value`, or None when there is none.

    A range ("1.2-1.35", "16-18") is ambiguous for a single-valued field, so
    it yields None rather than a guessed endpoint (dedicated range cells go
    through parse_range). A leading minus is kept ("-65W" -> -65, which the
    schema range check then rejects); thousands commas are removed
    ("10,000" -> 10000) while a lone decimal comma stays decimal ("1,5")."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            number = float(value)
        except OverflowError:
            return None
        return number if math.isfinite(number) else None
    if value is None:
        return None
    text = str(value)
    if _RANGE_RE.search(text):
        return None
    text = _de_thousands(text)
    if _PURE_NUMBER.fullmatch(text):
        text = text.replace(",", ".")
    match = _SIGNED_NUM.search(text)
    if not match:
        return None
    try:
        return float(match.group(0).replace(",", "."))
    except ValueError:
        return None


# Storage/memory sizes arrive with the unit glued on ("2TB", "1.92TB"). The
# field name declares the unit, so strip_unit() removes the token — but the
# magnitude must be scaled FIRST, or a 2TB drive ships as 2GB (the Sep 2026
# audit found ~800 storage capacities dropped by the <16GB sanity rule for
# exactly this reason).
_TB_RE = re.compile(r"(?i)\d(?:[.,]\d+)?\s*tb\b")
_GB_FIELD_RE = re.compile(r"_gb$")
TB_IN_GB = 1000


def gb_magnitude(value) -> float | None:
    """Gigabytes in a size value: '2TB' -> 2000.0, '512GB' -> None (already GB)."""
    if not isinstance(value, str):
        return None
    if not _TB_RE.search(str(value)):
        return None
    number = first_number(str(value))
    return None if number is None else number * TB_IN_GB


MEMORY_KIT_FIELDS = frozenset({"total_gb", "module_count", "module_size_gb"})
_MEMORY_KIT_RE = re.compile(r"(?i)(?<![\d.])(\d{1,2})\s*[x×*]\s*(\d{1,4})\s*gb")
_MEMORY_KIT_ALT_RE = re.compile(r"(?i)(?<![\d.])(\d{1,4})\s*gb\s*[x×*]\s*(\d{1,2})(?![\d.])")
_MEMORY_KIT_HINT_RE = re.compile(r"(?i)\d\s*(?:gb\s*)?[x×*]\s*\d")


def memory_kit_dimensions(value) -> tuple[int, int] | None:
    """Explicit (count, GB per module); absent notation is not a quantity.

    Ambiguous, unitless or self-contradictory kits raise InvalidValue so no
    consumer can rescue an unrelated number from the same cell/quote.
    """
    if not isinstance(value, str):
        return None
    text = value
    if re.search(r"\b(?:not|no|without|max(?:imum)?|up\s+to)\b|לא|ללא", text, re.I):
        raise InvalidValue("negative/qualified memory capacity")
    matches = [(m, int(m.group(1)), int(m.group(2))) for m in _MEMORY_KIT_RE.finditer(text)]
    matches += [(m, int(m.group(2)), int(m.group(1))) for m in _MEMORY_KIT_ALT_RE.finditer(text)]
    if not matches:
        if _MEMORY_KIT_HINT_RE.search(text):
            raise InvalidValue("memory kit lacks an explicit GB unit")
        return None
    if len(matches) != 1:
        raise InvalidValue("ambiguous memory kit")
    match, count, module = matches[0]
    if text[match.end():match.end() + 1].isalpha():
        raise InvalidValue("GB fragment is not a memory capacity unit")
    remaining = text[:match.start()] + text[match.end():]
    declared = [int(v) for v in re.findall(r"(?i)(?<![\w.])(\d{1,4})\s*gb\b", remaining)]
    if any(total != count * module for total in declared):
        raise InvalidValue("printed memory total contradicts kit arithmetic")
    fields = field_map("memory")
    to_int(count, fields["module_count"].lo, fields["module_count"].hi)
    to_int(module, fields["module_size_gb"].lo, fields["module_size_gb"].hi)
    return count, module


def _number_to_float(token: str) -> float | None:
    try:
        return float(token.replace(",", "."))
    except ValueError:
        return None


def _finite_number(value, original) -> float:
    """float() of a numeric input, or InvalidValue (never OverflowError:
    callers like canonicalize_filter_values catch only InvalidValue)."""
    try:
        number = float(value)
    except (OverflowError, ValueError):
        raise InvalidValue(f"not a finite number: {original!r}") from None
    if not math.isfinite(number):
        raise InvalidValue(f"not a finite number: {original!r}")
    return number


def to_int(value, lo: float | None = None, hi: float | None = None) -> int:
    """Integer coercion. 12.0 -> 12, 2.5 -> invalid (never silently halved)."""
    if isinstance(value, bool):
        raise InvalidValue(f"bool is not an int: {value!r}")
    if isinstance(value, (list, tuple, dict, set, frozenset)):
        raise InvalidValue(f"not an int: {value!r}")
    if isinstance(value, (int, float)):
        number = _finite_number(value, value)
    else:
        number = first_number(strip_unit(value))
    if number is None:
        raise InvalidValue(f"no number in {value!r}")
    rounded = round(number)
    if abs(number - rounded) > 0.01:
        raise InvalidValue(f"not an integer: {value!r}")
    result = int(rounded)
    if lo is not None and result < lo:
        raise InvalidValue(f"{result} below minimum {lo}")
    if hi is not None and result > hi:
        raise InvalidValue(f"{result} above maximum {hi}")
    return result


def to_float(value, lo: float | None = None, hi: float | None = None) -> float:
    if isinstance(value, bool):
        raise InvalidValue(f"bool is not a float: {value!r}")
    if isinstance(value, (list, tuple, dict, set, frozenset)):
        raise InvalidValue(f"not a float: {value!r}")
    if isinstance(value, (int, float)):
        number = _finite_number(value, value)
    else:
        number = first_number(strip_unit(value))
    if number is None:
        raise InvalidValue(f"no number in {value!r}")
    if lo is not None and number < lo:
        raise InvalidValue(f"{number} below minimum {lo}")
    if hi is not None and number > hi:
        raise InvalidValue(f"{number} above maximum {hi}")
    return round(float(number), 3)


def to_bool(value) -> bool:
    if isinstance(value, (list, tuple, dict, set, frozenset)):
        raise InvalidValue(f"not a boolean: {value!r}")
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        if value in (0, 1):
            return bool(value)
        raise InvalidValue(f"non-boolean number {value!r}")
    text = str(value).strip().lower()
    if text in _TRUE:
        return True
    if text in _FALSE:
        return False
    # Negation outranks the affirmative word it negates: "not included in
    # box" / "not true" must not read True via the word after "not".
    if re.match(r"(not|no|never)\s+\w", text) or text.startswith("לא "):
        return False
    if re.search(r"\b(yes|true|included|includes)\b", text):
        return True
    if re.search(r"\b(no|false|none)\b", text):
        return False
    raise InvalidValue(f"not a boolean: {value!r}")


MAX_STR = 120


def to_str(value) -> str:
    # Structural garbage (list/dict/set) is dropped, never stringified into
    # a shipped spec value ("['Ryzen']" as a model name).
    if isinstance(value, (list, tuple, dict, set, frozenset)):
        raise InvalidValue(f"not a string: {value!r}")
    text = re.sub(r"\s+", " ", str(value).replace("\ufffd", " ")).strip(" ,;.")
    text = _PLACEHOLDER_STRIP_RE.sub("", text).strip()
    if not text or _placeholder_key(text) in PLACEHOLDERS:
        raise InvalidValue(f"empty string: {value!r}")
    if len(text) > MAX_STR:
        raise InvalidValue(f"string too long ({len(text)}): {value!r}")
    return text


# Shape of a manufacturer part number rather than a model name —
# "100-1000001084WOF", "MZ-V9P2T0BW", "SR3XW". Deliberately narrow, because
# a false positive demotes a real model name:
#   - no spaces (vendor names are written with spaces: "Ryzen 7 9800X3D");
#   - either a separated code whose later groups are 4+ characters (so
#     "100-1000001084WOF" matches while board-style names like "B650M-A"
#     survive: the trailing group is 1 character) or one unbroken run of 10+.
_PART_NUMBER_SEP_RE = re.compile(r"^[A-Z0-9]{2,}(?:[-/][A-Z0-9]{4,}){1,3}$", re.I)
_PART_NUMBER_LONG_RE = re.compile(r"^[A-Z0-9]{10,}$", re.I)


def looks_like_part_number(value) -> bool:
    """True when a `model`-shaped string is really a manufacturer code.

    Why this exists (Sep 2026): Ivory's product pages put the manufacturer
    part number in their "דגם" (model) row — a Ryzen 7 9800X3D page carries
    "100-1000001084WOF". That vendor-tier fact outranked the title-derived
    lineup name, so the site showed "model: 100-1000001084WOF", and the
    product's identity key flipped from model:cpu:ryzen79800x3d-tray to
    sku:cpu:100000001084-tray (the golden fixture caught exactly that).
    Used by merge.py to order a name ahead of a code for the `model` field.

    Errs toward False: a value that could plausibly be a name is left alone.
    """
    if not isinstance(value, str):
        return False
    text = value.strip()
    if not text or " " in text:
        return False
    if _PART_NUMBER_SEP_RE.match(text):
        return True
    return bool(_PART_NUMBER_LONG_RE.match(text))


# Callers strip each piece and drop empties, so spaces need no matching here.
_LIST_SPLIT_RE = re.compile(r"[,;|]|\s\s")


def _split_list(value) -> list[str]:
    if isinstance(value, (list, tuple)):
        parts: list[str] = []
        for v in value:
            # Structural elements (dicts, nested lists, bools) are dropped,
            # never stringified into spec values ("{'HDMI': 2}", "True").
            if isinstance(v, bool) or not isinstance(v, (str, int, float)):
                continue
            # One vendor ships the list as tokens, another comma-glues it
            # into a single cell ("ATX, Micro ATX, Mini ITX"); splitting
            # inside elements makes both spellings converge instead of
            # recording 500 phantom conflicts per run (Sep 2026).
            parts.extend(_LIST_SPLIT_RE.split(str(v)))
    else:
        parts = _LIST_SPLIT_RE.split(str(value))
    return [p.strip() for p in parts if p and p.strip()]


def to_list_str(value) -> list[str]:
    items: list[str] = []
    for part in _split_list(value):
        try:
            cleaned = to_str(part)
        except InvalidValue:
            continue
        if cleaned not in items:
            items.append(cleaned)
    if not items:
        raise InvalidValue(f"empty list: {value!r}")
    return items[:16]


def to_dict_int(value) -> dict[str, int]:
    """GPU-style output maps: {'DisplayPort 1.4a': 3} from a dict or from
    '3x DisplayPort 1.4a, 1x HDMI 2.1'."""
    out: dict[str, int] = {}
    if isinstance(value, dict):
        for key, raw in value.items():
            try:
                out[str(key).strip()] = int(to_int(raw, 0, 99))
            except InvalidValue:
                continue
    else:
        for part in _split_list(value):
            match = re.match(r"(?i)^(\d+)\s*x\s*(\S.*)$", part.strip())
            if match:
                out[match.group(2).strip()] = int(match.group(1))
                continue
            try:
                out[to_str(part)] = 1
            except InvalidValue:
                continue
    if not out:
        raise InvalidValue(f"empty output map: {value!r}")
    return out


def parse_range(value) -> tuple[float, float] | None:
    """'600-1500 RPM' / '650 - 2000' / [650, 2000] -> (min, max).

    Zero is a real endpoint (rpm_min allows 0), negatives keep their sign,
    and thousands commas are marks, not decimals ('1,000-2,000')."""
    if isinstance(value, (list, tuple)) and len(value) >= 2:
        try:
            return float(value[0]), float(value[1])
        except (TypeError, ValueError, OverflowError):
            return None
    tokens = _SIGNED_NUM.findall(_de_thousands(str(value or "")))
    numbers = [n for n in (_number_to_float(t) for t in tokens) if n is not None]
    if len(numbers) >= 2:
        return min(numbers[0], numbers[-1]), max(numbers[0], numbers[-1])
    if len(numbers) == 1:
        return numbers[0], numbers[0]
    return None


# A slot count is an integer under a count label, or a quantity attached
# directly to M.2. PCIe generations, lane widths and drive lengths are not counts.
_M2_NUMBER = re.compile(r"^\s*(\d{1,2}(?:\s*\+\s*\d{1,2})*)\s*(?:\(|$)")
_M2_SLOT_COUNT_LABEL = re.compile(r"^\s*(?:(\d{1,2})\s+(?:slots?|חריצים|חריצי|חריץ)\b|חריץ\s+אחד\b)", re.I)
_M2_LEADING_QUANTITY = re.compile(r"^\s*(\d{1,2})\s*[x×]\s*M\.?2\b", re.I)
_M2_TRAILING_QUANTITY = re.compile(r"^\s*M\.?2\s*[x×]\s*(\d{1,2})(?![\w.])", re.I)
_M2_SLOT_TYPE = re.compile(r"^\s*(PCIe\s*\d\.\d|SATA)\b", re.I)


def m2_slot_count(value) -> int | None:
    """Project a labelled total, an explicit sum or disjoint counted slot types."""
    entries = value if isinstance(value, (list, tuple)) else [value]
    explicit_totals = set()
    typed_slots = {}
    for entry in entries:
        cell = str(entry).strip()
        if match := _M2_NUMBER.match(cell):
            parts = [int(part) for part in match[1].split("+")]
            explicit_totals.add(sum(parts))
        elif match := _M2_SLOT_COUNT_LABEL.match(cell):
            explicit_totals.add(int(match[1] or 1))
        elif match := _M2_TRAILING_QUANTITY.match(cell):
            explicit_totals.add(int(match[1]))
        elif match := _M2_LEADING_QUANTITY.match(cell):
            slot_type = _M2_SLOT_TYPE.match(cell[match.end():])
            kind = "".join(slot_type[1].lower().split()) if slot_type else ""
            typed_slots[cell.casefold()] = (kind, int(match[1]))
    kinds = {kind for kind, _ in typed_slots.values() if kind}
    if len(typed_slots) > 1 and len(kinds) != len(typed_slots):
        return None
    typed_total = sum(count for _, count in typed_slots.values())
    if len(explicit_totals) > 1:
        return None
    if explicit_totals:
        result = next(iter(explicit_totals))
        if typed_total > result:
            return None
    elif typed_slots:
        result = typed_total
    else:
        return None
    return result if 0 <= result <= 24 else None


# Unit suffixes are stripped by to_int/to_float — but a *convertible* suffix
# must scale, not vanish ("512MB" in a GB field is 0.512GB, not 512GB;
# "12 ס\"מ" is a 120mm fan). Families key off the field-name suffix, since
# units live there (capacity_gb, fan_size_mm, weight_g, voltage_v, *_mhz).
_UNIT_FACTORS: dict[str, dict[str, float]] = {
    "capacity": {"kb": 1e-6, "mb": 0.001, "gb": 1.0, "tb": 1000.0,
                 "kib": 1024.0**-3, "mib": 1024.0**-2, "gib": 1024.0**-1, "tib": 1024.0},
    "mass": {"mg": 0.001, "g": 1.0, "kg": 1000.0},
    "length": {"mm": 1.0, "מ\"מ": 1.0, "cm": 10.0, "ס\"מ": 10.0, "ס״מ": 10.0,
               "m": 1000.0, "inch": 25.4, "in": 25.4},
    "voltage": {"mv": 0.001, "v": 1.0, "kv": 1000.0},
    # Frequencies convert through Hz (the three families share one map; the
    # field's own suffix picks the target base below).
    "frequency": {"hz": 1.0, "khz": 1e3, "mhz": 1e6, "ghz": 1e9},
}
# Field-family -> (group, divisor): the value in group-base units divided by
# the field unit's size in group-base units ("256MB" on cache_mb is base 0.256
# GB / 0.001 = 256; "500g" on weight_kg is 500 g / 1000 = 0.5 kg).
_UNIT_GROUP_BASE = {
    "capacity": ("capacity", 1.0),
    "capacity_mb": ("capacity", 0.001),
    "mass": ("mass", 1.0),
    "mass_kg": ("mass", 1000.0),
    "length": ("length", 1.0),
    "voltage": ("voltage", 1.0),
    "frequency_mhz": ("frequency", 1e6),
    "frequency_ghz": ("frequency", 1e9),
    "frequency_hz": ("frequency", 1.0),
}
_UNIT_TOKEN_RE = re.compile(
    r"^(-?[\d][\d.,]*)\s*(kb|mb|gb|tb|kib|mib|gib|tib|mg|kg|mm|cm|ס[\"״]?מ|מ[\"״]?מ|"
    r"inch|in|mv|kv|khz|mhz|ghz|hz|v|g|m)\s*\.?$",
    re.I,
)


def _field_unit_family(field: FieldSpec) -> str | None:
    name = field.name
    if name.endswith("_gb"):
        return "capacity"
    if name.endswith("_mb"):
        return "capacity_mb"
    if name.endswith("_mm"):
        return "length"
    if name.endswith("_mhz"):
        return "frequency_mhz"
    if name.endswith("_ghz"):
        return "frequency_ghz"
    if name.endswith("_hz"):
        return "frequency_hz"
    if name.endswith("_v"):
        return "voltage"
    if name.endswith("_kg"):
        return "mass_kg"
    if name == "weight_g":
        return "mass"
    return None


def _scaled_unit_value(value, field: FieldSpec) -> float | None:
    """Number scaled from its stated unit into the field's unit, or None when
    the value carries no convertible unit suffix. A stated unit from another
    family ("512MB" on a gram field) is a wrong-unit claim: InvalidValue."""
    if not isinstance(value, str):
        return None
    match = _UNIT_TOKEN_RE.match(value.strip())
    if not match:
        return None
    unit = match.group(2).lower().replace("״", '"')
    family = _field_unit_family(field)
    number = _number_to_float(_de_thousands(match.group(1)))
    if number is None:
        return None
    for fam, factors in _UNIT_FACTORS.items():
        if unit in factors:
            group = _UNIT_GROUP_BASE.get(family) if family else None
            if group is not None and group[0] == fam:
                return number * factors[unit] / group[1]
            raise InvalidValue(f"unit {unit!r} does not belong to field {field.name!r}")
    return None


def coerce(field: FieldSpec, value, category: str | None = None):
    """Convert `value` to the field's declared type, applying canonical
    forms and enum checks. Raises InvalidValue so callers drop + count."""
    from .canon import canonicalize

    if is_placeholder(value):
        raise InvalidValue(f"placeholder value: {value!r}")
    value = canonicalize(field, value, category)
    if is_placeholder(value):
        raise InvalidValue(f"placeholder after canonicalization: {value!r}")

    if category == "memory" and field.name in MEMORY_KIT_FIELDS:
        kit = memory_kit_dimensions(value)
        if kit is not None:
            count, module = kit
            roles = {"module_count": count, "module_size_gb": module,
                     "total_gb": count * module}
            return to_int(roles[field.name], field.lo, field.hi)

    # A TB value in a _gb field is a unit conversion, not a parse: 2TB -> 2000.
    if _GB_FIELD_RE.search(field.name):
        scaled = gb_magnitude(value)
        if scaled is not None:
            return to_int(scaled, field.lo, field.hi) if field.type == "int" \
                else to_float(scaled, field.lo, field.hi)
    # Any other stated convertible unit scales the same way ("512MB" ->
    # 0.512GB -> rejected below range, never shipped as 512GB; "0.5kg" ->
    # 500g; a foreign-family unit is a wrong-unit claim -> InvalidValue).
    if field.type in ("int", "float"):
        scaled = _scaled_unit_value(value, field)
        if scaled is not None:
            return to_int(scaled, field.lo, field.hi) if field.type == "int" \
                else to_float(scaled, field.lo, field.hi)
    if field.type == "int":
        return to_int(value, field.lo, field.hi)
    if field.type == "float":
        return to_float(value, field.lo, field.hi)
    if field.type == "bool":
        return to_bool(value)
    if field.type == "list_str":
        return to_list_str(value)
    if field.type == "dict_int":
        return to_dict_int(value)

    text = to_str(value)
    if field.name == "color" and (text.casefold() in _TRUE or text.casefold() in _FALSE):
        raise InvalidValue(f"boolean token in color: {value!r}")
    if field.type == "enum" and field.enum:
        for allowed in field.enum:
            if text.lower() == allowed.lower():
                return allowed
        raise InvalidValue(f"{text!r} not in enum {field.enum}")
    return text
