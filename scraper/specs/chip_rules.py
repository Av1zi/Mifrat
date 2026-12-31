"""
specs/chip_rules.py - a graphics card's sheet against what its chip fixes.

Every RTX 5070 Ti has a 256-bit bus and 28 Gbps memory, whoever builds the
card. Shops retype those rows and get them wrong (audit 2026-12-31: a 192-bit
5070 Ti, eight RTX 5080 cards at the memory chip's rated 32 Gbps instead of
the 30 the card runs, 41 cards whose "core clock" is the boost clock).
tables/gpu_chipsets.json holds the chip designer's figures; this module

- drops a chip-fixed fact that differs from the chip (the table refills it),
- drops a board power or a power-supply advice the chip rules out,
- moves a "core clock" at boost speed to `boost_clock_mhz`.

Partner choices (factory overclock, higher power limit, larger PSU advice)
are never touched. A value an editor pinned always stays.
"""

from __future__ import annotations

import re

from .tables import load

FIXED_FIELDS = ("memory_bus_bit", "memory_speed_gbps", "memory_type", "interface")
_PINNED = ("override", "verified-answer")
# A partner card runs at or above the designer's boost clock; the base clock
# of every listed chip is at least 6% below it.
_BOOST_MARGIN = 0.97
# No factory card is clocked this far above the chip: such a number is
# another row of the sheet.
_CLOCK_LIMIT = 1.25
# Slot (75 W) plus one 12V-2x6 plug (600 W) is the ceiling, and no maker
# rates a one-plug card above the plug.
_MAX_BOARD_W = 600


def chip_row(specs: dict) -> dict:
    """The table row for this card's chip, with its memory size's extras."""
    key = str(specs.get("chipset") or "").strip().lower()
    if not key:
        return {}
    row = next((value for name, value in load("gpu_chipsets").items() if name.lower() == key), None)
    if row is None:
        return {}
    extra = (row.get("_by_memory_gb") or {}).get(str(specs.get("memory_gb")))
    return {**row, **extra} if extra else row


def _requires_met(row: dict, specs: dict) -> bool:
    return all(specs.get(field) in allowed for field, allowed in (row.get("_requires") or {}).items())


def correct_gpu(specs: dict, sources: dict) -> list[str]:
    """Mutates `specs` / `sources`; returns the fields that were dropped or moved."""
    row = chip_row(specs)
    if not row or not _requires_met(row, specs):
        return []
    changed: list[str] = []

    def open_value(field: str):
        return None if sources.get(field) in _PINNED else specs.get(field)

    def drop(field: str) -> None:
        specs[field] = None
        sources.pop(field, None)
        changed.append(field)

    for field in FIXED_FIELDS:
        value, fixed = open_value(field), row.get(field)
        if value is None or fixed is None or value == fixed:
            continue
        # An external box connects by cable: its interface is not the chip's.
        if field == "interface" and re.search(r"thunderbolt|usb", str(value), re.I):
            continue
        drop(field)
    for field, allowed in (row.get("_allowed") or {}).items():
        if open_value(field) is not None and specs[field] not in allowed:
            drop(field)

    board, reference = open_value("tdp_w"), row.get("tdp_w")
    if board and reference and (board < 0.95 * reference or board > _MAX_BOARD_W):
        drop("tdp_w")
    draw = row.get("_board_w") or specs.get("tdp_w") or reference
    supply = open_value("recommended_psu_w")
    if supply and draw and supply < draw + 75:
        drop("recommended_psu_w")

    core, boost = open_value("core_clock_mhz"), row.get("_boost_mhz")
    if core and (core in (row.get("_not_clock_mhz") or []) or (boost and core > boost * _CLOCK_LIMIT)):
        drop("core_clock_mhz")
    elif core and boost and core >= boost * _BOOST_MARGIN:
        if specs.get("boost_clock_mhz") is None:
            specs["boost_clock_mhz"] = core
            sources["boost_clock_mhz"] = sources.get("core_clock_mhz", "vendor")
        drop("core_clock_mhz")
    return changed
