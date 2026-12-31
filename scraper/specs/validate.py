"""
specs/validate.py — per-field validators + cross-field consistency.

Two layers:

1. `validate_fact(category, field, value)` — per-value sanity: type, enum,
   range (already applied during coercion) PLUS the semantic guards that used
   to be scattered through extractors.py (socket shapes, planar core counts,
   plausible memory speeds, board memory-max whitelist, Hebrew/promo junk).
   Returns a reason string when the value must be dropped, else None.

2. `cross_check(category, specs, sources)` — post-merge contradiction rules
   from the plan §6: chipset <-> socket <-> memory type, memory module math,
   CPU tray-without-cooler, and warn-only notes (GPU external power).
   The higher-tier field wins; the loser is nulled and every change is logged
   for the QA report. Nothing is silently flipped.
"""

from __future__ import annotations

import math
import re

from .ports import has_board_storage_interface
from .values import m2_slot_count
from . import chip_rules, schema
from .derive import expected_microarchitecture, zen_generation
from .witness import GPU_MEMORY_TYPES
from .schema import FieldSpec

# Tier preference for cross-field fights (lower number = stronger source).
# Mirrors merge.TIER_NAMES. Every source label the merge can write must be here:
# an unlisted label ranked 99, so until Oct 2026 a manufacturer-page socket lost
# a cross-check to a title-parsed chipset.
_TIER_ORDER = {"override": 0, "part_number": 0.25, "witness": 0.5, "reference": 1, "manufacturer": 1.5,
               "catalog": 1.75, "vendor": 2, "extracted": 2.5, "title": 3, "weak": 4}
# `derived:<rule>` values were inferred after the merge from other fields: they
# lose to every sourced value.
_DERIVED_RANK = 5

_SOCKET_SHAPE = re.compile(
    r"^(?:\d x )?(AM\d\+?|FM\d\+?|LGA\d{3,4}(?:-[0-9v]\d?)?|BGA\d+|sTR\d+|sTRX\d+|sWRX\d+"
    r"|TRX?\d{1,2}|SP\d+|G\d{1,2}|PGA\d+|Socket\s?[A-Z0-9]+)$",
    re.I,
)
_CHIPSET_SHAPE = re.compile(r"^[A-Za-z]{1,4}\d{2,4}[A-Za-z]{0,2}$")
# A GPU chip is a marketing name ("GeForce RTX 5070 Ti"), not a board chipset
# code, so it is checked as a name: a model number, no listing dump.
_GPU_CHIPSET_SHAPE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 .+\-]{1,31}$")

# Planar CPU core counts (a "7-core" CPU is always a parse error).
_PLANAR_CORES = frozenset({
    1, 2, 4, 6, 8, 10, 12, 14, 16, 18, 20, 22, 24, 28, 32, 36, 40, 44, 48,
    56, 60, 64, 72, 84, 96, 112, 128, 144, 192, 256,
})

# Board memory-maximum sizes worth accepting (GB). Anything else is a
# misparsed title ("2000", "1", "2"), not a memory limit.
_BOARD_MAX_MEM_GB = frozenset({
    16, 24, 32, 48, 64, 96, 128, 192, 256, 384, 512, 768, 1024, 1536, 2048,
    3072, 4096, 6144, 8192,
})

# Plausible memory clock steps (JEDEC + XMP/EXPO common values). 5066 is the
# G.Skill DDR4 XMP step (KSP 148642 "Ripjaws V ... 5066Mhz CL20"; audit
# 2026-11-12 RC-003): refused, the kit shipped DDR4-5066 with no speed.
_MEMORY_SPEEDS = frozenset({
    1066, 1333, 1600, 1866, 2133, 2400, 2666, 2800, 2933, 3000, 3200, 3333,
    3466, 3600, 3733, 3800, 4000, 4133, 4200, 4266, 4400, 4600, 4800, 5000, 5066,
    5200, 5400, 5600, 5800, 6000, 6200, 6400, 6600, 6800, 7000, 7200, 7400,
    7600, 7800, 8000, 8200, 8400, 8600, 8800, 9000, 9200, 9400, 9600, 9800,
    10000,
})

