"""Facts a maker prints in its own part number: memory kits and fan packs.

A kit's part number spells its generation, speed, timing, size and often its
colour: CMK32GX5M2B6000C36W is a Vengeance (no lighting) 2x16GB DDR5-6000 CL36
in white. The number belongs to one exact kit, so it beats a family page or a
reference row that mixes the kit's colours; a reviewed override still wins.

Each pattern matches the whole code. A code that does not match, or a letter
that is not listed here, states nothing.
"""

from __future__ import annotations

import re

from .merge import TIER_PART_CODE, Fact

SOURCE = "part_number"

_CORSAIR = re.compile(
    r"CM([A-Z])(\d{1,3})G(S?)X([45])M([1248])[A-Z](\d{4})([CZ])(\d{2})([A-Z]?)")
_GSKILL_DDR5 = re.compile(r"(?:F5-?)?(\d{4})[A-Z](\d{2})\d{2}[A-Z](\d{2})G([A-Z])([1248])-?.*")
_GSKILL_DDR4 = re.compile(r"F4-?(\d{4})C(\d{2})([SDQ])-?(\d{1,3})G.*")
_KINGSTON_FURY = re.compile(
    r"KF([45])(\d{2})(C|S)(\d{2})(?:BB|BW|RB|RW|RS|IB)[A-Z0-9]*?(?:K([248]))?-(\d{1,3})")
_ADATA_XPG = re.compile(r"AX([45])C?U(\d{4})C(\d{2})(\d{2})G-([SDC])([A-Z]+)")
_ADATA_XPG_DDR4 = re.compile(r"AX4U(\d{4})0?0?(8|16|32)G(\d{2})A?-([SD])([A-Z]{3}).*")
_ADATA_PLAIN = re.compile(r"AD([45])C?([US])(\d{4})0?(8|16|24|32|48|64)G(\d{2})?-S(?:GN)?")
_KLEVV = re.compile(r"KD([45])[A-Z0-9]+-(\d{2})[A-Z](\d{2})0[A-Z0-9]?")
_CRUCIAL_KIT = re.compile(r"C[PT](2K)?(\d{1,2})G(\d{2})C(\d{2})([US])5([BW]?)")

# Lian Li ends a fan code with the pack count and the colour: 12SLIN1W3B is
# three black fans, 14ALV21B one. NZXT writes Single / Double / Triple:
# RF-D12TF-W1. Noctua marks its only multi-packs "SX2".
_LIAN_LI_FAN = re.compile(r"1[24]R?(?:SL|AL|TL|CL|ST|P28)[A-Z0-9]*?([1-4])[BW]")
_NZXT_FAN = re.compile(r"RF-[A-Z]\d{2}([SDT])F-[BW]\d")
_NOCTUA_FAN = re.compile(r"NF-[A-Z]\d{1,2}[A-Z0-9.\-]*")

_KIT = {"S": 1, "D": 2, "Q": 4}