_HEBREW_OR_MOJIBAKE = re.compile(r"[\u0590-\u05FF\ufffd\u05f3]")
_PROMO_TEXT = re.compile(r"לחץ/י|לרכישה|מומלץ|לקרר")

# Standard fan sizes a mis-keyed "radiator" value is allowed to be read as.
_FAN_SIZES = frozenset({80, 92, 120, 135, 140, 150, 170, 200, 230})

# An Ethernet column holding a wireless marketing paragraph is a mis-mapping;
# a Bluetooth radio is never Ethernet.
_NOT_ETHERNET = re.compile(r"bluetooth", re.I)
_DISPLAY_CONNECTOR = re.compile(r"\b(?:HDMI|Display\s*Port|DVI(?:-[DI])?|VGA)\b", re.I)
_GPU_BUS = re.compile(
    r"\b(?:PCI(?:[- ]?E(?:xpress)?| Express)?|AGP|ISA|Thunderbolt|USB\s*4|OCuLink)\b", re.I
)

# The reference dataset occasionally leaks a GPU architecture into a CPU's
# microarchitecture ("RDNA 2, Codename", "Xe-LPG / Gen 12.7").
_GPU_ARCH = re.compile(r"\bRDNA\b|\bVega\b|\bNavi\b|\bXe-?LPG\b|\bGen\s?12\.?\d*\b", re.I)


def _looks_like_junk(text: str) -> bool:
    """Hebrew prose, mojibake, or Ivory promo copy that leaked into a spec."""
    if _HEBREW_OR_MOJIBAKE.search(text):
        return True
    return bool(_PROMO_TEXT.search(text))


# The largest case on sale is under 1 m on every side; "D=4450" is a typo.
_MAX_AXIS_MM = 1500
NO_SERIES_CLAIM = "names no product line"
SERIES_GENERIC = frozenset({"ssd", "hdd", "nas", "series", "iii", "ii", "i", "cache",
                             "enterprise", "video", "sas", "sata", "pcie", "24", "7"})


def storage_series_words(value: str) -> list[str]:
    """Words of a drive's series name, without bus, cache and capacity."""
    return [token for token in re.findall(r"[a-z0-9]+", value.casefold())
            if token not in SERIES_GENERIC
            and not re.fullmatch(r"\d+(gb|tb|mb|rpm|gbps|g)", token)]


def validate_fact(category: str | None, field: FieldSpec, value) -> str | None:
    """Return a drop-reason for `value`, or None when it is acceptable."""
    if value is None:
        return "null value"

    if field.type in ("int", "float"):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return f"expected a number, got {type(value).__name__}"
        if not math.isfinite(value):
            return f"{value} is not a finite number"
        if field.type == "int" and not (isinstance(value, int) and not isinstance(value, bool)):
            return f"expected an integer, got {value!r}"
        if field.lo is not None and value < field.lo:
            return f"{value} below minimum {field.lo}"
        if field.hi is not None and value > field.hi:
            return f"{value} above maximum {field.hi}"
    elif field.type == "bool":
        if not isinstance(value, bool):
            return f"expected a boolean, got {type(value).__name__}"
    elif field.type in ("str", "enum"):
        if not isinstance(value, str):
            return f"expected text, got {type(value).__name__}"
        if _looks_like_junk(value):
            return "content looks like Hebrew prose / mojibake / promo copy"
    elif field.type == "list_str":
        if not isinstance(value, (list, tuple)):
            return f"expected a list, got {type(value).__name__}"
        for token in value:
            if not isinstance(token, str):
                return f"expected text items, got {type(token).__name__}"
            if _looks_like_junk(token):
                return "content looks like Hebrew prose / mojibake / promo copy"
    elif field.type == "dict_int":
        if not isinstance(value, dict):
            return f"expected a map, got {type(value).__name__}"
        for token in value:
            if isinstance(token, str) and _looks_like_junk(token):
                return "content looks like Hebrew prose / mojibake / promo copy"
    else:
        if not isinstance(value, (str, list, dict)):
            return f"expected text, got {type(value).__name__}"
        for token in ([value] if isinstance(value, str)
                      else value if isinstance(value, list) else list(value)):
            if isinstance(token, str) and _looks_like_junk(token):
                return "content looks like Hebrew prose / mojibake / promo copy"

    if field.type == "enum" and field.enum and value not in field.enum:
        return f"{value!r} not in {field.enum}"

    # ---- semantic guards (the good parts of the old extractors heuristics) --
    if field.name == "m2_slots" and m2_slot_count(value) is None:
        return "no explicit M.2 slot count"
    if field.name == "socket" and isinstance(value, str):
        if not (category == "motherboard" and value == "On-board") and not _SOCKET_SHAPE.match(value.strip()):
            return f"socket {value!r} has an implausible shape"
    if field.name == "chipset" and isinstance(value, str):
        # Board chipsets are short codes ("B850"); GPU chips are chip names
        # ("GeForce RTX 5070"). Applying the board rule to both silently threw
        # away every multi-word GPU chipset — 87% of the GPU catalogue.
        # "SoC" is the honest value for soldered-mobile boards (no PCH).
        if value.strip() == "SoC":
            pass
        elif category == "motherboard":
            if not _CHIPSET_SHAPE.match(value.strip()):
                return f"chipset {value!r} has an implausible shape"
        elif category == "gpu":
            if not _GPU_CHIPSET_SHAPE.match(value.strip()):
                return f"GPU chipset {value!r} is not a chip name"
    if field.name == "core_count" and isinstance(value, int):
        if value not in _PLANAR_CORES:
            return f"core count {value} is not a planar CPU layout"
    if field.name == "thread_count" and isinstance(value, int):
        if value > 512:
            return f"thread count {value} is implausible"
    if field.name == "memory_max_gb" and isinstance(value, int):
        if category == "motherboard" and value not in _BOARD_MAX_MEM_GB:
            return f"board memory maximum {value}GB is not a real board limit"
    if field.name == "speed_mhz" and isinstance(value, int):
        if value not in _MEMORY_SPEEDS:
            return f"memory speed {value}MHz is not a JEDEC/XMP/EXPO rating"
    if field.name == "wattage_w" and isinstance(value, int):
        if value % 10:
            return f"wattage {value}W is not a standard PSU rating"
    if field.name == "manufacturer" and isinstance(value, str):
        # Brand names are short; a marketing/rating blurb that leaked into the
        # brand slot ("80 PLUS Gold (according to manufacturer, 115V)") is not.
        if len(value) > 32 or "(" in value or "," in value or "according to" in value.lower():
            return f"manufacturer {value!r} is not a brand name"
    if field.name == "capacity_gb" and category == "storage" and isinstance(value, int):
        # No internal consumer drive ships under 16GB; a smaller number is a
        # unit/parse error ("2 TB" extracted as 2).
        if value < 16:
            return f"storage capacity {value}GB is implausibly small"
    if field.name == "series" and category == "storage" and isinstance(value, str):
        # Fragments of a cleaned title ("III 512MB", "HDD 400GB", "III
        # 5400RPM") name a bus, a cache or a capacity, never a product line.
        if not storage_series_words(value):
            return f"storage series {value!r} {NO_SERIES_CLAIM}"
    if field.name == "dimensions_mm" and isinstance(value, str):
        if any(float(number) > _MAX_AXIS_MM for number in re.findall(r"\d+(?:\.\d+)?", value)):
            return f"dimensions {value!r} exceed any part on sale"
    if field.name == "ethernet" and isinstance(value, str):
        if _NOT_ETHERNET.search(value):
            return "ethernet value carries Bluetooth, so it is a wireless row"
    if category == "gpu" and field.name == "interface" and isinstance(value, str):
        if _DISPLAY_CONNECTOR.search(value) and not _GPU_BUS.search(value):
            return "GPU bus interface contains only display connector evidence"
    if category == "motherboard" and field.name == "storage_interface" and isinstance(value, list):
        text = " | ".join(str(part) for part in value)
        if not has_board_storage_interface(text):
            return "board storage interface contains only peripheral or display evidence"
    if field.name == "microarchitecture" and category == "cpu" and isinstance(value, str):
        if _GPU_ARCH.search(value):
            return f"microarchitecture {value!r} is a GPU architecture"
    if field.name == "form_factor" and category == "memory" and isinstance(value, str):
        if value.strip() not in ("DIMM", "SO-DIMM", "CAMM2"):
            return f"memory form factor {value!r} is not a module type"
    if field.name == "memory_type" and category == "gpu" and isinstance(value, str):
        # GDDR4 never shipped on a card ("4GD4" is plain DDR4); DDR6 is a
        # dropped G, not a standard (audit 2026-11-10 G).
        if value.strip().upper() not in GPU_MEMORY_TYPES:
            return f"GPU memory {value!r} is not a real memory standard"
    return None