def _pairs(code: str) -> list[tuple[str, object]]:
    if m := _CORSAIR.fullmatch(code):
        line, total, laptop, gen, count, speed, profile, cas, colour = m.groups()
        out = [("memory_type", f"DDR{gen}"), ("speed_mhz", int(speed)), ("cas_latency", int(cas))]
        out += _kit(int(count), total=int(total))
        if laptop:
            return out + [("form_factor", "SO-DIMM")]
        if line == "K":
            # Vengeance and Vengeance LPX have no lights; the RGB kits are CMH / CMW / CMG.
            out.append(("lighting", "No"))
        if colour == "W":
            out.append(("color", "White"))
        elif colour == "K":
            out.append(("color", "Black"))
        elif not colour and gen == "5" and line in "KH":
            # Vengeance DDR5: plain C (XMP) kits are black, plain Z (EXPO) gray.
            out.append(("color", "Gray" if profile == "Z" else "Black"))
        return out
    if m := _GSKILL_DDR5.fullmatch(code):
        speed, cas, size, _, count = m.groups()
        return [("memory_type", "DDR5"), ("speed_mhz", int(speed)), ("cas_latency", int(cas)),
                *_kit(int(count), size=int(size))]
    if m := _GSKILL_DDR4.fullmatch(code):
        speed, cas, kit, total = m.groups()
        return [("memory_type", "DDR4"), ("speed_mhz", int(speed)), ("cas_latency", int(cas)),
                *_kit(_KIT[kit], total=int(total))]
    if m := _KINGSTON_FURY.fullmatch(code):
        gen, speed, module, cas, count, total = m.groups()
        out = [("memory_type", f"DDR{gen}"), ("speed_mhz", _step(int(speed) * 100)),
               ("cas_latency", int(cas)), ("form_factor", "SO-DIMM" if module == "S" else "DIMM")]
        if re.match(r"KF\d{3}C\d{2}[BR]W", code):
            out.append(("color", "White"))
        return out + _kit(int(count or 1), total=int(total))
    if m := _ADATA_XPG.fullmatch(code):
        gen, speed, cas, size, kit, tail = m.groups()
        out = [("memory_type", f"DDR{gen}"), ("speed_mhz", int(speed)), ("cas_latency", int(cas)),
               ("form_factor", "DIMM")]
        if kit != "C":
            out += _kit(1 if kit == "S" else 2, size=int(size))
        if tail.endswith("RBK"):
            out.append(("color", "Black"))
        elif tail.endswith("RWH"):
            out.append(("color", "White"))
        return out
    if m := _ADATA_XPG_DDR4.fullmatch(code):
        speed, size, cas, kit, colour = m.groups()
        out = [("memory_type", "DDR4"), ("speed_mhz", int(speed)), ("cas_latency", int(cas)),
               ("form_factor", "DIMM"), *_kit(1 if kit == "S" else 2, size=int(size))]
        return out + [("color", value) for key, value in (("BKD", "Black"), ("WHD", "White")) if colour == key]
    if m := _ADATA_PLAIN.fullmatch(code):
        gen, module, speed, size, cas = m.groups()
        out = [("memory_type", f"DDR{gen}"), ("speed_mhz", int(speed)),
               ("form_factor", "SO-DIMM" if module == "S" else "DIMM"),
               ("ecc", False), ("registered", False), *_kit(1, size=int(size))]
        return out + ([("cas_latency", int(cas))] if cas else [])
    if m := _KLEVV.fullmatch(code):
        gen, speed, cas = m.groups()
        return [("memory_type", f"DDR{gen}"), ("speed_mhz", int(speed) * 100), ("cas_latency", int(cas))]
    if m := _CRUCIAL_KIT.fullmatch(code):
        kit, size, speed, cas, module, colour = m.groups()
        out = [("memory_type", "DDR5"), ("speed_mhz", int(speed) * 100), ("cas_latency", int(cas)),
               ("form_factor", "SO-DIMM" if module == "S" else "DIMM"),
               *_kit(2 if kit else 1, size=int(size))]
        return out + ([("color", "White")] if colour == "W" else [])
    return []


def _fan_pairs(code: str) -> list[tuple[str, object]]:
    if m := _LIAN_LI_FAN.fullmatch(code):
        return [("quantity", int(m.group(1)))]
    if m := _NZXT_FAN.fullmatch(code):
        return [("quantity", {"S": 1, "D": 2, "T": 3}[m.group(1)])]
    if _NOCTUA_FAN.fullmatch(code):
        return [("quantity", 2 if "SX2" in code else 1)]
    return []


def _step(speed: int) -> int:
    """Kingston prints 26 / 29 for the 2666 / 2933 steps."""
    return {2600: 2666, 2900: 2933, 3700: 3733}.get(speed, speed)


def _kit(count: int, *, total: int | None = None, size: int | None = None) -> list[tuple[str, int]]:
    if size is None:
        if total % count:
            return []
        size = total // count
    return [("module_count", count), ("module_size_gb", size), ("total_gb", size * count)]


def facts_for(category: str | None, part_numbers) -> dict[str, list[Fact]]:
    """The facts every decodable part number of the product agrees on."""
    read = {"memory": _pairs, "case_fan": _fan_pairs}.get(str(category))
    if read is None:
        return {}
    seen: dict[str, dict] = {}
    for number in part_numbers or []:
        code = re.sub(r"\s+", "", str(number or "").upper())
        for field, value in read(code):
            seen.setdefault(field, {}).setdefault(value, code)
    return {field: [Fact(value=value, tier=TIER_PART_CODE, source=SOURCE, confidence=1.0,
                         evidence={"origin": f"part_number:{code}", "raw": code})]
            for field, values in seen.items() if len(values) == 1
            for value, code in values.items()}