# --------------------------------------------------------------------------
# Cross-field consistency (post-merge)
# --------------------------------------------------------------------------


def _tier_rank(sources: dict, field: str) -> float:
    label = sources.get(field, "")
    if label.startswith("derived:"):
        return _DERIVED_RANK
    return _TIER_ORDER.get(label, 99)


def cross_check(category: str | None, specs: dict, sources: dict,
                *, title_supported: frozenset[str] | set[str] = frozenset()) -> list[dict]:
    """Mutates `specs`/`sources` in place; returns the list of QA issues.

    Each issue: {"kind": "spec_conflict"|"spec_note", "field": ..., "detail":
    ..., "kept": ..., "dropped": ...}. Conflicts drop a value; notes are
    informational only (never change data). `title_supported` names the
    fields a product title agrees with (specs/witness.py): in a socket/chipset
    fight the side no title supports is dropped, whatever its tier.
    """
    issues: list[dict] = []

    def drop(field: str, reason: str, kept_field: str) -> None:
        issues.append({
            "kind": "spec_conflict",
            "field": field,
            # The other field supports the consistency decision; it is not
            # an answer to this field (24 cores does not mean 24 threads).
            "kept": None,
            "kept_field": kept_field,
            "kept_value": specs.get(kept_field),
            "detail": reason,
            "dropped": specs.get(field),
        })
        specs[field] = None
        sources.pop(field, None)

    if category == "motherboard":
        chipset = specs.get("chipset")
        info = schema.CHIPSET_INFO.get(str(chipset or "").upper())
        successor = schema.CHIPSET_INFO.get(f"{str(chipset or '').upper()}A")
        if (info and successor and specs.get("socket") and info[0] != specs.get("socket")
                and successor[0] == specs.get("socket")):
            # Vendors print the Ice Lake-SP PCH as plain "C621" (audit
            # 2026-11-10 M): on its own socket it is the A part, not a conflict.
            chipset = specs["chipset"] = f"{str(chipset).upper()}A"
            info = successor
        if info:
            known_socket, known_memory = info
            socket = specs.get("socket")
            if known_socket and socket and socket != known_socket:
                socket_backed = "socket" in title_supported
                chipset_backed = "chipset" in title_supported
                if socket_backed != chipset_backed:
                    socket_wins = socket_backed
                else:
                    socket_wins = _tier_rank(sources, "socket") <= _tier_rank(sources, "chipset")
                if socket_wins:
                    drop("chipset", f"chipset {chipset} implies socket {known_socket}", "socket")
                else:
                    drop("socket", f"socket {socket} contradicts chipset {chipset}", "chipset")
            memory = specs.get("memory_type")
            if known_memory and memory and memory != known_memory:
                if _tier_rank(sources, "memory_type") <= _tier_rank(sources, "chipset"):
                    drop("chipset", f"chipset {chipset} implies {known_memory}", "memory_type")
                else:
                    drop("memory_type", f"{memory} contradicts chipset {chipset}", "chipset")

    if category == "memory":
        count, size, total = (specs.get("module_count"), specs.get("module_size_gb"),
                              specs.get("total_gb"))
        if count and size:
            computed = count * size
            if total is None:
                specs["total_gb"] = computed
                sources["total_gb"] = "derived:memory.module_arithmetic"
            elif total != computed:
                modules_rank = max(_tier_rank(sources, "module_count"),
                                   _tier_rank(sources, "module_size_gb"))
                if modules_rank <= _tier_rank(sources, "total_gb"):
                    issues.append({
                        "kind": "spec_conflict", "field": "total_gb",
                        "kept": computed,
                        "rule": "memory.module_arithmetic",
                        "detail": f"{count}x{size}GB = {computed}GB, not {total}GB",
                        "dropped": total,
                    })
                    specs["total_gb"] = computed
                    sources["total_gb"] = sources.get("module_count", "vendor")
                else:
                    drop("total_gb", f"{count}x{size}GB != {total}GB", "module_count")

        speed, cas, volts = specs.get("speed_mhz"), specs.get("cas_latency"), specs.get("voltage_v")
        if (specs.get("memory_type") == "DDR5" and not specs.get("registered") and speed and cas and volts
                and speed >= 6000 and cas <= 40 and volts <= 1.2):
            # The page printed the SPD default (1.1V). No kit runs an XMP / EXPO
            # profile this tight on it, so the tested voltage is unknown.
            drop("voltage_v", f"{volts}V is the default, not the DDR5-{speed} CL{cas} profile", "speed_mhz")

    if category == "storage":
        interface = str(specs.get("interface") or "")
        nvme_interface = bool(re.search(r"\bnvme\b|pcie", interface, re.I))
        sata_interface = bool(re.search(r"\bsata\b", interface, re.I))

        def drop_weaker(left: str, right: str, detail: str,
                            *, prefer: str | None = None) -> None:
                """Drop the contradictory claim, retaining the stronger source."""
                if specs.get(left) is None or specs.get(right) is None:
                    return
                left_rank, right_rank = _tier_rank(sources, left), _tier_rank(sources, right)
                if left_rank < right_rank:
                    keep = left
                    drop(right, detail, keep)
                elif right_rank < left_rank:
                    keep = right
                    drop(left, detail, keep)
                else:
                    keep = prefer or right
                    drop(left if keep == right else right, detail, keep)
                if specs.get("interface") is None and specs.get("pcie_gen") is not None and (
                        sources.get("pcie_gen", "").startswith("derived:storage.interface_")):
                    drop("pcie_gen", "PCIe generation depends on discarded interface",
                         keep if keep != "interface" else "type")

        if nvme_interface and specs.get("nvme") is False:
                drop_weaker("nvme", "interface",
                            "NVMe/PCIe interface contradicts nvme=false",
                            prefer="interface")
        if sata_interface and specs.get("nvme") is True:
                drop_weaker("nvme", "interface",
                            "SATA interface contradicts nvme=true",
                            prefer="interface")
        if nvme_interface and specs.get("type") == "HDD":
                drop_weaker("type", "interface",
                            "NVMe/PCIe storage is solid-state, not HDD",
                            prefer="interface")
        if specs.get("nvme") is True and specs.get("type") == "HDD":
                drop_weaker("type", "nvme",
                            "NVMe storage is solid-state, not HDD",
                            prefer="nvme")

    if category == "cpu":
        cores, threads = specs.get("core_count"), specs.get("thread_count")
        if isinstance(cores, int) and isinstance(threads, int) and threads < cores:
            # A core runs at least one thread. The weaker source goes; on a tie
            # the thread count (the field retailers mistype more).
            detail = f"{threads} threads < {cores} cores"
            if _tier_rank(sources, "core_count") <= _tier_rank(sources, "thread_count"):
                drop("thread_count", detail, "core_count")
            else:
                drop("core_count", detail, "thread_count")

    if category == "cpu" and specs.get("packaging") == "tray" and specs.get("includes_cooler"):
        drop("includes_cooler", "tray CPUs never include a cooler", "packaging")

    if category == "cpu" and specs.get("microarchitecture"):
        # Note only: the lineup rule is strong enough to contradict a source
        # (the reference dataset lists a Threadripper 7960X as Zen 2), but a
        # wrong reference value is a data question, not something to silently
        # overwrite here.
        expected = expected_microarchitecture(specs.get("model"))
        admitted, implied = zen_generation(specs["microarchitecture"]), zen_generation(expected)
        if admitted and implied and admitted != implied:
            issues.append({
                "kind": "spec_note", "field": "microarchitecture",
                "detail": f"{specs['microarchitecture']} contradicts "
                          f"{specs.get('model')} ({expected})",
            })

    if category == "gpu":
        chip_rules.correct_gpu(specs, sources)
        tdp = specs.get("tdp_w")
        if isinstance(tdp, int) and tdp > 75 and not specs.get("external_power"):
            issues.append({
                "kind": "spec_note", "field": "external_power",
                "detail": f"{tdp}W card with no external power info",
            })

    if category in ("cooler_air", "cooling_other"):
        # An air cooler is never water-cooled and has no radiator. Vendor
        # detail rows keyed "aio"/"size" used to flip these (Sep 2026: a
        # Thermalright Peerless Assassin shipped as water_cooled=true with a
        # "120mm radiator").
        if specs.get("water_cooled"):
            drop("water_cooled", "an air cooler is not water-cooled", "category")
        radiator = specs.get("radiator_size_mm")
        if radiator is not None:
            if specs.get("fan_size_mm") is None and int(radiator) in _FAN_SIZES:
                specs["fan_size_mm"] = int(radiator)
                sources["fan_size_mm"] = sources.get("radiator_size_mm", "vendor")
            drop("radiator_size_mm", "an air cooler has no radiator", "category")

    if category == "aio" and specs.get("water_cooled") is False:
        drop("water_cooled", "an AIO is water-cooled by definition", "category")

    if category == "psu":
        watts, connectors = specs.get("wattage_w"), specs.get("pcie8_connectors")
        if isinstance(watts, int) and isinstance(connectors, int) and connectors > watts // 150:
            issues.append({
                "kind": "spec_note", "field": "pcie8_connectors",
                "detail": f"{connectors} PCIe 8-pin connectors for a {watts}W unit",
            })

    return issues


def revalidate_derived(category: str | None, specs: dict, sources: dict) -> list[dict]:
    """Validate rule output as data, not as trusted input.

    Inference runs after merging, so inferred values did not pass through
    ``merge_facts``.  Re-run the same field validators and remove any value
    that a schema change or an arithmetic edge case makes invalid.
    """
    issues: list[dict] = []
    for field, source in list(sources.items()):
        if not source.startswith("derived:") or specs.get(field) is None:
            continue
        field_spec = schema.field_map(category).get(field)
        reason = validate_fact(category, field_spec, specs[field]) if field_spec else "unknown field"
        if reason:
            issues.append({
                "kind": "spec_conflict", "field": field,
                "detail": f"derived value rejected: {reason}",
                "dropped": specs[field],
            })
            specs[field] = None
            sources.pop(field, None)
    return issues


def fill_derived(category: str | None, specs: dict, sources: dict) -> None:
    """Fill fields that follow logically from higher-priority ones.

    Only unambiguous inferences (the socket/memory map excludes LGA1700,
    which really does ship in both DDR4 and DDR5 flavors). Marked with the
    `vendor` tier and a `derived:` source so provenance stays honest.
    """
    if category != "motherboard":
        return
    if not specs.get("memory_type") and specs.get("socket"):
        # SOCKET_MEMORY keys keep vendor casing ("sTR5", "sWRX8"); look up
        # case-insensitively or mixed-case server sockets never fill.
        memory_by_upper = {key.upper(): val for key, val in schema.SOCKET_MEMORY.items()}
        memory = memory_by_upper.get(str(specs["socket"]).upper())
        if memory and str(specs["socket"]).upper() != "LGA1700":
            specs["memory_type"] = memory
            sources["memory_type"] = "derived:motherboard.socket_memory"
