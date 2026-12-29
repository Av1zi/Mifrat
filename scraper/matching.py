"""
Phase 2 matching helpers.

This module enriches raw vendor listings and builds canonical products.

Matching hierarchy:
1. Manual confirmed merges from data/matching/manual_products.json
2. Exact MPN / manufacturer part number matches
3. Exact normalized vendor SKU matches
4. Singleton products for everything else
5. Optional fuzzy review suggestions, not auto-merged by default

This intentionally avoids silently merging uncertain products.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
import sys
import unicodedata
from collections.abc import Collection
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any
from urllib.parse import unquote

try:
    from rapidfuzz import fuzz
except ImportError:
    fuzz = None

# Photo picking (Sep 2026): which offer's image becomes the product cover was
# previously "the first offer with any URL" — see scraper/image_score.py for
# the scoring that replaced it.
try:
    from scraper.image_score import pick_image
    from scraper.image_urls import candidate_urls
except ImportError:
    from image_score import pick_image  # type: ignore[no-redef]
    from image_urls import candidate_urls  # type: ignore[no-redef]

# The spec system owns attribute extraction (scraper/specs/). These names are
# kept so the rest of this module reads exactly as before: extract_attributes()
# now returns the DERIVED view of the typed spec sheet (specs/legacy.py), and
# the two canonicalization helpers moved with it.
try:
    from scraper import identity
except ImportError:  # pragma: no cover - script-path invocation
    import identity  # type: ignore[no-redef]

try:
    from scraper.specs.api import extract_attributes
    from scraper.specs.api import canonicalize_filter_values as _canonicalize_filter_values
    from scraper.specs.api import unify_duplicate_attributes as _unify_duplicate_attributes
    from scraper.specs.witness import listing_title_packaging, part_number_packaging
except ImportError:
    from specs.api import extract_attributes
    from specs.api import canonicalize_filter_values as _canonicalize_filter_values
    from specs.api import unify_duplicate_attributes as _unify_duplicate_attributes
    from specs.witness import listing_title_packaging, part_number_packaging

# Optional: docyx/pc-part-dataset reference specs (Aug 2026, see
# DECISIONS.md). Never required for the core pipeline — if it can't be
# imported (or the index hasn't been built), Tier 0 is skipped with a loud warning
# below skips itself entirely and the catalog builds exactly as before.
# Reference specs (docyx/pc-part-dataset + PC Kombo) are merged into
# `product["specs"]` by scraper/specs/build.py, which matches with a strict
# per-category anchor cross-check. matching.py no longer attaches reference
# data itself: a score-only fuzzy attach was exactly the wrong-spec risk the
# spec overhaul removed.

try:
    from scraper.pckombo import find_by_mpn as _pckombo_find_by_mpn
    from scraper.pckombo import load_index as _pckombo_load_index
except ImportError:
    try:
        from pckombo import find_by_mpn as _pckombo_find_by_mpn
        from pckombo import load_index as _pckombo_load_index
    except ImportError:
        _pckombo_find_by_mpn = None
        _pckombo_load_index = None


HEBREW = re.compile(r"[\u0590-\u05FF]+")


CATEGORY_ALIASES = {
    # Motherboards
    "motherboard": "motherboard",
    "motherboards": "motherboard",

    # Cases
    "case": "case",
    "cases": "case",
    "computercase": "case",
    "computercases": "case",

    # Memory
    "memory": "memory",
    "ram": "memory",

    # CPU
    "cpu": "cpu",
    "cpus": "cpu",

    # GPU
    "gpu": "gpu",
    "displayadapter": "gpu",
    "displayadapters": "gpu",
    "graphicscard": "gpu",

    # PSU
    "psu": "psu",
    "powersupply": "psu",
    "powersupplies": "psu",

    # Case fans
    "casefan": "case_fan",
    "casefans": "case_fan",

    # Liquid cooling
    "liquidcooling": "aio",
    "aio": "aio",

    # General cooling
    "fansandcoolingsolutions": "cooling",
    "fans": "cooling",
    "fan": "cooling",
    "cooling": "cooling",
    "coolingother": "cooling_other",
    "othercooling": "cooling_other",

    # Thermal paste
    "thermalpaste": "thermal_paste",

    # Storage
    "storage": "storage",
    "harddrives": "storage",
    "ssd": "storage",

        # --- storage gaps (1PC "harddrive", TMS/Ivory "hdd") ---
    "hdd": "storage",
    "harddrive": "storage",
    "solidstatedrive": "storage",
    "solidstatedrives": "storage",
    "nvme": "storage",
    "m2": "storage",
    # --- CPU-cooling gaps (TMS "cpu cooler", 1PC "cpu_cooling",
    #     Ivory "cpu_cooler_air" / "cpu_cooler_aio") ---
    # Generic umbrella guesses ("cpu cooler", "cpu cooling") stay ambiguous
    # ("cooling") so the title classifier decides air vs liquid vs fan vs
    # accessory per listing. Only explicit air/aio guesses map directly.
    # (Mapping the umbrella straight to cooler_air misfiled every TMS/1PC
    # liquid cooler whose title lacked an English liquid keyword — e.g.
    # HydroShift Hebrew titles — as air.)
    "cpucooler": "cooling",
    "cpucoolers": "cooling",
    "cpucoling": "cooling",
    "cpucooling": "cooling",
    "cpucoolerair": "cooler_air",
    "aircooler": "cooler_air",
    "aircoolers": "cooler_air",
    "cpucooleraio": "aio",
    "liquidcooler": "aio",
    "liquidcoolers": "aio",
    "watercooler": "aio",
    "allinonecooler": "aio",
    # --- PSU / GPU variants ---
    "psus": "psu",
    "powersupplyunit": "psu",
    "powersupplyunits": "psu",
    "videocard": "gpu",
    "videocards": "gpu",
    "graphicscards": "gpu",
    "gpus": "gpu",
    # --- single accessory umbrella (KSP's `accessories` leaf: thermal paste,
    #     fan controllers, iCUE cables; the old granular ids merge in
    #     ACCESSORY_CATEGORIES below) ---
    "accessories": "cooler_accessory",
    "accessory": "cooler_accessory",
    # --- not build parts -> other ---
    "monitor": "other",
    "monitors": "other",
    "laptop": "other",
    "laptops": "other",
    "tablet": "other",
    "tablets": "other",
}


ACCESSORY_CATEGORIES = {
    "thermal_paste",
    "fan_controller",
    "rgb_lighting",
    "cooler_accessory",
    # Case mods (LAN216 USB/ARGB modules, front-panel controls): own subtype
    # so they filter separately from cooler mounts and fan hubs, while still
    # living under the single `accessories` umbrella category.
    "case_accessory",
}


BRAND_ALIASES = {
    # Motherboard / GPU / general brands
    "asus": "ASUS",
    "gigabyte": "Gigabyte",
    "msi": "MSI",
    "asrock": "ASRock",
    "sapphire": "Sapphire",
    "maxsun": "MAXSUN",
    "afox": "AFOX",
    "zotac": "ZOTAC",
    "inno3d": "Inno3D",
    "powercolor": "PowerColor",
    "nvidia": "NVIDIA",
    "palit": "Palit",
    "xfx": "XFX",
    "intel": "Intel",
    "amd": "AMD",

    # Cases / cooling
    "fractal design": "Fractal Design",
    "fractal": "Fractal Design",
    "lian li": "Lian Li",
    "lian-li": "Lian Li",
    "corsair": "Corsair",
    "be quiet": "be quiet!",
    "arctic": "Arctic",
    "noctua": "Noctua",
    "cooler master": "Cooler Master",
    "coolermaster": "Cooler Master",
    "deepcool": "Deepcool",
    "zalman": "Zalman",
    "gamdias": "GAMDIAS",
    "antec": "Antec",
    "istarusa": "iStarUSA",
    "supermicro": "Supermicro",
    "silverstone": "SilverStone",
    "havn": "HAVN",
    "cougar": "Cougar",
    "1stplayer": "1stPlayer",
    "nzxt": "NZXT",
    "thermaltake": "Thermaltake",
    "ivory": "Ivory",
    "arktek": "ARKTEK",
    "biostar": "Biostar",

    # Memory
    "kingston": "Kingston",
    "fury": "Kingston",
    "patriot": "Patriot",
    "viper": "Patriot",
    "g.skill": "G.Skill",
    "gskill": "G.Skill",
    "lexar": "Lexar",
    "geil": "GeIL",
    "v-color": "V-Color",
    "vcolor": "V-Color",
    "adata": "ADATA",
    "pny": "PNY",
    "silicon power": "Silicon Power",
    "teamgroup": "TeamGroup",
    "t-force": "TeamGroup",

    # PSU
    "seasonic": "Seasonic",
    "fsp": "FSP",
}


MPN_PATTERNS = [
    # ASUS motherboards / GPUs
    r"90MB[A-Z0-9-]+",
    r"90YV[A-Z0-9-]+",

    # Corsair
    r"CO-90\d{5}-WW",
    r"CC-90\d{5}-WW",
    r"CL-90\d{5}-WW",
    r"CT-90\d{5}-WW",

    # Gigabyte
    r"GV-[A-Z0-9-]+",

    # Kingston / Corsair memory
    r"KF[0-9A-Z-]+",
    r"CMK[0-9A-Z-]+",

    # Fractal cases
    r"FD-C-[A-Z0-9-]+",

    # Cooler Master examples
    r"MAZ-[A-Z0-9-]+",
    r"MAP-[A-Z0-9-]+",
    r"MCM-[A-Z0-9-]+",
    r"MB\d{3}-[A-Z0-9-]+",

    # be quiet!
    r"BW\d{2,3}",
    r"BK\d{2,3}",
    r"BGW\d{2,3}",

    # AMD CPU OPNs
    r"100-\d{8,}[A-Z]*",

    # Antec UPC-style codes
    r"0-761345-\d{5}-\d",

    # Generic barcode / EAN-like identifiers
    r"\b\d{12,14}\b",
]


# --------------------------------------------------------------------------
# Basic normalization
# --------------------------------------------------------------------------

def _compact_key(value: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").lower())


def _clean(value: str | None) -> str:
    """
    Clean text for matching.

    - Unescape HTML entities
    - Unicode normalize
    - Remove Hebrew script
    - Keep Latin letters, digits, and useful punctuation
    """
    if value is None:
        return ""

    s = html.unescape(str(value))
    # 1PC's malformed title spans bleed JSON key/value fragments into the
    # title ('NX420 ... Black", "product_short_description": ...'). The real
    # name always precedes the first '",' — cut there (already-poisoned
    # snapshots are cleaned by this; the spider truncates going forward).
    s = s.split('",')[0]
    # Trademark symbols MUST go before NFKC: NFKC folds ™->TM / ®->R,
    # gluing them onto the previous word ("Ryzen™" -> "RYZENTM") and
    # breaking every \b-anchored model regex after it. (Mirrors
    # extractors.clean_text — keep the two in sync.)
    s = re.sub(r"[®™©℗]", " ", s)
    s = unicodedata.normalize("NFKC", s)

    # Common mojibake / trademark noise seen in some feeds.
    s = s.replace("Ö²Â®", " ").replace("\ufffd", " ")

    # Hebrew characters are useful for UI, but usually noise for model matching.
    s = HEBREW.sub(" ", s)

    # Keep letters, numbers, and some punctuation useful for MPNs/models.
    s = re.sub(r"[^A-Za-z0-9#+/.&()-]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value).lower()).strip("-")


def canonical_vendor_id(value: str | None) -> str:
    v = str(value or "").lower()
    if v in {"1pc", "onepc"}:
        return "1pc"
    return v


def normalize_price(value):
    """
    Coerce vendor price to integer ILS.

    Handles int, float, string numbers, 1PC floating-point noise,
    and Plonter string prices.
    """
    if value is None or value == "":
        return None

    s = re.sub(r"[^\d.,-]", "", str(value))
    s = s.replace(",", "")

    if not s:
        return None

    try:
        d = Decimal(s)
        result = int(d.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    except Exception:
        return None
    # A shekel price is positive by definition (cf. eilat._price): zero or
    # negative vendor junk is "no price", never a minimum-setting offer.
    return result if result > 0 else None


# --------------------------------------------------------------------------
# Category normalization
# --------------------------------------------------------------------------

AIO_TITLE_RE = re.compile(
    # NOTE: bare "hydro" and bare "radiator" deliberately excluded.
    # "Hydro Bearing"/"Fluid Dynamic Bearing" is a fan bearing type found on
    # air coolers (AG400 etc.), and "Thermal Radiator"/"Twin Tower Radiator"
    # is air-tower marketing (PH-TC14PE). Both used to false-positive every
    # air cooler into `aio`. Bare "liquid" counts (AIO titles like "H100i
    # ... Liquid" or "ML240 Vivid liquid" name no cool* word); known air
    # families mislabeled "liquid cooling" by a vendor (BOREAS M2-51D) are
    # rescued by checking AIR first. Spaceless "IllusionLiquid Cooler"
    # still hits via the substring match. Explicit AIO model families listed.
    r"(aio|all[\s\-]*in[\s\-]*one|liquid|water[\s\-]*cool|"
    r"hydroshift|pure loop|kraken|eisbaer|eiswolf|nucleus|masterliquid|"
    r"coreliquid|navis|levante|silent loop|ryujin|ryuo|liquid freezer|"
    r"galahad|ek-aio|coolit|alphacool|\baorus\s+elite\s+360\b|"
    # Cooler Master liquid part codes (MLW/MLX/MLY/MLZ/ELW-D<rad>M-...):
    # 1PC titles carry only "קירור למעבד" + the code (audit 2026-11-10 I).
    r"\b(?:ml[a-z]|elw)-d(?:12|24|28|36|42)m\b)",
    re.I,
)
AIR_TITLE_RE = re.compile(
    # NOTE: the generic "CPU/air/tower cooler" phrases are deliberately NOT
    # here — they appear in AIO titles too ("H100i ... Liquid CPU Cooler")
    # and live in _GENERIC_COOLER_PHRASE_RE (checked after AIO) instead.
    # Everything below never appears on a liquid cooler: heatsinks,
    # heatpipes, towers, and air-only model families.
    r"\b(heatsink|heat sinks?|"
    # Plural-aware: "4x 6mm Heat Pipes" must match, not just singular.
    r"heat\s*pipes?|heatpipes?|"
    r"dual tower|twin tower|single tower|"
    r"cnps[\w-]+|burst assassin|"
    r"masterair|gammaxx|boreas|a115|"
    r"peerless assassin|phantom spirit|assassin x|assassin spirit|"
    # Model families with suffixes: the trailing model letters are part of
    # the alternative itself ("NH-U9S", "AG400", "AK500S" must all hit) so
    # the pattern keeps its trailing \b — without it, "freezer i" matches
    # inside the AIO "freezer iii" ("Liquid Freezer III" -> cooler_air).
    r"ak\d{3}[a-z]*|ag\d{3}[a-z]*|aero\s?cool|tjmax|"
    r"nh-[dulp][a-z0-9]*|dark rock|pure rock|shadow rock|"
    r"hyper 212|freezer 3[46]|freezer i\b|freezer e|big shuriken|katana|"
    # ID-Cooling's air line is "Frozn A410/A610" (Frozn + A-series number).
    # Bare "frozen" would also catch Thermalright's Frozen Magic/Warframe/
    # Notte AIOs — those stay liquid.
    r"grandis|ta-?120|ps120|pa120|axp90|ax120|tc14pe|frozn[\s\-]*a\d{3})\b",
    re.I,
)
# Generic cooler phrases shared by air AND liquid titles ("Liquid CPU
# Cooler" is an AIO) — checked only after the AIO pass, so liquid wins.
_GENERIC_COOLER_PHRASE_RE = re.compile(
    r"\b(cpu cooler|air cooler|tower cooler|low[- ]profile cooler)\b", re.I)

# Model families seen without any cooler word in the title. Antec's air
# line is the A/C series (A30/A35/A40/A450/A400, Copper Tiger C40/C400);
# the F series (F12/F14) and the C120 packs are CASE FANS — the old
# `a|c|f` alternation let every Antec fan pack pass here and line 1106
# then flipped the vendor's correct `case_fans` bucket into CPU cooling.
_AIR_MODEL_RE = re.compile(
    r"\bhyper\s?\d{3}\b|\bi70c\b|\bp60t\b|\balpine\s?\d+\b|"
    r"\bfreezer\s+xtreme\b|\bantec\s+(?:a\d{2,3}|c(?!120)\d{2,3})\b",
    re.I,
)

# A bare "tower" also appears in case titles ("Mid Tower"), so tower alone
# is never a cooler signal — it only counts with cooler internals nearby.
_TOWER_COOLER_RE = re.compile(
    r"\btowers?\b.{0,60}\b(heat\s*pipes?|heatsink|tdp|cpu|lga|am[45])\b"
    r"|\b(heat\s*pipes?|heatsink|tdp)\b.{0,60}\btowers?\b",
    re.I,
)
# Cooler internals that never appear on a bare case fan: any of these makes
# a listing a CPU cooler, full stop (used to guard the case_fan heuristics
# and the backplate accessory rule below).
_COOLER_INTERNALS_RE = re.compile(
    r"\b(heat\s*pipes?|heatpipes?|heatsinks?|heat\s*sinks?|tower|tdp|"
    r"socket|lga\s*\d+|am[45]|processor|cpu\s*(cooler|fan|cooling))\b",
    re.I,
)
# Corsair's "FRAME 4000D/4500X/5000D" is a case line, not a fan frame.
_CORSAIR_FRAME_CASE_RE = re.compile(
    r"\bframe\s*(4000d|4500x|5000d)\b|\bframe\b.{0,30}\b(case|tower|chassis|atx)\b",
    re.I,
)


def _cooler_brandless(title_clean: str) -> str:
    """Title without the maker name "Cooler Master" in it: the brand word
    "cooler" is not product evidence, yet `"cooler" not in t` reads it as
    one and every Cooler Master listing without stronger signals fell to
    CPU cooling (MasterFan/SickleFlow fans especially)."""
    return re.sub(r"cooler[\s-]*master", " ", title_clean, flags=re.I)


# Fan telemetry glued to digits ("1200rpm", "2200RPM") has no word boundary
# before the unit — \brpm\b never matches it. Match digit-glued RPM too.
_RPM_RE = r"(?:pwm|cfm|airflow|\d\s*rpm|\brpm\b)"
# Fan-BUNDLE signals (strict): a hub/controller/remote bundled WITH a sized
# or packed set of fans is still fans ("RX120 120mm PWM ... Requires Hub",
# "Prizm 120 ... 3 in 1 Pack ... Controller", "4x 120mm Trio Ring ... with
# Controller"). Sized/packed evidence only — a bare "fan" word is NOT enough
# here, or every pure port-count splitter ("5-Way 4-pin PWM Fan Splitter",
# "sleeved 3-Way ... to 3 fans") poses as a fan kit. (The looser fan-word
# test lives only in the connector-rule guard below, where over-blocking
# merely falls through to the normal fan branches.)
_FAN_KIT_RE = re.compile(
    r"\b\d{2,3}\s*mm\b"
    r"|\b\d+\s*x\s*fans?\b|\bfans?\b.{0,20}\bx\s*[2-9]\b"
    r"|\b\d+\s*in\s*1\b"
    r"|\b(pack|kit|bundle)\b"
    r"|\b\d\s*x\s*\d{2,3}\s*mm\b"
    r"|\b(?:sp|ll|ql|ml|af|rx|neob|neon)\s?(?:80|92|120|140)\b",
    re.I,
)
# Case signals for the accessory peel-off: form factors/towers, fan arrays,
# glass/windows, and WxHxD case dimensions ("770x225x595mm").
_CASE_LOOK_RE = re.compile(
    r"\b(?:tower|chassis|atx|e-?atx|m-?atx|itx)\b|"
    r"\b\d+x\s*(?:80|92|120|140|170|200)\s*mm\b|"
    r"\bglass\b|\bwindows?\b|"
    r"\b\d{3,4}\s*x\s*\d{3,4}\s*x\s*\d{2,4}\b",
    re.I,
)
_FRAME_ACCESSORY_RE = re.compile(r"\bframes?\b", re.I)
_FAN_LED_RE = re.compile(r"\b(fans?|led|rgb|argb|halo)\b", re.I)
# Generic small-part words: connectors, cables, adapters, control modules.
# Guarded by _BOARD_SIGNAL_RE so board/case spec prose never trips it.
_CONNECTOR_RE = re.compile(
    r"\b(connectors?|cables?|adapters?|extenders?|extensions?|modules?|"
    r"controls?(?:ler)?s?|splitters?)\b",
    re.I,
)
_BOARD_SIGNAL_RE = re.compile(
    r"\b(motherboards?|boards?|chipsets?|sockets?|lga\s*\d+|am[45]|"
    r"ddr[345]l?|atx|m[\s\-]?atx|e[\s\-]?atx|mini[\s\-]?itx|itx|"
    r"pcie\s*x?\d*|m\.?2|sata|usb\s*\d|hdmi|displayport)\b",
    re.I,
)
_CHIPSETISH_RE = re.compile(
    r"\b([abh]x\d{3}[a-z]?|z\d{3}[a-z]?|x\d{3}[a-z]?|b\d{3}[a-z]?|"
    r"h\d{3}[a-z]?|w\d{3}|trx50|wrx90)\b",
    re.I,
)

# Thermal compound by name when the title never says "paste" ("Antec
# Compund", "ARCTIC MX-4 Thermal 4g", "Noctua NT-H2 Tybrid 3.5g", "Kryonaut").
_THERMAL_COMPOUND_RE = re.compile(
    r"\b(?:thermal\s+(?:compou?nd|grease|interface)|compund|compound|kryonaut|"
    r"nt[\s\-]?h[12]|mx[\s\-]?[4-6]|xtm\s?\d+|mastergel|ice\s*fusion|"
    r"cryofuze|ph[\s\-]?ndc)\b"
    r"|\bthermal\b.{0,12}\b\d+(?:\.\d+)?\s?g\b",
    re.I,
)

# Hebrew category hints (TMS/1PC/Ivory titles carry the category in Hebrew;
# _clean strips Hebrew entirely, so check the raw title first).
_HEBREW_LIQUID_RE = re.compile(r"נוזלי|קירור\s*מים")
# "מיסב דינמי נוזלי" = fluid-dynamic BEARING — a fan spec on AIR coolers
# ("Arctic Freezer 8A ... מיסב דינמי נוזלי"), never a liquid-cooling hint.
_HEBREW_BEARING_RE = re.compile(r"מיסב")
_HEBREW_CASE_FAN_RE = re.compile(r"מארז")
_HEBREW_CPU_COOLER_RE = re.compile(
    r"(?:מצנן|מקרר|מאו?ו?רר)\s*(?:ל)?מעבד|מאוורר\s*ופתרון\s*קירור|"
    r"קירור\s*(?:אוויר\s*|אוריר\s*)?(?:ל)?מעבד|מאוורר\s*(?:ל)?(?:מעבד|cpu)|מאוורר\s*cpu|"
    # An air cooler title can put the brand or qualifiers before the CPU.
    r"^\s*קירור\s+(?:אוויר|אוריר)\b[^,|]*\bלמעבד(?:י|ים)?\b",
    re.I,
)
_HEBREW_THERMAL_RE = re.compile(
    r"משחה|גריז\s*[תט]רמי|חומר\s*[תט]רמי|פד(?:ים)?\s*[תט]רמי|"
    r"[תט]רמית"
)
# Cooling accessories that Hebrew-first feeds file inside the part's own leaf:
# KSP puts cooler expansion/mounting kits under CPU coolers, anti-vibration
# pads, Y-cables and mounting adapters under case fans, and hubs/iCUE cables
# under thermal paste. `_clean` strips Hebrew, so the English accessory rules
# in `_category_from_title` never see these titles; without a hint the part's
# leaf wins and the accessory ships as a cooler/fan. The same words guard the
# spider at the source (`scraper/spiders/ksp.py`).
#
# Every pattern is anchored: an accessory title STARTS with the accessory
# ("סט 16 פדים ...", "ערכת כבלים ...", "כבל ...", "פד תרמי ..."), while a fan
# that merely ships with pads names itself first ("מאוורר למארז ... עם
# רפידות נגד ויברציות") and must stay a fan. The lead accepts a count word
# ("סט 20", "זוג", "שני", "שתי") and KSP's clearance banner
# ("מציאון ועודפים - ").
_HEBREW_ACCESSORY_LEAD = (
    r"^\s*(?:(?:מציאון|עודפים|מבצע|מלאי)[^\d]{0,24}?[-–]\s*)?"
    r"(?:סט\s+\d+\s+|זוג\s+|שני\s+|שתי\s+|ערכת\s+)?"
)
_HEBREW_COOLER_ACCESSORY_RE = re.compile(
    _HEBREW_ACCESSORY_LEAD
    + r"(?:רפידות|תושבות|תושבת|פדים|מתא(?:ם|מי)|כבל(?:ים|י)?|"
    r"הרחבה|התקנה|הרכבה|הסטה|שדרוג|כבלים|תעלת\s*אוויר|"
    r"מסגרת(?:\s+תאורה)?\s+למאוורר(?:י|ים)?)\b",
    re.I,
)
# A fan CONTROLLER title starts with the controller ("בקר מאווררים ...",
# "בקר רכזת מאוורר PWM"). A fan bundle only mentions one ("... מאוורר למארז
# עם בקר תאורה ...") and must stay a fan, hence the start anchor. A splitter
# ("מפצל מאווררים") is the same kind of accessory cable.
_HEBREW_FAN_CONTROLLER_RE = re.compile(r"^\s*(?:בקר|רכזת|מפצל)\b")


def _hebrew_category_hint(title_raw: str) -> str | None:
    """Coarse category from Hebrew words in the raw (pre-clean) title."""
    if not title_raw:
        return None
    if _HEBREW_THERMAL_RE.search(title_raw):
        return "thermal_paste"
    # Accessories before the coarse cooler/fan words: "ערכת הרחבה ... למערכת
    # קירור" and "רפידות ... למאווררי מארז" name the part they fit, not the
    # product being sold.
    if _HEBREW_COOLER_ACCESSORY_RE.search(title_raw):
        return "cooler_accessory"
    if _HEBREW_FAN_CONTROLLER_RE.search(title_raw):
        return "fan_controller"
    # Liquid check first: "קירור נוזלי למעבד" contains both liquid and the
    # generic CPU-cooler phrase — liquid wins. Each occurrence counts on
    # its own: a bearing's "נוזלי" never does (see _HEBREW_BEARING_RE),
    # but a real "קירור נוזלי" elsewhere in the same title still does.
    if any(
        not _HEBREW_BEARING_RE.search(
            title_raw[max(0, m.start() - 16):m.end() + 8])
        for m in _HEBREW_LIQUID_RE.finditer(title_raw)
    ):
        return "aio"
    if _HEBREW_CASE_FAN_RE.search(title_raw):
        return "case_fan"
    if _HEBREW_CPU_COOLER_RE.search(title_raw):
        return "cooler_air"
    return None


# What the title says the item IS, as opposed to what it fits (audit
# 2026-11-10 I): "panel only" for a case, a fan unit with a frame, a screen
# module for an AIO, a drive cage, a custom-loop block, a server barebone.
# Each rule is definitive and beats both the vendor bucket and the coarse
# Hebrew/English cooler-fan words. Order matters only between rules that can
# share a title (none in the Nov 2026 snapshot).
#
# English phrases are anchored the way the Hebrew ones are (review 2,
# 2026-11-12): a phrase the item comes WITH ("Dark Base 900 with HDD cage",
# "AIO with LCD screen module", "+ Controller") or is READY for ("custom
# loop ready") names an extra, not the item. A Hebrew panel phrase saying
# where the glass is ("פאנל זכוכית בלבד בצד", glass on the side only) on a
# title that starts "מארז" (case) is a case.
_IS_A_RULES: tuple[tuple[re.Pattern, str], ...] = (
    (re.compile(r"(?:פאנל|זכוכית)[^|]{0,40}?בלבד(?!\s*ב?צד)|\b(?:glass|panel)\s+only\b", re.I),
     "case_accessory"),
    (re.compile(r"^\s*(?:ערכת|יחידת|מערכת)\s+מאווררים"), "case_fan"),
    (re.compile(r"^\s*מודול\s+(?:מסך|תצוגה)|\b(?:lcd|screen|display)\s+module\b", re.I),
     "cooler_accessory"),
    (re.compile(r"כלוב\s*כוננים|\b(?:drive|hdd)\s*cages?\b", re.I), "case_accessory"),
    (re.compile(r"בלוק\s*(?:מעבד|מים)|\b(?:water|cpu)\s*blocks?\b|\bcustom\s*loop\b", re.I),
     "cooler_accessory"),
    (re.compile(r"\bbarebones?\b|\bsuperserver\b|\bSYS-\d{3,4}", re.I), "other"),
    # README I is-a words the classifier lacked (they were gate-only):
    # a bracket for a drive/GPU is a case part, any other a cooler mount;
    # a fan/RGB controller on its own is a fan controller.
    (re.compile(r"\b(?:hdd|ssd|drive|gpu|vga)\s+(?:mounting\s+)?brackets?\b", re.I), "case_accessory"),
    (re.compile(r"\bbrackets?\b", re.I), "cooler_accessory"),
    (re.compile(r"\b(?:fan|rgb|argb|led|pwm)?\s*controller\b", re.I), "fan_controller"),
    (re.compile(r"^\s*(?:NVIDIA\s+)?NVLINK\s+(?:bridge\b|for\b)", re.I), "case_accessory"),
    (re.compile(r"^\s*קירור\s*(?:פסיבי\s*)?לכונן\s+SSD\b", re.I), "cooler_accessory"),
)
_HEBREW_LIGHTING_NODE_RE = re.compile(r"לייטינג\s*נוד")
_FAN_WORD_RE = re.compile(r"מאוורר|\bfans?\b", re.I)
# An extra the item ships with, or a part it is ready for.
_WITH_BEFORE_RE = re.compile(
    r"(?:\bwith|\bw/|\bincl(?:uding|udes?)?\.?|\+|&|\bplus|\band|עם|כולל)\s*(?:\S+\s+){0,2}$", re.I)
_READY_AFTER_RE = re.compile(r"^\W*(?:ready|compatible|support(?:ed)?)\b", re.I)
_CASE_TITLE_RE = re.compile(r"^\s*מארז(?!\s+\d)")
# Rules whose phrase an item can come with (all but panel/fan-unit/server).
_ACCOMPANIED = frozenset({2, 3, 4, 6, 7, 8})
_FAN_PACK_RE = re.compile(r"מאוורר|\bfans?\b|\b\d\s*x\s*1[24]0|\b(?:triple|3)\s*pack\b", re.I)
_UNIFIED_FRAME_FANS_RE = re.compile(
    r"^\s*(?:(?:\d+\s+)?מאוורר(?:י|ים)?\b.*\bunified[\s-]+frame\b|"
    r"unified[\s-]+frame\s+(?:(?:argb|rgb|pwm|\d{2,3}\s*mm)\s+)*fans?\b)",
    re.I,
)


def _is_a_category(title_raw: str) -> str | None:
    """Definitive category from an is-a phrase in the raw title, else None."""
    title_raw = str(title_raw or "")
    for index, (pattern, category) in enumerate(_IS_A_RULES):
        match = pattern.search(title_raw)
        if not match:
            continue
        if index == 0 and _CASE_TITLE_RE.search(title_raw) and not re.search(
                r"\b(?:glass|panel)\s+only\b", title_raw, re.I):
            continue
        if index in _ACCOMPANIED and (
                _WITH_BEFORE_RE.search(title_raw[:match.start()])
                or _READY_AFTER_RE.search(title_raw[match.end():])):
            continue
        if category == "fan_controller" and _FAN_PACK_RE.search(
                title_raw[:match.start()].replace("fan controller", "")):
            continue
        return category
    # The fans are the product and the shared frame is their construction.
    # A replacement frame for fans has a different title head.
    if _UNIFIED_FRAME_FANS_RE.search(title_raw):
        return "case_fan"
    # Corsair's Hebrew transliteration of its Lighting Node controller; with a
    # fan word the node is the bundled extra of a fan kit.
    if _HEBREW_LIGHTING_NODE_RE.search(title_raw) and not _FAN_WORD_RE.search(title_raw):
        return "rgb_lighting"
    return None


_AIO_HINT_RE = re.compile(
    r"\b(?:240|280|360|420)\b|\bh\d{2,3}i?\b|\b(?:nautilus|titan|lumen|celsius|"
    r"omni|apex|capellix|asetek|\d{3}lc|icue\s*link|fairy)\b|\b(?:lcd|oled)\b",
    re.I,
)


def _cooling_fallback(title_clean: str) -> str:
    """Where an undecided cooling listing lands: the site has no 'other
    cooling' bucket, so it is a mounting accessory, a liquid cooler (radiator
    size / known AIO line), an air cooler, or `other` (temporary review bucket)."""
    t = (title_clean or "").lower()
    if re.search(r"\b(?:mounting\s*kit|bracket|backplate)\b", t) and not re.search(
            r"\bfans?\b", t):
        return "accessories"
    if _AIO_HINT_RE.search(t):
        return "aio"
    if re.search(r"\b(?:tdp|rpm|cfm|passive|cooler|heatsink|heat\s*pipe|wraith|"
                 r"hyper|argb|rgb)\b|\b\d{2,3}\s*mm\b", t):
        return "cooler_air"
    # Nothing decisive: surface it in the temporary `other` bucket for review.
    return "other"


def _category_from_title(title_clean: str) -> str | None:
    """Strong title-based hints for sub-classifying messy listings.

    Priority order is load-bearing (verified against 2026-09-16 snapshots):
    cooler internals (heatpipes/tower/TDP/socket) and liquid phrases beat
    the generic mm+fan heuristics — otherwise every tower cooler with a fan
    spec ("MasterAir MA612 Dual Tower 2x120mm ... LGA1700", "AK500S ...
    120mm PWM fan") falls into case_fan, and every "Hydro Bearing" air
    cooler falls into aio.
    """
    if not title_clean:
        return None
    t = title_clean
    if "thermal paste" in t or "thermal grease" in t:
        return "thermal_paste"
    if _THERMAL_COMPOUND_RE.search(t):
        return "thermal_paste"
    # A kit explicitly sold WITHOUT the cooler is never the cooler itself —
    # checked before the model-family regexes (kit titles list compatible
    # cooler models like "NH-U14S, NH-U12A" which would otherwise trip AIR).
    if "mounting kit" in t and "cooler not included" in t:
        return "cooler_accessory"
    # Mounting ADAPTERS for a socket ("Adapter to LGA1700 for SHADOW ROCK
    # 3...") name compatible cooler lines, which is exactly what trips AIR
    # ("shadow rock") — but an adapter has no heatpipes/tower/TDP/fan/liquid
    # of its own, so it is an accessory all the same.
    if ("adapter" in t or "adaptor" in t) and re.search(
            r"\b(lga\s*\d+|am[45]|socket|mounting|bracket)\b", t):
        if not re.search(
                r"\b(heat\s*pipes?|heatpipes?|heatsinks?|tower|tdp|"
                r"radiator|pump|liquid|water[\s\-]*cool)\b", t):
            if not re.search(r"\bfans?\b", t):
                return "cooler_accessory"
    # --- Strong cooler signals first (beat fan/mm heuristics below) ---
    # Air internals and air-only model families never appear on a liquid
    # cooler, so they beat everything below — including a bare vendor
    # "liquid" word (1PC mislabels the air tower BOREAS M2-51D as "liquid
    # cooling": model identity wins over the generic word). The generic
    # "CPU cooler" phrase is NOT in this set (it appears in AIO titles too:
    # "H100i ... Liquid CPU Cooler") — it is checked after the AIO pass.
    # Air internals: heatpipes/heatsinks/towers never appear on bare fans.
    if AIR_TITLE_RE.search(t) or _TOWER_COOLER_RE.search(t):
        return "cooler_air"
    # Model families seen without any cooler word in the title.
    if _AIR_MODEL_RE.search(t):
        return "cooler_air"
    # An LCD/OLED screen on a 240mm+ part is a pump-cap display (AIO), not a
    # fan: air-tower screens pair with 92-140mm fan sizes and never with a
    # socket-compat list ("Frozr-O II 360 LCD ... 3x120mm ARGB" is liquid).
    # Case-insensitive: title_clean is already lowercased here.
    if (re.search(r"\b(240|280|360|420)\s?mm\b", t)
            and re.search(r"\b(lcd|oled)\b", t)):
        return "aio"
    # be quiet!'s "Light Loop" AIO line vs Corsair's "Light Loop" (LL120)
    # FANS: the name alone decides nothing — a 240mm+ radiator or an
    # explicit liquid word makes it the AIO ("LIGHT LOOP 240mm" from a
    # Hebrew TMS title that lost its liquid word to Hebrew-stripping).
    if re.search(r"light loop", t) and (
            re.search(r"\b(240|280|360|420)\s?mm\b", t)
            or re.search(r"(liquid|water[\s\-]*cool|aio)", t)):
        return "aio"
    # AIO liquids: "Liquid ...", "Water Cooler", HydroShift, Kraken, etc.
    if AIO_TITLE_RE.search(t):
        return "aio"
    # Generic cooler phrases, only when no liquid signal claimed the title.
    if _GENERIC_COOLER_PHRASE_RE.search(t):
        return "cooler_air"
    if (
        re.search(r"\btdp\s*:?\s*\d+\s*w\b", t)
        or re.search(r"\b\d+\s*w\s*tdp\b", t)
    ) and re.search(r"\b(?:lga\s*\d+|am[45])\b", t):
        return "cooler_air"
    # --- Accessories (guarded: never when cooler internals present) ---
    # A cooler mentioning its bracket ("NH-U9S ... backplate required") is
    # still a cooler — standalone brackets have no cooler/fan/tower/TDP.
    if (
        re.search(r"\b(?:backplate|mounting bracket|retention bracket)\b", t)
        and re.search(r"\b(?:am[45]|lga\s*\d+|intel|amd)\b", t)
        and not _COOLER_INTERNALS_RE.search(t)
        and "cooler" not in t
        and not re.search(r"\bfans?\b", t)
    ):
        return "cooler_accessory"
    # Fan frames (Phanteks Halos ... Frame) are accessories, not fans.
    # Corsair "FRAME 4000D/4500X/5000D" is a case line — excluded.
    if (
        _FRAME_ACCESSORY_RE.search(t)
        and _FAN_LED_RE.search(t)
        and not _CORSAIR_FRAME_CASE_RE.search(t)
        and not _COOLER_INTERNALS_RE.search(t)
    ):
        return "cooler_accessory"
    # A fan bundle that SHIPS WITH its controller ("Prizm 120 ... 3 in 1
    # Pack With Fan Controller") is fans, not a controller — but only with
    # bundle words (pack/kit/bundle): a pure controller counting its ports
    # ("5 x 4 Pin PWM connectors") has none and stays a controller.
    if ("fan controller" in t or "fan hub" in t):
        if re.search(r"\b(pack|kit|bundle|box|set)\b", t) and _FAN_KIT_RE.search(t):
            return "case_fan"
        return "fan_controller"
    # "Hub mounted" is a fan design phrase (NZXT F140 Hub-Mounted RGB), not
    # a hub product — excluded from the hub rule outright.
    _hub_product = ("hub" in t and "hub mounted" not in t
                    and "hub-mounted" not in t)
    # Hub/splitter kits (PWM/SATA power, RGB) are fan controllers even when
    # the title omits the word "fan" ("10Way 4pin PWM Controller Hub
    # Splitter with Sata Power connector") — unless they ARE a fan kit
    # ("RX120 ... Expansion Requires Hub" with 120mm PWM is fans).
    if ("splitter" in t or _hub_product) and (
        "fan" in t or "rgb" in t or "argb" in t
        or "pwm" in t or "controller" in t
    ):
        if _FAN_KIT_RE.search(t):
            return "case_fan"
        return "fan_controller"
    # "Light Tint" is tinted glass (Fractal Epoch TG RGB Light Tint), not
    # lighting — excluded from both lighting rules.
    _light_tint = "light tint" in t
    if not _light_tint and re.search(r"\b(?:rgb\s+)?(?:led|light)\s+strips?\b", t):
        return "rgb_lighting"
    # LED starter kits / light bars ("Digital RGB LED Starter Kit") are
    # lighting even without the word "strip". The fan guard is real fan
    # evidence (fan words/sizes/RPM), not _FAN_KIT_RE — that also matches
    # a bare "kit", which every starter kit has by definition. Same
    # case/board/cooler guards as the connector rule.
    if (not _light_tint and re.search(r"\bled\b", t)
            and re.search(r"\bstarter\s*kits?\b|\blight\s*bars?\b", t)
            and not re.search(r"\bfans?\b|\b\d{2,3}\s*mm\b|\brpm\b", t)
            and not _CASE_LOOK_RE.search(t)
            and not re.search(
                r"\b(motherboards?|boards?|chipsets?|sockets?|lga\s*\d+|am[45]|"
                r"ddr[345]l?|atx|m[\s\-]?atx|e[\s\-]?atx|mini[\s\-]?itx)\b", t)
            and not _CHIPSETISH_RE.search(t)
            and not _COOLER_INTERNALS_RE.search(t)
            and not re.search(r"\b(motherboards?|cases?|chassis|towers?)\b", t)):
        return "rgb_lighting"
    # A fan kit that SHIPS WITH a controller ("3x SP120 ... with Lighting
    # Node CORE", "LL120 ... with Lighting Node PRO", "Prizm 120 ... with
    # Controller") is still fans — only a standalone controller/strip with
    # no fan is lighting.
    if not _light_tint and re.search(
            r"\b(?:rgb\s+light|led\s+light|lighting node|controller|remote)\b", t):
        if _FAN_KIT_RE.search(t):
            return "case_fan"
        return "rgb_lighting"
    # Generic small parts (connectors/cables/adapters/modules) with no
    # board/case/cooler/fan signals: RGB-Connector, LAN216 USB modules, etc.
    # Board-identity guard is deliberately narrow (board/chipset/socket/DDR/
    # form-factor words only): interface words like SATA/USB/PCIe/M.2 also
    # appear in accessory titles ("SATA power connector", "USB module") and
    # must not block them — real boards always name a chipset/socket too.
    # Fan-kit and case guards come first: a fan's own connectors ("4 pin PWM
    # connector" on a 120mm PWM fan) and a case's bundled controller ("5x RGB
    # Fans ... Glass Windows ... 770x225x595mm") are not accessories.
    if (
        _CONNECTOR_RE.search(t)
        and not _FAN_KIT_RE.search(t)
        and not _CASE_LOOK_RE.search(t)
        and not re.search(
            r"\b(motherboards?|boards?|chipsets?|sockets?|lga\s*\d+|am[45]|"
            r"ddr[345]l?|atx|m[\s\-]?atx|e[\s\-]?atx|mini[\s\-]?itx)\b", t)
        and not _CHIPSETISH_RE.search(t)
        and not _COOLER_INTERNALS_RE.search(t)
        and not re.search(r"\b(motherboards?|cases?|chassis|towers?)\b", t)
    ):
        # Fan-hub wording ("controller hub splitter with SATA power") is a
        # fan controller; case mods (USB/ARGB/front-panel modules) get their
        # own subtype; plain connectors are cooler accessories (all land in
        # the `accessories` umbrella downstream).
        if re.search(r"\b(hub|controller)\b", t) and not re.search(
                r"\b(module|lan\d+|lancool|front\s*panel)\b", t):
            return "fan_controller"
        if re.search(r"\b(module|lan\d+|lancool|front\s*panel)\b", t):
            return "case_accessory"
        return "cooler_accessory"
    # Splitter semantics without the word ("4 pin - female to two
    # females - 30cm"): pin + male/female ends + length is a cable or
    # splitter, never a case/fan/board. The fan guard is real fan
    # evidence (see the LED rule above), not bare-"kit" matching.
    if (
        re.search(r"\bfemales?\b|\bmales?\b", t)
        and re.search(r"\b\d+\s*pins?\b|\bpins?\b", t)
        and not re.search(r"\bfans?\b|\b\d{2,3}\s*mm\b|\brpm\b", t)
        and not _CASE_LOOK_RE.search(t)
        and not re.search(
            r"\b(motherboards?|boards?|chipsets?|sockets?|lga\s*\d+|am[45]|"
            r"ddr[345]l?|atx|m[\s\-]?atx|e[\s\-]?atx|mini[\s\-]?itx)\b", t)
        and not _CHIPSETISH_RE.search(t)
        and not _COOLER_INTERNALS_RE.search(t)
        and not re.search(r"\b(motherboards?|cases?|chassis|towers?)\b", t)
    ):
        return "cooler_accessory"
    if "starter kit" in t and "fan" in t:
        return "case_fan"
    if "expansion kit" in t and "fan" in t:
        return "case_fan"
    # Hub-mounted-LED fans (NZXT F140 Hub-Mounted RGB): the hub is the LED
    # mount design, the product is a sized fan.
    if "hub mounted" in t or "hub-mounted" in t:
        if re.search(r"\b\d{2,3}\s*mm\b", t):
            return "case_fan"
    # --- Case fans (all branches exclude cooler internals) ---
    if (
        re.search(r"\b\d{2,3}\s*mm\b", t)
        and re.search(r"\bfans?\b", t)
        and not _COOLER_INTERNALS_RE.search(t)
        and not re.search(r"\bcooler\b", _cooler_brandless(t))
    ):
        return "case_fan"
    # Many vendor feeds omit the word "fan" from model-style titles
    # ("NF-A14 140MM PWM", "120mm ... RPM", "CFD 120mm ... 1200rpm").  Do
    # not let coolers or socket-compatible parts fall into case_fan.
    if (
        re.search(r"\b\d{2,3}\s*mm\b", t)
        and re.search(_RPM_RE, t)
        and not _COOLER_INTERNALS_RE.search(t)
        and not re.search(r"\bcooler\b", _cooler_brandless(t))
        and "radiator" not in t
    ):
        return "case_fan"
    # Cooler Master's fan lines never spell "fan" as its own token
    # ("MasterFan MF120") and single packs carry no "mm" suffix, so every
    # branch above misses them — while the bare "cooler" rule below reads
    # the BRAND word "Cooler Master" as product evidence and filed the
    # whole MasterFan/SickleFlow range as air coolers.
    if re.search(r"\bmaster\s*fan\b|\bsickleflow\b", t) and not (
            _COOLER_INTERNALS_RE.search(t)):
        return "case_fan"
    # Brand-aware: "Cooler Master" is a maker name, not a product-type
    # word — strip it before the bare "cooler" evidence rules, so a
    # MasterFan without mm/rpm signals falls through to its vendor bucket
    # instead of landing in CPU cooling.
    t_nobrand = _cooler_brandless(t)
    if (
        re.search(r"\bcooler\b", t_nobrand)
        and re.search(r"\b\d{2,3}\s*mm\b", t_nobrand)
        and not _COOLER_INTERNALS_RE.search(t)
    ):
        return "case_fan"
    if re.search(r"\bcooler\b", t_nobrand):
        return "cooler_air"
    # --- broad fallbacks, used only when the vendor guess is missing/unknown ---
    if re.search(r"\b(ssd|solid state|nvme|m\.2)\b", t):
        return "storage"
    if re.search(r"\bddr[345]\b", t) and re.search(
        r"\b(ram|memory|dimms?|vengeance|trident|ripjaws|fury|predator)\b|\d+\s?gb\b", t
    ):
        return "memory"
    if re.search(r"\b(?:geforce|radeon|quadro)\b", t):
        return "gpu"
    # \b after a single digit can never match real cards (RX 7600, RTX 5060Ti
    # — a digit follows the digit). Match 3-4 digit model numbers instead;
    # no trailing \b so Ti/Super/XT suffixes and spaceless "RTX5060" still hit.
    if re.search(r"\b(?:rtx\s?\d{3,4}|rx\s?\d{3,4}|arc\s?[ab]\s?\d{3})", t):
        return "gpu"
    if re.search(r"\b(power supply|psu|80 plus|80\+|cybenetics)\b", t) and re.search(
        r"\b\d{3,4}\s?w\b", t
    ):
        return "psu"
    if re.search(r"\b(case|chassis|tower)\b", t) and re.search(
        r"\b(atx|micro-atx|matx|mini-itx|itx|e-atx)\b", t
    ):
        return "case"
    return None


RISER_RE = re.compile(
    r"\b(risers?|pci-?e?\s?(riser|extender|extension|splitter)|ver00\d{1,2}[a-z]?|"
    r"mining\s?(frame|rig|bundle)|gpu\s?(riser|extender|splitter))\b",
    re.I,
)
# "mining/crypto" CARDS are junk, but mining *motherboards* stay boards.
MINING_CARD_RE = re.compile(
    r"\b(crypto|bitcoin|btc|ethereum|mining|miner)\b",
    re.I,
)
BOARD_EVIDENCE_RE = re.compile(r"\b(motherboard|board)\b", re.I)
MONITOR_RE = re.compile(r"\b(monitor|television|led tv)\b", re.I)

# GPU support brackets / holders / anti-sag stands are accessories, never GPUs.
# Checked before the vendor-guess win so a "gpu" guess can't keep them as cards.
# Verified against current snapshots: no real GPU title contains these words.
# Bare "holder"/"bracket" alone also matches cooler mounting brackets, so those
# only count with GPU context (gpu/vga/graphics); anti-sag phrases are
# unambiguous on their own.
GPU_HOLDER_SPECIFIC_RE = re.compile(
    r"\b(support\s+brace|anti[\s-]?sag|sag\s+holder|gpu\s+stand)\b",
    re.I,
)
GPU_HOLDER_GENERIC_RE = re.compile(
    r"\b(holders?|brackets?)\b",
    re.I,
)
GPU_CONTEXT_RE = re.compile(r"\b(gpu|vga|graphics|video\s*cards?)\b", re.I)


def _is_gpu_holder(title_clean: str) -> bool:
    if GPU_HOLDER_SPECIFIC_RE.search(title_clean):
        return True
    return bool(
        GPU_HOLDER_GENERIC_RE.search(title_clean)
        and GPU_CONTEXT_RE.search(title_clean)
    )

TMS_FLAG_SUFFIXES = ("bundle-only", "new-pc-deal")


def _split_category_flags(guess: str | None) -> tuple[str, set[str]]:
    """Split a vendor category_guess into (base, flags).

    TMS appends ":bundle-only" / ":new-pc-deal" to the guess (tms.py).
    The base alone is looked up in CATEGORY_ALIASES; the flags ride along
    as offer attributes. Never looks up the suffixed string.
    """
    raw = str(guess or "")
    parts = raw.split(":")
    base = (parts[0] or "").strip()
    flags: set[str] = set()
    for part in parts[1:]:
        key = part.strip().lower()
        if key in TMS_FLAG_SUFFIXES:
            flags.add(key)
    # Legacy safety: a guess that already embeds the flag without a colon
    # (should not happen from the spider, but old snapshots exist).
    compact = _compact_key(base)
    if "bundleonly" in compact:
        flags.add("bundle-only")
    if "newpcdeal" in compact:
        flags.add("new-pc-deal")
    return base, flags


def _is_junk_listing(
    title_clean: str,
    category_guess_base: str = "",
    url: str = "",
) -> bool:
    if RISER_RE.search(title_clean):
        return True
    m = MINING_CARD_RE.search(title_clean)
    if not m:
        return False
    # Mining motherboards stay boards, mining CARDS go to "other".
    # A bare motherboard guess is not enough: Plonter misfiles its crypto
    # expansion card (DCBTC2 "Crypto Mining Card") under Motherboards, so a
    # motherboard guess only protects titles with real board signals
    # (board words, chipset, socket, DDR, or form factor). Real mining
    # boards (B250 MINING EXPERT etc.) always carry at least one.
    window = title_clean[max(0, m.start() - 40):m.end() + 40]
    if BOARD_EVIDENCE_RE.search(window):
        return False
    if _BOARD_SIGNAL_RE.search(title_clean) or _CHIPSETISH_RE.search(title_clean):
        return False
    if _compact_key(category_guess_base) in ("motherboard", "motherboards"):
        # Guess says board but the title has zero board signals and names a
        # card/adapter/riser/extender — trust the title, it is a card.
        if re.search(r"\b(cards?|adapters?|risers?|extenders?|expansions?)\b",
                     title_clean):
            return True
        return False
    if re.search(r"motherboard|/board", str(url or "").lower()):
        return False
    return True


# Whole computers 1PC files under its storage tree: laptops (מחשב נייד),
# mini PCs (מחשב מיני / מיני מחשב), NAS units (נאס, שרת NAS, "8Bay"). Drives
# MADE for a NAS ("IronWolf ... ל-NAS", "WD Red NAS") and portable SSDs
# ("כונן SSD נייד") stay storage: the computer words never appear on them.
_COMPUTER_IN_STORAGE_RE = re.compile(
    r"מחשב\s*(?:נייד|מיני)|מיני\s*מחשב|^\s*נאס\b|שרת\s*NAS|"
    r"\b(?:laptop|notebook|mini[\s-]?pc)\b|\b\d{1,2}[\s-]?bay\b",
    re.I,
)


def _reclassify(category: str, title_clean: str, raw_title: str = "") -> str:
    if category == "gpu" and MONITOR_RE.search(title_clean):
        return "other"
    if category == "storage" and _COMPUTER_IN_STORAGE_RE.search(
            f"{raw_title} {title_clean}"):
        return "other"
    return category

def title_category(raw_title: str, title_clean: str | None = None) -> str | None:
    """The category one title argues for: Hebrew hint + English classifier.

    Shared by the per-listing pass (canonical_category) and the product-level
    cooling re-vote, which used to re-vote on the Hebrew-stripped English
    alone: "קירור נוזלי למעבד ... Corsair iCUE H150i ... 360mm RGB 75CFM"
    then lost its liquid word and 19 AIOs shipped as case fans (Oct 2026).
    """
    is_a = _is_a_category(raw_title)
    if is_a:
        return is_a
    if title_clean is None:
        title_clean = _clean(str(raw_title or "")).lower()
    hebrew_cat = _hebrew_category_hint(str(raw_title or ""))
    title_cat = _category_from_title(title_clean)
    if hebrew_cat in ACCESSORY_CATEGORIES:
        # Explicit Hebrew accessory wording names the product itself, even
        # when the title also names the fan/cooler it fits ("ערכת הרחבה ...
        # עם מאוורר NF-P12", "רפידות ... למאווררי מארז Noctua", "פד תרמי
        # ... 100x100mm"). English fan-only evidence in those titles is
        # compatibility prose, so it must not win.
        return hebrew_cat
    if hebrew_cat in ("aio", "cooler_air", "case_fan", "thermal_paste"):
        # English accessory evidence (a real hub/strip/frame/bracket title)
        # still wins over a coarse Hebrew cooler/fan hint — e.g. a Hebrew
        # "מאוורר למארז" fan kit titled "... with Lighting Node" is decided
        # by the fan+controller rule above, not here. But a Hebrew liquid
        # hint beats an English miss (model-only titles like HydroShift with
        # no English liquid word).
        if title_cat in ACCESSORY_CATEGORIES and hebrew_cat in (
            "aio", "cooler_air", "case_fan"):
            pass
        elif title_cat in ("aio", "cooler_air", "case_fan",
                           "thermal_paste") and title_cat != hebrew_cat:
            # Both sides claim a primary type but disagree: trust Hebrew for
            # the vendor's own storefront language (TMS "קירור נוזלי למעבד
            # ... HydroShift" has no English liquid word — English says
            # nothing/air, Hebrew says liquid), unless English found cooler
            # internals Hebrew cannot see (heatpipes/TDP/tower in English),
            # or Hebrew only said the generic "קירור למעבד" (CPU cooling,
            # air OR liquid) against an explicit English liquid word
            # ("Tulong Warrior W360 ... Water Cooler").
            if _COOLER_INTERNALS_RE.search(title_clean) and hebrew_cat == "case_fan":
                pass
            elif hebrew_cat == "cooler_air" and title_cat == "aio":
                pass
            elif (
                hebrew_cat == "aio"
                and title_cat == "cooler_air"
                and (
                    AIR_TITLE_RE.search(title_clean)
                    or _TOWER_COOLER_RE.search(title_clean)
                    or _AIR_MODEL_RE.search(title_clean)
                )
            ):
                # An air-only model identity beats the vendor's coarse
                # Hebrew "נוזלי" word: 1PC labels the air tower BOREAS
                # M2-51D as "קירור נוזלי" and it shipped as the only
                # air cooler under Water (Oct 2026). Weak English air
                # evidence ("air cooler" phrase, bare brand "cooler")
                # still loses to Hebrew — real AIO titles are safe from
                # this set by construction (heatpipes/towers/air-only
                # families never name a liquid cooler).
                pass
            else:
                title_cat = hebrew_cat
        elif title_cat is None:
            title_cat = hebrew_cat
    return title_cat


def canonical_category(
    guess: str | None, title: str = "", url: str = "", sku: str = ""
) -> str:
    """Map vendor category guesses into canonical categories.

    TMS flag suffixes (":bundle-only", ":new-pc-deal") are split off first —
    only the base is ever looked up in CATEGORY_ALIASES.

    `sku` is consulted ONLY as accessory evidence in the case-peel below
    (vendor SKUs like "RGB-Extender" name the part when the title is a
    bare spec fragment). It never drives primary classification — SKU
    tokens name whole model lines that collide with product families.
    """
    guess_base, _flags = _split_category_flags(guess)
    raw_key = _compact_key(guess_base).replace("bundleonly", "").replace(
        "newpcdeal", ""
    )
    raw_title = str(title or "")
    title_clean = _clean(raw_title).lower()

    # Manufacturer's exact accessory SKU, verified on its product page
    # (JSON-LD sku FD-A-BRKT-001): 1PC wrongly labels the bracket as an SSD.
    # Scoped to this code, never a generic substring guess about drive models.
    if re.search(r"\bFD-A-BRKT-001\b", f"{raw_title} {sku}", re.I):
        return "accessories"

    # Quadro Sync is a synchronization add-in board, not a GPU. Keep the
    # match to the named board so cards that mention Sync compatibility stay GPUs.
    if re.fullmatch(r"(?:(?:pny|nvidia)\s+)*quadro\s+sync\s+ii", title_clean):
        return "accessories"

    # GPU holders / brackets / anti-sag stands are accessories, never GPUs —
    # re-routed before the vendor guess can win. Bare holder/bracket needs
    # GPU context so cooler mounting brackets are not hijacked.
    if _is_gpu_holder(title_clean):
        return "accessories"

    # Hard blacklist: risers / mining cards never enter a build category —
    # dump them into "other" (owner decision, Aug 2026). Mining motherboards
    # stay boards via board-evidence (title window, board signals, or URL).
    if _is_junk_listing(title_clean, guess_base, url):
        return "other"

    is_a = _is_a_category(raw_title)
    if is_a:
        return "accessories" if is_a in ACCESSORY_CATEGORIES else is_a

    # Hebrew-first: TMS/Ivory titles carry the category in Hebrew
    # ("קירור נוזלי"=liquid, "מארז"=enclosure, "קירור למעבד"=CPU cooler).
    # _clean strips Hebrew entirely, so consult the raw title before the
    # English classifier. The Hebrew hint is authoritative for the coarse
    # fan-vs-air-vs-liquid split; the English pass below still refines
    # accessories (frames, hubs, strips) which Hebrew never names.
    title_cat = title_category(raw_title, title_clean)

    if raw_key in CATEGORY_ALIASES:
        category = CATEGORY_ALIASES[raw_key]
    elif raw_key.startswith("case") and "fan" not in raw_key:
        category = "case"
    else:
        # No usable vendor guess — fall back to title detection before "other".
        category = title_cat or "other"

    # Single umbrella Accessories category: the old granular accessory ids
    # (thermal_paste / fan_controller / rgb_lighting / cooler_accessory /
    # case_accessory) merge here; the old value is preserved in
    # attributes.accessory_type.
    if category in ACCESSORY_CATEGORIES:
        return "accessories"

    # A case "Kit" with nothing case-like and no fans is a conversion kit
    # for a case (Lian Li O11D EVO "Upright GPU Black Kit", "Front Mesh Kit").
    if (category == "case" and re.search(r"\bkit\b", title_clean)
            and not _CASE_LOOK_RE.search(title_clean)
            and not _FAN_WORD_RE.search(raw_title)):
        return "accessories"

    # Plonter sometimes puts accessory items under COMPUTER CASES (and 1PC
    # files case mods like the LAN216 USB/ARGB modules under `case`).
    # Peel off accessory-only titles, but never a genuine case: cases name a
    # form factor/tower/chassis, a fan array (Nx120mm), glass/windows, or
    # WxHxD dimensions — accessories never do.
    if category == "case" and title_cat in ACCESSORY_CATEGORIES:
        # "COMPUTER CASES" is a noisy Plonter parent category.  It also
        # contains genuine cases whose marketing copy mentions bundled RGB
        # strips/controllers, so only peel off unambiguous accessory-only
        # titles (splitters, hubs, strips, kits, connectors, modules, frames,
        # or thermal paste).
        looks_like_case = bool(_CASE_LOOK_RE.search(title_clean))
        accessory_only = (
            title_cat in ("thermal_paste", "cooler_accessory",
                          "case_accessory", "fan_controller", "rgb_lighting")
            and not looks_like_case
        )
        if accessory_only:
            return "accessories"
        return "case"

    # Same peel on SKU-only evidence: the title can be a bare spec
    # fragment ("4 pin - female to two females - 30cm") while the vendor
    # SKU names the part ("RGB-Extender"). Only when the title says
    # nothing decidable (title_cat None) and nothing looks like a case —
    # a conflicting primary title verdict always wins.
    if category == "case" and title_cat is None and sku:
        try:
            sku_cat = _category_from_title(_clean(str(sku)))
        except Exception:
            sku_cat = None
        if sku_cat in ("thermal_paste", "cooler_accessory",
                       "case_accessory", "fan_controller", "rgb_lighting") \
                and not _CASE_LOOK_RE.search(title_clean):
            return "accessories"

    # Ambiguous cooling guesses ("Fans and Cooling solutions", "cpu cooler").
    if category == "cooling":
        if title_cat in (
            "aio",
            "cooler_air",
            "case_fan",
            "fan_controller",
            "rgb_lighting",
            "thermal_paste",
            "cooler_accessory",
            "case_accessory",
        ):
            return "accessories" if title_cat in ACCESSORY_CATEGORIES else title_cat
        return _cooling_fallback(title_clean)

    # Vendor feeds also use "cooling_other" for CPU coolers and fan hubs.
    # Re-run the title classifier for this broad bucket instead of exposing
    # those products under an undifferentiated category.
    if category == "cooling_other" and title_cat in (
        "aio",
        "cooler_air",
        "case_fan",
        "fan_controller",
        "rgb_lighting",
        "thermal_paste",
        "cooler_accessory",
        "case_accessory",
    ):
        return "accessories" if title_cat in ACCESSORY_CATEGORIES else title_cat
    if category == "cooling_other":
        return _cooling_fallback(title_clean)

    if category == "case_fan" and title_cat in ("cooler_air", "aio"):
        return title_cat

    # Explicit fan buckets holding an accessory (frames, standalone hubs):
    # the title is authoritative over the vendor bucket.
    if category == "case_fan" and title_cat in ACCESSORY_CATEGORIES:
        return "accessories"

    if category == "cooler_air" and title_cat == "case_fan":
        return title_cat

    # Explicit cooler buckets holding a pure accessory (mounting kit filed
    # under cpu cooling): same rule, opposite direction.
    if category in ("cooler_air", "aio") and title_cat in ACCESSORY_CATEGORIES:
        return "accessories"

    if category in ("fan_controller", "rgb_lighting") and title_cat == "case":
        return "case"

    # Accessory words in a case title describe bundled lighting/fans, not the
    # product's primary type.
    if category in ("fan_controller", "rgb_lighting") and re.search(
        r"\b(?:tower|chassis|case|atx|e-?atx|m-?atx|itx)\b", title_clean
    ):
        return "case"

    if category in ("cooler_air", "aio") and title_cat in ("cooler_air", "aio"):
        return title_cat

    return _reclassify(category, title_clean, raw_title)


# --------------------------------------------------------------------------
# Listing identity
# --------------------------------------------------------------------------

def listing_key(listing: dict) -> str:
    """
    Build a stable unique key for a vendor listing.

    Special handling:
    - 1PC product URLs contain stable numeric product IDs; 1PC vendor_sku is
      NOT unique (Hebrew color slugs repeat across products).
    - Ivory can repeat `barcode` across catalog IDs, so prefer URL id.
    """
    vendor = canonical_vendor_id(listing.get("vendor_id"))
    sku = str(listing.get("vendor_sku", "") or "").strip()
    url = str(listing.get("url", "") or "").strip()

    if vendor == "1pc":
        # Pre-redesign /en/product-153876-slug, new /web/product/213835
        # and canonical /web/item/107265 (JSON-LD url) — all carry the
        # stable numeric product id.
        m = re.search(r"(?:product-|/product/|/item/)(\d+)", url)
        if m:
            return f"1pc:{m.group(1)}"
        if sku:
            return f"1pc:{sku}"

    if vendor == "ivory":
        m = re.search(r"[?&]id=(\d+)", url)
        if m:
            return f"ivory:{m.group(1)}"
        if sku:
            return f"ivory:{sku}"

    if sku:
        return f"{vendor}:{sku}"

    if url:
        return f"{vendor}:{hashlib.sha1(url.encode('utf-8')).hexdigest()[:12]}"

    payload = json.dumps(listing, sort_keys=True, ensure_ascii=False)
    return f"{vendor}:{hashlib.sha1(payload.encode('utf-8')).hexdigest()[:12]}"


def normalize_sku(value: str | None) -> str:
    """
    Normalize vendor SKU for exact SKU matching.

    Decodes URL-encoded Hebrew SKUs and removes non-alphanumerics.
    """
    s = unquote(str(value or ""))
    s = html.unescape(s)
    # Replacement characters are already-lossy vendor encoding artifacts,
    # never part of a product identity.
    s = s.replace("\ufffd", " ")
    s = unicodedata.normalize("NFKC", s)
    s = HEBREW.sub(" ", s)
    s = re.sub(r"[^A-Za-z0-9]", "", s)
    return s.upper()


def match_text(listing: dict) -> str:
    """
    Text used for matching.

    Combines vendor SKU and raw title because vendor SKUs often contain
    the model, especially for TMS and Plonter.
    """
    return _clean(f"{listing.get('vendor_sku', '')} {listing.get('title_raw', '')}")


# Compact brand forms ("lianli", "teamgroup", "bequiet"): vendors print the
# same brand joined or spaced, and the spaced-alias search alone missed the
# joined spelling (brand undetected -> its token leaked into model codes).
_BRAND_COMPACTS: dict[str, str] = {}
for _alias, _brand in BRAND_ALIASES.items():
    _BRAND_COMPACTS.setdefault(re.sub(r"[^a-z0-9]", "", _alias), _brand)
    _BRAND_COMPACTS.setdefault(re.sub(r"[^a-z0-9]", "", _brand.lower()), _brand)
_BRAND_COMPACT_ORDER = sorted(_BRAND_COMPACTS, key=len, reverse=True)


def detect_brand(text: str) -> str | None:
    t = " " + _clean(text).lower() + " "
    best_len = 0
    best_brand = None

    for alias, brand in BRAND_ALIASES.items():
        if f" {alias} " in t:
            if len(alias) > best_len:
                best_len = len(alias)
                best_brand = brand

    if best_brand is not None:
        return best_brand

    # Joined/spaced variants: a run of title tokens whose concatenation is a
    # known brand compact ("lianli ...", "team group ...", "bequiet ...").
    tokens = [tok for tok in re.split(r"[^a-z0-9]+", t) if tok]
    for compact in _BRAND_COMPACT_ORDER:
        if len(compact) < 4:
            continue  # short brands are already token-exact above
        for start in range(len(tokens)):
            joined = ""
            for token in tokens[start:]:
                joined += token
                if joined == compact:
                    return _BRAND_COMPACTS[compact]
                if len(joined) > len(compact):
                    break
    return None


def extract_mpn(text: str) -> str | None:
    """
    Extract likely manufacturer part number from SKU/title.

    The token is returned **as printed** (uppercased, punctuation kept:
    "FD-C-POV2A-02"). Punctuation is part of the part number and this value
    is what ships as the product's `part_numbers` / display MPN, so stripping
    it here made the displayed form depend on which vendor happened to print
    the dashes — a product only showed "MZ-V9P2T0BW" while some vendor's
    detail page supplied one, and "MZV9P2T0BW" otherwise (the Sep 2026 golden
    fixture flake). Identity keys are compacted separately (mpn_part_key), so
    matching is unaffected by the spelling kept here.
    """
    t = _clean(text).upper()
    found = []

    for pattern in MPN_PATTERNS:
        found.extend(re.findall(pattern, t))

    if not found:
        return None

    # Prefer longer MPNs; usually more specific.
    found.sort(key=len, reverse=True)
    for cand in found:
        compact = re.sub(r"[^A-Z0-9]", "", cand)
        # Pure-digit strings of 12+ chars are GTIN/EAN barcodes, not
        # manufacturer part numbers (e.g. 4711377028363). Accepting them
        # as MPNs produced products literally named after their barcode.
        if compact.isdigit() and len(compact) >= 12:
            continue
        return cand.strip("-")
    return None


def _strip_gv_prefix(key: str) -> str:
    """Strip Gigabyte's vendor prefix for cross-vendor keying.

    Gigabyte cards are listed as "GV-N5070AERO OC-12GD" by some vendors and
    "N5070AEROOC12GD" by others (likewise "GV-R9070..." vs "R9070...") — the
    same card. The normalized part key drops the leading GV so both land on
    one product. Only applies when the remainder still looks like a part
    number (3+ chars with a digit).
    """
    if len(key) > 5 and key.startswith("gv"):
        rest = key[2:]
        if len(rest) >= 3 and re.search(r"\d", rest):
            return rest
    return key


def mpn_part_key(mpn: str | None) -> str:
    """Normalized lookup key for an MPN/SKU part number (tiers 3+4 share
    this so a part reached via its MPN meets the same part reached via its
    vendor SKU)."""
    return _strip_gv_prefix(_compact_key(mpn))


def mpn_affix_related(a: str | None, b: str | None) -> bool:
    """True when two MPN candidates are the same code at different
    truncation levels (one compact form affixes the other, modulo the GV
    vendor prefix) — e.g. "GVN5070AERO" vs "N5070AEROOC12GD", "KFGX" vs
    "WD161KFGX". Used to tell truncation apart from true conflicts.

    A one-character tail is the opposite: it is a variant suffix, not a
    truncation. "GX870MAORUSELITEWIFI7" vs "...WIFI7I" (Gigabyte's ICE
    white board) and "...WIFI7P" (the Plus revision) differ by exactly one
    printed suffix letter, so treating them as truncation over-merges two
    different boards into one product.

    The guard is deliberately one-sided. Those suffix letters hang off the
    END of the shorter code; a one-character difference at the FRONT is
    the maker's own printed prefix ("GB760DS3HDDR4" vs "B760-DS3H-DDR4"),
    which is how the same board legitimately prints at two vendors.
    """
    if not a or not b:
        return False
    c = _strip_gv_prefix(_compact_key(a))
    n = _strip_gv_prefix(_compact_key(b))
    if not c or not n or c == n:
        return bool(c and n)
    short, long = (c, n) if len(c) < len(n) else (n, c)
    if len(long) - len(short) == 1 and long.startswith(short):
        return False
    return (n.startswith(c) or n.endswith(c)
            or c.startswith(n) or c.endswith(n))


def _prefer_printed(*values: str) -> str:
    """Pick one spelling among equivalent part-number variants.

    Punctuation-bearing first (that is how the manufacturer/vendor prints a
    part number: "MZ-V9P2T0BW", not "MZV9P2T0BW"), then the longer, then
    lexicographic so the choice is deterministic no matter which source
    answered first. Feeds the display/`part_numbers` value only — every
    match key goes through mpn_part_key().
    """
    def rank(value: str) -> tuple[int, int, str]:
        text = str(value)
        return (0 if re.search(r"[^A-Za-z0-9]", text) else 1, -len(text), text)

    return min((str(value) for value in values), key=rank)


def prefer_longer_mpn(current: str | None, candidate: str | None) -> str | None:
    """Reconcile two MPN candidates for one listing.

    Pattern extraction truncates at spaces/slashes ("GV-N5070AERO" out of
    "GV-N5070AERO OC-12GD", "KF432C16BBK2" out of "KF432C16BBK2/16",
    "BW029" out of "BW029EU") while the vendor SKU — or a detail scrape —
    carries the full code; conversely a detail row sometimes carries only
    the tail ("KFGX" for "WD161KFGX"). When one compact candidate extends
    the other (affix, modulo the GV vendor prefix), the longer one is the
    full part number — take it. Unrelated candidates (different parts)
    resolve to `current` (status quo: the earlier/authoritative source
    wins over fallback/detail sources).

    Two spellings of the SAME part number (same compact key) resolve to the
    printed one (see _prefer_printed) rather than to whichever source
    answered first, so the displayed part number is stable run to run.
    """
    if not current:
        return candidate
    if not candidate:
        return current
    if _compact_key(current) == _compact_key(candidate):
        return _prefer_printed(current, candidate)
    c = _strip_gv_prefix(_compact_key(current))
    n = _strip_gv_prefix(_compact_key(candidate))
    if c == n:
        return _prefer_printed(current, candidate)
    if n.startswith(c) or n.endswith(c) or c.startswith(n) or c.endswith(n):
        return candidate if len(n) > len(c) else current
    return current


def sku_as_mpn(vendor_sku: str | None) -> str | None:
    """Fallback MPN for listing spiders that carry the manufacturer part
    number as their SKU (TMS/Plonter/Ivory all do) without it matching any
    MPN_PATTERNS brand prefix — e.g. ARKTEK's "AK-H81MEL-VS", a bare
    Supermicro "MZ73-LM0", Gigabyte "GB550MAORUSE".

    Guard rails (all must hold, else None):
    - must contain BOTH letters and digits (pure digits are vendor ids like
      1PC's "217314" or bar codes; pure letters are generic slugs),
    - 4-22 alphanumeric chars,
    - at least one dash OR 4+ compact chars — short vendor codes such as
      "BL114" are still valid when they contain both letters and digits.

    Returns the SKU in the form the vendor printed it (uppercased, internal
    whitespace collapsed, punctuation kept: "MZ-V9P2T0BW"). The compact form
    is only the *key* (mpn_part_key) — merging with detail scrapes and other
    vendors' identical part numbers happens on that key regardless of how
    each side hyphenates, while `part_numbers` keeps a canonical printed
    spelling instead of whichever source answered first.
    """
    if not vendor_sku:
        return None
    compact = re.sub(r"[^A-Za-z0-9]", "", str(vendor_sku))
    if not compact:
        return None
    if len(compact) < 4 or len(compact) > 22:
        return None
    if not re.search(r"[A-Za-z]", compact) or not re.search(r"\d", compact):
        return None
    # NOTE: no digit-leading rejection here. The letters+digits requirement
    # above already excludes pure-numeric vendor ids ("217314") and pure
    # slugs, while digit-leading MPNs are legitimate and common (G.Skill
    # "5600J3636C16GX2-RS5K", Lenovo "4X71M23186x2"). A previous
    # fullmatch guard for `\d+([A-Z]+\d*)*` rejected exactly those and split
    # same-SKU cross-vendor listings into duplicate products (Sep 2026).
    return re.sub(r"\s+", "", str(vendor_sku)).upper()


# --------------------------------------------------------------------------
# Manufacturer model codes (Gigabyte)
# --------------------------------------------------------------------------
#
# Israeli retailers key Gigabyte boards on distributor codes, not on
# Gigabyte's model ("GB650AORUSEAX" at TMS/1PC, "B850AELITEWF7" at Ivory,
# "B650-AORUS-ELITE-AX" at Yahav), so the same board landed on up to three
# products and no exact-identifier join (Icecat, mfr pages) could hit it.
# Every one of those codes is the model squeezed together, optionally
# behind a "G"/"GB" distributor prefix, with words cut down to initials or
# consonants ("ELITE" -> "E", "WIFI7" -> "WF7"). A model is therefore read
# only from text the vendor printed (title, 1PC "Model:", Ivory "דגם") and
# kept only when that run of words accounts for the listing's own code,
# character for character — never inferred, never padded.

_MODEL_CODE_BRANDS = frozenset({"Gigabyte"})
_MODEL_CODE_WORD_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9\-]*")
_MODEL_CODE_MAX_WORDS = 9


def _abbreviates(word: str, chunk: str) -> bool:
    """`chunk` is `word` cut down the way distributor codes do it: same
    first character, letters dropped but never reordered, every digit kept
    ("ELITE"->"E", "WIFI7"->"WF7", "DDR4"->"D4"; never "B650"->"B65")."""
    if not chunk or chunk[0] != word[0]:
        return False
    if re.sub(r"\D", "", chunk) != re.sub(r"\D", "", word):
        return False
    rest = iter(word)
    return all(ch in rest for ch in chunk)


def _words_spell_code(words: tuple[str, ...], code: str) -> bool:
    """True when the words, in order, spell exactly `code`: the first word
    verbatim (the chipset line, "B650"/"Z890I"), each later one verbatim or
    abbreviated, nothing left over on either side."""
    memo: dict[tuple[int, int], bool] = {}

    def go(i: int, pos: int) -> bool:
        if i == len(words):
            return pos == len(code)
        if (i, pos) in memo:
            return memo[(i, pos)]
        word = words[i]
        ok = False
        if i == 0:
            ok = code.startswith(word, pos) and go(1, pos + len(word))
        else:
            for end in range(pos + 1, min(len(code), pos + len(word)) + 1):
                if _abbreviates(word, code[pos:end]) and go(i + 1, end):
                    ok = True
                    break
        memo[(i, pos)] = ok
        return ok

    return bool(words) and go(0, 0)


def _code_bodies(code: str) -> set[str]:
    """A vendor code and the same code without the distributor prefix."""
    compact = re.sub(r"[^A-Z0-9]", "", code.upper())
    bodies = {compact}
    for prefix in ("GB", "G"):
        if compact.startswith(prefix) and len(compact) > len(prefix) + 2:
            bodies.add(compact[len(prefix):])
    return bodies


def _printed_spans(text: str):
    """Every run of up to _MODEL_CODE_MAX_WORDS Latin words in `text`, as
    (printed span, uppercase word tuple split on dashes, the next word or
    None)."""
    words = list(_MODEL_CODE_WORD_RE.finditer(re.sub(r"[֐-׿]", " ", text)))
    for i in range(len(words)):
        tokens: list[str] = []
        for j in range(i, min(len(words), i + _MODEL_CODE_MAX_WORDS)):
            tokens.extend(t for t in words[j].group(0).upper().split("-") if t)
            following = words[j + 1].group(0) if j + 1 < len(words) else None
            yield text[words[i].start():words[j].end()], tuple(tokens), following


# Words that may follow a printed model without being part of it: form
# factor, platform, memory generation of the platform, ports, colour. Any
# other word right after the matched span ("... WIFI7 ICE" when the code
# stops at WIFI7) means title and code disagree on the variant.
_MODEL_CODE_TRAILING_NOISE_RE = re.compile(
    r"^(?:E-?ATX|M?-?ATX|MICRO(?:-ATX)?|MINI(?:-ITX)?|ITX|AMD|INTEL|AM[45]|"
    r"LGA\d*|S?TR[X]?\d*|\d{4}|DDR5|HDMI|DP|DISPLAYPORT|VGA|USB\S*|"
    r"\d+X\S*|THUNDERBOLT|BLACK|WHITE|MOTHERBOARD)$", re.I)


def _model_code_texts(listing: dict) -> list[str]:
    """Where vendors print a Gigabyte model: labelled detail rows first
    (1PC "Model: H410M S2H V2", Ivory "דגם"), then the title."""
    texts: list[str] = []
    detail = (listing.get("vendor_meta") or {}).get("detail_specs") or {}
    if isinstance(detail, dict):
        overview = str(detail.get("overview_text_raw") or "")
        labelled = re.search(r"(?:^|,)\s*Model:\s*([^,]+)", overview)
        if labelled:
            texts.append(labelled.group(1))
        if detail.get("דגם"):
            texts.append(str(detail["דגם"]))
    texts.append(str(listing.get("title_raw") or ""))
    return texts


def _printed_form(span: str) -> str:
    return re.sub(r"\s+", " ", span).strip().upper()


def manufacturer_model_code(listing: dict) -> str | None:
    """The manufacturer's own model code for a Gigabyte listing, exactly as
    the vendor printed it, or None.

    - Motherboards: the longest printed run of words that spells the
      listing's own code (see _words_spell_code): GB760GAMINGXD4GEN5 ->
      "B760 GAMING X DDR4 GEN5", B850AELITEWF7 -> "B850 AORUS ELITE WIFI7".
      A title that drops a word the code has ("B760M DS3H" for
      GB760MDS3HDDR4) yields nothing.
    - GPUs: Gigabyte's "GV-" part number when the title prints it and it is
      the same code as the listing's MPN ("GV-N5060AERO OC-8GD" for
      N5060AEROOC8GD).
    """
    if listing.get("brand") not in _MODEL_CODE_BRANDS:
        return None
    category = listing.get("category_normalized")
    code = listing.get("mpn") or sku_as_mpn(listing.get("vendor_sku"))
    if not code:
        return None
    best: str | None = None
    if category == "motherboard":
        bodies = _code_bodies(str(code))
        # A code that already spells the model out with separators (Yahav's
        # "Z890-AORUS-ELITE-WIFI7") is the identity itself; whatever its
        # title adds afterwards ("... Wi-Fi 7 ATX DDR5") is description.
        spelled_out = bool(re.search(r"[\s\-]", str(code).strip()))
        for text in _model_code_texts(listing):
            found, after = None, None
            for span, tokens, following in _printed_spans(text):
                if not re.search(r"\d", tokens[0]):
                    continue
                if any(_words_spell_code(tokens, body) for body in bodies):
                    if found is None or len(span) > len(found):
                        found, after = span, following
            if found and after and not (
                    spelled_out
                    and re.sub(r"[^A-Z0-9]", "", found.upper()) in bodies):
                if (not _MODEL_CODE_TRAILING_NOISE_RE.match(after)
                        and _compact_key(after) not in (
                            _compact_key(code), _compact_key(listing.get("vendor_sku")))):
                    found = None
            if found:
                best = found
                break
    elif category == "gpu":
        key = mpn_part_key(str(code))
        for span, tokens, _following in _printed_spans(
                str(listing.get("title_raw") or "")):
            if tokens[0].startswith("GV") and span.upper().startswith("GV-") \
                    and mpn_part_key(span) == key:
                if best is None or len(span) > len(best):
                    best = span
    return _printed_form(best) if best else None


def model_code_key(model_code: str | None) -> str:
    """Identity key of a model code (same keyspace as mpn_part_key)."""
    return mpn_part_key(model_code)


# --------------------------------------------------------------------------
# Enrichment
# --------------------------------------------------------------------------

# Vendor-guess fallback for accessory subtypes when the title carries no
# granular hint. Keys are compacted guess bases (see _split_category_flags).
_GUESS_ACCESSORY_SUBTYPE = {
    "thermalpaste": "thermal_paste",
}

#: Yahav sells some parts only with a full PC build. It marks those rows in
#: the Hebrew title and appends "-PC" to the part number; the tail is the
#: shop's promo marker, not the maker's code. TMS carries the same deal in
#: its category_guess suffix instead (see _split_category_flags). Keeping the
#: tail splits one physical part across two products (audit R6).
PC_BUNDLE_TITLE_RE = re.compile(r"מחשב\s+שלם")
_YAHAV_BUNDLE_ONLY_TITLE_RE = re.compile(r"מחשב\s+שלם\s+בלבד")
# A title that states a conditional price. Never sets the flag on its own
# (220 flagged TMS tiles carry no phrase); an unflagged hit is a QA case.
DEAL_PHRASE_RE = re.compile(
    r"מחשב\s+שלם|ברכישת\s+מחשב|בקניית\s+מחשב|with\s+(?:a\s+)?pc\b|bundle\s+only",
    re.IGNORECASE,
)
PC_BUNDLE_MPN_RE = re.compile(r"[\s-]+PC$", re.IGNORECASE)


def _is_pc_bundle_title(listing: dict) -> bool:
    return bool(PC_BUNDLE_TITLE_RE.search(str(listing.get("title_raw") or "")))


def _strip_pc_bundle_suffix(mpn: str | None) -> str | None:
    """Drop a retailer's "-PC" bundle tail; keep maker codes untouched."""
    if not mpn:
        return mpn
    stripped = PC_BUNDLE_MPN_RE.sub("", str(mpn)).strip()
    return stripped or None


# A store-wide sale sticker ("-12%"), as opposed to "הנחת New PC".
_SALE_STICKER_RE = re.compile(r"-?\s*\d{1,2}\s*%")


def is_store_sale(listing: dict) -> bool:
    """The row is a store-wide sale everyone pays (owner live check 2026-11-12).

    The fixed TMS spider says so (`promo_kind` "tms-sale"). Rows written
    before it carry the sticker text only: a bare "-N%" sticker is a sale
    (CW-9061018-WW 843 -> 745), never the new-PC condition, whatever deal
    flag the old spider set.
    """
    if listing.get("promo_kind") == "tms-sale":
        return True
    text = str(listing.get("promo_text_raw") or "").strip()
    return bool(text) and bool(_SALE_STICKER_RE.fullmatch(text))


def apply_bundle_mpn(enriched: dict) -> None:
    """Fold a bundle row onto the plain part it is a bundle of.

    Runs twice in a normalize: once right after `enrich_listing`, and again
    after `_merge_detail_specs`, because the vendor detail page can put the
    "-PC" tail back into `mpn` after the first pass.
    """
    if not (_is_pc_bundle_title(enriched) or enriched.get("bundle_only")
            or enriched.get("new_pc_deal")):
        return
    # Yahav also prints the explicit condition without a -PC SKU tail
    # (10617: three additional components / a whole PC only). Keep the
    # captured price conditional; never invent its standalone price.
    if enriched.get("vendor_id") == "yahav" and _YAHAV_BUNDLE_ONLY_TITLE_RE.search(
            str(enriched.get("title_raw") or "")):
        enriched["bundle_only"] = True
    stripped = _strip_pc_bundle_suffix(enriched.get("mpn"))
    if stripped != enriched.get("mpn"):
        enriched["mpn"] = stripped
        enriched["bundle_only"] = True
        enriched["new_pc_deal"] = True


def _accessory_subtype(title: str, title_cat: str | None) -> str:
    """Subtype for the umbrella `accessories` category."""
    t = _clean(title).lower()
    if _is_gpu_holder(t):
        return "gpu_holder"
    if title_cat == "thermal_paste":
        return "thermal_paste"
    if title_cat == "rgb_lighting":
        return "rgb_lighting"
    if title_cat == "fan_controller":
        return "fan_controller"
    if title_cat == "cooler_accessory":
        return "cooler_accessory"
    if title_cat == "case_accessory":
        return "case_accessory"
    if re.search(r"\bfan\b", t):
        return "fan_accessory"
    return "other_accessory"


def _accessory_type(title_raw: str, guess_base: str) -> str:
    """accessory_type for a listing already routed to `accessories`."""
    tc = _is_a_category(title_raw) or _category_from_title(_clean(title_raw).lower())
    if tc not in ACCESSORY_CATEGORIES:
        # Hebrew-only accessory titles ("תושבת מתאם ...") name nothing in
        # English; the hint is a fallback so English subtypes keep priority.
        hint = _hebrew_category_hint(title_raw)
        if hint in ACCESSORY_CATEGORIES:
            tc = hint
    if tc not in ACCESSORY_CATEGORIES:
        # Title gives no granular hint (e.g. "Kryonaut 1g" without the
        # words "thermal paste") — fall back to the vendor guess itself,
        # which may be the old granular id ("thermal paste").
        tc = _GUESS_ACCESSORY_SUBTYPE.get(_compact_key(guess_base), tc)
    subtype = _accessory_subtype(title_raw, tc)
    # Whatever a case bucket peels off fits a case (O11D EVO conversion kits).
    if subtype == "other_accessory" and canonical_category(guess_base) == "case":
        return "case_accessory"
    return subtype


def enrich_listing(listing: dict) -> dict:
    """
    Add Phase 2 matching metadata to a raw listing.

    This does not mutate the original spider contract; it only adds fields.
    """
    enriched = dict(listing)

    enriched["vendor_id"] = canonical_vendor_id(listing.get("vendor_id"))
    enriched["listing_key"] = listing_key(listing)
    if enriched["vendor_id"] == "ivory" and enriched.get("image_url"):
        image_url = str(enriched["image_url"])
        image_url = re.sub(
            r"^(https?://[^/]+/)?computer/[^/]+/ws/",
            "https://www.ivory.co.il/",
            image_url.lstrip("/"),
        )
        if image_url.startswith("https://www.ivory.co.il/"):
            enriched["image_url"] = image_url

    enriched["price_ils_raw"] = listing.get("price_ils")
    enriched["price_ils"] = normalize_price(listing.get("price_ils"))

    _guess_base, _guess_flags = _split_category_flags(
        listing.get("category_guess")
    )
    enriched["category_normalized"] = canonical_category(
        listing.get("category_guess"),
        listing.get("title_raw", ""),
        str(listing.get("url") or ""),
        str(listing.get("vendor_sku") or ""),
    )

    enriched["match_text"] = match_text(listing)
    enriched["brand"] = detect_brand(enriched["match_text"])
    # Prefix-aware pick: pattern extraction truncates at spaces/slashes
    # ("GV-N5070AERO" out of "GV-N5070AERO OC-12GD") while the vendor SKU
    # carries the full code — take the longer when one extends the other.
    enriched["mpn"] = prefer_longer_mpn(
        extract_mpn(enriched["match_text"]),
        sku_as_mpn(listing.get("vendor_sku")),
    )

    enriched["bundle_only"] = "bundle-only" in _guess_flags
    enriched["new_pc_deal"] = "new-pc-deal" in _guess_flags
    sale = is_store_sale(listing)
    if sale:
        # A store-wide sale everyone pays, not a new-PC deal (owner live
        # check 2026-11-12): the pre-fix TMS spider flagged every "-N%" tile
        # as a deal with the deal price equal to the price.
        enriched["new_pc_deal"] = False
    # A "-PC" tail is a "must buy a full build" promo marker (Yahav prints
    # the deal in the title, TMS in the guess suffix), never a maker suffix:
    # drop it so the bundle row lands on the same part as the plain listing.
    apply_bundle_mpn(enriched)
    # TMS promo side-column (Phase 1): regular price stays price_ils; the
    # conditional deal price rides along and must never set min/sorting.
    promo = normalize_price(listing.get("price_promo_ils"))
    price = enriched.get("price_ils")
    # A deal price is cheaper than the price, or it is no deal price.
    if promo is not None and not sale and (price is None or promo < price):
        enriched["price_promo_ils"] = promo
    if listing.get("promo_kind"):
        enriched["promo_kind"] = str(listing.get("promo_kind"))
    if listing.get("promo_text_raw"):
        enriched["promo_text_raw"] = str(listing.get("promo_text_raw"))
    if sale:
        enriched["promo_kind"] = "tms-sale"
        enriched.pop("price_promo_ils", None)
        was = normalize_price(listing.get("price_was_ils"))
        if was is not None and price is not None and was > price:
            enriched["price_was_ils"] = was
    elif not enriched.get("new_pc_deal") and enriched.get("promo_kind") == "tms-new-pc" \
            and "price_promo_ils" not in enriched:
        enriched.pop("promo_kind", None)

    enriched["attributes"] = extract_attributes(enriched)

    if enriched.get("category_normalized") == "accessories":
        enriched["attributes"].setdefault(
            "accessory_type",
            _accessory_type(str(listing.get("title_raw") or ""), _guess_base),
        )

    # Attribute-level brand: the title parsers only set brand for some
    # categories (cpu/gpu/...), but the offer-level detect_brand above
    # fires everywhere — propagate it so brand filters/columns work for
    # memory/cases/etc. too. Runs before the motherboard rule below.
    _attrs = enriched["attributes"]
    if "brand" not in _attrs and enriched.get("brand"):
        _attrs["brand"] = enriched["brand"]

    # Chip-vendor cleanup: "AMD"/"Intel"/"NVIDIA" as a motherboard brand
    # (Plonter generics like "AMD A520 AM4" with no board partner) or a
    # memory brand ("compatible with AMD EXPO" sticks with no maker named)
    # is chipset bleed, not a brand — a wrong facet is worse than none.
    # (CPUs/GPUs keep theirs: AMD/NVIDIA really make those.)
    if enriched.get("category_normalized") in ("motherboard", "memory"):
        if _attrs.get("brand") in ("AMD", "Intel", "NVIDIA"):
            del _attrs["brand"]
        if enriched.get("brand") in ("AMD", "Intel", "NVIDIA"):
            enriched["brand"] = None

    # Server-board SKU brands: spec-dump titles name no maker ("AMD EPYC
    # 9004 DP Server Board"), but the SKU does (MZ73-LM0 = Gigabyte,
    # MBD-H12SSL = Supermicro). Without this backstop these boards have
    # no brand facet at all (no rail entry, no PDP brand, no variants).
    # Runs after the chip-vendor cleanup so it only fills true gaps.
    if enriched.get("category_normalized") == "motherboard" \
            and not enriched.get("brand"):
        try:
            _stoks = re.sub(
                r"[^A-Za-z0-9]+", " ",
                str(listing.get("vendor_sku") or "")).split()
            _sb = _board_sku_brand(_stoks)
        except Exception:
            _sb = None
        if _sb:
            enriched["brand"] = _sb
            _attrs.setdefault("brand", _sb)

    # "Sapphire Rapids" (Intel codename) in a CPU title wins longest-match
    # brand detection over "Intel" — but Sapphire only makes GPUs. (Attrs
    # level is fixed in _canonicalize_filter_values; this is offer level.)
    if enriched.get("category_normalized") == "cpu":
        if enriched.get("brand") == "Sapphire":
            enriched["brand"] = "Intel"

    return enriched


def _wins_title_tiebreak(new: dict, old: dict) -> bool:
    """Same listing_key AND an identical best-offer rank — one product filed
    under two vendor categories (seen live: 1PC's builder serves RTX 5070 Ti
    213835 under both the `gpu` and the `motherboard` slots with identical
    title/price/image). Keep the row whose vendor guess agrees with the
    title-only classification; when neither or both agree, keep the
    lexicographically smaller guess so the survivor is stable across runs
    instead of depending on async crawl arrival order.

    Runs only on exact rank ties (rare), so the extra classifications cost
    nothing on the common path.
    """
    try:
        new_title_cat = canonical_category(
            None, new.get("title_raw", ""),
            str(new.get("url") or ""), str(new.get("vendor_sku") or ""))
        old_title_cat = canonical_category(
            None, old.get("title_raw", ""),
            str(old.get("url") or ""), str(old.get("vendor_sku") or ""))
    except Exception:
        return False
    new_agrees = new.get("category_normalized") == new_title_cat
    old_agrees = old.get("category_normalized") == old_title_cat
    if new_agrees != old_agrees:
        return new_agrees
    return str(new.get("category_guess") or "") < str(old.get("category_guess") or "")


def dedupe_enriched_listings(enriched_listings: list[dict]) -> list[dict]:
    """
    Deduplicate listings with the same listing_key.

    Only rows of the key's newest crawl compete (rows within
    `_SAME_CRAWL_HOURS` of its newest `scraped_at`); among them the old
    ranking picks the row whose title/category survive: lowest known
    price, in-stock preferred, then the title-agreement tiebreak (same
    product filed under two categories). Price, stock and promo fields
    always come from the newest row (audit 2026-11-10 E, owner Q2: a
    second TMS crawl appended to 2026-11-09 and the lowest, superseded
    price won on 25 offers).
    """
    newest: dict[str, dict] = {}
    for e in enriched_listings:
        k = e["listing_key"]
        if k not in newest or _scraped_at(e) >= _scraped_at(newest[k]):
            newest[k] = e

    best: dict[str, dict] = {}

    def date_num(e: dict) -> int:
        try:
            return int(str(e.get("last_seen", "")).replace("-", ""))
        except Exception:
            return 0

    def rank(e: dict):
        price = e.get("price_ils")
        return (
            price is None,
            price if price is not None else 0,
            e.get("in_stock") is not True,
            e.get("stale", False),
            -date_num(e),
            e.get("url", ""),
        )

    for e in enriched_listings:
        k = e["listing_key"]
        if not _same_crawl(e, newest[k]):
            continue
        if k not in best or rank(e) < rank(best[k]):
            best[k] = e
        elif rank(e) == rank(best[k]) and _wins_title_tiebreak(e, best[k]):
            best[k] = e

    out = []
    for k, e in best.items():
        latest = newest[k]
        if latest is not e:
            e = dict(e)
            for field in _NEWEST_ROW_FIELDS:
                if field in latest:
                    e[field] = latest[field]
                else:
                    e.pop(field, None)
        out.append(e)
    return out


_SAME_CRAWL_HOURS = 6
# The offer itself: price, stock and the condition the price is under.
_NEWEST_ROW_FIELDS = ("price_ils", "in_stock", "price_promo_ils", "price_was_ils", "promo_kind",
                      "promo_text_raw", "bundle_only", "new_pc_deal", "scraped_at")


def _scraped_at(e: dict) -> datetime:
    try:
        stamp = datetime.fromisoformat(str(e.get("scraped_at") or "").replace("Z", "+00:00"))
    except ValueError:
        return datetime.min.replace(tzinfo=timezone.utc)
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


def _same_crawl(e: dict, latest: dict) -> bool:
    return (_scraped_at(latest) - _scraped_at(e)).total_seconds() <= _SAME_CRAWL_HOURS * 3600


# --------------------------------------------------------------------------
# Manual merge ledger
# --------------------------------------------------------------------------

def load_manual(path: Path | str | None):
    """
    Load manual product merges.

    Returns (key_to_product, products, blocked_pairs).
    """
    if not path:
        return {}, {}, set()

    path = Path(path)
    if not path.exists():
        return {}, {}, set()

    data = json.loads(path.read_text(encoding="utf-8"))

    key_to_product: dict[str, str] = {}
    products: dict[str, dict] = {}
    blocked_pairs: set[frozenset[str]] = set()

    for product in data.get("products", []):
        pid = product["product_id"]
        products[pid] = product

        for listing_key_value in product.get("listing_keys", []):
            previous = key_to_product.get(listing_key_value)
            if previous is not None and previous != pid:
                # One listing belongs to one product: a duplicate assignment
                # must surface, not be decided silently by file order. The
                # last entry still wins (shipped grouping unchanged) until
                # the owner cleans the data.
                print(f"[matching] WARNING duplicate manual listing key "
                      f"{listing_key_value!r} in {previous!r} and {pid!r}; "
                      f"assigning to {pid!r}", file=sys.stderr)
            key_to_product[listing_key_value] = pid

    for pair in data.get("blocked_pairs", []):
        if len(pair) == 2:
            blocked_pairs.add(frozenset(pair))

    return key_to_product, products, blocked_pairs


# --------------------------------------------------------------------------
# Product building
# --------------------------------------------------------------------------

# --------------------------------------------------------------------------
# Identity tier (docs/merge-identity-plan.md)
# --------------------------------------------------------------------------
#
# A product is one physical SKU. Its identity is (category, canonical model
# code, variant axes) — see scraper/identity.py, the single source of truth
# for all three. This tier replaced the old CPU-only "model merge" that keyed
# on each vendor's free-text model row: that key was a different string per
# vendor (TMS "Core Ultra 5 245KF", yahav "Ultra 5 245KF", 1PC "C245KFT"), so
# the same chip landed on four products, and the `len(sub) < 2: continue`
# orphan guard left every single-packaging listing to the MPN/SKU tiers.


def _dominant_code(category: str, members: list[dict]) -> str | None:
    """The model code that names the group: most listings, then lowest.

    Deterministic on purpose — the pid is built from this code, so the same
    data must always produce the same name.
    """
    counts: dict[str, int] = {}
    for enriched in members:
        code = identity.model_code(category, enriched)
        if code:
            counts[code] = counts.get(code, 0) + 1
    if not counts:
        return None
    return min(counts, key=lambda value: (-counts[value], value))


def _identity_values(category: str, members: list[dict]) -> dict[str, str]:
    """One value per variant axis, agreed by the group (unknown skipped)."""
    merged: dict[str, str] = {}
    for enriched in members:
        for axis, value in identity.variant_values(category, enriched).items():
            if value is not None:
                merged.setdefault(axis, value)
    return merged


_PID_AXIS_FORMAT = {
    "total_gb": "{v}gb",
    "capacity_gb": "{v}gb",
    "memory_gb": "{v}gb",
    "size_mm": "{v}mm",
    "radiator_size_mm": "{v}mm",
    "height_mm": "{v}mm",
    "fan_size_mm": "{v}mm",
    "speed_mhz": "{v}mhz",
    "cas_latency": "cl{v}",
    "wattage_w": "{v}w",
    "module_count": "x{v}",
}


def _identity_token(axis: str, value: str) -> str | None:
    """Short, stable URL token for one axis value (None = the default)."""
    if axis == "packaging":
        # Box keeps the bare pid (today's convention: only tray carries a
        # suffix), so existing box URLs keep their shape.
        return None if value == "box" else "tray"
    if axis in ("lighting", "led"):
        return None if value == "no" else "rgb"
    template = _PID_AXIS_FORMAT.get(axis)
    token = template.format(v=value) if template else value
    return identity.code_slug(token) or None


def identity_pid_suffix(category: str, members: list[dict]) -> str:
    """``-tray`` / ``-32gb-6000-cl30-rgb`` for a known variant; ``""`` else."""
    values = _identity_values(category, members)
    tokens: list[str] = []
    for axis in identity.PID_AXES.get(category, ()):
        value = values.get(axis)
        if value is None:
            continue
        token = _identity_token(axis, value)
        if token:
            tokens.append(token)
    return "".join(f"-{token}" for token in tokens)


def _confirmed_cpu_packaging(members: list[dict]) -> str | None:
    """The listing's title and maker ordering code must agree for each offer."""
    stated = {listing_title_packaging(str(member.get("title_raw") or "")) for member in members}
    if len(stated) != 1:
        return None
    packaging = next(iter(stated))
    if packaging and all({kind for key in ("mpn", "vendor_sku")
                          if (kind := part_number_packaging(member.get(key)))} == {packaging}
                         for member in members):
        return packaging
    return None


def _identity_qr_case(category: str, members: list[dict], *,
                      kind: str, pid: str | None = None,
                      extra: dict | None = None) -> dict:
    """One QA-page case describing an identity decision (§3.5)."""
    case = {
        "kind": kind,
        "category": category,
        "product_id": pid,
        "vendor": "",
        "offers": [
            {
                "listing_key": e.get("listing_key"),
                "vendor": e.get("vendor_id"),
                "vendor_sku": e.get("vendor_sku"),
                "title": e.get("title_raw"),
                "price": e.get("price_ils"),
            }
            for e in members
        ],
    }
    if extra:
        case.update(extra)
    return case


def _proven_same_part(category: str, members: list[dict]) -> str | None:
    """Why listings with no shared maker part number are still one part.

    A processor number plus a stated Box/Tray names one CPU. A memory kit whose
    titles state the same maker, series, capacity, speed, latency and colour,
    word for word, names one kit. Anything looser stays a review case.
    """
    if category == "cpu":
        codes = {identity.model_code("cpu", e) for e in members}
        packs = {identity.stated_packaging(e) for e in members}
        if len(codes) == 1 and None not in codes and len(packs) == 1 and None not in packs:
            return "exact_processor_and_packaging"
    if category == "memory":
        titles = {identity.memory_title_words(e.get("title_raw")) for e in members}
        if len(titles) == 1 and None not in titles:
            return "same_memory_kit_title"
    return None


def _auto_resolution(rule: str, reason: str) -> dict:
    return {"auto_resolved": True, "resolution": {"state": "auto_resolved", "rule": rule, "reason": reason}}


def _sold_separately(offers_a: list[dict], offers_b: list[dict]) -> bool:
    """One shop lists both sides, plainly, under two different part numbers.

    A shop's own catalogue then says they are two products, which is what the
    split says. Retailer row numbers are not part numbers.
    """
    def codes(offers: list[dict]) -> dict[str, set[str]]:
        out: dict[str, set[str]] = {}
        for offer in offers:
            code = None if offer_decoration(offer) else _offer_code(offer)
            if code and len(code) >= 5 and re.search(r"[A-Z]", code) and re.search(r"\d", code):
                out.setdefault(str(offer.get("vendor_id") or ""), set()).add(code)
        return out

    left, right = codes(offers_a), codes(offers_b)
    return any(left[vendor].isdisjoint(right[vendor]) for vendor in left.keys() & right.keys() if vendor)


def _titles_state_other_colours(a: dict, b: dict) -> bool:
    left, right = (identity.title_colours(offer.get("title_raw")) for offer in (a, b))
    return bool(left and right) and left.isdisjoint(right)


def _codes_differ(codes_a: list[str], codes_b: list[str],
                  variant_tokens: set[str]) -> bool:
    """Only-spelling difference: some pair of codes differs, and only by
    variant words.

    A product may spell its code two ways ("360-a-freezer..." and
    "77cfm-freezer..."); requiring the difference itself to be variant
    words — not just any spelling difference — keeps a stray second
    spelling from pairing one product with everything.
    """
    for code_a in codes_a:
        tokens_a = frozenset(code_a.split("-"))
        for code_b in codes_b:
            tokens_b = frozenset(code_b.split("-"))
            if tokens_a != tokens_b and (tokens_a ^ tokens_b) <= variant_tokens:
                return True
    return False


def flag_identity_collisions(products: list[dict],
                             existing_cases: list[dict] | None = None) -> list[dict]:
    """QA cases for two products that are variants of one model.

    Runs on the *finished* product list, after the spec merge, so the key is
    computed from exactly the offer attributes the catalog ships — the same
    inputs `scripts/check_identity_merge.py` (I2) reads. An earlier sweep
    inside the matcher saw a grouping reconciliation had not finished yet:
    tier 5b moves offers between pids, so a pair could look apart to the
    matcher (different pids, one of them missing an axis) and merged to the
    checker, which read the shipped offers (the Z890 Aorus Elite base/Plus
    pair). Comparing the shipped data is the only self-consistent option.

    Two manufacturer part numbers under one (category, model code, axes) are
    two variants of one model: they stay apart, and the pair is public as
    `variant_conflict` (plan §3.5). A product is registered under *every*
    code it carries, since the checker picks one by count and that pick is
    a tie whenever a product's offers spell the code two ways.

    Near codes (differing only by a quantity/lighting/edition word the axes
    do not model — audit R7) are flagged the same way when there is evidence
    of two variants: two different manufacturer PNs, or a modelled axis that
    conflicts. The products stay apart either way; the case is the signal.
    """
    flagged = {str(case.get("product_id")) for case in existing_cases or []
               if case.get("product_id")}
    # pid -> why every split this pass sees is right: one shop sells both
    # sides under their own part numbers, or every listing on one side states
    # another colour/size than every listing on the other. None = unexplained.
    explained: dict[str, str | None] = {}
    paired: set[tuple[str, str]] = set()
    shared_pns = identity.shared_part_numbers(
        offer for product in products for offer in product.get("offers") or [])
    by_pid: dict[str, dict] = {}
    buckets: dict[tuple, list[str]] = {}
    for product in products:
        pid = str(product.get("product_id") or "")
        # A curator's split is a decision, not a matcher miss (as in I2).
        if not pid or product.get("matched_by") == "manual":
            continue
        category = product.get("category")
        if category not in identity.IDENTITY_CATEGORIES:
            continue
        offers = list(product.get("offers") or [])
        codes = {code for code in (identity.model_code(category, offer)
                                   for offer in offers) if code}
        if not codes:
            continue
        axes: dict[str, str] = {}
        for offer in offers:
            for axis, value in identity.variant_values(category, offer).items():
                if value is not None:
                    axes.setdefault(axis, value)
        pns = {identity.part_number_key(offer.get("mpn")) for offer in offers
               if identity.part_number_class(
                   offer.get("mpn"), offer, shared_pns.get(str(category), ()))
               == "manufacturer"}
        pns.discard(None)
        by_pid[pid] = {"category": str(category), "offers": offers,
                       "pns": frozenset(pns), "codes": sorted(codes)}
        axes_key = tuple(sorted(axes.items()))
        for code in codes:
            buckets.setdefault((str(category), code, axes_key),
                               []).append(pid)

    cases: list[dict] = []

    def _pair(pid_a: str, pid_b: str) -> None:
        if (pid_a, pid_b) in paired or (pid_b, pid_a) in paired:
            return
        paired.add((pid_a, pid_b))
        info_a, info_b = by_pid[pid_a], by_pid[pid_b]
        why = None
        if _sold_separately(info_a["offers"], info_b["offers"]):
            why = "one_shop_sells_both_part_numbers"
        elif not info_a["pns"] & info_b["pns"] and all(
                identity.variant_conflict(info_a["category"], x, y) or _titles_state_other_colours(x, y)
                for x in info_a["offers"] for y in info_b["offers"]):
            why = "every_listing_states_another_variant"
        for pid in (pid_a, pid_b):
            explained[pid] = why if explained.get(pid, why) else None

    def _emit(pid: str) -> None:
        """One `variant_conflict` case for `pid`, once (already-flagged
        products keep their original case)."""
        if pid in flagged:
            return
        info = by_pid[pid]
        cases.append(_identity_qr_case(
            info["category"], info["offers"],
            kind="variant_conflict", pid=pid,
            extra={
                "model_code": info["codes"][0],
                "manufacturer_pn": sorted(info["pns"]),
            },
        ))
        flagged.add(pid)
    for key, pids in sorted(buckets.items()):
        pids = sorted(set(pids))
        if len(pids) < 2:
            continue
        pns = [by_pid[pid]["pns"] for pid in pids]
        if not any(pns) or len(set(pns)) < 2:
            continue
        for i, pid in enumerate(pids):
            for other in pids[i + 1:]:
                _pair(pid, other)
        for pid in pids:
            _emit(pid)

    # R7: codes that differ only by a variant word the axes do not model
    # (quantity: "3"/"triple"/"pack"; lighting: "rgb"/"argb"; edition: "ice"
    # or a letter suffix like "w"). The products already stay apart; make
    # the pair public as `variant_conflict` so the QA page shows the split
    # instead of hiding it. Narrow by construction: group codes by their
    # signature with the variant words stripped, then require evidence of
    # two variants — two different manufacturer PNs, or a modelled axis
    # that conflicts. Colour words are NOT here: every category models
    # `color`, so black/white pairs are already axis splits, not R7.
    _VARIANT_TOKENS = {"rgb", "argb", "ice", "w", "triple", "pack", "x3"}
    # Bare digits mean "pack quantity" only where a quantity axis exists;
    # anywhere else a small digit is a spec version ("850 ... 5") and
    # pairing on it would merge across generations.
    _QUANTITY_TOKENS = {"1", "2", "3", "4", "5"}

    def _variant_tokens(category: str) -> set[str]:
        if category == "case_fan":
            return _VARIANT_TOKENS | _QUANTITY_TOKENS
        return _VARIANT_TOKENS

    sig_buckets: dict[tuple, list[str]] = {}
    for pid, info in by_pid.items():
        for code in info["codes"]:
            tokens = frozenset(t for t in code.split("-")
                               if t not in _variant_tokens(info["category"]))
            sig_buckets.setdefault((info["category"], tokens), []).append(pid)
    for (category, _tokens), pids in sorted(sig_buckets.items()):
        pids = sorted(set(pids))
        if len(pids) < 2:
            continue
        for i, pid_a in enumerate(pids):
            for pid_b in pids[i + 1:]:
                info_a, info_b = by_pid[pid_a], by_pid[pid_b]
                if not _codes_differ(info_a["codes"], info_b["codes"],
                                      _variant_tokens(category)):
                    continue
                pns_a, pns_b = info_a["pns"], info_b["pns"]
                pn_diff = bool(pns_a) and bool(pns_b) and pns_a != pns_b
                if not pn_diff and not any(
                        identity.variant_conflict(category, x, y)
                        for x in info_a["offers"] for y in info_b["offers"]):
                    continue
                _pair(pid_a, pid_b)
                for pid in (pid_a, pid_b):
                    _emit(pid)
    # The matcher raises its own conflicts one model code at a time, before the
    # list is final; judge those pairs on the same shipped offers.
    raised: dict[tuple[str, str], list[str]] = {}
    for case in existing_cases or []:
        pid = str(case.get("product_id") or "")
        if case.get("kind") == "variant_conflict" and pid in by_pid:
            raised.setdefault((str(case.get("category")), str(case.get("model_code"))), []).append(pid)
    for pids in raised.values():
        for i, pid in enumerate(pids):
            for other in pids[i + 1:]:
                if other != pid:
                    _pair(pid, other)
    for case in [*(existing_cases or []), *cases]:
        if case.get("kind") == "variant_conflict" and (why := explained.get(str(case.get("product_id")))):
            case.update(_auto_resolution("distinct_products", why))
    return cases


def flag_title_axis_conflicts(products: list[dict],
                              existing_cases: list[dict]) -> list[dict]:
    """`identity_merge` QA cases for a product whose titles disagree on an axis.

    Audit 2026-11-10 A2: two offers whose raw titles state different values
    on one axis (`identity.title_axis_values`: colour, lighting, GPU chip)
    are two parts, unless they share a maker PN (the RX 9070 whose TMS
    title says "XT" under `90YV0L71-M0NA00`). Two offers of one vendor
    differ when only one title states the value (`title_axis_differs`),
    unless both print one code. A flag, never a split. A product that
    already has an `identity_merge` case gets the reason on that case
    (mutated in place); otherwise a new case is returned.
    """
    shared = identity.shared_part_numbers(
        offer for product in products for offer in product.get("offers") or [])
    merge_case = {str(case.get("product_id")): case for case in existing_cases
                  if case.get("kind") == "identity_merge"}
    cases: list[dict] = []
    for product in products:
        pid = str(product.get("product_id") or "")
        category = str(product.get("category") or "")
        if not pid or product.get("matched_by") == "manual" or category not in identity.TITLE_AXES:
            continue
        offers = list(product.get("offers") or [])
        if len(offers) < 2:
            continue
        values = [identity.title_axis_values(category, o.get("title_raw")) for o in offers]

        def _pn(offer: dict):
            if identity.part_number_class(offer.get("mpn"), offer, shared.get(category, ())) \
                    != "manufacturer":
                return None
            return identity.part_number_key(offer.get("mpn"))

        clash: dict[str, set[str]] = {}
        for i, a in enumerate(offers):
            for j in range(i + 1, len(offers)):
                b = offers[j]
                if a.get("vendor_id") and a.get("vendor_id") == b.get("vendor_id"):
                    code = _offer_code(a)
                    if code and code == _offer_code(b):
                        continue
                    axes = identity.title_axis_differs(category, a, b)
                else:
                    pn = _pn(a)
                    if pn and pn == _pn(b):
                        continue
                    axes = [axis for axis in values[i].keys() & values[j].keys()
                            if identity.title_values_conflict(axis, values[i][axis], values[j][axis])]
                unstated = identity.TITLE_AXIS_DEFAULTS
                for axis in axes:
                    axis_values = (values[i].get(axis, unstated.get(axis)),
                                   values[j].get(axis, unstated.get(axis)))
                    clash.setdefault(axis, set()).update(value for value in axis_values if value is not None)
        if not clash:
            continue
        conflicts = {axis: sorted(found) for axis, found in sorted(clash.items())}
        reason = "title-axis conflict: " + "; ".join(
            f"{axis} {' vs '.join(found)}" for axis, found in conflicts.items())
        case = merge_case.get(pid)
        if case is not None:
            case["reason"] = f"{case['reason']}; {reason}" if case.get("reason") else reason
            case["axis_conflicts"] = conflicts
            continue
        codes = sorted({code for code in (identity.model_code(category, o) for o in offers) if code})
        cases.append(_identity_qr_case(
            category, offers, kind="identity_merge", pid=pid,
            extra={"model_code": codes[0] if codes else pid.rsplit(":", 1)[-1],
                   "reason": reason, "axis_conflicts": conflicts}))
    return cases


def offer_from_listing(enriched: dict) -> dict:
    offer = {
        "vendor_id": enriched.get("vendor_id"),
        "vendor_sku": enriched.get("vendor_sku"),
        "listing_key": enriched.get("listing_key"),
        "url": enriched.get("url"),
        "price_ils": enriched.get("price_ils"),
        "in_stock": enriched.get("in_stock"),
        "last_seen": enriched.get("last_seen"),
        "seen_day": enriched.get("seen_day"),
        "stale": enriched.get("stale", False),
        "title_raw": enriched.get("title_raw"),
        "category_guess": enriched.get("category_guess"),
        "category_normalized": enriched.get("category_normalized"),
        "brand": enriched.get("brand"),
        "mpn": enriched.get("mpn"),
        "image_url": enriched.get("image_url"),
        "bundle_only": enriched.get("bundle_only", False),
        "attributes": enriched.get("attributes", {}),
        # Verified manufacturer model code (tier 5c). Catalog-only: the site
        # offer whitelist (site_data._trim_offer) does not ship it. The
        # identity check (scripts/check_identity_merge.py) needs it to tell a
        # merge justified by a maker code from one that is not.
        "model_code": enriched.get("model_code"),
    }
    if enriched.get("price_promo_ils") is not None:
        offer["price_promo_ils"] = enriched.get("price_promo_ils")
    if enriched.get("promo_kind"):
        offer["promo_kind"] = enriched.get("promo_kind")
    if enriched.get("promo_text_raw"):
        offer["promo_text_raw"] = enriched.get("promo_text_raw")
    if enriched.get("price_was_ils") is not None:
        offer["price_was_ils"] = enriched.get("price_was_ils")
    if enriched.get("new_pc_deal"):
        offer["new_pc_deal"] = True
    if enriched.get("packaging_basis"):
        # CPU: which evidence set the packaging (specs/witness.py); catalog only.
        offer["packaging_basis"] = enriched["packaging_basis"]
    if enriched.get("packaging_retailer_code"):
        offer["packaging_retailer_code"] = enriched["packaging_retailer_code"]
    if enriched.get("bridged_model_code"):
        # Catalog only: identity.model_code reads it on offers too.
        offer["bridged_model_code"] = enriched["bridged_model_code"]
    # The vendor's Eilat-store price (scraper/eilat.py). Never price_ils:
    # every regular minimum, sort, total and history line ignores it.
    for field in ("eilat_price_ils", "eilat_presence", "eilat_in_stock", "eilat_stale",
                  "eilat_fresh_until", "eilat_last_seen", "eilat_url", "eilat_bundle_only",
                  "eilat_only", "regional_listing"):
        if field in enriched:
            offer[field] = enriched[field]
    return offer


TITLE_NOISE_RE = re.compile(
    r"\b(free shipping|ship(?:s|ping)? worldwide|brand new|new in (?:sealed )?box|"
    r"open box|b-?stock|refurbished|used|best price|cheap|wholesale|"
     r"bulk (?:pack|order)|with (?:heatsink|fan|rgb lighting)|color tray|"
     r"with (?:lcd|oled|digital)\s+displays?|"
     r"with (?:a\s+)?(?:[\d.]+\s?-?inch\s+)?(?:lcd|oled)\s+(?:screen|display)|"
     r"flat color|flat|tray|"
    r"oem(?: (?:box|packaging))?|retail (?:box|packaging)|warranty included|"
    r"\d+(?:-| )?years? (?:warranty|warr)|incl\.? (?:vat|ma'am)|vat included)\b",
    re.I,
)

# Generic part-type words vendors prepend to titles ("Motherboard ARKTEK...",
# "Processor AMD..."). These add nothing once the product already has a
# category, so strip them from the front of a display name only.
LEADING_CATEGORY_WORD_RE = re.compile(
    r"^((water|liquid)\s+(cooling|cooler)\s+(system\s+)?for\s+(the\s+|cpu\s+)?|"
    r"motherboard|processor|cpu|graphics card|video card|power supply|"
    # "Cooler Master" is a brand, not the category word — guard it.
    r"memory|ram|case|chassis|for|with|cooler(?!\s+master))\b[\s:.-]*",
    re.I,
)

# Extra filler phrases scrubbed from display names (beyond TITLE_NOISE_RE,
# which targets match-text). All case-insensitive, applied to raw titles.
NAME_FILLER_RE = re.compile(
    r"\b(processor|processors|graphics card|video card|motherboard|power supply|"
    r"with integrated graphics|color tray|flat color|\bdimm\b|"
    r"laptop memory|desktop memory|blister pack|\bram\b|\bmemory\b|\bmodel\b|"
    r"computer case|liquid cooling|liquid cooler|water cooling|water cooler|"
    r"air cooler|cpu cooler|\bcpu\b|\bgpu\b|\bfans?\b|\bcase\b)\b",
    re.I,
)

HEBREW_RUN_RE = re.compile(r"[\u0590-\u05FF]+")
TRADEMARK_RE = re.compile(r"[®™©℗ªº]")
# "(series 2)" is identity, not noise (disambiguates same-numbered Intel
# parts) — hoisted out before the generic paren-drop below. Same for model
# years ("Corsair RM850x (2024)" vs "(2021)" are different products).
SERIES_PAREN_RE = re.compile(r"\(\s*series\s?(\d{1,2})\s*\)", re.I)
YEAR_PAREN_RE = re.compile(r"\(\s*((?:19|20)\d{2})\s*\)")
PAREN_RE = re.compile(r"\([^)]*\)")
DASH_RUN_RE = re.compile(r"\s*(?:[–—|·]|-(?:\s*-)+|-)\s*")


def _scrub_title(text: str) -> str:
    """Aggressive display-name scrub for raw vendor titles.

    Hebrew runs, trademark symbols, parentheticals (except Intel series
    tags), dash-runs ("- -"), filler phrases ("graphics card", "color
    tray"), duplicated words ("Intel Intel") and trailing MPN tails
    ("HX318LC11FB/8") all go. Returns "" when nothing salvageable remains.
    """
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    if not s:
        return ""
    # 1PC JSON-bleed guard (mirrors _clean — the raw title hits this path).
    s = s.split('",')[0]
    # Ivory titles carry HTML entities ("12 ס&#39;&#39;מ"); without decoding
    # they leak verbatim into display names.
    s = html.unescape(s)
    s = s.replace("\ufffd", " ")
    # Inch-mark artifacts ("12 ''", '12 ""') never carry identity.
    s = re.sub(r"['`\"’‘]{1,2}", "", s)
    s = HEBREW_RUN_RE.sub(" ", s)
    s = TRADEMARK_RE.sub("", s)
    sm = SERIES_PAREN_RE.search(s)
    series_tag = f" series {sm.group(1)}" if sm else ""
    s = SERIES_PAREN_RE.sub(" ", s)
    ym = YEAR_PAREN_RE.search(s)
    year_tag = f" ({ym.group(1)})" if ym else ""
    s = YEAR_PAREN_RE.sub(" ", s)
    s = PAREN_RE.sub(" ", s)
    # Lone unbalanced parens ("...x4) M.2...") survive the pair-drop above.
    s = re.sub(r"[()]", " ", s)
    # Comma-separated spec clauses ("..., 15th generation, socket 1851
    # BOX."): identity lives in the first segment; later segments that are
    # pure packaging/generation/socket noise go, real continuations stay.
    if "," in s:
        segs = [p.strip() for p in s.split(",")]
        kept = [segs[0]] if segs[0] else []
        for seg in segs[1:]:
            if re.fullmatch(
                r"(?:BOX\.?|TRAY|WOF|OEM|.*\bgeneration\b|socket\s+\S+|"
                r".*\bcompatible\b.*|(?:intel|amd)?\s*(?:LGA\s?[\d/]+|AM\s?\d\S*|sockets?).*|"
                r".*\bwith\s+\d+\s*$|"
                r"LGA\s*\d*|retail.*|bulk.*)",
                seg, re.I,
            ):
                continue
            kept.append(seg)
        s = ", ".join(kept)
    # Comma color-variant tails ("COOLDEX ST4 CPU, white" -> "...ST4 CPU").
    s = re.sub(
        r",\s*(black|white|red|blue|green|gr[ae]y|silver|brown|pink|"
        r"purple|orange|beige)\s*$", "", s, flags=re.I)
    # Trailing bare "CPU" on the identity segment ("...AIO CPU, LCD" ->
    # "...AIO, LCD"); the whole-string strip below can't reach it.
    s = re.sub(r"\s+CPU\s*(?=,)", " ", s)
    # Loop: layered prefixes peel one at a time ("Cooler for CPU Coolleo"
    # -> "for CPU Coolleo" -> "CPU Coolleo" -> "Coolleo").
    for _ in range(3):
        s2 = LEADING_CATEGORY_WORD_RE.sub("", s)
        if s2 == s:
            break
        s = s2
    s = TITLE_NOISE_RE.sub(" ", s)
    # "U-DIMM"/"U DIMM" shorthand -> UDIMM before the filler pass sees it.
    s = re.sub(r"\bU[-\s]?DIMM\b", "UDIMM", s, flags=re.I)
    s = NAME_FILLER_RE.sub(" ", s)
    # Spec tokens that belong in attributes, never in a name: pin counts
    # ("260pin"), rail voltages ("1.2V"), JEDEC codes ("PC3-12800").
    s = re.sub(r"\b\d{3}\s?pin\b", " ", s, flags=re.I)
    s = re.sub(r"\b\d\.\d+\s?V\b", " ", s)
    s = re.sub(r"\bPC\d+-\d+\b", " ", s, flags=re.I)
    # Unit casing / shorthand normalization (display-only).
    s = re.sub(r"(\d)\s?[mM][hH][zZ]\b", r"\1MHz", s)
    s = re.sub(r"\bU\s+(?=DDR)", "UDIMM ", s)
    # Split on dash separators, drop empties (kills "- -" artifacts), rejoin.
    parts = [p.strip(" ,;:|·") for p in DASH_RUN_RE.split(s)]
    parts = [p for p in parts if p]
    # Echo-clause drop: spec-dump titles (server/workstation boards)
    # restate the brand+model in a later clause ("AMD EPYC 9004 DP Server
    # Board - AMD EPYC 9004 series processor family - ..."). A clause whose
    # first three tokens repeat the first clause's is marketing echo, never
    # new identity — drop it.
    if len(parts) > 1:
        def _lead3(p: str) -> tuple:
            return tuple(re.findall(r"[A-Za-z0-9]+", p.lower())[:3])
        lead = _lead3(parts[0])
        if len(lead) >= 3:
            parts = [parts[0]] + [p for p in parts[1:] if _lead3(p) != lead]
    s = " ".join(parts)
    # Second filler pass: the dash-split can expose filler words that were
    # hyphen-joined before ("U-DIMM" -> "U DIMM" -> "U").
    s = NAME_FILLER_RE.sub(" ", s)
    # Collapse empty comma segments left by filler removal ("CPU Air Cooler"
    # -> ", ,") and any resulting double-whitespace.
    s = re.sub(r",\s*,", ",", s)
    s = re.sub(r"\s{2,}", " ", s).strip()
    # Trailing dots/spaces shield every $-anchored tail rule below
    # ("...in green color."), so they go first. Only literal trailing
    # "./space runs — "Gen 3.0"/"v2.0" end in digits and survive.
    s = re.sub(r"[.\s]+$", "", s)
    # The word "color(s)" is never identity ("Blue Color 140mm" -> "Blue
    # 140mm"); the adjective stays, the attribute column carries the rest.
    s = re.sub(r"\s+colou?rs?\b", "", s, flags=re.I)
    # Dangling "in <color...>" tails ("...in white", "...in charcoal gray",
    # "...in white with 4 ARGB" after the with-clause rule below exposes it).
    s = re.sub(r"\s+in\s+[A-Za-z/]+(?:\s+[A-Za-z/]+){0,2}\s*$", "", s)
    # Mid-title "in <color>" ("BS 2 in black BK...") — the color adjective
    # is kept in attributes; inline it only obscures the model.
    s = re.sub(
        r"\s+in\s+((?:charcoal|midnight|light|dark)\s+)?"
        r"(black|white|red|blue|green|gr[ae]y|silver|brown|pink|"
        r"purple|orange|beige)(?![A-Za-z])",
        " ", s, flags=re.I)
    # SKU tails ("...White SKU: BL090") and controller-remote tails
    # ("...with black remote") — accessories, not identity.
    s = re.sub(r"\s*\bSKU\s*:?\s*\S+\s*$", "", s, flags=re.I)
    s = re.sub(r"\s+with\s+[A-Za-z]+\s+remote\s*$", "", s, flags=re.I)
    # Bare model years ("AF140 LED 2018"). Paren-years were hoisted above;
    # a bare 19xx/20xx token mid-title is a revision marker, never identity
    # (speeds are 3-4 digits by whitelist, core counts carry "cores").
    s = re.sub(r"\b(?:19|20)\d{2}\b", " ", s)
    # "support 14th/13th/12th Generation Intel Core" clauses on workstation
    # boards — chipset identity lives elsewhere in the title.
    s = re.sub(r"\s*\bsupport\s+[\w/]+\s+generation\b[^,]*,?", " ", s, flags=re.I)
    # "with N ARGB" clauses ("...in white with 4 ARGB" -> "...in white",
    # which the in-tail rule above then takes).
    s = re.sub(r"\s+with\s+\d+\s+ARGB\w*\b", " ", s, flags=re.I)
    # Socket-compat tails on non-CPU fallback titles ("...for AM5 Socket",
    # "...with LGA1851 socket", "...for Socket LGA 1700", "...for the CPU").
    # CPU/cooler templates never reach this path, so no identity is lost.
    s = re.sub(
        r"\s+(for|with)\s+(the\s+)?(socket\s+)?(AM\s?\d|LGA\s?\d+|sTRX4|TR4|SP3|CPU)\b(\s+socket)?\.?\s*$",
        "", s, flags=re.I)
    # Mid-title lone "CPU" between model tokens ("TS4 360 CPU TS4-360").
    # Grep over 2026-09-03 snapshots: zero non-cooler/fan/cpu titles contain
    # " CPU ", so this is cooler-vendor filler, never identity.
    s = re.sub(r"\s+CPU\s+(?=[A-Za-z0-9])", " ", s)
    # Trailing bare "CPU" is never identity — real CPU names end in model
    # numbers, and a snapshot grep shows zero non-CPU titles end in "CPU"
    # except cooler filler ("Symphony 240 ARGB CPU").
    s = re.sub(r"\s+CPU\s*$", "", s)
    # Wraith-style revision / blade-count tails ("...Rev E 7 Blades").
    s = re.sub(r"\s+Rev\s+[A-Z]\b", " ", s)
    s = re.sub(r"\s+\d+\s+Blades\b", " ", s, flags=re.I)
    # Packaging / color tails vendors append after the real name ("...BOX.",
    # "...black color.", "...memory in green color."). Trailing-only, so
    # genuine mid-title words never match. These run BEFORE the MPN pop
    # below — a color tail would otherwise shield the MPN behind it.
    s = re.sub(r"\s*\bBOX\.?\s*$", "", s)
    s = re.sub(r"\s+in\s+[A-Za-z]+(?:\s+[A-Za-z]+)?\s+colou?rs?\.?\s*$", "", s, flags=re.I)
    s = re.sub(
        r"\s+(black|white|green|red|blue|grey|gray|silver|brown|pink|"
        r"purple|orange|beige)\s+colou?rs?\.?\s*$", "", s, flags=re.I)
    # Trailing MPN tail: token with a slash ("HX318LC11FB/8") or an
    # all-caps digit-letter jumble ("AD4U320032G22", "B3200GSST"). The
    # dash-split above can sever an MPN from its suffix ("...G22-SGN" ->
    # "...G22 SGN"), so after the jumbles allow one short all-caps suffix
    # ("SGN"). Genuine board/CPU models survive: they are short ("B550M"),
    # lack digits, or sit mid-title — and edition words ("EVO", "OC") are
    # only reachable after a jumble pop, which never precedes them.
    toks = s.split(" ")

    def _is_jumble(tok: str) -> bool:
        return (
            len(tok) >= 8
            and re.fullmatch(r"[A-Z0-9-]+", tok) is not None
            and re.search(r"\d", tok) is not None
            and re.search(r"[A-Z]", tok) is not None
        )

    # A dash-severed MPN suffix ("...G22-SGN" -> "...G22 SGN"): drop the
    # short all-caps tail when it sits right behind a jumble/slash token —
    # or behind a long pure-digit token (Corsair "CW-9061001-WW" ->
    # "CW 9061001 WW"). Edition words ("EVO", "OC") never qualify — no
    # jumble precedes them.
    if (
        len(toks) >= 2
        and re.fullmatch(r"[A-Z]{2,5}", toks[-1]) is not None
        and ("/" in toks[-2] or _is_jumble(toks[-2])
             or (toks[-2].isdigit() and len(toks[-2]) >= 6))
    ):
        toks.pop()
    while toks and ("/" in toks[-1] or _is_jumble(toks[-1])
                    or (toks[-1].isdigit() and len(toks[-1]) >= 6)):
        toks.pop()
    # Severed Corsair SKU prefix left behind by the pops above
    # ("...420mm Liquid CW").
    s = re.sub(r"\s+\bC[WC]\b\s*$", "", " ".join(toks))
    # End pass: later steps (color-word drop, clause removals) expose new
    # tails the early pass couldn't see ("..., white color." -> "..., white"
    # -> "" ; "...ST4 CPU" -> "...ST4"). Idempotent — safe to repeat.
    s = re.sub(
        r",\s*(black|white|red|blue|green|gr[ae]y|silver|brown|pink|"
        r"purple|orange|beige)\s*$", "", s, flags=re.I)
    s = re.sub(r"\s+CPU\s*(?=,)", " ", s)
    s = re.sub(r"\s+CPU\s*$", "", s)
    # Trailing dangling prepositions from dropped clauses ("...EPYC Series
    # Without", left by "...Without Cooler").
    s = re.sub(r"\s*\b(Without|With)\s*$", "", s, flags=re.I)
    toks = s.split(" ")
    s = " ".join(toks)
    # Dedupe consecutive duplicate words ("Intel Intel", "DDR4 DDR4") and
    # repeated adjacent bigrams ("TS4 360 TS4 360" from dash-split models).
    # Also normalize " ," artifacts from dropped clauses.
    s = re.sub(r"\s+,", ",", s)
    # Empty tokens from clause removals would break adjacency checks below.
    words = [w for w in s.split(" ") if w]
    deduped = [words[0]] if words else []
    for w in words[1:]:
        if w.lower() != deduped[-1].lower():
            deduped.append(w)
    # Adjacent bigram repeats ("TS4 360 TS4 360 WH" -> "TS4 360 WH").
    merged: list[str] = []
    i = 0
    while i < len(deduped):
        if (
            i + 3 < len(deduped)
            and deduped[i].lower() == deduped[i + 2].lower()
            and deduped[i + 1].lower() == deduped[i + 3].lower()
            and re.fullmatch(r"[A-Za-z0-9]+", deduped[i])
            and re.fullmatch(r"[A-Za-z0-9]+", deduped[i + 1])
        ):
            merged.extend([deduped[i], deduped[i + 1]])
            i += 4
        else:
            merged.append(deduped[i])
            i += 1
    s = re.sub(r"\s{2,}", " ", " ".join(merged)).strip(" -–—|·,;:. ")
    if series_tag and series_tag.strip().lower() not in s.lower():
        s = f"{s}{series_tag}"
    if year_tag and ym is not None and ym.group(1) not in s:
        s = f"{s}{year_tag}"
    return s


def display_title(text: str, max_len: int = 120) -> str:
    """Trim marketing noise and hard-cap display names."""
    s = _scrub_title(text)
    if not s:
        return "unknown"
    if len(s) > max_len:
        # Clause-aware truncation: prefer a comma boundary within the first
        # 60% of max_len (keeps identity visible) over a mid-word cut.
        first_comma = s.find(",")
        if 25 <= first_comma <= int(max_len * 0.7):
            cut = s[:first_comma]
        else:
            cut = s[:max_len]
            if " " in cut:
                cut = cut.rsplit(" ", 1)[0]
        # Strip trailing dangling spec fragments that the word-cut may leave
        # behind ("… DIMMs 24x", "… ports 1x", "… audio 2.1") and
        # technology/category words left by echo-clause removal ("Dual",
        # "5nm").
        cut = re.sub(
            r"(?:\s+(?:\d+[xX]?|\d+nm\b|[:/,;]|and|or|with|for|to|of|in|up|max|min"
            r"|support|supports|channel|ports?|slots?|Dual|Quad|Single|Octa))+$",
            "", cut, flags=re.I,
        )
        s = cut.rstrip(" -–—|·,;:. ") + "…"
    return s or "unknown"


def _memory_canonical_name(group: list[dict], attributes: dict) -> str | None:
    """'Kingston DDR4 8GB 3200 CL22' from structured parts + title tokens.

    Brand: first matching combo below (word-boundary, title order across
    the group). Model: first digit-bearing token after the brand span that
    isn't itself a spec token (capacity/speed/CL/JEDEC/voltage/DIMM/color).
    Specs (capacity/type/speed/CAS) come from attributes, so Hebrew filler
    and MPN tails never survive.
    """
    cap: Any = attributes.get("capacity_gb") or attributes.get("total_gb")
    try:
        cap = int(cap) if cap is not None else None
    except (ValueError, TypeError):
        cap = None
    mem_type = attributes.get("memory_type")
    speed: Any = attributes.get("speed_mhz")
    try:
        speed = int(speed) if speed is not None else None
    except (ValueError, TypeError):
        speed = None
    cas: Any = attributes.get("cas_latency")
    try:
        cas = int(cas) if cas is not None else None
    except (ValueError, TypeError):
        cas = None
    if not cap or not mem_type or not speed:
        return None

    titles = [str(e.get("title_raw") or "") for e in group]
    blob = " | ".join(titles)
    clean = HEBREW_RUN_RE.sub(" ", blob)
    # Normalize look-alike dashes (en/em dashes, Hebrew maqaf) to ASCII
    # hyphens for tokenizing only — display keeps clean ASCII. (Never in
    # clean_text/match_text: that would re-key every existing product.)
    clean = re.sub(r"[‐‑‒–—―־]", "-", clean)
    low = clean.lower()

    brand = None
    brand_end = 0
    brand_in_title = False
    brand_key = ""
    for key, canon in MEMORY_NAME_BRANDS:
        m = re.search(rf"\b{re.escape(key)}\b", low)
        if m:
            brand = canon
            brand_end = m.end()
            brand_in_title = True
            brand_key = key
            break
    if not brand:
        # Brand-less titles ("32GB ... SODIMM") often carry the maker in
        # the vendor SKU (ADATA's "AD5S560016G-Sx2") — search those too.
        sku_blob = " | ".join(str(e.get("vendor_sku") or "") for e in group)
        sku_low = sku_blob.lower()
        for key, canon in MEMORY_NAME_BRANDS:
            if re.search(rf"\b{re.escape(key)}", sku_low):
                brand = canon
                break
    if not brand:
        return None

    # Speed unit follows the vendor's own wording (MT/s vs MHz).
    unit = "MT/s" if re.search(r"\b\d+\s*MT/?s\b", clean, re.I) else "MHz"

    # Model token: first digit-bearing token after the brand that isn't a
    # spec token itself — searched only BEFORE the first capacity mention
    # in the whole title ("OSCOO OSC-P200 DDR4 … 8GB" -> OSC-P200). When
    # the brand sits after all specs ("… HyperX Fury Series - Black -
    # HX318LC11FB/8") the region is empty and no model is emitted, which
    # keeps trailing MPN tails from ever becoming the "model". Pure
    # numbers (speeds, years) are never models.
    #
    # Series words use a wider region: unlike model codes they come from a
    # closed whitelist ("Beast", "Vengeance"), so a post-brand search is
    # safe even when the brand trails the specs ("… CL40 - FURY Beast
    # Black Series" -> Beast).
    model = ""
    after = clean[brand_end:] if brand_in_title else clean
    cap_all = re.search(r"\d+\s?GB", clean, re.I)
    if cap_all and brand_in_title and cap_all.start() > brand_end:
        region = clean[brand_end:cap_all.start()]
        series_region = region
    elif cap_all and brand_in_title:
        region = ""
        series_region = after[:80]
    else:
        region = after[:80]
        series_region = region
    for tok in re.findall(r"[A-Za-z0-9][A-Za-z0-9.+-]*", region):
        up = tok.upper()
        if re.fullmatch(r"(DDR\dL?|PC\d+\S*|\d+G(B)?|\d+MHZ|\d+MT/S|CL\d+|1\.\d+V?|DIMM|SODIMM|RGB|ARGB|BLACK|WHITE|GREY|GRAY|RED|BLUE|GREEN|\d+X\d+GB)", up, re.I):
            continue
        if tok.isdigit():
            continue
        if re.search(r"\d", tok) and len(tok) >= 4 and "/" not in tok:
            model = tok.upper()
            break

    parts = [brand]
    # The matched brand key itself can be the series ("VENGEANCE" titles
    # match brand "Corsair" via the vengeance key) — hunt it too.
    series = _memory_series(f"{brand_key} {series_region}", brand)
    # Overlap join: brand "Kingston Fury" + series "Fury Beast" must become
    # "Kingston Fury Beast", not "Kingston Fury Fury Beast"; a series fully
    # inside the brand adds nothing.
    if series:
        last = brand.split()[-1].lower() if brand.split() else ""
        if series.lower() in (brand.lower(), last):
            series = ""
        elif last and series.lower().startswith(last + " "):
            series = series[len(last) + 1:].strip()
    if series:
        parts.append(series)
    lighting = attributes.get("lighting")
    if isinstance(lighting, str) and lighting.upper() in ("RGB", "ARGB"):
        parts.append(lighting.upper())
    if model:
        parts.append(model)
    # With an explicit model/series the type reads naturally right after
    # it ("OSC-P200 DDR4 8GB…", "Trident Z5 DDR5 32GB…"); without either
    # the capacity leads ("HyperX Fury 8GB DDR3L…").
    if model or series:
        parts.append(str(mem_type).upper())
        parts.append(f"{cap}GB")
    else:
        parts.append(f"{cap}GB")
        parts.append(str(mem_type).upper())
    # Kit config disambiguates same-total twins ("64GB (2x32GB)" vs
    # "64GB (4x16GB)" — different MPNs, different prices).
    modules = attributes.get("modules") or attributes.get("kit")
    if isinstance(modules, str) and re.fullmatch(
            r"\d+x\d+GB", modules.strip(), re.I):
        parts.append(f"({modules.strip()})")
    parts.append(f"{speed}{unit}")
    if cas:
        parts.append(f"CL{cas}")
    return " ".join(parts)


# Memory product lines (heatsink series). Without these, every same-spec
# kit from one brand collapses to one identical display name ("G.Skill 32GB
# DDR5 6000MHz CL30" x27) even though the MPNs — and prices — differ.
MEMORY_SERIES_WORDS = (
    "ripjaws", "trident", "flare", "vengeance", "predator", "viper",
    "beast", "ballistix", "dominator", "aegis", "spectrix", "delta",
    "fury", "t-force", "tforce",
)

# Bare suffix tokens that belong to the series ("Ripjaws S5", "Trident Z5",
# "Vengeance LPX"). RGB/ARGB/DDR/DIMM/CL are lighting/specs, never suffixes.
_MEMORY_SERIES_SUFFIX_RE = re.compile(
    r"^(?:[A-Z]{1,4}\d{1,2}[A-Z]{0,2}|LPX|RS|SL|PRO|GT|XT)$")


def _memory_series(region: str, brand: str = "") -> str:
    """'Ripjaws S5' / 'Trident Z5' from the title region. Words already in
    the brand are skipped ("Kingston Fury Beast" with brand "Kingston
    Fury" yields "Beast" — the caller overlap-joins it back). Returns ''
    when no known series word is present."""
    brand_words = set(re.findall(r"[a-z0-9]+", brand.lower()))
    toks = re.findall(r"[A-Za-z][A-Za-z0-9.+-]*", region)
    lows = [t.lower() for t in toks]
    for i, low in enumerate(lows):
        norm = low.replace("-", "")
        if norm in ("tforce",):
            norm = "t-force"
        if norm not in MEMORY_SERIES_WORDS:
            continue
        if norm in brand_words:
            continue
        series = toks[i].title()
        if norm == "t-force":
            series = "T-Force"
        # Optional second word: a short model suffix ("S5", "LPX") or a
        # second series word ("T-Force Delta", "Kingston Fury Beast").
        if i + 1 < len(lows):
            nxt, nxt_low = toks[i + 1], lows[i + 1]
            if (nxt_low in MEMORY_SERIES_WORDS
                    or _MEMORY_SERIES_SUFFIX_RE.match(nxt.upper())):
                series += f" {nxt.upper() if _MEMORY_SERIES_SUFFIX_RE.match(nxt.upper()) else nxt.title()}"
        return series
    return ""


def _gpu_canonical_name(group: list[dict], attributes: dict) -> str | None:
    """'ASUS GeForce GT 710 2GB EVO' from brand + chip + VRAM + edition.

    Memory type (GDDR5/SDDR3), bus width and MPN tails are deliberately
    dropped — the canonical name carries identity, the attributes carry
    the rest.
    """
    brand = attributes.get("brand") or next(
        (e.get("brand") for e in group if e.get("brand")), None
    )
    if not brand:
        # Last resort: scan the raw titles against the global brand
        # aliases (some vendors' board-partner names never reached attrs).
        blob_all = " | ".join(str(e.get("title_raw") or "") for e in group)
        brand = detect_brand(blob_all)
    chip = attributes.get("gpu_chip") or attributes.get("chipset")
    vram: Any = attributes.get("vram_gb")
    try:
        vram = int(vram) if vram is not None else None
    except (ValueError, TypeError):
        vram = None
    if not brand or not chip:
        return None

    cu = re.sub(r"\s+", " ", str(chip).upper()).strip()
    titles = [str(e.get("title_raw") or "") for e in group]
    blob = HEBREW_RUN_RE.sub(" ", " | ".join(titles))
    # The chip string can still carry a vendor word ("NVIDIA QUADRO"); the
    # brand is printed once, up front.
    for word in {str(brand).upper(), "NVIDIA", "AMD", "INTEL"}:
        if cu.startswith(word + " "):
            cu = cu[len(word):].strip()
            break
    workstation = bool(
        re.match(r"^(RTX (PRO|A\d)|QUADRO)\b", cu)
        or re.search(r"\b(Ada Generation|Blackwell|Quadro)\b", blob, re.I)
    )
    if cu.startswith("GEFORCE "):
        family, core = ("" if workstation else "GeForce"), cu[len("GEFORCE "):].strip()
    elif cu.startswith("RADEON "):
        family, core = "Radeon", cu[len("RADEON "):].strip()
    elif cu.startswith("ARC "):
        family, core = "Arc", cu[len("ARC "):].strip()
    elif re.match(r"^(RTX|RX|GTX|GT|GTS|R[579]|HD)\b", cu):
        fam_word = "Radeon" if re.match(r"^(RX|R[579]|HD)\b", cu) else "GeForce"
        family, core = ("" if workstation else fam_word), cu
    else:
        family, core = "", cu
    core = re.sub(r"\bTI\b", "Ti", core)
    core = re.sub(r"\bSUPER\b", "Super", core)
    if core == "QUADRO":
        core = "Quadro"
        mm = re.search(r"\b(GP100|GV100|[PTK]\d{3,4}|RTX \d{4})\b", blob, re.I)
        if mm:
            core += " " + mm.group(1).upper()
    # Workstation generations keep same-chip cards apart (RTX 6000 Ada 48GB
    # vs RTX PRO 6000 Blackwell 96GB).
    for pat, label in ((r"\bAda(?: Generation)?\b", "Ada"),
                       (r"\bBlackwell\b", "Blackwell"),
                       (r"\bMax-?Q\b", "Max-Q")):
        if workstation and re.search(pat, blob, re.I) and label.lower() not in core.lower():
            core += " " + label

    # Product line (ROG Astral, Windforce, Pulse...) from the raw titles.
    series = ""
    for rx, label in _GPU_SERIES.get(str(brand).lower(), ()):
        if re.search(rx, blob, re.I):
            series = label
            break

    # Edition: "Low Profile" phrase wins; else trailing all-caps tokens
    # after the VRAM token (EVO, LP, OC…), excluding memory-type words,
    # bus widths and digit-bearing MPN tails.
    edition = ""
    if re.search(r"\blow profile\b", blob, re.I):
        edition = "Low Profile"
    else:
        for t in titles:
            tc = HEBREW_RUN_RE.sub(" ", t)
            vm = re.search(r"\b\d{1,3}\s?GB?\b", tc, re.I)
            tail = tc[vm.end():] if vm else tc
            toks = re.findall(r"[A-Za-z][A-Za-z0-9.+-]*", tail)
            picks = []
            for tok in toks:
                up = tok.upper()
                # Skip memory-type / bus-width tokens to reach the real
                # edition word behind them ("SDDR3 LP", "GDDR5 EVO").
                if up in ("GDDR", "SDDR", "DDR", "HBM", "BIT", "PCI", "RGB", "ARGB", "LED",
                          "WITH", "AND", "FOR", "THE", "NEW"):
                    continue
                if re.fullmatch(r"(G|S)?DDR\dX?|HBM\d?|\d+BIT", up):
                    continue
                if up == str(brand).upper():
                    break
                if re.fullmatch(r"[A-Z]{2,4}s?", up):
                    picks.append(up)
                    if len(picks) == 2:
                        break
                    continue
                break
            if picks:
                edition = " ".join(picks)
                break

    parts = [brand]
    if series and series.lower() not in str(brand).lower():
        parts.append(series)
    if family:
        parts.append(family)
    parts.append(core)
    if vram:
        parts.append(f"{vram}GB")
    if edition:
        parts.append(edition)
    return " ".join(parts)


# Board-partner product lines, matched against the raw titles in priority
# order. Per brand so a generic word ("Dual", "Prime") only counts where it
# really is that brand's line.
_GPU_SERIES: dict[str, tuple[tuple[str, str], ...]] = {
    "asus": (
        (r"\bROG[\s-]+Astral\b|\bAstral\b", "ROG Astral"),
        (r"\bROG[\s-]+Strix\b|\bStrix\b", "ROG Strix"),
        (r"\bTUF\b", "TUF Gaming"),
        (r"\bProArt\b", "ProArt"),
        (r"\bPrime\b", "Prime"),
        (r"\bDual\b", "Dual"),
        (r"\bPhoenix\b", "Phoenix"),
    ),
    "msi": (
        (r"\bSuprim\b", "Suprim"),
        (r"\bGaming\s+Trio\b", "Gaming Trio"),
        (r"\bVentus\s+3X\b", "Ventus 3X"),
        (r"\bVentus\s+2X\b", "Ventus 2X"),
        (r"\bVanguard\b", "Vanguard"),
        (r"\bShadow\b", "Shadow"),
        (r"\bInspire\b", "Inspire"),
        (r"\bMech\b", "Mech"),
    ),
    "gigabyte": (
        (r"\bAorus\b", "Aorus"),
        (r"\bWindforce\b", "Windforce"),
        (r"\bEagle\b", "Eagle"),
        (r"\bAero\b", "Aero"),
    ),
    "palit": (
        (r"\bGameRock\b", "GameRock"),
        (r"\bInfinity\b", "Infinity"),
        (r"\bStormX\b", "StormX"),
        (r"\bDual\b", "Dual"),
    ),
    "gainward": ((r"\bPhoenix\b", "Phoenix"), (r"\bGhost\b", "Ghost")),
    "sapphire": (
        (r"\bNitro\+?", "Nitro+"),
        (r"\bPulse\b", "Pulse"),
        (r"\bPure\b", "Pure"),
    ),
    "xfx": (
        (r"\bMercury\b", "Mercury"),
        (r"\bSwift\b", "Swift"),
        (r"\bSpeedster\b", "Speedster"),
        (r"\bQuicksilver\b", "Quicksilver"),
    ),
    "powercolor": (
        (r"\bRed\s+Devil\b", "Red Devil"),
        (r"\bHellhound\b", "Hellhound"),
        (r"\bReaper\b", "Reaper"),
        (r"\bFighter\b", "Fighter"),
    ),
    "asrock": (
        (r"\bTaichi\b", "Taichi"),
        (r"\bSteel\s+Legend\b", "Steel Legend"),
        (r"\bPhantom\b", "Phantom Gaming"),
        (r"\bChallenger\b", "Challenger"),
    ),
    "zotac": (
        (r"\bTwin\s+Edge\b", "Twin Edge"),
        (r"\bSolid\b", "Solid"),
        (r"\bAMP\b", "AMP"),
    ),
    "pny": ((r"\bVerto\b", "Verto"), (r"\bXLR8\b", "XLR8")),
    "inno3d": ((r"\bTwin\s?X2\b", "Twin X2"), (r"\biChill\b", "iChill")),
}


# --------------------------------------------------------------------------
# Short canonical names for the remaining categories (Sep 2026).
#
# Plonter titles are dash-separated spec dumps ("AMD B550 (Ryzen AM4) ROG
# STRIX ATX - 4x DDR4 - ...", "Z10 Black Mid Tower Case - 4x 120mm Fans -
# ...") and TMS/1PC titles append paint/packaging tails — without builders
# these products inherit the whole dump as their display name (see
# site_names dumps: "AMD A520 AM4 4x DDR4 DVI Displayport HDMI ...",
# "Flux Black Wood 3x 120mm PWM in front ... 530x245x545mm"). The builders
# below compose identity-only names ("Brand Model [key specs]") from
# structured attributes + first-clause title/SKU tokens; the dropped spec
# clauses already live in `attributes` (filters/spec table) and the full
# vendor title is preserved verbatim as product `description`
# (build_description). Every builder returns None when its essentials are
# missing so the caller falls back to best_name() — and a length gate there
# guarantees a built name never exceeds the scrubbed-title fallback.
# --------------------------------------------------------------------------

# Plonter dash-clause separator: hyphens with whitespace on BOTH sides, so
# intra-word hyphens in models/SKUs ("Sneaker-X", "B550M-DS3H") survive.
_CLAUSE_SPLIT_RE = re.compile(r"\s+[–—-]\s+")

_COLOR_WORDS_NAME = (
    "black", "white", "silver", "gray", "grey", "red", "blue", "green",
    "pink", "purple", "orange", "beige", "brown", "gold",
)


def _display_token(tok: str) -> str:
    """Display casing for one name token: digit-bearing codes, short codes
    and known acronyms stay upper ("DS3H", "WIFI6", "X", "TG", "ARGB"),
    plain words title-case ("Gaming", "Eagle", "Strix"). Hyphenated
    compounds are cased per part ("Sneaker-X", "Trio-Ring") instead of
    collapsing to "Sneaker-x"."""
    t = str(tok or "").strip(".,;:|·\"'()")
    if not t:
        return ""

    def _one(part: str) -> str:
        if not part:
            return ""
        if part.upper() in _ACRONYMS:
            return part.upper()
        if re.search(r"\d", part):
            return part.upper()
        if len(part) <= 3:
            return part.upper()
        return part[:1].upper() + part[1:].lower()

    return "-".join(_one(p) for p in t.split("-"))


# Industry acronyms that must never title-case ("Argb" / "M.2" would be
# wrong; "Strix" is a line name and correctly title-cases).
_ACRONYMS = frozenset({
    "ARGB", "RGB", "LED", "LCD", "OLED", "WIFI", "WIFI6", "WIFI6E", "WIFI7",
    "USB", "USBC", "HDMI", "DP", "VGA", "DVI", "PWM", "RPM", "CFM",
    "ATX", "MATX", "EATX", "ITX", "SFX", "DDR3", "DDR4", "DDR5",
    "NVME", "SATA", "SAS", "SSD", "HDD", "M2", "M.2", "PSU", "CPU", "GPU",
    "AIO", "TDP", "RAM", "GB", "TB", "MB", "MHZ", "GHZ",
})


def _tok_drop(low: str, drop: set[str]) -> bool:
    """Stop-word test that also sees through hyphen compounds: "Mid-tower"
    drops via its "mid"/"tower" parts, while "Sneaker-X" survives (neither
    part is a stop word)."""
    if low in drop:
        return True
    if "-" in low:
        return any(p in drop for p in low.split("-") if p)
    return False


def _clause_tokens(clause: str, strip_mpn_tail: bool = True) -> list[str]:
    """Word-ish tokens of a title clause with edge punctuation stripped.
    The token regex admits interior dots ("M.2", "5+C") so trailing dots
    ("Fans.") and dashes ("V2-") must be stripped here — otherwise "Fans."
    never equals the "fans" stop word and leaks into names everywhere.
    Slashes always split ("LGA2066/2011/1200" socket lists must not glue
    into one unmatchable token that then poses as a model word).
    A trailing vendor part-number tail ("...Single Fan CO-9050097-WW",
    "...338mm 90DC00G0-B39010", "...Cooler GP-AORUSWXII360I") is never
    identity — that lives in the model words and the SKU paths — so it
    goes. Narrow on purpose: a 4-digit run alone is not enough ("RM1000e"
    is the model), it needs a dash or jumble length with it."""
    toks = []
    for raw in re.findall(r"[A-Za-z0-9][A-Za-z0-9+.-]*", clause):
        t = raw.strip(".,;:-")
        if t:
            toks.append(t)
    if strip_mpn_tail and toks:
        last = toks[-1]
        if (re.search(r"\d{5,}", last)
                or (re.search(r"\d{4,}", last)
                    and ("-" in last or len(last) > 12))):
            toks.pop()
    return toks


# Color abbreviations vendors bake into model tokens ("AG400 BK ARGB",
# "CC-9011257-WW").
_TOKEN_COLORS = {
    "bk": "Black", "blk": "Black", "wh": "White", "wt": "White",
    "wht": "White", "ww": "White", "gry": "Gray", "gr": "Gray",
}

# Edition markers worth merging from a SKU when the accepted title model
# omits them ("SE" in Alpha2-SE-A24-WHITE). Closed set on purpose: an
# open merge pulled vendor-code fragments ("GHS", "MAP") into names.
_EDITION_WORDS = frozenset({
    "SE", "PRO", "MAX", "PLUS", "ULTRA", "LITE", "MINI", "NANO", "XT",
    "EVO", "II", "III", "IV", "V2", "R2",
})


def _compact_alnum(s: str) -> str:
    """Lowercase alphanumeric fold for equality checks ("A-RGB" == "ARGB",
    "B550M" == "b550m")."""
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


# Lighting/display suffixes glued onto model words in compact vendor codes
# ("MATRIXARGB", "SLINFARGB"): split off so they filter as specs instead
# of fusing into phantom model words ("Matrixargb").
_SPLIT_SUFFIXES = ("ARGB", "RGB", "LED", "PWM", "LCD", "OLED")


def _split_compact_sku(tok: str) -> list[str]:
    """Split a dash-less vendor code into runs ("OMNI240ARGB" ->
    ["OMNI", "240", "ARGB"]) so model words hidden in compact TMS SKUs
    still match title words and gate tokens. Only for fully-glued
    letter/digit runs; dashed tokens arrive pre-split. Short codes ("E4",
    "P2", "X3") stay whole — only long glued runs ("OMNI240ARGB") split."""
    t = str(tok or "")
    if len(t) < 6:
        return [t]
    if not re.fullmatch(r"[A-Za-z0-9]+", t):
        return [t]
    if not (re.search(r"[A-Za-z]", t) and re.search(r"\d", t)):
        return [t]
    if re.search(r"[^A-Za-z0-9]", t):
        return [t]
    parts = re.findall(r"[A-Za-z]+|\d+", t)
    out: list[str] = []
    for part in parts:
        up = part.upper()
        split_done = False
        for suffix in _SPLIT_SUFFIXES:
            if (len(up) > len(suffix) and up.endswith(suffix)
                    and not up == suffix):
                head = part[:len(part) - len(suffix)]
                if len(head) >= 2:
                    out.extend([head, part[len(head):]])
                    split_done = True
                    break
        if not split_done:
            out.append(part)
    return out if len(out) > 1 else [t]


def _first_clause(text: str) -> str:
    """Identity head of a spec-dump title: text before the first dash/comma
    clause separator ("Z10 Black Mid Tower Case - 4x ..." -> "Z10 Black Mid
    Tower Case")."""
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    if not s:
        return ""
    s = HEBREW_RUN_RE.sub(" ", s)
    head = _CLAUSE_SPLIT_RE.split(s)[0]
    head = head.split(",")[0]
    return head.strip(" ,;:|·")


def _last_clause(text: str) -> str:
    """Trailing series clause of a spec-dump title ("... - MP600 ELITE
    Series" -> "MP600 ELITE Series"). Trailing pure-measurement clauses
    ("7100/6000" speeds after the series) are skipped — the series names
    the product, the speeds don't."""
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    if not s:
        return ""
    s = HEBREW_RUN_RE.sub(" ", s)
    parts = [p.strip(" ,;:|·") for p in _CLAUSE_SPLIT_RE.split(s)]
    parts = [p for p in parts if p]
    for part in reversed(parts):
        # Pure-measurement tails ("7100/6000" speeds, "3 Years Warranty")
        # name nothing — the series clause sits just before them.
        if re.fullmatch(r"[\d\s/x.,-]+", part):
            continue
        if re.search(r"\bwarrant|\byears?\b|\btbw\b|\bmtbf\b", part, re.I):
            continue
        return part
    return parts[-1] if parts else ""


def _brand_words(brand: str | None) -> set[str]:
    """Normalized brand vocabulary for token comparison: punctuation-free
    lowercase words, so "quiet!" in "be quiet!" actually matches the title
    word "Quiet" (a naive .split() compares "quiet" against "quiet!" and
    leaks brand echo into names: "be quiet! Quiet Pure Base 501")."""
    return set(
        re.sub(r"[^a-z0-9]+", " ", str(brand or "").lower()).split())


def _is_brand_word(low: str, brand: str | None) -> bool:
    """Brand-word test that sees through hyphen compounds: title token
    "Lian-Li" matches brand "Lian Li" via its parts (exact match alone
    compares "lian-li" against {"lian", "li"} and doubles the brand:
    "Lian Li Lian-LI TL120 ...")."""
    if not brand:
        return False
    words = _brand_words(brand)
    if low in words:
        return True
    if "-" in low:
        return any(p in words for p in low.split("-") if p)
    return False


def _group_brand(
    attributes: dict, group: list, exclude: tuple[str, ...] = ()
) -> str | None:
    brand = attributes.get("brand") or next(
        (e.get("brand") for e in group if e.get("brand")), None)
    if brand:
        return str(brand)
    blob = " | ".join(
        f"{e.get('vendor_sku', '')} {e.get('title_raw', '')}" for e in group)
    found = detect_brand(blob)
    if found and found in exclude:
        return None
    return found


_CHIP_BRANDS = ("AMD", "Intel", "NVIDIA")

# Genuine chip-maker cooling products: bundled stock coolers ("AMD Wraith
# Stealth", "Intel Stock Cooler", "Laminar"). Anything else wearing a chip
# brand ("... for Intel LGA1700 ...", "... compatible with AMD AM4") is
# socket-compat prose, not a maker.
_STOCK_COOLER_RE = re.compile(r"\b(stock|wraith|prism|spire|laminar)\b", re.I)

# Bare CPU-line words: a "name" made only of these ("Ryzen Threadripper"
# for a generic TR4 cooler) is marketing echo, not identity.
_CPU_LINE_WORDS = frozenset({
    "ryzen", "threadripper", "epyc", "athlon", "core", "celeron", "pentium",
    "xeon", "processor", "processors",
})


def _cooler_fan_brand(attributes: dict, group: list, blob: str) -> str | None:
    """Maker for cooler/fan builders: chip brands count only on genuine
    bundled stock coolers, otherwise they are socket-compat bleed."""
    brand = _group_brand(attributes, group)
    if brand in _CHIP_BRANDS and not _STOCK_COOLER_RE.search(blob):
        return None
    return brand


def _title_color(group: list, attributes: dict, text: str | None = None) -> str:
    col = attributes.get("color")
    if isinstance(col, str) and col.strip():
        return _display_token(col.split(",")[0].split("/")[0])
    # Blob scan is first-clause-only when the caller passes one: a full-text
    # scan mistakes spec prose for paint ("850W Gold" efficiency, "RGB Gold"
    # trim) and appends phantom colors.
    blob = text if text is not None else " | ".join(
        str(e.get("title_raw") or "") for e in group)
    m = re.search(
        r"\b(black|white|silver|gray|grey|red|blue|green|pink|purple|orange|beige|brown)\b",
        blob, re.I)
    if m:
        return _display_token(m.group(1))
    # TMS/Ivory Hebrew titles carry the paint in Hebrew (לבן/שחור/...).
    for stem, canon in (
        ("שחור", "Black"), ("לבן", "White"), ("אדום", "Red"),
        ("כחול", "Blue"), ("אפור", "Gray"), ("ירוק", "Green"),
        ("ורוד", "Pink"), ("סגול", "Purple"), ("כתום", "Orange"),
    ):
        if stem in blob:
            return canon
    # Bare color abbreviations in model tails ("... Vision 360 BK",
    # "... LAN216-1W").
    m = re.search(r"\b(BK|BLK)\b", blob, re.I)
    if m:
        return "Black"
    m = re.search(r"\b(WT|WH|WHT)\b", blob, re.I)
    if m:
        return "White"
    return ""


def _pure_number(tok: str, max_keep_digits: int = 0) -> bool:
    """Bare numeric token with more than `max_keep_digits` digits ("1600",
    "1.4", "9020"). Short numbers ("4", "12") are usually model parts
    ("DARK ROCK 4", "PRO 12") and are kept."""
    m = re.fullmatch(r"(\d+)(?:\.\d+)?", tok)
    return bool(m) and len(m.group(1)) > max_keep_digits


def _longest_title(group: list) -> str:
    titles = [str(e.get("title_raw") or "") for e in group]
    titles = [t for t in titles if t.strip()]
    return max(titles, key=len) if titles else ""


def _sku_display_tokens(group: list) -> list[str]:
    """De-dashed vendor-SKU tokens of the most model-like SKU in the group
    ("A520M-DS3H" -> ["A520M", "DS3H"]). Skips numeric vendor ids (1PC) and
    digit-leading internal codes (ASUS "90MB...") — those are not models."""
    best: list[str] = []
    for e in group:
        toks = re.sub(r"[^A-Za-z0-9]+", " ",
                      str(e.get("vendor_sku") or "")).split()
        if not toks or not toks[0][:1].isalpha():
            continue
        if not re.search(r"[A-Za-z]", " ".join(toks)):
            continue
        if len(" ".join(toks)) > len(" ".join(best)):
            best = toks
    return best


# Storage brand overlay (first-match-wins, longest names first). Lines map
# to their makers; bare series words ("Barracuda" -> Seagate) included since
# Plonter storage titles rarely name the vendor.
STORAGE_NAME_BRANDS = [
    ("western digital", "WD"), ("san disk", "SanDisk"), ("sandisk", "SanDisk"),
    ("ultrastar", "WD"), ("hgst", "WD"), ("seagate", "Seagate"),
    ("barracuda", "Seagate"), ("firecuda", "Seagate"), ("ironwolf", "Seagate"),
    ("skyhawk", "Seagate"), ("toshiba", "Toshiba"), ("kioxia", "KIOXIA"),
    ("sk hynix", "SK Hynix"), ("hynix", "SK Hynix"), ("samsung", "Samsung"),
    ("crucial", "Crucial"), ("micron", "Crucial"), ("kingston", "Kingston"),
    ("fury", "Kingston"), ("adata", "ADATA"), ("xpg", "ADATA"),
    ("pny", "PNY"), ("lexar", "Lexar"), ("silicon power", "Silicon Power"),
    ("siliconpower", "Silicon Power"), ("teamgroup", "TeamGroup"),
    ("t-force", "TeamGroup"), ("tforce", "TeamGroup"), ("patriot", "Patriot"),
    ("viper", "Patriot"), ("apacer", "Apacer"), ("transcend", "Transcend"),
    ("corsair", "Corsair"), ("gigabyte", "Gigabyte"), ("aorus", "Gigabyte"),
    ("msi", "MSI"), ("sabrent", "Sabrent"), ("solidigm", "Solidigm"),
    ("geil", "GeIL"), ("v-color", "V-Color"), ("netac", "Netac"),
    ("fanxiang", "Fanxiang"), ("oscoo", "OSCOO"),
]


def _storage_brand(blob: str) -> str | None:
    low = f" {blob.lower()} "
    for key, canon in STORAGE_NAME_BRANDS:
        if f" {key} " in low or f" {key}-" in low or f" {key}/" in low:
            return canon
    return None


# Vendor-exclusive board line prefixes in Plonter SKUs ("ROG-STRIX-B650-A"
# is always ASUS; "B850M-DS3H" always Gigabyte). Conservative: only lines a
# single maker uses. Used to brand otherwise anonymous spec-dump boards.
BOARD_SKU_BRANDS = (
    ("rog", "ASUS"), ("strix", "ASUS"), ("tuf", "ASUS"), ("prime", "ASUS"),
    ("aorus", "Gigabyte"), ("eagle", "Gigabyte"), ("ds3h", "Gigabyte"),
    ("d3hp", "Gigabyte"),
    ("mag", "MSI"), ("mpg", "MSI"), ("meg", "MSI"), ("tomahawk", "MSI"),
    ("mortar", "MSI"),
    ("taichi", "ASRock"),
    ("mbd", "Supermicro"),
)

# WiFi-bearing SKU fragments and their canonical tag. "AC"/"AX" are Intel
# WiFi generations board makers bake into model names ("DS3H AC",
# "GAMING X AX" — kept verbatim as model words); WF6/WF6E/WF7 are
# Gigabyte's shorthand, normalized so the WiFi-tag dedupe below sees them.
_BOARD_WIFI_FRAGMENTS = {
    "WIFI": "WIFI", "WIFI6": "WIFI6", "WIFI6E": "WIFI6E", "WIFI7": "WIFI7",
    "WF6": "WIFI6", "WF6E": "WIFI6E", "WF7": "WIFI7",
}


def _board_sku_model(group: list) -> tuple[list[str], str]:
    """Model tokens from the most structured dashed SKU in the group.

    Plonter board SKUs ARE the model ("ROG-STRIX-B650-A-GAMING-WIFI"),
    while board titles are pure spec dumps with no model words at all.
    Only bare numbers go ("V2-1_4" tails); DDR/GEN markers stay — they
    tell twins apart ("DS3H DDR4" vs "DS3H GEN5"). Returns (tokens,
    wifi_tag). Empty when no usable SKU exists (numeric 1PC ids,
    digit-leading internal codes)."""
    toks = _sku_display_tokens(group)
    if not toks:
        return [], ""
    model: list[str] = []
    wifi_tag = ""
    for tok in toks:
        up = tok.upper()
        if _pure_number(tok):
            continue
        norm_wifi = _BOARD_WIFI_FRAGMENTS.get(up)
        if norm_wifi:
            wifi_tag = norm_wifi
            model.append(norm_wifi)
            continue
        model.append(_display_token(tok))
        if len(model) >= 5:
            break
    return model, wifi_tag


def _board_sku_brand(sku_toks: list[str]) -> str | None:
    low = [t.lower() for t in sku_toks]
    for key, canon in BOARD_SKU_BRANDS:
        if key in low:
            return canon
    # Gigabyte server lines (MZ73-LM0, MZ31-AR0, MZ01-CE1 EPYC boards):
    # the line prefix carries digits, so exact-token matching above
    # never fires — prefix-match instead. No other maker uses MZ\d.
    if any(re.fullmatch(r"mz\d+", t) for t in low):
        return "Gigabyte"
    return None


def _server_board_name(group: list, attributes: dict) -> str | None:
    """Short fallback for chipset-less (server) boards: brand +
    de-dashed SKU model + server socket ("Gigabyte MZ73 LM0 SP5",
    "Supermicro H12SSL CO SP3").

    Only fires on server sockets — a consumer board whose chipset parse
    merely failed keeps today's best_name() fallback (its prose title is
    usually a fine name). Returns None when even the SKU yields nothing,
    preserving the old fallback chain.
    """
    socket = attributes.get("socket")
    socket = str(socket or "").strip()
    if socket not in ("SP3", "SP5", "sTR5", "sWRX8", "sTRX4", "TR4"):
        return None
    brand = _group_brand(attributes, group, exclude=("AMD", "Intel", "NVIDIA"))
    sku_toks = _sku_display_tokens(group)
    if not brand:
        brand = _board_sku_brand(sku_toks)
    if not brand:
        return None
    model, _ = _board_sku_model(group)
    # "MBD" is Supermicro's literal board prefix, not a line name —
    # drop the leading token so it doesn't echo the brand.
    if model and model[0].upper() == "MBD":
        model = model[1:]
    if not model:
        return None
    parts = [str(brand), *model[:4], socket]
    return re.sub(r"\s+", " ", " ".join(parts)).strip() or None


def _motherboard_canonical_name(group: list, attributes: dict) -> str | None:
    """'Gigabyte B850 Gaming WIFI6' / 'ASUS ROG STRIX B650-A GAMING WIFI' /
    'A520M DS3H' from brand + chipset + model.

    Plonter board titles are pure spec dumps with no model words
    ("Socket AM5 - AMD B850 Chipset - 4x DDR5 - WIFI - ATX"), so the model
    comes from the vendor SKU (which for boards IS the model), while
    TMS/1PC/Ivory titles carry the model in prose ("Gigabyte B850M DS3H")
    and are read from the first clause. The spec clauses
    (socket/DDR/form factor/ports) stay in attributes; WiFi/DDR markers
    ride along only to tell twins apart (EAGLE vs EAGLE WIFI6E, DS3H DDR4
    vs DS3H).

    Server boards (EPYC/Xeon-SP) have no chipset — they take a short
    fallback instead of the full title: brand + de-dashed SKU model +
    socket ("Gigabyte MZ73 LM0 SP5")."""
    chipset = attributes.get("chipset")
    if not isinstance(chipset, str) or not chipset.strip():
        return _server_board_name(group, attributes)
    chipset = chipset.strip().upper()
    # Chip vendors never make boards: an "AMD"/"Intel" hit on a motherboard
    # title is chipset bleed, not a brand (mirrors the enrich_listing rule).
    brand = _group_brand(attributes, group, exclude=("AMD", "Intel", "NVIDIA"))

    wifi_tag = ""
    std = attributes.get("wifi_standard")
    if isinstance(std, str) and re.fullmatch(r"WIFI\s?\dE?", std.strip(), re.I):
        wifi_tag = re.sub(r"\s+", "", std.strip().upper())
    elif attributes.get("wifi") is True or str(
            attributes.get("wifi") or "").strip().lower() in ("yes", "true"):
        wifi_tag = "WiFi"

    sku_toks = _sku_display_tokens(group)
    if not brand:
        brand = _board_sku_brand(sku_toks)
    sku_model, sku_wifi = _board_sku_model(group)
    if sku_wifi and not wifi_tag:
        wifi_tag = sku_wifi

    stop = {
        "motherboard", "motherboards", "mainboard", "desktop", "support",
        "supports", "with", "for", "and", "the", "in", "on", "at",
        "is", "are", "was", "were", "be", "it", "its",
        "this", "that", "these", "those", "has", "have", "had",
        "processor", "processors",
        "family", "generation", "ryzen", "core", "chipset", "chipsets",
        "socket", "sockets", "memory", "memories", "series", "atx", "matx",
        "microatx", "micro-atx", "eatx", "e-atx", "itx", "mini-itx",
        "miniitx", "amd", "intel", "ddr3", "ddr3l", "ddr4", "ddr5", "board",
        "boards", "ddr", "pcie", "m.2", "m2", "sata", "usb", "hdmi",
        "digital", "solution", "solutions", "design", "smart", "rev",
        "revision", "version", "ver",
        # Packaging words carry no model identity on boards.
        "retail", "bulk", "oem",
        # "Gaming" stays: weak alone but real identity ("B550 Gaming").
        # Lone lowercase "a" goes, but uppercase "A"/"X" stay ("B650-A",
        # "GAMING X" need them) — hence the stop holds "a", matched
        # case-insensitively below only for lowercase tokens.
    }
    def _take_into(clause: str, kept: list[str], seen: set[str]) -> None:
        for tok in _clause_tokens(clause):
            if len(kept) >= 4:
                return
            up = tok.upper()
            low = tok.lower()
            # Articles only when lowercase ("is a motherboard"); uppercase
            # single letters are variants ("B650-A", "GAMING X").
            if low in ("a", "an") and tok.islower():
                continue
            if _tok_drop(low, stop):
                continue
            if re.fullmatch(r"(AM[45]|LGA\s?\d+|STR5|SWRX8|TR4)", up):
                continue
            if re.sub(r"[^A-Z0-9]", "", up) == re.sub(r"[^A-Z0-9]", "", chipset):
                continue
            if re.fullmatch(
                    r"(DDR[345]L?|PCIE?(\d|X\d*)?|M\.?2|SATA|USB|HDMI|WIFI\d?E?|BT)",
                    up, re.I):
                continue
            if low in ("wi-fi", "wifi") or low.startswith("wifi"):
                continue
            if _pure_number(tok):
                continue
            if _is_brand_word(low, brand):
                continue
            key = re.sub(r"[^a-z0-9]", "", low)
            if not key or key in seen:
                continue
            # A token restating a kept one ("AK-B760MEG-DDR4" over "B760M",
            # "AK-H610MEG-VS" over "H610M") adds nothing — skip, don't
            # double. Substring in both directions, not just prefixes.
            if any(
                k in key or key in k
                for k in seen
                if len(k) >= 4 and len(key) >= 4
            ):
                continue
            seen.add(key)
            kept.append(_display_token(tok))

    def _candidate_for_clause(clause: str) -> list[str]:
        c_kept: list[str] = []
        c_seen: set[str] = set()
        _take_into(clause, c_kept, c_seen)
        return c_kept

    # Branded prose titles (TMS/1PC/Ivory: "Gigabyte B850M DS3H") carry the
    # model in words — use them when they yield 2+ tokens, else the SKU.
    # Per-offer voting (chimera fix 2026-09-18): the old code accumulated
    # tokens across offers into one shared kept list, so same-MPN offers
    # with disagreeing titles (1PC B850-F vs TMS/Ivory B850M-F) concatenated
    # into one phantom name. Now each offer votes one candidate; majority
    # wins, ties prefer branded prose (TMS/1PC/Ivory) over spec-dump/SKU
    # sources, then longest, then alphabetical (deterministic).
    kept: list[str] = []
    if brand:
        _BRANDED_VENDORS = {"tms", "1pc", "ivory"}
        _votes: dict[tuple[str, ...], dict] = {}
        for e in group:
            cand = _candidate_for_clause(
                _first_clause(e.get("title_raw") or ""))
            if not cand:
                continue
            fold = tuple(_compact_alnum(t) for t in cand)
            if not any(fold):
                continue
            entry = _votes.setdefault(
                fold, {"count": 0, "branded": False, "rep": cand})
            entry["count"] += 1
            try:
                v = canonical_vendor_id(e.get("vendor_id"))
            except Exception:
                v = str(e.get("vendor_id") or "").lower()
            if v in _BRANDED_VENDORS:
                entry["branded"] = True
        if _votes:
            def _vote_rank(item: tuple[tuple[str, ...], dict]):
                fold, entry = item
                rep = entry["rep"]
                label = " ".join(rep)
                return (
                    -entry["count"],
                    0 if entry["branded"] else 1,
                    -len(rep),
                    label,
                )
            _winner_fold, _winner = sorted(
                _votes.items(), key=_vote_rank)[0]
            if len(_winner["rep"]) >= 2:
                kept = list(_winner["rep"])
    if len(kept) < 2 and sku_model:
        kept = sku_model[:5]
    if not kept:
        return None
    # Bare revision tokens ("V2") lose to real model words ("Gaming").
    if any(len(re.sub(r"[^A-Za-z]", "", k)) >= 4 for k in kept):
        filtered = [k for k in kept
                    if not re.fullmatch(r"(V|R|REV)\d*(\.\d+)?", k.upper())]
        if filtered:
            kept = filtered

    parts: list[str] = []
    if brand:
        parts.append(str(brand))
    # A kept token that itself looks like a chipset code ("H81M", "B760M")
    # means the title carried its own chipset. Prepending the attribute
    # chipset then produces contradictions ("ARKTEK H610 H81M EL VS" — an
    # H81 board with a title-bled H610). Trust the model; one boards name
    # never shows two chipset-looking codes.
    def _chipsetish(token: str) -> bool:
        norm = re.sub(r"[^A-Z0-9]", "", token.upper())
        return bool(
            re.fullmatch(r"[A-Z]{1,2}\d{2,4}[A-Z0-9]{0,3}", norm)
        )

    chipset_norm = re.sub(r"[^A-Z0-9]", "", chipset)
    if not any(chipset_norm in re.sub(r"[^A-Z0-9]", "", p.upper())
               for p in parts + kept) and not any(
                   _chipsetish(p) for p in kept):
        parts.append(chipset)
    parts.extend(kept)
    if wifi_tag and not any("WIFI" in p.upper() or p.upper() in ("AC", "AX")
                           for p in parts):
        parts.append(wifi_tag)
    name = re.sub(r"\s+", " ", " ".join(parts)).strip()
    return name or None


def _psu_canonical_name(group: list, attributes: dict) -> str | None:
    """'Corsair RM1000e 1000W 80 PLUS Gold White' from brand + series tokens
    + wattage + efficiency. Spec clauses (ATX version, fan size, PCIe 5.1)
    stay in attributes."""
    watts: Any = attributes.get("wattage_w")
    try:
        watts = int(watts) if watts is not None else None
    except (ValueError, TypeError):
        watts = None
    if not watts:
        return None
    brand = _group_brand(attributes, group)
    eff = attributes.get("efficiency")
    eff = str(eff).strip() if isinstance(eff, str) and eff.strip() else ""

    drop = {
        # "power" stays: "DARK POWER PRO 12", "SYSTEM POWER 10" need it
        # ("supply"/"supplies" still go).
        "psu", "supply", "supplies", "active", "pfc", "modular",
        "semi", "full", "non", "atx", "sfx", "sfx-l", "sfxl", "tfx",
        "fan", "fans", "silent", "silence", "noise", "low-noise", "hdb",
        "series", "edition", "version", "rev", "revision", "model",
        "cables", "cable", "sleeved", "white", "black", "plus", "80", "80+",
        "80plus",
        "gold", "silver", "bronze", "platinum", "titanium", "cybenetics",
        "fully", "certified", "eu", "uk", "cable-free", "zero",
        "in", "on", "at",
    }
    kept: list[str] = []
    seen: set[str] = set()
    clause = _first_clause(_longest_title(group))
    for tok in _clause_tokens(clause):
        up = tok.upper()
        low = tok.lower()
        if re.fullmatch(r"P?\d+\s*W", up):
            continue
        if re.fullmatch(r"\d+\s?(MM|CM)\b", up, re.I):
            continue
        if low in ("mm", "cm"):
            continue
        # Short numbers are series parts ("PRO 12", "POWER 10"); 3+ digit
        # runs are wattage/version noise.
        if _pure_number(tok, max_keep_digits=2):
            continue
        if _tok_drop(low, drop):
            continue
        if _is_brand_word(low, brand):
            continue
        key = re.sub(r"[^a-z0-9]", "", low)
        if not key or key in seen:
            continue
        seen.add(key)
        kept.append(_display_token(tok))
        if len(kept) >= 4:
            break

    if not kept:
        # Spec-only title ("550W 80 Plus Bronze"): the SKU is the series
        # ("ATLAS-550" -> "ATLAS 550").
        kept = [_display_token(t) for t in _sku_display_tokens(group)[:2]
                if not re.fullmatch(r"\d+", t)]
        if not kept:
            return None
    parts: list[str] = []
    if brand:
        parts.append(str(brand))
    parts.extend(kept)
    parts.append(f"{watts}W")
    if eff:
        parts.append(eff)
    color = _title_color(group, attributes)
    if color and color.lower() not in {p.lower() for p in parts}:
        parts.append(color)
    return re.sub(r"\s+", " ", " ".join(parts)).strip() or None


def _tb_str(cap_gb: int) -> str:
    """1024/2048/4096/8192 (binary) and round 1000s display as TB."""
    table = {512: "512GB", 1024: "1TB", 2048: "2TB", 4096: "4TB", 8192: "8TB"}
    if cap_gb in table:
        return table[cap_gb]
    if cap_gb >= 1000 and cap_gb % 1000 == 0:
        return f"{cap_gb // 1000}TB"
    return f"{cap_gb}GB"


def _storage_canonical_name(group: list, attributes: dict) -> str | None:
    """'XPG GAMMIX S70 Blade 1TB NVMe Gen4 M.2' from brand + trailing series
    clause + capacity + interface. Speeds/warranty/NAND trivia stay in
    attributes."""
    cap: Any = attributes.get("capacity_gb")
    try:
        cap = int(cap) if cap is not None else None
    except (ValueError, TypeError):
        cap = None
    if not cap:
        return None

    blob = " | ".join(
        f"{e.get('vendor_sku', '')} {e.get('title_raw', '')}" for e in group)
    brand = attributes.get("brand") or _storage_brand(blob)

    dtype = attributes.get("drive_type")
    dtype = str(dtype).upper() if isinstance(dtype, str) else ""
    iface = attributes.get("interface")
    iface = str(iface) if isinstance(iface, str) else ""
    gen = ""
    gm = re.search(r"Gen\s?([345])", attributes.get("pcie_gen") or iface or "")
    if gm:
        gen = f"Gen{gm.group(1)}"
    form = attributes.get("drive_form_factor")
    form = str(form).strip() if isinstance(form, str) else ""
    if re.fullmatch(r"M\.?\s*2(\s*2280)?", form, re.I):
        form = "M.2"

    drop = {
        "series", "ssd", "hdd", "sshd", "nvme", "sata", "sas", "pcie",
        "warranty", "warranties", "years", "year", "tlc", "qlc", "nand",
        "3d", "cache", "dram", "heatsink", "w", "with", "without",
        "oem", "bulk", "tray", "retail", "box",
    }
    iface_pat = re.compile(
        r"(SATA\d*|NVME|PCIE\d*|GEN\d|M\.?2|2280|2260|2242|2230)$", re.I)
    series: list[str] = []
    seen: set[str] = set()
    tail = _last_clause(_longest_title(group))
    for tok in _clause_tokens(tail):
        up = tok.upper()
        low = tok.lower()
        if re.fullmatch(r"\d+\s?(GB|TB|MB/S|G|MM)\b", up, re.I):
            continue
        if re.fullmatch(r"\d+(\.\d+)?", tok):
            continue
        if re.search(r"\d", tok) and "/" in tok:
            continue
        # Interface fragments inside the series clause ("SATA3 6GB/s")
        # describe the bus, not the product line.
        if iface_pat.search(re.sub(r"[^A-Za-z0-9]", "", up)):
            continue
        if re.search(r"[GM]B/S", up):
            continue
        if low in drop:
            continue
        if _is_brand_word(low, brand):
            continue
        key = re.sub(r"[^a-z0-9]", "", low)
        if not key or key in seen:
            continue
        seen.add(key)
        series.append(_display_token(tok))
        if len(series) >= 4:
            break

    parts: list[str] = []
    if brand:
        parts.append(str(brand))
    parts.extend(series)
    if not series and not brand:
        return None
    parts.append(_tb_str(cap))
    if "NVME" in iface.upper() or dtype == "SSD" and gen:
        parts.append("NVMe")
        if gen:
            parts.append(gen)
        if form:
            parts.append(form)
        elif dtype:
            parts.append(dtype.title())
    elif dtype == "SSD" and "SATA" in iface.upper():
        parts.append("SATA")
        parts.append("SSD")
        if form:
            parts.append(form)
    elif dtype in ("SSD", "HDD", "SSHD"):
        if form:
            parts.append(form)
        parts.append(dtype.title() if dtype != "SSHD" else "SSHD")
        if gen:
            parts.append(gen)
    elif form:
        parts.append(form)
    return re.sub(r"\s+", " ", " ".join(parts)).strip() or None


# Vendor-exclusive case prefixes in SKUs. Corsair's own part numbers all
# open CC-9011 ("CC-9011257-WW" = Corsair 6500X); without this, compat
# prose naming other makers ("...supports ASUS BTF motherboards") wins
# brand detection and the case is misbranded ("ASUS CC WW Black").
_CASE_SKU_BRANDS = (
    ("cc-901", "Corsair"), ("cs-hyte", "HYTE"),
)


def _case_canonical_name(group: list, attributes: dict) -> str | None:
    """'ASUS Prime AP201 Black' / 'Z10 Black' from brand + first-clause model
    + color. Fan arrays, dimensions, GPU clearance stay in attributes."""
    # SKU evidence first: it beats title prose (compat text naming other
    # makers must never win brand detection).
    brand: str | None = None
    for e in group:
        sku = re.sub(r"[^a-z0-9]+", "-", str(e.get("vendor_sku") or "").lower())
        for prefix, canon in _CASE_SKU_BRANDS:
            if sku.startswith(prefix):
                brand = canon
                break
        if brand:
            break
    if not brand:
        brand = _group_brand(attributes, group)
    # Bundle titles ("Sneaker-X + 850W + Liquid Cooler"): identity is the
    # segment before the first plus — color is read from the first two
    # segments, never from the bundle tail ("850W Gold" efficiency is not
    # paint; metals only count in the identity segment).
    longest = _longest_title(group)
    s_long = re.sub(r"\s+", " ", longest).strip()
    clauses_all = [p.strip(" ,;:|·")
                   for p in _CLAUSE_SPLIT_RE.split(HEBREW_RUN_RE.sub(" ", s_long))]
    clause = _first_clause(longest).split("+")[0]
    color = _title_color(group, attributes, text=clause)
    if not color and len(clauses_all) > 1:
        m2 = re.search(
            r"\b(black|white|red|blue|green|pink|purple|orange|beige|brown|gray|grey)\b",
            clauses_all[1], re.I)
        if m2:
            color = _display_token(m2.group(1))

    drop = {
        "tower", "towers", "case", "cases", "chassis", "computer", "pc",
        "gaming", "atx", "matx", "microatx", "micro-atx", "eatx", "e-atx",
        "itx", "mini-itx", "miniitx", "with", "without", "window", "windows",
        "glass", "tempered", "mesh", "mid", "full", "mini", "dual",
        "chamber", "series", "for", "support", "supports", "offer", "offers",
        "offered", "radiator", "radiators", "graphics", "card", "cards",
        "clean", "cable", "cables", "management", "options", "option",
        "color", "colors", "colour", "colours", "two", "up", "to", "and",
        "or", "the", "a", "max", "maximum", "height", "length", "size",
        "sizes", "fits", "fit", "compatible", "compatibility", "includes",
        "included", "including", "panel", "side", "front", "silent",
        "sound", "dampening", "foam", "fan", "fans", "nps", "in", "on",
        "at",
        # "Elite"/"Pro" stay: line names ("ARGUS E4 Elite"; dropping costs
        # more than keeping).
    }
    model: list[str] = []
    seen: set[str] = set()
    prev_kept = False
    for tok in _clause_tokens(clause):
        low = tok.lower()
        if _tok_drop(low, drop) or low in _COLOR_WORDS_NAME:
            prev_kept = False
            continue
        # Bare single digits are counts in case titles ("4 Built-in 120mm
        # fans"), never models — without this they fill the model slots
        # and block the SKU rescue below ("4 ARGB PWM" for ATLAS-M4).
        if re.fullmatch(r"\d", tok):
            prev_kept = False
            continue
        if low in ("mm", "cm", "inch", "inches"):
            prev_kept = False
            continue
        if _pure_number(tok, max_keep_digits=1):
            # A short number directly extending a kept model word is the
            # model ("Elite 301", "GT502"); standalone counts ("360 mm"
            # of radiator support) are specs.
            if not (prev_kept and re.fullmatch(r"\d{2,3}", tok)):
                prev_kept = False
                continue
        if re.fullmatch(r"\d+\s?(MM|CM)\b", tok, re.I):
            prev_kept = False
            continue
        # Pack counts are single digits ("5x"); multi-digit x-tails are
        # model numbers ("6500X", "4500X") and must survive.
        if re.fullmatch(r"[2-9]\s*x\b|\bx\s*[2-9]\b", low):
            prev_kept = False
            continue
        if _is_brand_word(low, brand):
            prev_kept = False
            continue
        key = re.sub(r"[^a-z0-9]", "", low)
        if not key or key in seen:
            prev_kept = False
            continue
        seen.add(key)
        model.append(_display_token(tok))
        prev_kept = True
        if len(model) >= 4:
            break

    if len(model) < 2 or (
        # Spec-word title model ("ARGB PWM" — no digit-bearing token)
        # with a model-like SKU ("ATLAS-M4"): the SKU names the line.
        not any(re.search(r"\d", m) for m in model)
        and any(re.search(r"\d", t)
                for t in _sku_display_tokens(group))):
        # Thin title model ("5x RGB Fans", "C8", "ARGB PWM"): the SKU
        # ("VCX200-RGB-ELITE", "C8-Aluminum-White"). Digit-bearing line
        # tokens lead ("VCX200 RGB Elite", not "RGB Elite VCX200"); colors
        # and NPS ride as themselves, not model words.
        # Hyphen-parts of kept compounds join `seen` first, so a dashed
        # SKU restating the title ("ATHENA-M6-LITE" over title token
        # "Athena-M6-Lite") adds nothing instead of doubling it.
        for m in list(model):
            for part in re.split(r"[-]", m.lower()):
                key = _compact_alnum(part)
                if len(key) >= 2:
                    seen.add(key)
        sku_toks = _sku_display_tokens(group)
        extra: list[str] = []

        def _sku_ok(t: str) -> bool:
            low = t.lower()
            if (low in drop or low in _COLOR_WORDS_NAME
                    or low in _TOKEN_COLORS):
                return False
            if _tok_drop(low, drop):
                return False
            if low in ("mm", "cm", "nps"):
                return False
            # 2-letter vendor prefixes ("CC" in CC-9011257) are not models.
            if re.fullmatch(r"[a-z]{2}", low):
                return False
            if _pure_number(t, max_keep_digits=1) and not (
                    model and re.fullmatch(r"\d{2,3}", t)):
                return False
            key = _compact_alnum(t)
            if not key or key in seen:
                return False
            # Affix dupes of the title model ("C8W" over title "C8") are
            # skipped, not doubled ("Antec C8 C8W White").
            if any(key.startswith(k) or k.startswith(key)
                   for k in seen if len(k) >= 2 and len(key) >= 2):
                return False
            return True

        # Single ordered pass: vendor SKUs are already line-leading
        # ("ATLAS-M4", "VCX200-RGB-ELITE"), so SKU order IS model order.
        # (An earlier two-pass version put digit-bearing tokens first and
        # scrambled "ATLAS M4" into "M4 ATLAS".)
        for t in sku_toks:
            if not _sku_ok(t):
                continue
            seen.add(_compact_alnum(t))
            extra.append(_display_token(t))
        # Line-leading SKU tokens ("VCX200") go first only when the title
        # left no digit-bearing model ("RGB"); otherwise ("C8") they would
        # scramble the title order ("ARGB C8").
        if any(re.search(r"\d", m) for m in model):
            model = (model + extra)[:4]
        else:
            model = (extra + model)[:4]
    if not model:
        return None

    parts: list[str] = []
    if brand:
        parts.append(str(brand))
    parts.extend(model)
    if color and color.lower() not in {p.lower() for p in parts}:
        parts.append(color)
    return re.sub(r"\s+", " ", " ".join(parts)).strip() or None


# Generic tails after "Liquid" in a spec phrase ("Liquid CPU Cooler") —
# when the token after "liquid" is one of these, it is spec prose and drops
# with the other spec words; anything else means the word heads the model
# ("Liquid Freezer III PRO" — dropping it renamed every Arctic AIO into the
# air "Freezer ..." line on the water-cooling list).
_LIQUID_GENERIC_TAILS = frozenset({
    "cpu", "processor", "processors", "cooler", "coolers", "cooling",
    "system", "water", "radiator", "for", "and", "with",
})
# Bare size numbers that are model identity in a cooler's identity clause
# ("Assassin King 120 SE", "PA120") — same set the size/air_size searches
# below accept, so they are never weights or speeds. Kept in the model so
# `_has_model_id` sees real identity and stops handing these titles to the
# vendor-SKU fallback (which read the bundled fan code "TL-C12C-S" as the
# model and shipped "Thermalright TL C12C" as a CPU cooler).
_COOLER_SIZE_TOKENS = frozenset({
    "92", "120", "140", "170", "200", "240", "280", "360", "420",
})


def _cooler_canonical_name(
    group: list, attributes: dict, category: str
) -> str | None:
    """Air: 'AG400 BK ARGB [95W]'. AIO: 'H100i ELITE CAPELLIX XT 240mm
    [ARGB] [LCD]'. Model = first-clause tokens minus spec words; the
    radiator size (AIO) or TDP (air) tells same-model twins apart."""
    blob = _longest_title(group)
    brand = (_cooler_fan_brand(attributes, group, blob)
             or _cooler_sku_brand(group))

    tdp = ""
    lighting = ""
    if category == "cooler_air":
        m = re.search(r"(\d{2,3})\s?W\s*TDP|TDP[^\d]{0,10}(\d{2,3})\s?W", blob, re.I)
        if m:
            tdp = f"{m.group(1) or m.group(2)}W"
    li = attributes.get("lighting")
    if isinstance(li, str) and li.upper() in ("ARGB", "RGB"):
        lighting = li.upper()
    elif re.search(r"\bARGB\b", blob, re.I):
        lighting = "ARGB"
    elif re.search(r"\bRGB\b", blob, re.I):
        lighting = "RGB"

    size = ""
    if category == "aio":
        rad: Any = attributes.get("radiator_size_mm") or attributes.get(
            "fan_size_mm")
        try:
            rad = int(rad) if rad is not None else None
        except (ValueError, TypeError):
            rad = None
        if rad not in (120, 140, 240, 280, 360, 420):
            m = re.search(r"\b(120|140|240|280|360|420)\s?MM\b", blob, re.I)
            rad = int(m.group(1)) if m else None
        if rad:
            size = f"{rad}mm"

    # Air fan size ("Bloody Tiger 92mm") when no TDP was parsed: same-model
    # twins are told apart by something, and the size is the next best fact.
    air_size = ""
    if category == "cooler_air" and not tdp:
        m = re.search(r"\b(92|120|140|170|200)\s?MM\b", blob, re.I)
        if m:
            air_size = f"{m.group(1)}mm"

    drop = {
        "liquid", "water", "cooler", "coolers", "cooling", "cpu", "processor",
        "processors", "thermal", "radiator", "radiators", "heatsink",
        "heatsinks", "tower", "towers", "twin", "dual", "with", "without",
        "for", "and", "all-in-one", "aio", "system", "series", "socket",
        "sockets", "fan", "fans", "recommend", "recommended", "in", "on",
        "at", "weight", "weights", "lxwxh", "dimensions", "dimension",
        "amd", "intel", "nvidia", "display", "displays", "screen", "screens",
        "lcd", "oled", "color", "colors", "colour", "colours", "icue",
        "link",
    }
    model: list[str] = []
    seen: set[str] = set()
    clause = _first_clause(blob)
    clause_toks = _clause_tokens(clause)
    # Divider-delimited run index per clause token: "|" / "," / "/" start a
    # new fact ("Noctua NH-D15 | 140" — the 140 is Hebrew spec prose, not
    # part of the model), while spaces keep a run ("King 120" is identity).
    # Only used to gate bare size numbers in the loop below; splitting on
    # characters that are never token chars keeps this aligned with
    # _clause_tokens' findall (the popped MPN tail only ever shortens the
    # end of the list).
    _seg_of: list[int] = []
    for _si, _part in enumerate(re.split(r"[|/,;·—–]", clause)):
        _seg_of.extend(
            [_si] * len(re.findall(r"[A-Za-z0-9][A-Za-z0-9+.-]*", _part)))
    for _i, tok in enumerate(clause_toks):
        up = tok.upper()
        low = tok.lower()
        if _tok_drop(low, drop):
            # Model-name "Liquid": keep when it is not spec prose (see
            # _LIQUID_GENERIC_TAILS) — exact token or hyphen compound. The
            # next token must be lowercased BEFORE the key strip: `[^a-z0-9]`
            # swallows capitals, so "Cooler" used to strip to "ooler", miss
            # the tails set, and keep spec-phrase "Liquid Cooler" as model.
            _parts = low.split("-") if "-" in low else [low]
            _tail_key = re.sub(
                r"[^a-z0-9]+", "",
                (clause_toks[_i + 1] if _i + 1 < len(clause_toks) else ""
                 ).lower())
            if (
                "liquid" in _parts
                and not any(p in drop for p in _parts if p != "liquid")
                and _tail_key
                and _tail_key not in _LIQUID_GENERIC_TAILS
            ):
                pass
            else:
                continue
        if low in ("mm", "cm"):
            continue
        # Ranges and decimals with units ("600-2200RPM", "103.7x86.6x126mm").
        if re.fullmatch(r"[\d.x-]+\s?(MM|CM|G|GR|KG|RPM|DBA?|CFM|W)\b", up, re.I):
            continue
        if re.fullmatch(r"\d+(\.\d+)?x\d+(\.\d+)?(x\d+(\.\d+)?)?(MM)?", up, re.I):
            continue
        # Short numbers are model parts ("DARK ROCK 4"); long runs are
        # weights/speeds ("3100", "2200"). On air coolers a bare size is
        # model identity and stays ("Assassin King 120") — see
        # _COOLER_SIZE_TOKENS — but only inside the same uninterrupted run
        # as the word before it ("NH-D15 | 140" is spec prose), and never
        # for AIOs: there the bare radiator number only ever duplicates the
        # "360mm" size appended below ("Antec Ultra 360 360mm"), which
        # pushed built names over the length gate and handed them back to
        # the raw-title fallback.
        if _pure_number(tok, max_keep_digits=1) and not (
            category == "cooler_air"
            and low in _COOLER_SIZE_TOKENS
            and _i > 0
            and _seg_of[_i] == _seg_of[_i - 1]
        ):
            continue
        if re.fullmatch(r"(AM[45]|LGA\s?\d+|PWM|ARGB|RGB|LED|TDP)", up):
            continue
        if _is_brand_word(low, brand):
            continue
        key = re.sub(r"[^a-z0-9]", "", low)
        if not key or key in seen:
            continue
        seen.add(key)
        model.append(_display_token(tok))
        # Cap 5, not 4: cooler lines carry edition tails that matter
        # ("WATERFORCE X II" + "ICE" are different products). The length
        # gate still rejects runaway models against the scrubbed title.
        if len(model) >= 5:
            break

    # Split compact vendor codes once for both SKU paths below
    # ("OMNI240ARGB" -> OMNI/240/ARGB). Long-number neighbors mark
    # vendor-internal codes: "CW" in "CW-9061018-WW" is Corsair's prefix,
    # not a model — while "SE" in "Alpha2-SE-A24-WHITE" (surrounded by
    # model words) is the edition.
    raw_toks: list[str] = []
    for t in _sku_display_tokens(group):
        raw_toks.extend(_split_compact_sku(t))
    long_idx = {i for i, t in enumerate(raw_toks)
                if re.fullmatch(r"\d{4,}", t)}
    neighbor_of_long = {i - 1 for i in long_idx} | {i + 1 for i in long_idx}

    if not model or not _has_model_id(model):
        # Spec-prose titles ("360mm ARGB Liquid Cooler With Real-time
        # Digital Display") yield word-only models: the SKU carries the
        # real model ("CHIONE-E4-360"). Short numbers are model parts here
        # ("SE-914-XT": 914 tells the 914/207/214 apart); long runs are
        # internal codes, and the size itself ("360" next to "360mm") is
        # redundant.
        rad_num = ""
        msz = re.fullmatch(r"(\d+)mm", size)
        if msz:
            rad_num = msz.group(1)

        def _sku_num_ok(t: str) -> bool:
            # Long runs are internal codes ("000052"); the size itself
            # ("360" next to "360mm") is redundant; short numbers are
            # model parts ("SE-914-XT").
            if not _pure_number(t):
                return True
            if rad_num and t == rad_num:
                return False
            return bool(re.fullmatch(r"\d{2,3}", t))

        sku_toks = [t for i, t in enumerate(raw_toks)
                    if _sku_num_ok(t)
                    and i not in neighbor_of_long
                    and len(t) > 1
                    and t.lower() not in drop
                    and t.lower() not in _COLOR_WORDS_NAME
                    and t.lower() not in _TOKEN_COLORS
                    and t.upper() not in ("ARGB", "RGB", "LED", "PWM")]
        sku_model = [_display_token(t) for t in sku_toks[:3]]
        # A digit-bearing or multi-token SKU model beats spec prose
        # ("CHIONE E4" over "Real-Time Digital Display"); a lone
        # abbreviation ("CW") never does.
        if sku_model and (any(re.search(r"\d", m) for m in sku_model)
                          or len(sku_model) >= 2):
            model = sku_model
    elif model:
        # Title model accepted, but the SKU may carry an edition marker
        # the title omits ("SE" in Alpha2-SE-A24-WHITE vs the plain A24,
        # whose titles are otherwise identical). Only known edition words
        # merge — vendor-code fragments ("GHS"/"SB"/"TW" in TMS's glued
        # "GHS2LCDS36CB", "MAP"/"T6PS" in "MAP-T6PS-218PK-R1") must never
        # sneak in, which an open-ended merge did (HydroShift/AG400 names
        # regressed). Appended after the title model, capped with it.
        for t in raw_toks:
            if len(model) >= 5:
                break
            if t.upper() not in _EDITION_WORDS:
                continue
            key = _compact_alnum(t)
            if not key or key in seen:
                continue
            seen.add(key)
            model.append(_display_token(t))
    if not model:
        return None

    # A bare brand ("AMD Ryzen") is not a name — let the scrubbed title
    # speak instead (it carries the edition/dims). Same for a model made
    # only of CPU-line echo ("Ryzen Threadripper" for a generic TR4 unit).
    # A single digit-bearing token ("NH-U9S") is a complete model, though.
    if (len(model) < 2 and not size and not tdp and not air_size
            and not lighting and not any(re.search(r"\d", m) for m in model)):
        return None
    if not brand and model and all(
            m.lower() in _CPU_LINE_WORDS for m in model):
        return None

    parts: list[str] = []
    if brand and brand.lower() not in {p.lower() for p in model}:
        parts.append(str(brand))
    parts.extend(model)
    if size:
        parts.append(size)
    if category == "cooler_air":
        if tdp:
            parts.append(tdp)
        elif air_size:
            parts.append(air_size)
    if lighting and _compact_alnum(lighting) not in {
            _compact_alnum(p) for p in parts}:
        parts.append(lighting)
    if category == "aio" and re.search(r"\b(LCD|OLED|DISPLAY|SCREEN)\b", blob, re.I):
        if "LCD" not in {p.upper() for p in parts}:
            parts.append("LCD")
    color = _title_color(group, attributes)
    # A model token may already carry the color as an abbreviation
    # ("AG400 BK ARGB" is already black — don't append "Black").
    if color and color.lower() not in {p.lower() for p in parts}:
        if not any(_TOKEN_COLORS.get(re.sub(r"[^a-z]", "", p.lower())) == color
                   for p in parts):
            parts.append(color)
    return re.sub(r"\s+", " ", " ".join(parts)).strip() or None


# Vendor-exclusive prefixes in SKUs ("ZM-AF120R" is always Zalman; "NF-"
# always Noctua; Noctua's AIO line is "NL-LC1"). Tight: bare model numbers
# never qualify. The cooler map rescues brand-less AIO titles whose maker
# lives only in the SKU ("420mm Quiet All-in-One Water Cooler" is a
# Noctua NL-LC1).
_FAN_SKU_BRANDS = (
    ("zm-", "Zalman"), ("nf-", "Noctua"),
)

_COOLER_SKU_BRANDS = (
    ("nl-lc", "Noctua"),
)


def _cooler_sku_brand(group: list) -> str | None:
    for e in group:
        sku = re.sub(r"[^a-z0-9]+", "-", str(e.get("vendor_sku") or "").lower())
        for prefix, canon in _COOLER_SKU_BRANDS:
            if sku.startswith(prefix):
                return canon
    return None


def _fan_sku_brand(group: list) -> str | None:
    for e in group:
        sku = re.sub(r"[^a-z0-9]+", "-", str(e.get("vendor_sku") or "").lower())
        for prefix, canon in _FAN_SKU_BRANDS:
            if sku.startswith(prefix):
                return canon
    return None


def _fan_canonical_name(group: list, attributes: dict) -> str | None:
    """'Antec 120mm ARGB x3' / 'NF-F12 IndustrialPPC-2000 120mm PWM' from
    brand + model + size + PWM + lighting + pack count."""
    blob = _longest_title(group)
    brand = (_group_brand(attributes, group) or _fan_sku_brand(group))
    if brand in _CHIP_BRANDS and not _STOCK_COOLER_RE.search(blob):
        brand = None


    size = ""
    fsz: Any = attributes.get("fan_size_mm")
    try:
        fsz = int(fsz) if fsz is not None else None
    except (ValueError, TypeError):
        fsz = None
    blob = _longest_title(group)
    if fsz not in (40, 60, 80, 92, 120, 140, 170, 200):
        m = re.search(r"\b(40|60|80|92|120|140|170|200)\s?MM\b", blob, re.I)
        fsz = int(m.group(1)) if m else None
    if fsz:
        size = f"{fsz}mm"

    pwm = attributes.get("pwm") == "Yes" or bool(
        re.search(r"\bPWM\b", blob, re.I))
    li = attributes.get("lighting")
    lighting = ""
    if isinstance(li, str) and li.upper() in ("ARGB", "RGB"):
        lighting = li.upper()
    elif re.search(r"\bARGB\b", blob, re.I):
        lighting = "ARGB"
    elif re.search(r"\bRGB\b", blob, re.I):
        lighting = "RGB"

    pack = ""
    # Hebrew pack counts ("3 מאווררים" = 3 fans) for Ivory/TMS kit titles.
    # No inner word boundary on the x-count: glued "3xFans" is the common
    # vendor spelling ("\bx\b" between x and F never matches).
    m = re.search(r"\b([2-9])\s*x|\bx\s*([2-9])\b|\b([2-9])\s*in\s*1\b|\b([2-9])\s*(?:fan\s*)?pack\b",
                  blob, re.I)
    if not m:
        m = re.search(r"([2-9])\s*מאוורר", blob)
    if m:
        pack = f"x{next(g for g in m.groups() if g)}"
    if not pack:
        # Word packs in kit/pack context ("Triple Starter Kit", "Dual Fan
        # Kit"). Bare "dual" alone is excluded — it usually means dual-loop
        # lighting ("Dual Light Loop"), not two fans — and digit counts
        # above already won where present. "Single" maps to nothing
        # (singles are the unmarked default).
        wm = re.search(
            r"\b(dual|triple|trio|quad)\s+(?:fans?\s+)?(?:kit|pack)\b",
            blob, re.I)
        if wm:
            pack = {"dual": "x2", "triple": "x3", "trio": "x3", "quad": "x4"}[
                wm.group(1).lower()]
    drop = {
        "fan", "fans", "case", "computer", "pc", "pwm", "argb", "rgb", "led",
        "kit", "kits", "pack", "packs", "bulk", "oem", "triple", "quad",
        "with", "without", "for", "and", "performance", "series",
        "edition", "sold", "as", "connected", "each", "other", "requires",
        "controller", "controllers", "remote",
        "control", "in", "on", "at", "amd", "intel", "nvidia",
        "color", "colors", "colour", "colours", "icue", "link",
        # Bearing types are specs ("FDB", "Hydro Bearing"), never model
        # words — the size + lighting already tell fans apart.
        "fdb", "hdb", "rifle", "hydro", "sleeve", "ball", "fluid",
        "dynamic", "magnetic", "levitation", "bearing", "bearings",
        # "single"/"dual" stay: they tell kit twins apart ("Single
        # Expansion" vs "Dual Starter Kit") once xN packs are normalized.
        # "starter"/"expansion"/"trio" stay for the same reason ("Trio" is
        # also Cougar's line name).
    }
    model: list[str] = []
    seen: set[str] = set()

    def _take(clause: str) -> None:
        for tok in _clause_tokens(clause):
            if len(model) >= 3:
                return
            up = tok.upper()
            low = tok.lower()
            if _tok_drop(low, drop) or low in _COLOR_WORDS_NAME:
                continue
            if low in ("mm", "cm"):
                continue
            if re.fullmatch(r"\d+\s?(MM|CM|RPM|DBA?|CFM)\b", up, re.I):
                continue
            # Bare telemetry units ("...1500 RPM 120MM...") are specs, not
            # model words.
            if re.fullmatch(r"(RPM|DBA?|CFM)", up):
                continue
            if re.fullmatch(r"\d+(\.\d+)?", tok):
                continue
            # Single-digit pack counts only ("3x"); model tails ("6500X").
            if re.fullmatch(r"[2-9]\s*x\b|\bx\s*[2-9]\b", low):
                continue
            if _is_brand_word(low, brand):
                continue
            key = re.sub(r"[^a-z0-9]", "", low)
            if not key or key in seen:
                continue
            seen.add(key)
            model.append(_display_token(tok))

    _take(_first_clause(blob))
    if not model:
        # Model lives in a later clause ("120mm PWM Case Fan - F12 RACING
        # ARGB"): scan two more before falling back to the SKU.
        s = re.sub(r"\s+", " ", blob).strip()
        clauses = [p.strip(" ,;:|·")
                   for p in _CLAUSE_SPLIT_RE.split(HEBREW_RUN_RE.sub(" ", s))]
        for clause in clauses[1:3]:
            _take(clause)
            if model:
                break
    if not model:
        # De-dashed SKU ("AEOLUS-P2-1201" -> "AEOLUS P2 1201"): dedupes the
        # otherwise identical "120mm PWM ARGB" generics. Vendor prefixes
        # ("ZM"), single letters ("W" white-abbrev, "R") and colors ride
        # as brand/color, not model words. Compact codes split first
        # ("F12RARGB" -> F12/R/ARGB) the same way.
        brand_prefixes = {p.rstrip("-") for p, _ in _FAN_SKU_BRANDS}
        raw_toks: list[str] = []
        for t in _sku_display_tokens(group):
            raw_toks.extend(_split_compact_sku(t))
        sku_model = [t for t in raw_toks
                     if len(t) > 1
                     and t.lower() not in drop
                     and t.lower() not in _COLOR_WORDS_NAME
                     and t.lower() not in brand_prefixes
                     and not re.fullmatch(r"\d+\s?(MM|CM|RPM|DBA?|CFM)",
                                          t, re.I)]
        model = [_display_token(t) for t in sku_model[:3]]
        if not model:
            return None

    parts: list[str] = []
    if brand:
        parts.append(str(brand))
    parts.extend(model)
    if size:
        parts.append(size)
    if pwm:
        parts.append("PWM")
    if lighting and _compact_alnum(lighting) not in {
            _compact_alnum(p) for p in parts}:
        parts.append(lighting)
    # A screen tells screen twins apart ("UNI SL Wireless LCD" vs the
    # plain "UNI SL Wireless") the same way lighting does.
    if re.search(r"\b(LCD|OLED)\b", blob, re.I):
        if "LCD" not in {p.upper() for p in parts}:
            parts.append("LCD")
    if pack:
        parts.append(pack)
    # Color variants share everything else ("DF120 BLACK" vs "DF120 WHITE").
    color = _title_color(group, attributes)
    if color and color.lower() not in {p.lower() for p in parts}:
        if not any(_TOKEN_COLORS.get(re.sub(r"[^a-z]", "", p.lower())) == color
                   for p in parts):
            parts.append(color)
    if len(parts) <= (1 if brand else 0) and not size:
        return None
    return re.sub(r"\s+", " ", " ".join(parts)).strip() or None


# Memory brand combos for canonical names, first-match-wins on the
# lowercased title (multi-word lines before their parents).
MEMORY_NAME_BRANDS = [
    ("hyperx fury", "HyperX Fury"),
    ("kingston fury", "Kingston Fury"),
    ("kingston beast", "Kingston Beast"),
    ("g.skill", "G.Skill"),
    ("gskill", "G.Skill"),
    ("ripjaws", "G.Skill"),
    ("trident", "G.Skill"),
    ("flare", "G.Skill"),
    ("corsair vengeance", "Corsair Vengeance"),
    ("corsair", "Corsair"),
    ("vengeance", "Corsair"),
    ("kingston", "Kingston"),
    ("hyperx", "HyperX"),
    ("fury", "Kingston Fury"),
    ("beast", "Kingston"),
    ("teamgroup", "TeamGroup"),
    ("t-force", "TeamGroup"),
    ("tforce", "TeamGroup"),
    ("delta", "TeamGroup"),
    ("silicon power", "Silicon Power"),
    ("siliconpower", "Silicon Power"),
    ("adata", "ADATA"),
    ("a data", "ADATA"),
    # ADATA OEM SODIMM prefixes (brand-less titles, maker only in SKU).
    ("ad5s", "ADATA"),
    ("ad4s", "ADATA"),
    ("xpg", "ADATA"),
    ("samsung", "Samsung"),
    ("crucial", "Crucial"),
    ("ballistix", "Crucial"),
    ("sk hynix", "SK Hynix"),
    ("hynix", "SK Hynix"),
    ("patriot", "Patriot"),
    ("viper", "Patriot"),
    ("pny", "PNY"),
    ("oscoo", "OSCOO"),
    ("lexar", "Lexar"),
    ("geil", "GeIL"),
    ("v-color", "V-Color"),
    ("klevv", "Klevv"),
    ("apacer", "Apacer"),
    ("transcend", "Transcend"),
    ("timetec", "Timetec"),
    ("thermaltake", "Thermaltake"),
    ("gloway", "Gloway"),
    # OEM/server lines: brand-less titles whose maker hides in the vendor
    # SKU (Crucial "CT8G4...", Kingston ValueRAM "KVR...", Lexar "LD4AS...").
    # The short SKU prefixes never match whole title words (the title pass
    # needs a trailing boundary); the four below match in titles too and
    # are unambiguous maker signals there as well.
    ("ct", "Crucial"),
    ("kvr", "Kingston"),
    ("ld4", "Lexar"),
    ("ld5", "Lexar"),
    ("thinkpad", "Lenovo"),
    ("lenovo", "Lenovo"),
    ("jetram", "Transcend"),
    ("ktl", "Kingston"),
]


_GATE_STRIP_RE = re.compile(
    r"\b(black|white|silver|gray|grey|red|blue|green|pink|purple|orange|"
    r"beige|brown|gold|argb|rgb|led|lcd|oled|wifi\d?e?|liquid|"
    r"water|cooler|cooling|fan|fans|cpu|aio|system|blade|blades|design|"
    r"icue|link|fdb|hdb|rifle|hydro|sleeve|ball|fluid|dynamic|magnetic|"
    r"levitation|bearings?)\b"
    # Units glued to digits ("1600RPM", "120mm", "1500W") need no leading
    # boundary — \brpm\b never matches inside "1600RPM".
    r"|\b\d+\s?(mm|cm|rpm|dba?|cfm|w|gb|tb|mhz|ghz|pwm)\b"
    r"|\b(rpm|pwm|dba?|cfm)\b",
    re.I,
)


_ROMAN_MODEL_RE = re.compile(r"^(II|III|IV|VI|VII|VIII|IX|X|XI|XII)$", re.I)


def _has_model_id(model: list[str]) -> bool:
    """True when a model token list carries real identity: a digit-bearing
    token ("NH-U9S", "AG400") or a roman-numeral revision ("Freezer III"
    vs "Freezer III Pro" — without this, word-only models always lose to
    the SKU fallback and "ACFRE00150A" becomes "Acfre A")."""
    return any(
        re.search(r"\d", m) or _ROMAN_MODEL_RE.fullmatch(m)
        for m in model)


def _gate_toks(name: str) -> set[str]:
    """Identity tokens of a name minus paint/lighting/size/category trivia
    ("360mm Black Liquid AIO, LCD" carries no identity at all). Single
    letters ("A" from a split "A-RGB") and bare numbers ("3", "12" from
    Hebrew pack/size prose) are scrub artifacts, never identity."""
    s = _GATE_STRIP_RE.sub(" ", str(name or ""))
    toks = re.sub(r"[^a-z0-9]+", " ", s.lower()).split()
    return {t for t in toks if len(t) > 1 and not t.isdigit()}


def _shorter_than_fallback(built: str | None, group: list) -> str | None:
    """Length gate for the speculative builders below: a structured name is
    only an improvement when it is actually shorter than the scrubbed-title
    fallback (ties go to the structured form — deterministic casing beats
    vendor shout-case). A built name that is a strict informational
    SUPERSET of the fallback (same identity + color/lighting/size the
    scrubber ate, e.g. "CHIONE E4-420 Black" vs "CHIONE E4 420") also wins
    within a small premium — otherwise color twins collapse onto one
    colorless name. Returns the winner or None."""
    if not built:
        return None
    built = re.sub(r"\s+", " ", built).strip()
    if not built:
        return None
    fallback = best_name(group)
    if len(built) <= len(fallback):
        return built
    if (_gate_toks(fallback) <= _gate_toks(built)
            and len(built) <= len(fallback) + 25):
        return built
    return None


def build_description(group: list) -> str | None:
    """Vendor spec prose for the product page: the most spec-dense raw title
    in the group (Plonter's dash-dump titles carry the full clause list),
    whitespace-collapsed and capped. The short canonical name carries
    identity; this preserves everything the scrub drops. Returns None when
    there is nothing worth keeping."""
    # A vendor's decorated twin (clearance prefix, whole-PC suffix) never
    # writes the prose while a plain listing can (audit 2026-11-10 P).
    plain = [e for e in group if offer_decoration(e) is None]
    titles = [(e.get("vendor_id"),
               CLEARANCE_TITLE_RE.sub("", str(e.get("title_raw") or "")))
              for e in plain or group]
    titles = [(v, t) for v, t in titles if t.strip()]
    if not titles:
        return None
    plonter = [t for v, t in titles
               if canonical_vendor_id(v) == "plonter"]
    src = max(plonter or [t for _, t in titles], key=len)
    s = html.unescape(src).split('",')[0]
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) > 500:
        cut = s[:500].rsplit(" ", 1)[0]
        s = (cut or s[:500]).rstrip(" ,;:-") + "…"
    return s or None


_CPU_FAMILY_RE = re.compile(
    r"\b(?:Ryzen\s+Threadripper(?:\s+PRO)?|Threadripper(?:\s+PRO)?"
    r"|Ryzen\s+AI\s+[3579]|Ryzen\s+[3579]|Core\s+Ultra\s+[3579]"
    r"|Core\s+i[3579]|EPYC|Xeon(?:\s+(?:Platinum|Gold|Silver|Bronze|W))?"
    r"|Athlon(?:\s+(?:Gold|Silver|PRO))?|Pentium(?:\s+Gold)?|Celeron)\b",
    re.I,
)
_CPU_JUNK_RE = re.compile(
    r"\b(?:(?:gaming\s+)?processors?|series|tray|boxed?|retail|cpu"
    r"|desktop|graphics|radeon)\b",
    re.I,
)
_TITLE_MARKS_RE = re.compile("[™®©]")
_ADJACENT_DUP_RE = re.compile(r"\b([A-Za-z][A-Za-z0-9.+-]+)(\s+\1\b)+", re.I)
_BRAND_FIXES = (
    (re.compile(r"\bWD Western Digital\b", re.I), "Western Digital"),
    (re.compile(r"\bCooler ?Master Cooler ?master\b", re.I), "Cooler Master"),
    (re.compile(r"\bCoolerMaster\b"), "Cooler Master"),
)


def clean_title_part(text: str) -> str:
    """Final pass shared by every canonical name: drop ™/®/©, collapse
    immediately repeated words ("Silver Silver", "Ippon Ippon") and unify
    brand spellings."""
    out = _TITLE_MARKS_RE.sub("", text)
    out = _ADJACENT_DUP_RE.sub(r"\1", out)
    for rx, repl in _BRAND_FIXES:
        out = rx.sub(repl, out)
    return re.sub(r"\s+", " ", out).strip()


def _cpu_model_text(brand: str, model: str) -> str:
    """'Ryzen 5 8400F' from the vendor model row, however messy:
    '8400F AMD Ryzen™ 5 Processor', 'AMD Ryzen 5 7600 Gaming Processor',
    'Intel™ Core™ Ultra Processor 7 265K'. Family phrase first (once),
    then the model code tokens in their original order."""
    text = _TITLE_MARKS_RE.sub(" ", model)
    text = re.sub(rf"\b{re.escape(brand)}\b", " ", text, flags=re.I)
    text = _CPU_JUNK_RE.sub(" ", text)
    text = re.sub(r"\s+", " ", text).strip()
    fams = [re.sub(r"\s+", " ", m.group(0)) for m in _CPU_FAMILY_RE.finditer(text)]
    rest = re.sub(r"\s+", " ", _CPU_FAMILY_RE.sub(" ", text)).strip()
    seen: set[str] = set()
    toks = []
    for tok in rest.split():
        if tok.lower() not in seen:
            seen.add(tok.lower())
            toks.append(tok)
    head = fams[0] if fams else ""
    if head:
        head = " ".join(w if w.isupper() else w.capitalize() for w in head.split())
        head = re.sub(r"\bPro\b", "PRO", head)
        head = re.sub(r"\bAi\b", "AI", head)
        head = re.sub(r"\bI([3579])\b", r"i\1", head)
    return " ".join([p for p in [head, " ".join(toks)] if p]).strip()


def name_from_attributes(
    category: str, attributes: dict, group: list | None = None
) -> str | None:
    """Canonical display name (see _name_from_attributes_raw), passed
    through clean_title_part."""
    name = _name_from_attributes_raw(category, attributes, group)
    return clean_title_part(name) if name else name


def _name_from_attributes_raw(
    category: str, attributes: dict, group: list | None = None
) -> str | None:
    """
    Canonical display names built from structured data, not scrubbed titles:
    - cpu: "<brand> <model>" (+ "series N" only when the model doesn't
      already carry the family; "Tray" suffix for tray packaging).
    - memory: "<brand> [model] <type> <cap>GB <speed><unit> [CLnn]".
    - gpu: "<brand> <family> <chip> <vram>GB [edition]".
    - motherboard: "<brand> <chipset> <model...> [WIFI tag]".
    - psu: "<brand> <series...> <watts>W <efficiency> [color]".
    - storage: "<brand> <series...> <cap> <type/interface>".
    - case: "<brand> <model...> [color]".
    - cooler_air/aio: "<brand> <model...> [size|tdp] [lighting] [LCD] [color]".
    - case_fan: "<brand> <model...> <size>mm [PWM] [lighting] [xN]".
    Returns None to fall back to best_name() when the parts aren't there.
    """
    group = group or []
    if category == "cpu":
        brand = attributes.get("brand")
        model = attributes.get("model")
        if not brand or not model:
            return None
        # A vendor "דגם" row may repeat the brand inside the model
        # ("AMD Ryzen™ 5 Processor"): strip the doubled leading token
        # instead of printing "AMD AMD Ryzen™ 5 Processor".
        model_text = _cpu_model_text(str(brand), str(model))
        if not model_text:
            return None
        name = f"{brand} {model_text}".strip()
        # Tray CPUs are separate products from boxed ones (different
        # items, prices, warranties) — the suffix says which one a list
        # row is. Unknown packaging stays unmarked.
        packaging = str(attributes.get("packaging") or "").strip().lower()
        if packaging == "tray":
            name += " Tray"
        elif packaging in ("box", "boxed", "retail"):
            name += " Box"
        return name
    if category == "memory":
        return _memory_canonical_name(group, attributes)
    if category == "gpu":
        return _gpu_canonical_name(group, attributes)
    if category == "motherboard":
        return _shorter_than_fallback(
            _motherboard_canonical_name(group, attributes), group)
    if category == "psu":
        return _shorter_than_fallback(
            _psu_canonical_name(group, attributes), group)
    if category == "storage":
        return _shorter_than_fallback(
            _storage_canonical_name(group, attributes), group)
    if category == "case":
        return _shorter_than_fallback(
            _case_canonical_name(group, attributes), group)
    if category in ("cooler_air", "aio"):
        return _shorter_than_fallback(
            _cooler_canonical_name(group, attributes, category), group)
    if category == "case_fan":
        return _shorter_than_fallback(
            _fan_canonical_name(group, attributes), group)
    return None


def best_name(enriched_listings: list[dict]) -> str:
    """Choose a display name, preferring branded, model-bearing, sane-length titles."""
    if not enriched_listings:
        return "unknown"
    vendor_preference = {"tms": 0, "1pc": 1, "ivory": 2, "plonter": 3}

    def sort_key(e: dict):
        vendor_rank = vendor_preference.get(canonical_vendor_id(e.get("vendor_id")), 9)
        text = e.get("match_text", "") or ""
        has_brand_penalty = 0 if e.get("brand") else 1
        too_long_penalty = 1 if len(text) > 110 else 0
        has_model_bonus = 0 if re.search(r"\d{3,}", text) else 1
        return (has_brand_penalty, too_long_penalty, has_model_bonus, vendor_rank, -len(text))

    chosen = sorted(enriched_listings, key=sort_key)[0]
    title_value = chosen.get("title_raw")
    if isinstance(title_value, str) and title_value.strip():
        raw_title = title_value.strip()
        # Plonter's board and server feeds often put the identity first and
        # then append every port, slot, and compatibility sentence with
        # " - ". If no structured builder won, keep that identity clause
        # instead of truncating a feature dump at an arbitrary word.
        clauses = re.split(r"\s+-\s+", raw_title)
        if len(raw_title) > 120 and len(clauses) >= 3 and len(clauses[0]) >= 16:
            raw_title = clauses[0]
        return display_title(raw_title)
    match_text_value = chosen.get("match_text")
    if isinstance(match_text_value, str) and match_text_value.strip():
        return display_title(match_text_value)
    listing_key_value = chosen.get("listing_key")
    if isinstance(listing_key_value, str) and listing_key_value.strip():
        return display_title(listing_key_value)
    return "unknown"


def is_conditional_offer(offer: dict) -> bool:
    """The offer's only price needs a whole-PC purchase (vendor flag, owner Q1).

    A `new_pc_deal` offer is not conditional: its `price_ils` is the regular
    price and the deal amount sits apart in `price_promo_ils`.
    """
    return bool(offer.get("bundle_only"))


def choose_best_offer(offers: list[dict]) -> dict | None:
    priced = [o for o in offers if isinstance(o.get("price_ils"), (int, float))
              and not o.get("alias_of")]
    if not priced:
        return None
    # A conditional price never outranks a plain one; it wins only when the
    # product has nothing else (and then ships with its flag).
    plain = [o for o in priced if not is_conditional_offer(o)]
    if plain:
        priced = plain

    known_in_stock = [o for o in priced if o.get("in_stock") is True]
    unknown_stock = [o for o in priced if o.get("in_stock") is None]

    if known_in_stock:
        pool = known_in_stock
    elif unknown_stock:
        pool = unknown_stock
    else:
        pool = priced

    return min(
        pool,
        key=lambda o: (
            o["price_ils"],
            o.get("stale", False),
            o.get("vendor_id", ""),
        ),
    )


def merge_offer_attributes(enriched_listings: list[dict]) -> tuple[dict, dict]:
    """
    Union of attributes across all offers of one product.

    If offers disagree on a field, keep the majority value and record the
    disagreement in `conflicts` — an attribute conflict is also a signal
    that the merge itself may be wrong.
    """
    tallies: dict[str, dict[str, list]] = {}

    for e in enriched_listings:
        for k, v in (e.get("attributes") or {}).items():
            if v in (None, ""):
                continue
            norm = str(v).strip().lower()
            slot = tallies.setdefault(str(k), {}).setdefault(norm, [0, v])
            slot[0] += 1

    # Values so vague they lose to any specific rival on the same product:
    # a vendor saying merely "modular" must not outvote "Full Modular"; a
    # gen-less "M.2 PCIe NVMe" must not outvote "M.2 PCIe 4.0 x4".
    VAGUE_VALUES: dict[str, set[str]] = {
        "modular": {"yes"},
        "interface": {"m.2 pcie nvme", "pcie", "nvme"},
    }

    merged: dict = {}
    conflicts: dict = {}

    for k, options in tallies.items():
        if len(options) == 1:
            merged[k] = next(iter(options.values()))[1]
        else:
            vague = VAGUE_VALUES.get(k, set())
            specific = {n: opt for n, opt in options.items() if n not in vague}
            pool = specific or options
            best = max(pool, key=lambda n: pool[n][0])
            merged[k] = pool[best][1]
            conflicts[k] = [opt[1] for opt in options.values()]

    return merged, conflicts


_CPU_TIER_ALIASES = {
    "intel core i3": "I3",
    "intel core i5": "I5",
    "intel core i7": "I7",
    "intel core i9": "I9",
    "intel core ultra 3": "Ultra 3",
    "intel core ultra 5": "Ultra 5",
    "intel core ultra 7": "Ultra 7",
    "intel core ultra 9": "Ultra 9",
    "amd ryzen 3": "Ryzen 3",
    "amd ryzen 5": "Ryzen 5",
    "amd ryzen 7": "Ryzen 7",
    "amd ryzen 9": "Ryzen 9",
}

_CPU_GEN_REWRITES = [
    ("intel core ultra series", "Ultra Series"),
    ("core ultra series", "Ultra Series"),
]


def normalize_cpu_legacy_attrs(attributes: dict) -> None:
    """
    Reconcile the legacy Ivory-style CPU attribute keys (``cpu_tier`` /
    ``cpu_generation``, verbose values like "Intel Core i5" / "Gen 12
    Alder Lake 12th Gen") with the canonical short-form keys that
    ``extractors._parse_cpu`` produces (``tier`` = "I5", ``generation`` =
    "Gen 12").

    This keeps exactly ONE set of tier/generation values per product so the
    filter rail doesn't show two overlapping generation/tier groups with
    inconsistent values. It mutates the dict in place and runs after all
    vendor attributes are merged, before the product is built.
    """
    legacy_gen = attributes.pop("cpu_generation", None)
    legacy_tier = attributes.pop("cpu_tier", None)

    for legacy_key, canonical_key in (
        ("number_of_cores", "cores"),
        ("number_of_processor_cores", "cores"),
        ("processor_cores", "cores"),
        ("core_count", "cores"),
        ("number_of_threads", "threads"),
        ("number_of_processor_threads", "threads"),
        ("processor_threads", "threads"),
        ("thread_count", "threads"),
    ):
        legacy_value = attributes.pop(legacy_key, None)
        if legacy_value is not None and not attributes.get(canonical_key):
            try:
                attributes[canonical_key] = int(str(legacy_value).split()[0])
            except (ValueError, TypeError):
                pass

    if legacy_gen and not attributes.get("generation"):
        g = str(legacy_gen).strip()
        m = re.match(r"^Gen\s+([0-9]+)", g)
        if m:
            attributes["generation"] = f"Gen {m.group(1)}"
        else:
            gl = g.lower()
            for pat, repl in _CPU_GEN_REWRITES:
                if pat in gl:
                    attributes["generation"] = repl
                    break

    if legacy_tier and not attributes.get("tier"):
        t = str(legacy_tier).strip().lower()
        for alias, canonical in _CPU_TIER_ALIASES.items():
            if t.startswith(alias):
                attributes["tier"] = canonical
                break


# --------------------------------------------------------------------------
# Reference specs (pcpartdb + PC Kombo) are merged into product[specs] by
# scraper/specs/build.py with a strict per-category anchor cross-check.
# See scraper/specs/README.md (Tier 0).
# --------------------------------------------------------------------------

PCKOMBO_SPEC_KEYS = {
    "Cache | Cache": "cache_mb",
    "Clock | Base Clock": "base_clock_ghz",
    "Clock | Turbo Clock": "boost_clock_ghz",
    "Core | Cache": "cache_mb",
    "Core | Chipset": "chipset",
    "Core | Clock": "base_clock_ghz",
    "Core | Efficiency Rating": "efficiency",
    "Core | Cores": "cores",
    "Core | Form Factor": "form_factor",
    "Core | NAND": "nand",
    "Core | Protocol": "interface",
    "Core | Ram Type": "memory_type",
    "Core | RPM": "rpm",
    "Core | Socket": "socket",
    "Core | TDP": "tdp",
    "Core | Timings": "timings",
    "Core | Unlocked": "unlocked",
    "Core | Watt": "wattage_w",
    "Cores | Cores": "cores",
    "Cores | Threads": "threads",
    "Dimensions | Length": "length_mm",
    "Dimensions | Slots": "slots",
    "Dimensions | Supported GPU length": "gpu_length_mm",
    "Memory | Memory Capacity": "capacity_gb",
    "Memory | Memory Type": "memory_type",
    "Memory | Supported Ramspeeds": "speed_mhz",
    "Misc | Color": "color",
    "Misc | Form Factor": "form_factor",
    "Misc | Integrated graphics": "integrated_graphics",
    "Misc | Socket": "socket",
    "Misc | TDP": "tdp",
    "Performance | Boost Clock": "boost_clock_ghz",
    "Performance | Memory Clock": "memory_clock_mhz",
    "Performance | Vram": "vram_gb",
}


def _scrub_float_noise(value: str) -> str:
    """Collapse float-arithmetic artifacts in scraped spec strings.

    The PC Kombo dataset carries values like "5.300000000000001 GHz"
    (produced by float math upstream). Round every decimal token to at
    most 3 places and strip trailing zeros, so "5.300000000000001 GHz"
    becomes "5.3 GHz" while clean values ("16GB", "3.8GHz") pass through
    unchanged.
    """

    def _fix(m: re.Match) -> str:
        try:
            rounded = round(float(m.group(0)), 3)
        except (ValueError, OverflowError):
            return m.group(0)
        return f"{rounded:.3f}".rstrip("0").rstrip(".")

    return re.sub(r"\d+\.\d+", _fix, value)


# PC Kombo values carry units and the target field's unit lives in its NAME
# ("_gb", "_mb"), so numbers must be converted, never just extracted. Without
# this a "2 TB" drive landed as capacity_gb=2 and a "1 GB" DRAM cache as
# cache_mb=1 — Tier-0/1 numbers that are simply wrong (Sep 2026).
_PCKOMBO_UNIT_FACTORS: dict[str, dict[str, float]] = {
    "capacity_gb": {"tb": 1000.0, "t": 1000.0},
    "cache_mb": {"gb": 1000.0, "g": 1000.0},
    "vram_gb": {"mb": 1.0 / 1000.0},
}


def normalize_pckombo_specs(specs: dict[str, str]) -> dict[str, str | int | float]:
    """Convert PC Kombo's grouped headers into our canonical filter keys.

    Count/size keys come back as real numbers (matching our own parsers'
    types), everything else stays a string — hence the union value type.
    """
    normalized: dict[str, str | int | float] = {}
    for raw_key, raw_value in specs.items():
        key = PCKOMBO_SPEC_KEYS.get(raw_key)
        if not key or not raw_value or "Notices" in raw_key:
            continue
        if key in normalized:
            continue
        cleaned = _scrub_float_noise(raw_value)
        parsed: str | int | float = cleaned
        if key in {
            "cores", "threads", "cache_mb", "capacity_gb", "speed_mhz",
            "vram_gb", "wattage_w", "length_mm", "gpu_length_mm",
            "memory_clock_mhz", "rpm",
        }:
            match = re.search(r"\d+(?:\.\d+)?", cleaned)
            if match:
                num = float(match.group(0))
                factors = _PCKOMBO_UNIT_FACTORS.get(key)
                if factors:
                    unit = re.search(r"[A-Za-z]+", cleaned[match.end():])
                    if unit:
                        num *= factors.get(unit.group(0).lower(), 1.0)
                # Match our own parsers' types (ints for counts/sizes):
                # a merged "395" next to our 395 would render the same
                # but split strict-equality paths — one type per fact.
                parsed = int(num) if float(num).is_integer() else round(num, 3)
        normalized[key] = parsed
    return normalized


def _pckombo_name_vram(row: dict) -> int | None:
    """VRAM implied by the PC Kombo row's own MPN/URL text, if any."""
    for text in (row.get("mpn") or "", row.get("url") or ""):
        match = re.search(r"(?<!\d)(\d{1,2})\s?G(?:B)?(?![A-Za-z0-9])",
                          str(text).upper())
        if match:
            return int(match.group(1))
    return None


def _drop_pckombo_vram_mismatch(specs: dict, row: dict) -> None:
    """Drop PC Kombo's `vram_gb` when the row's own name disagrees with it.

    The dataset lists "MSI ... RTX5070 Ti 16G SHADOW 3X OC" with
    Performance|Vram "12 GB" (Icecat copy error) — a tier-0 fact that
    outranked the vendor's own "16GB" and renamed the product "12GB".
    GPU row names spell VRAM unambiguously ("16G" = 16 GB), so a
    disagreement means the structured field is untrustworthy: drop it and
    let the vendor/title value stand.
    """
    implied = _pckombo_name_vram(row)
    if implied is not None and specs.get("vram_gb") != implied:
        specs.pop("vram_gb", None)


def enrich_products_with_pckombo(products: list[dict]) -> None:
    """Attach PC Kombo specs using exact MPN matches only."""
    if _pckombo_find_by_mpn is None or _pckombo_load_index is None:
        return

    try:
        _pckombo_load_index()
    except (OSError, ValueError) as exc:
        print(f"[pckombo] skipping enrichment (dataset unavailable): {exc}", file=sys.stderr)
        return

    matched = 0
    for product in products:
        mpns = {
            value
            for offer in product.get("offers", [])
            for value in (offer.get("mpn"), offer.get("vendor_sku"))
            if value
        }
        mpns.update(
            value for value in [product.get("attributes", {}).get("mpn")] if value
        )
        candidates = [(_pckombo_find_by_mpn(mpn), mpn) for mpn in mpns]
        rows: list[tuple[dict, Any]] = [
            (row, mpn) for row, mpn in candidates
            if row is not None and row.get("specs")
        ]
        if not rows:
            continue
        row, _ = max(rows, key=lambda item: len(item[0]["specs"]))
        normalized_specs = normalize_pckombo_specs(row["specs"])
        if (product.get("category") or "") == "gpu":
            _drop_pckombo_vram_mismatch(normalized_specs, row)
        # External specs must enter through specs/build.py's anchor-checked
        # reference sidecar, never masquerade as a matching/vendor fact.
        # Updating the bridge here echoed rejected CPU counts back at tier1
        # after the sidecar was refused (14400: 6 P-cores / 12 threads).
        product["pckombo"] = {
            "mpn": row["mpn"],
            "url": row["url"],
            "specs": normalized_specs,
        }
        matched += 1

    print(f"[pckombo] enriched {matched}/{len(products)} products with exact MPN specs")


def _mpn_keys(e: dict) -> set[str]:
    """Compact MPN/SKU identity keys carried by one listing."""
    keys: set[str] = set()
    for raw in (e.get("mpn"), e.get("vendor_sku")):
        if raw:
            k = re.sub(r"[^A-Z0-9]", "", str(raw).upper())
            if k:
                keys.add(k)
    return keys


def _split_packaging_subgroups(
    group: list[dict],
) -> list[tuple[str, list[dict]]]:
    """Split a model-merge group into (packaging, members) subgroups.

    Box and Tray listings of one model are different items (different
    prices, coolers, warranties) and must never share a product. Listings
    with unknown packaging ride along with the majority subgroup (ties go
    to Box, deterministic) — EXCEPT unknown-packaging listings carrying a
    distinct MPN/SKU unseen among the known-packaging members: those stay
    separate so the MPN tier can place them by their part number instead of
    majority-joining the wrong packaging. A group with fewer than two KNOWN
    packagings is returned whole. The subgroup key is "" when nothing is
    known.
    """
    known: dict[str, list[dict]] = {}
    unknown: list[dict] = []

    for e in group:
        pack = (e.get("attributes") or {}).get("packaging")
        if not pack and e.get("packaging_basis") == "default":
            pack = "Box"
        if pack in ("Box", "Tray"):
            known.setdefault(pack, []).append(e)
        else:
            unknown.append(e)

    if len(known) < 2:
        only = next(iter(known)) if known else ""
        return [(only, group)]

    known_keys: set[str] = set()
    for members in known.values():
        for e in members:
            known_keys |= _mpn_keys(e)

    joinable: list[dict] = []
    distinct: list[dict] = []
    for e in unknown:
        keys = _mpn_keys(e)
        if keys and known_keys and keys.isdisjoint(known_keys):
            distinct.append(e)
        else:
            joinable.append(e)

    order = sorted(known, key=lambda p: (-len(known[p]), p))
    subs = {p: list(members) for p, members in known.items()}
    for e in joinable:
        subs[order[0]].append(e)
    out = [(p, subs[p]) for p in order]
    # Distinct-MPN unknowns stay out of the model merge: group same-MPN
    # ones together, singletons alone — downstream the len<2 guard leaves
    # them for the MPN tier.
    by_mpn: dict[str, list[dict]] = {}
    for e in distinct:
        keys = sorted(_mpn_keys(e))
        by_mpn.setdefault(keys[0] if keys else "", []).append(e)
    for _k in sorted(by_mpn):
        out.append(("", by_mpn[_k]))
    return out


_MODEL_TOKEN_RE = re.compile(r"[A-Z]*\d{3,4}[A-Z]*")


def _offer_model_tokens(enriched: dict) -> set[str]:
    """Digit-bearing model tokens of one offer's title ("B850M",
    "5070", "X870E"). Title-only: vendor SKUs name whole model lines
    that collide with cooler families (see the product-level category
    re-vote in match_listings)."""
    try:
        text = _clean(enriched.get("title_raw") or "").upper()
    except Exception:
        return set()
    if not text:
        return set()
    return set(_MODEL_TOKEN_RE.findall(text))


# Unit suffixes stripped before model-token comparison ("5600MT" vs
# "5600MHZ" is unit phrasing for one speed, not a model conflict).
_CONFLICT_UNIT_SUFFIXES = (
    "MHZ", "GHZ", "KHZ", "HZ", "MT", "GT",
    "GB", "TB", "MB", "KB", "PB", "MM", "CM", "RPM", "DB",
)


def _model_token_conflict(sets: list[set[str]]) -> bool:
    """True when two offers' token sets disagree on one model slot:
    tokens that normalize differently but share a core ("B850" vs
    "B850M"). Mere presence/absence (SKU codes one vendor prints and
    another omits: {120MM,BL066} vs {120MM}) and unit phrasing
    ("5600MT" vs "5600MHZ") are not conflicts. Both sides need a
    letter, so bare measurements ("500", "360") never trip this."""
    def _norm(tok: str) -> str:
        for unit in _CONFLICT_UNIT_SUFFIXES:
            if (len(tok) > len(unit) and tok.endswith(unit)
                    and tok[:-len(unit)][-1].isdigit()):
                return tok[:-len(unit)]
        if len(tok) > 1 and tok[-1] in "WV" and tok[-2].isdigit():
            return tok[:-1]
        return tok

    def _core(tok: str) -> str:
        return re.sub(r"[A-Z]+$", "", tok)

    def _has_letter(tok: str) -> bool:
        return bool(re.search(r"[A-Z]", tok))

    for i in range(len(sets)):
        for j in range(i + 1, len(sets)):
            for a in sets[i]:
                for b in sets[j]:
                    na, nb = _norm(a), _norm(b)
                    if (na != nb and _has_letter(na) and _has_letter(nb)
                            and _core(na) and _core(na) == _core(nb)):
                        return True
    return False


# An EAN-8 / UPC-12 / EAN-13 / GTIN-14 identifier: the only numeric
# lengths vendors use for a globally-unique product code (a 12+ digit
# all-numeric MPN is a barcode, not a part number — see extract_mpn).
_EAN_RE = re.compile(r"^(?:\d{8}|\d{12,14})$")


def _ean_shape(value) -> str | None:
    """The digits of `value` when it is a bare EAN/UPC/GTIN, else None.

    Deliberately strict: a real barcode is printed as digits only (grouping
    spaces/dots allowed), so anything carrying a Latin letter (Intel's
    "CM8071505092206" ordering code) or a dash (Antec's dashed UPC, AMD's
    "100-000000593" OPN) is NOT read as a barcode. Those vendor codes are part
    numbers, not global product ids — a false barcode would merge unrelated
    parts. Vendors that print such codes already merge on the MPN/SKU tiers.
    """
    if value is None:
        return None
    text = str(value).strip()
    if re.search(r"[A-Za-z]", text) or "-" in text or "_" in text:
        return None
    digits = re.sub(r"[\s.\u00a0]", "", text)
    if not digits.isdigit():
        return None
    return digits if _EAN_RE.fullmatch(digits) else None


def _listing_eans(enriched: dict) -> set[str]:
    """Every barcode a listing carries (dedicated attrs + EAN-shaped MPN/SKU).

    1PC stores the product's EAN as its MPN ("4711377001168"); another vendor
    prints the same number as its barcode or vendor SKU. Collecting all three
    is what lets the two meet.
    """
    out: set[str] = set()
    attrs = enriched.get("attributes") or {}
    for key in ("barcode", "ean", "gtin", "upc"):
        ean = _ean_shape(attrs.get(key))
        if ean:
            out.add(ean)
    for raw in (enriched.get("mpn"), enriched.get("vendor_sku")):
        ean = _ean_shape(raw)
        if ean:
            out.add(ean)
    return out


_PID_RANK = {"manual": 0, "model": 1, "mpn": 2, "sku": 3, "ean": 4}


def _pid_rank(pid: str) -> tuple[int, str]:
    """Survivor preference when two pids reunite: a curated/manual product and
    an MPN-derived pid keep their existing URL; a bare singleton is the last
    resort. Lexicographic tiebreak keeps the choice deterministic."""
    return (_PID_RANK.get(pid.split(":", 1)[0], 5), pid)


# --------------------------------------------------------------------------
# Part-number repairs before matching. Each rewrites a listing's `mpn` only
# when the evidence is in the listing's own title or in another vendor's
# printed part number; the catalog ships the repaired value.
# --------------------------------------------------------------------------

_GIGABYTE_TAIL_RE = re.compile(r"\d+GD?$", re.I)


def complete_gigabyte_mpn(enriched: dict) -> None:
    """Gigabyte prints a card's part number with a space in it
    ("GV-N5060WF2MAX OCV2-8GD"); `extract_mpn` keeps only the first half,
    which is the stem every variant of the card shares. The second half is
    the memory-size tail, so it is put back when the title prints it.
    """
    mpn = str(enriched.get("mpn") or "")
    if (enriched.get("category_normalized") != "gpu"
            or not mpn.upper().startswith("GV")):
        return
    match = re.search(re.escape(mpn) + r"\s+([A-Z0-9][A-Z0-9-]*)",
                      str(enriched.get("title_raw") or ""), re.I)
    if match and _GIGABYTE_TAIL_RE.search(match.group(1)):
        enriched["mpn"] = f"{mpn} {match.group(1)}"


_TITLE_TOKEN_SPLIT_RE = re.compile(r"[\s/,()\[\]|]+")


def _title_corroborated_part_numbers(enriched_listings: list[dict],
                                     shared: dict[str, frozenset[str]]
                                     ) -> dict[str, set[str]]:
    """`shared` plus the long codes one vendor prints as `mpn` and another
    prints in a title (letters and digits, >= 10 characters, no retailer
    shape)."""
    printers: dict[tuple[str, str], set] = {}
    for enriched in enriched_listings:
        category = str(enriched.get("category_normalized") or "")
        if category in identity.IDENTITY_CATEGORIES and enriched.get("mpn"):
            printers.setdefault(
                (category, identity.part_number_key(enriched["mpn"])), set()
            ).add(enriched.get("vendor_id"))
    out = {category: set(keys) for category, keys in shared.items()}
    for enriched in enriched_listings:
        category = str(enriched.get("category_normalized") or "")
        if category not in identity.IDENTITY_CATEGORIES:
            continue
        for token in _TITLE_TOKEN_SPLIT_RE.split(str(enriched.get("title_raw") or "")):
            key = identity.part_number_key(token)
            if (len(key) < 10 or not re.search(r"[A-Z]", key)
                    or not re.search(r"\d", key)
                    or any(p.match(key) for p in identity._VENDOR_CODE_RES)):
                continue
            if printers.get((category, key), set()) - {enriched.get("vendor_id")}:
                out.setdefault(category, set()).add(key)
    return out


def adopt_title_part_numbers(enriched_listings: list[dict],
                             shared: dict[str, frozenset[str]]) -> None:
    """A listing with no part number (KSP) or only a barcode (1PC) whose
    title prints exactly one code that another listing of the category
    carries as its manufacturer part number takes that code as its `mpn`.
    A barcode it replaces moves to `attributes.barcode`, where the EAN tier
    still reads it. A code is not adopted by a listing whose variant axes
    contradict another listing that carries or adopts it (Noctua's
    "NH-L9I-17XX" printed on both the brown and the chromax black cooler):
    there the printed code is the model's stem, not the full part number.

    A code one vendor prints as its `mpn` and another vendor prints in its
    title is corroborated like a code two vendors print as `mpn`
    (identity.shared_part_numbers): 1PC uses the maker's code as its own SKU,
    so "AX5U6400C3216G-SLABRWH" read as 1PC's catalogue id and KSP's title
    copy of it never joined (2026-11-13).
    """
    shared = {category: frozenset(keys) for category, keys in
              _title_corroborated_part_numbers(enriched_listings, shared).items()}
    maker_keys: dict[str, set[str]] = {}
    holders: dict[tuple[str, str], list[dict]] = {}
    for enriched in enriched_listings:
        category = str(enriched.get("category_normalized") or "")
        mpn = enriched.get("mpn")
        if (category in identity.IDENTITY_CATEGORIES
                and identity.part_number_class(mpn, enriched, shared.get(category, ()))
                == "manufacturer"):
            key = identity.part_number_key(mpn)
            maker_keys.setdefault(category, set()).add(key)
            holders.setdefault((category, key), []).append(enriched)
    adoptions: list[tuple[dict, str, str]] = []
    for enriched in enriched_listings:
        category = str(enriched.get("category_normalized") or "")
        if category not in maker_keys:
            continue
        mpn = str(enriched.get("mpn") or "")
        own_key = identity.part_number_key(mpn)
        if mpn and not own_key.isdigit():
            continue
        found: dict[str, set[str]] = {}
        for token in _TITLE_TOKEN_SPLIT_RE.split(str(enriched.get("title_raw") or "")):
            key = identity.part_number_key(token)
            if (len(key) >= 7 and re.search(r"[A-Z]", key) and re.search(r"\d", key)
                    and key in maker_keys[category] and key != own_key):
                found.setdefault(key, set()).add(token)
        if len(found) != 1:
            continue
        key, tokens = next(iter(found.items()))
        adoptions.append((enriched, key, min(tokens)))
    adopters: dict[tuple[str, str], list[dict]] = {}
    for enriched, key, _ in adoptions:
        adopters.setdefault((enriched["category_normalized"], key), []).append(enriched)
    for enriched, key, token in adoptions:
        category = enriched["category_normalized"]
        others = holders.get((category, key), []) + adopters[(category, key)]
        if any(other is not enriched
               and identity.variant_conflict(category, enriched, other)
               for other in others):
            continue
        mpn = str(enriched.get("mpn") or "")
        if mpn:
            attrs = enriched.get("attributes")
            if not isinstance(attrs, dict):
                attrs = enriched["attributes"] = {}
            attrs.setdefault("barcode", mpn)
        enriched["mpn"] = token


_COLOUR_TAIL_RE = re.compile(r"^(.+?)[\s_-]*(BLACK|WHITE)$", re.I)


def strip_colour_word_mpns(enriched_listings: list[dict]) -> None:
    """Ivory/Yahav append a colour word to the maker's part number
    ("C3-ARGB-BLACK" for Antec's "C3ARGB"). The bare code names the part when
    another listing of the category prints it and its colour agrees: black is
    the default finish, so a "...BLACK" code joins a bare code whose listings
    are black or say nothing; white is a separate SKU, so a "...WHITE" code
    joins only when the bare code's listings already say white.
    """
    by_key: dict[tuple[str, str], list[dict]] = {}
    for enriched in enriched_listings:
        category = str(enriched.get("category_normalized") or "")
        if category in identity.IDENTITY_CATEGORIES and enriched.get("mpn"):
            by_key.setdefault(
                (category, identity.part_number_key(enriched["mpn"])), []
            ).append(enriched)
    rewrites: list[tuple[dict, str]] = []
    for (category, key), members in by_key.items():
        match = re.fullmatch(r"(.+?)(BLACK|WHITE)", key)
        if not match or len(match.group(1)) < 4:
            continue
        targets = by_key.get((category, match.group(1)))
        if not targets:
            continue
        colours = {identity.variant_values(category, t).get("color")
                   for t in targets} - {None}
        if not (colours <= {"black"} if match.group(2) == "BLACK"
                else colours == {"white"}):
            continue
        for enriched in members:
            printed = _COLOUR_TAIL_RE.match(str(enriched["mpn"]).strip())
            if printed and identity.part_number_key(printed.group(1)) == match.group(1):
                rewrites.append((enriched, printed.group(1)))
    for enriched, mpn in rewrites:
        enriched["mpn"] = mpn


def bridge_board_title_codes(enriched_listings: list[dict],
                             skip: Collection[str] = ()) -> list[str]:
    """Give a board with no part number the code its title spells (KSP).

    KSP prints no part number and no model row, so its board code comes from
    the title, platform words and all: "Asus ROG STRIX B860-F Gaming WiFi
    LGA1851 B860 DDR5" never meets 1PC/TMS "ROG STRIX B860-F GAMING WIFI",
    and the KSP offer sat alone on its own product (2026-11-13: 3 of 131 KSP
    boards shared a product). With the platform words gone the title spells
    the other vendors' code exactly; the listing then carries that code as
    `bridged_model_code` (identity.model_code reads it).

    Only when nothing argues against the join, judged against the whole
    product the targets will form (their part-number and verified-model-code
    twins too, which later tiers pull in): one brand family, no conflicting
    variant axis and no hard title conflict (critical_conflict) with any of
    them, at most one maker part number on the code's side, and no target
    title word that may name a sibling board
    (identity.board_title_extra_harmless). Returns the bridged listing keys.
    """
    category = "motherboard"
    boards = [e for e in enriched_listings
              if e.get("category_normalized") == category]
    for enriched in boards:
        enriched.pop("bridged_model_code", None)
    by_code: dict[str, list[dict]] = {}
    by_pn: dict[str, list[dict]] = {}
    by_maker: dict[str, list[dict]] = {}
    for enriched in boards:
        code = identity.model_code(category, enriched)
        if code:
            by_code.setdefault(code, []).append(enriched)
        if enriched.get("mpn"):
            by_pn.setdefault(identity.part_number_key(enriched["mpn"]), []).append(enriched)
        if enriched.get("model_code"):
            by_maker.setdefault(
                f"{enriched.get('brand')}|{model_code_key(enriched['model_code'])}",
                []).append(enriched)

    def _linked(seed: list[dict], *, maker: bool) -> list[dict]:
        found = {e["listing_key"]: e for e in seed}
        queue = list(seed)
        while queue:
            current = queue.pop()
            near = list(by_pn.get(identity.part_number_key(current.get("mpn")), [])
                        if current.get("mpn") else [])
            if maker and current.get("model_code"):
                near += by_maker.get(
                    f"{current.get('brand')}|{model_code_key(current['model_code'])}", [])
            for other in near:
                if other["listing_key"] not in found:
                    found[other["listing_key"]] = other
                    queue.append(other)
        return list(found.values())

    plans: list[tuple[dict, str]] = []
    for enriched in boards:
        if enriched.get("mpn") or enriched.get("listing_key") in skip:
            continue
        vendor = enriched.get("vendor_id")
        own = identity.model_code(category, enriched)
        if own and any(e.get("vendor_id") != vendor for e in by_code.get(own, [])):
            continue
        bridged = identity.board_title_code(enriched)
        if not bridged or bridged == own:
            continue
        targets = [e for e in by_code.get(bridged, []) if e.get("vendor_id") != vendor]
        if not targets:
            continue
        # The identity tier joins the code's part-number twins; tier 5c
        # then joins their verified-maker-code twins (yahav's Wi-Fi 7 board
        # row beside TMS's plain code). Judge the join against all of them.
        tier_side = _linked(targets, maker=False)
        product = _linked(targets, maker=True)
        family = identity.listing_brand_family(category, enriched)
        if family is None or {identity.listing_brand_family(category, e)
                              for e in product} != {family}:
            continue
        group = [enriched] + product
        if any(identity.variant_conflict(category, a, b)
               for index, a in enumerate(group) for b in group[index + 1:]):
            continue
        if any(critical_conflict(enriched, e) for e in product):
            continue
        # Boards carry no colour axis: KSP's "X870 MAX GAMING WIFI7 - צבע
        # לבן" is the white edition, so a stated finish must be in a target.
        colours = identity.title_colours(enriched.get("title_raw")) - {"black"}
        if colours and not any(colours <= identity.title_colours(e.get("title_raw"))
                               for e in product):
            continue
        part_numbers = {identity.part_number_key(e.get("mpn"))
                        for e in tier_side if e.get("mpn")}
        if len(part_numbers) > 1:
            continue
        own_tokens = bridged.split("-")
        if not all(identity.board_title_extra_harmless(
                set(identity.board_title_tokens(e)) - set(own_tokens),
                own_tokens, e.get("mpn")) for e in targets):
            continue
        plans.append((enriched, bridged))

    for enriched, bridged in plans:
        enriched["bridged_model_code"] = bridged
    return [str(enriched["listing_key"]) for enriched, _ in plans]


def order_split_clusters(category: str, code_slug: str, clusters: list[list[dict]],
                         previous_assignments: dict[str, str]) -> list[list[dict]]:
    """After a part-number split, the cluster that held the bare pid in the
    previous build comes first, so it keeps that pid (review 2, 2026-11-12;
    the brand split already does this): a URL and its price history never
    switch to another part. Otherwise largest-first, as before."""
    if len(clusters) < 2 or not previous_assignments:
        return clusters

    # The suffix (axis words) differs per listing; the shared pid is the one
    # the clusters would compete for, so judge by the suffix of the union.
    union = [e for cluster in clusters for e in cluster]
    bare = f"model:{category}:{code_slug}{identity_pid_suffix(category, union)}"

    def held(cluster: list[dict]) -> int:
        return sum(1 for e in cluster if previous_assignments.get(e["listing_key"]) == bare)

    holders = [c for c in clusters if held(c)]
    if not holders:
        return clusters
    order = {id(c): i for i, c in enumerate(clusters)}
    return sorted(clusters, key=lambda c: (-held(c), order[id(c)]))


def match_listings(
    enriched_listings: list[dict],
    manual_path: Path | str | None = None,
    previous_assignments: dict[str, str] | None = None,
) -> dict:
    """
    Build canonical products.

    Tiers, in order:
    - Part-number repairs (Gigabyte tail, title part number, colour tail)
    - Manual merges
    - Curated part-number absorb (a listing printing a curated PN)
    - Identity tier (canonical model code + variant axes, every category)
    - Exact MPN matches
    - Exact normalized vendor SKU matches
    - MPN/SKU unification
    - Merge consistency guard (tier 4c)
    - Identity reconciliation (model pid absorbs its MPN/SKU twins)
    - Everything else becomes a singleton product
    - EAN/barcode unification (last: never churns an already-named pid)
    - Manufacturer model-code unification (Gigabyte distributor codes)
    - Vendor packaging-conflict resolution (one vendor, two labels)

    `previous_assignments` (listing key -> pid of the last build) only orders
    split clusters so the one that held a bare pid keeps it.
    """
    previous_assignments = previous_assignments or {}
    manual_key_to_pid, manual_products, blocked_pairs = load_manual(manual_path)

    # Part-number repairs first (every tier reads `mpn`), then the codes
    # several vendors print per category: those are maker part numbers
    # whatever their shape (`identity.shared_part_numbers`).
    for enriched in enriched_listings:
        complete_gigabyte_mpn(enriched)
    adopt_title_part_numbers(enriched_listings,
                             identity.shared_part_numbers(enriched_listings))
    strip_colour_word_mpns(enriched_listings)
    shared_pns = identity.shared_part_numbers(enriched_listings)

    # Verified manufacturer model codes (tier 5c below, and the spec build's
    # part_numbers). Set only where found, so other listings stay unchanged.
    for enriched in enriched_listings:
        enriched.pop("model_code", None)
        code = manufacturer_model_code(enriched)
        if code:
            enriched["model_code"] = code

    assignments: dict[str, str] = {}
    product_meta: dict[str, dict] = {}

    def _is_blocked_pair(lk1: str | None, lk2: str | None) -> bool:
        """Human not_match verdict: these two listings must never share
        a product (Sep 2026). Manual merges override (explicit human
        merge wins over an older veto)."""
        if not lk1 or not lk2 or lk1 == lk2:
            return False
        try:
            return frozenset((lk1, lk2)) in blocked_pairs
        except TypeError:
            return False

    # 1. Manual merges.
    for enriched in enriched_listings:
        pid = manual_key_to_pid.get(enriched["listing_key"])
        if pid:
            assignments[enriched["listing_key"]] = pid

            meta = dict(manual_products.get(pid, {}))
            meta.setdefault("product_id", pid)
            meta.setdefault("matched_by", "manual")
            product_meta.setdefault(pid, meta)

    # 1b. A listing printing the exact part number of one curated product's
    # listing is that product. The curator merged by hand what the tiers
    # could not, so another vendor's copy of the same code (or a new listing
    # of it) would otherwise land on a second product beside it. The code
    # must name exactly one curated product of the category. A CPU whose
    # packaging label disagrees with the curated product's stays where the
    # tiers put it (D1: box and tray are two products) and is flagged.
    _manual_pn_cases: list[dict] = []
    _manual_members: dict[str, list[dict]] = {}
    _manual_by_pn: dict[tuple[str, str], set[str]] = {}
    for enriched in enriched_listings:
        pid = assignments.get(enriched["listing_key"])
        if not pid:
            continue
        _manual_members.setdefault(pid, []).append(enriched)
        category = str(enriched.get("category_normalized") or "")
        key = identity.part_number_key(enriched.get("mpn"))
        if category in identity.IDENTITY_CATEGORIES and key:
            _manual_by_pn.setdefault((category, key), set()).add(pid)
    for enriched in enriched_listings:
        if enriched["listing_key"] in assignments:
            continue
        category = str(enriched.get("category_normalized") or "")
        key = identity.part_number_key(enriched.get("mpn"))
        if (len(key) < 6 or not re.search(r"[A-Z]", key)
                or not re.search(r"\d", key)):
            continue
        owners = _manual_by_pn.get((category, key)) or set()
        if len(owners) != 1:
            continue
        pid = next(iter(owners))
        members = _manual_members[pid]
        if any(_is_blocked_pair(enriched["listing_key"], m["listing_key"])
               for m in members):
            continue
        # A listing with no packaging evidence of its own takes the curated one.
        own_pack = identity.stated_packaging(enriched) if category == "cpu" else None
        if own_pack and any(
                identity.stated_packaging(m) not in (None, own_pack) for m in members):
            _manual_pn_cases.append(_identity_qr_case(
                category, members + [enriched],
                kind="packaging_conflict", pid=pid,
                extra={
                    "vendor": enriched.get("vendor_id"),
                    "model_code": identity.model_code(category, enriched),
                    "resolved": False,
                    "reason": "same part number as a curated product",
                },
            ))
            continue
        assignments[enriched["listing_key"]] = pid
        members.append(enriched)

    # A board title that spells another vendor's code once its platform
    # words go joins that code (KSP prints no part number or model row).
    bridge_board_title_codes(enriched_listings, skip=assignments)

    # 2. Identity tier.
    #
    # The same physical part sold by different vendors carries a different
    # SKU / product id at each vendor, so MPN/SKU matching can never link
    # them — which is why "the same CPU from three vendors" used to show up
    # as three one-vendor products. Identity is (category, canonical model
    # code, variant axes) from scraper/identity.py; see that module for the
    # per-category axes and the part-number classes.
    #
    # Guarded so we never silently merge the wrong thing:
    #   - every known-but-different variant axis splits (Box vs Tray, DDR
    #     generation, capacity, RGB, colour, ...); an unknown value rides;
    #   - two different manufacturer part numbers mean two variants and
    #     split (part_number_subgroups);
    #   - a human not_match verdict still wins (blocked pairs);
    #   - EVERY surviving subgroup gets a pid, including one-member ones —
    #     that is the orphan fix (D-1): the only boxed listing of a chip no
    #     longer falls through to a vendor-specific pid.
    #
    # A listing is joined to its own model code AND to its own manufacturer
    # part number (union-find), because the two describe the same part from
    # different sides: one vendor prints "RT7", another the whole
    # "RT7-BK-3FC7R-1FC7" model row, and only the shared maker part number
    # proves they are one product. Keying on the code alone would split them
    # again on every vendor's spelling.
    _parent: dict[str, str] = {}

    def _find(key: str) -> str:
        root = key
        while _parent[root] != root:
            root = _parent[root]
        while _parent[key] != root:
            _parent[key], key = root, _parent[key]
        return root

    def _union(a: str, b: str) -> None:
        root_a, root_b = _find(a), _find(b)
        if root_a != root_b:
            _parent[max(root_a, root_b)] = min(root_a, root_b)

    _identity_keys: dict[tuple[str, str, str], list[str]] = {}
    _identity_listing: dict[str, dict] = {}

    # Part numbers each vendor PRINTS as `mpn`, per category. A letters-only
    # code ("FLUX-PRO", "CXMIRROR", "ERA-ITX-BU") fails the SKU bridge's
    # letter+digit shape test, so TMS's SKU never met Yahav/1PC's printed MPN
    # and one case shipped as two products (audit 2026-11-12 RC-004). Another
    # vendor printing the code as the maker's number is the corroboration;
    # brand and variant axes still split the group below.
    _printed_by: dict[tuple[str, str], set] = {}
    for enriched in enriched_listings:
        if enriched.get("mpn"):
            _printed_by.setdefault(
                (str(enriched.get("category_normalized") or ""),
                 identity.part_number_key(enriched["mpn"])), set()).add(enriched.get("vendor_id"))

    for enriched in enriched_listings:
        if enriched["listing_key"] in assignments:
            continue
        category = str(enriched.get("category_normalized") or "")
        if category not in identity.IDENTITY_CATEGORIES:
            continue
        listing_key = enriched["listing_key"]
        keys: list[tuple[str, str, str]] = []
        code = identity.model_code(category, enriched)
        if code:
            keys.append(("code", category, code))
        mpn = enriched.get("mpn")
        if mpn:
            # Any printed part number joins its own listings: the old MPN
            # tier did exactly this, and a retailer does not reuse its
            # catalogue code for a different product. Two *manufacturer*
            # part numbers still end up as two components (two variants);
            # the class only decides which merges count as evidence.
            keys.append(("pn", category, identity.part_number_key(mpn)))
        sku_key = identity.sku_part_number_key(enriched.get("vendor_sku"),
                                               enriched)
        if not sku_key:
            letters = identity.part_number_key(enriched.get("vendor_sku"))
            if (len(letters) >= 6 and letters.isalpha()
                    and _printed_by.get((category, letters), set()) - {enriched.get("vendor_id")}):
                sku_key = letters
        if sku_key and ("pn", category,
                        identity.part_number_key(mpn)) not in keys:
            # A vendor SKU that IS a part number ("GB760DS3HDDR4", an EAN)
            # joins the product reached through that part number.
            keys.append(("pn", category, sku_key))
        if white := identity.white_part_number(category, enriched):
            keys.append(("pn-white", category, white))
        if not keys:
            continue
        _parent[listing_key] = listing_key
        _identity_listing[listing_key] = enriched
        for key in keys:
            _identity_keys.setdefault(key, []).append(listing_key)

    for listing_keys in _identity_keys.values():
        for other in listing_keys[1:]:
            _union(listing_keys[0], other)

    _components: dict[str, list[dict]] = {}
    for listing_key in _parent:
        _components.setdefault(_find(listing_key), []).append(
            _identity_listing[listing_key])

    # A component can carry several codes (the PN bridge pulled two
    # spellings together). Components whose codes share a slug are one group:
    # "O11 Vision Compact" and "o11-vision-compact" are the same part under
    # two spellings, and grouping them by the slug is what keeps one pid.
    identity_groups: dict[tuple[str, str], list[dict]] = {}
    for root, members in sorted(_components.items()):
        category = str(members[0].get("category_normalized") or "")
        code = _dominant_code(category, members)
        if not code:
            continue
        group_slug = identity.code_slug(code) or code
        identity_groups.setdefault((category, group_slug), []).extend(
            sorted(members, key=lambda e: str(e["listing_key"])))

    # pid -> identity facts, used by the reconciliation step (4d) and the
    # packaging-conflict check at the end.
    _identity_info: dict[str, dict] = {}
    _identity_cases: list[dict] = list(_manual_pn_cases)
    _packaging_cases: list[dict] = []
    _pid_aliases: dict[str, str] = {}

    # The full component may have been connected through a different colour
    # or part number. Once that variant leaves, only evidence carried by
    # the surviving listings can still connect them (I1).
    _keys_by_listing: dict[str, list[tuple]] = {}
    for evidence, members in _identity_keys.items():
        for listing_key in members:
            _keys_by_listing.setdefault(listing_key, []).append(evidence)

    def _connected_cluster(members: list[dict]) -> list[list[dict]]:
        parents = {e["listing_key"]: e["listing_key"] for e in members}

        def root(key: str) -> str:
            while parents[key] != key:
                parents[key] = parents[parents[key]]
                key = parents[key]
            return key

        first: dict[tuple, str] = {}
        for e in members:
            key = e["listing_key"]
            for evidence in _keys_by_listing.get(key, []):
                other = first.setdefault(evidence, key)
                parents[root(key)] = root(other)
        groups: dict[str, list[dict]] = {}
        for e in members:
            groups.setdefault(root(e["listing_key"]), []).append(e)
        return list(groups.values())

    for (category, code_slug), group in sorted(identity_groups.items()):
        code = _dominant_code(category, group) or code_slug
        if not code_slug:
            continue

        shared = shared_pns.get(category, frozenset())
        # One code under two makers is two parts (audit 2026-11-10 C).
        brand_split = identity.brand_subgroups(category, group)
        subgroups = [sub for brand_group in brand_split
                     for sub in identity.variant_subgroups(category, brand_group)]
        if len(brand_split) > 1:
            # Keep the order the subgroups had before the brand split, so the
            # one that held the bare pid keeps it (no pid swap between makers).
            rank = {e["listing_key"]: index for index, e in enumerate(
                e for sub in identity.variant_subgroups(category, group) for e in sub)}
            subgroups.sort(key=lambda sub: min(rank.get(e["listing_key"], len(rank))
                                               for e in sub))
        for sub in subgroups:
            clusters = identity.part_number_subgroups(list(sub), shared)
            clusters = [connected for cluster in clusters
                        for connected in _connected_cluster(cluster)]
            clusters = order_split_clusters(category, code_slug, clusters,
                                            previous_assignments)
            made: list[tuple[str, list[dict]]] = []
            for cluster in clusters:
                # Blocked-pair veto: a human not_match verdict keeps these
                # apart. Vetoed listings fall through to the MPN/SKU tiers.
                accepted = []
                for enriched in cluster:
                    if any(_is_blocked_pair(
                            enriched["listing_key"], a["listing_key"])
                            for a in accepted):
                        continue
                    accepted.append(enriched)
                if not accepted:
                    continue

                # A split cluster is named after its OWN code when it has one
                # (I3: a pid names its code). 2026-11-12: 1PC "3240T" and TMS
                # "3240" shared the copied code C3240T-P; split by packaging,
                # the 3240T side must not take the "3240" slug.
                # CPU only: there the code is the full model incl. its letter
                # suffix (I3); other categories keep the group slug.
                own = _dominant_code(category, accepted) if category == "cpu" else None
                own_slug = (identity.code_slug(own) or own) if own else code_slug
                pid_slug = own_slug if len(clusters) > 1 or len(subgroups) > 1 else code_slug
                pid = f"model:{category}:{pid_slug}{identity_pid_suffix(category, accepted)}"
                # Two clusters of one code can only collide when they split on
                # an axis that is not in the pid (socket, generation, ...).
                # Disambiguate with the first differing value, then an index.
                if pid in _identity_info:
                    differing = sorted(
                        axis for axis in identity.variant_axes(category)
                        if _identity_values(category, accepted).get(axis)
                        != _identity_info[pid]["values"].get(axis)
                    )
                    token = ""
                    for axis in differing:
                        value = _identity_values(category, accepted).get(axis)
                        token = _identity_token(axis, value or "") or ""
                        if token:
                            break
                    family = next((f for f in (identity.listing_brand_family(category, e)
                                               for e in accepted) if f), None)
                    if not token and len(brand_split) > 1 and family:
                        token = identity.code_slug(family) or ""
                    base = f"{pid}-{token}" if token else pid
                    candidate, index = base, 2
                    while candidate in _identity_info:
                        candidate = f"{base}-{index}"
                        index += 1
                    pid = candidate

                for enriched in accepted:
                    assignments[enriched["listing_key"]] = pid

                _identity_info[pid] = {
                    "category": category,
                    "code": code,
                    "values": _identity_values(category, accepted),
                    "manufacturer_pns": {
                        identity.part_number_key(e.get("mpn"))
                        for e in accepted
                        if identity.part_number_class(e.get("mpn"), e, shared)
                        == "manufacturer"
                    },
                }
                made.append((pid, accepted))
                product_meta.setdefault(
                    pid,
                    {
                        "product_id": pid,
                        "matched_by": "identity",
                    },
                )

                # A merge held together only by the model code (no shared
                # manufacturer part number) is the weakest kind of merge the
                # tier makes; it is public in the QA page (D3).
                shared_pn = _identity_info[pid]["manufacturer_pns"]
                if len(accepted) > 1 and not shared_pn:
                    vendors = {e.get("vendor_id") for e in accepted}
                    if len(vendors) > 1:
                        _identity_cases.append(_identity_qr_case(
                            category, accepted,
                            kind="identity_merge", pid=pid,
                            extra={"model_code": code,
                                   **(_auto_resolution("same_part", reason) if (
                                       reason := _proven_same_part(category, accepted)) else {})},
                        ))

            # Two different manufacturer part numbers inside one axis
            # subgroup mean two variants of the model: they stay apart, and
            # the pair is public as `variant_conflict` (plan §3.5).
            if len(made) > 1:
                for pid, accepted in made:
                    _identity_cases.append(_identity_qr_case(
                        category, accepted,
                        kind="variant_conflict", pid=pid,
                        extra={
                            "model_code": code,
                            "manufacturer_pn": sorted(
                                _identity_info[pid]["manufacturer_pns"]),
                        },
                    ))

    # 2b. Moved: the collision sweep now runs on the finished product
    # list (`flag_identity_collisions`, called from normalize after spec
    # merge). Before reconciliation the grouping is not final — tier 5b
    # moves offers between pids — so a pair could look apart to the
    # matcher and merged to the checker. See that function's docstring.

    # 3. Exact MPN matches.
    mpn_groups: dict[str, list[dict]] = {}

    for enriched in enriched_listings:
        if enriched["listing_key"] in assignments:
            continue

        mpn = enriched.get("mpn")
        category = enriched.get("category_normalized")

        if mpn and category not in ("other", "", None):
            # Key on the normalized MPN (strip dashes/spaces) so identical
            # part numbers match regardless of where each side got it from:
            # 1PC's detail-page extra yields "AK-H81MEL-VS" (dashed), the
            # sku_as_mpn fallback yields "AKH81MELVS" — both must land on
            # the same product. Gigabyte's "GV-" vendor prefix is stripped
            # too ("GV-N5070AERO OC-12GD" == "N5070AEROOC12GD").
            mpn_key = mpn_part_key(mpn)
            pid = f"mpn:{category}:{mpn_key}"
            mpn_groups.setdefault(pid, []).append(enriched)

    for pid, group in mpn_groups.items():
        # Box vs Tray is NEVER merged (same rule as the model tier): a
        # retail-box CPU and its tray twin share the MPN but are different
        # items (mpn:cpu:c7500tp shipped one mixed product before this
        # split existed). Box keeps the base pid (it is the unmarked
        # default); the Tray subgroup becomes pid-tray.
        for pack_key, sub in _split_packaging_subgroups(group):
            sub_pid = f"{pid}-tray" if pack_key == "Tray" else pid
            for enriched in sub:
                # Blocked-pair veto (human not_match): the vetoed listing
                # falls through to the SKU tier instead of joining here.
                _members = [
                    lk for lk, ap in assignments.items() if ap == sub_pid
                ]
                if any(_is_blocked_pair(enriched["listing_key"], lk)
                       for lk in _members):
                    continue
                assignments[enriched["listing_key"]] = sub_pid

            product_meta.setdefault(
                sub_pid,
                {
                    "product_id": sub_pid,
                    "matched_by": "mpn",
                },
            )

    # 4. Exact normalized vendor SKU matches.
    #
    # This helps when multiple vendors use the same model code,
    # e.g. Lian Li O11DMIV2W.
    sku_groups: dict[str, list[dict]] = {}

    for enriched in enriched_listings:
        if enriched["listing_key"] in assignments:
            continue

        category = enriched.get("category_normalized")
        sku_norm = normalize_sku(enriched.get("vendor_sku"))

        if (
            sku_norm
            and len(sku_norm) >= 5
            # Pure-numeric vendor ids (1PC's "217314") are database keys, not
            # part numbers — never merge on them. Long all-digit codes are
            # UPC/EAN/GTINs vendors use as the SKU itself (Antec's
            # "0-761345-10090-8"), so those MAY merge.
            and not (sku_norm.isdigit() and len(sku_norm) < 12)
            and category not in ("other", "", None)
        ):
            # Same GV-strip as the MPN tier so "GV-N5070WF3OC-12GD" (vendor
            # SKU) meets "N5070WF3OC12GD" (detail MPN) on one product.
            pid = f"sku:{category}:{_strip_gv_prefix(sku_norm.lower())}"
            sku_groups.setdefault(pid, []).append(enriched)

    for pid, group in sku_groups.items():
        # Same Box/Tray split as the MPN tier: one vendor SKU covering
        # both packagings must still yield two products.
        for pack_key, sub in _split_packaging_subgroups(group):
            sub_pid = f"{pid}-tray" if pack_key == "Tray" else pid
            for enriched in sub:
                # Blocked-pair veto, same as the MPN tier: vetoed listings
                # fall through to singletons.
                _members = [
                    lk for lk, ap in assignments.items() if ap == sub_pid
                ]
                if any(_is_blocked_pair(enriched["listing_key"], lk)
                       for lk in _members):
                    continue
                assignments[enriched["listing_key"]] = sub_pid

            product_meta.setdefault(
                sub_pid,
                {
                    "product_id": sub_pid,
                    "matched_by": "sku",
                },
            )

    # 4b. MPN/SKU unification.
    #
    # Both tiers above normalize to the same keyspace (strip all
    # non-alphanumerics, lowercase) but emit different pid prefixes, so one
    # vendor reaching a part via its MPN while another reaches the identical
    # part number via its SKU produced two one-vendor products for the same
    # physical part (e.g. 1PC's detail-scraped "5600J3636C16GX2-RS5K" MPN vs
    # TMS's identical vendor SKU while sku_as_mpn rejected digit-leading
    # codes; Antec UPC SKUs vs their MPN-tier twins). An identical normalized
    # part number in the same category is exactly as strong as a within-tier
    # match, so reunite them — preferring the `mpn:` pid as survivor for
    # URL/history stability. Runs before singletons so merged-away pids leave
    # no trace.
    suffix_to_pids: dict[str, list[str]] = {}
    for pid in list(product_meta):
        m = re.match(r"^(?:mpn|sku):([^:]+):(.+)$", pid)
        if m:
            suffix_to_pids.setdefault(f"{m.group(1)}:{m.group(2)}", []).append(pid)

    # Indexed reassignment (was O(pids × listings) with a full scan per
    # merged pid — same result, linear time).
    _pid_members: dict[str, list[str]] = {}
    for _lk, _pid in assignments.items():
        _pid_members.setdefault(_pid, []).append(_lk)
    for suffix, pids in suffix_to_pids.items():
        if len(pids) < 2:
            continue
        survivor = next(
            (p for p in sorted(pids) if p.startswith("mpn:")), sorted(pids)[0]
        )
        for pid in pids:
            if pid == survivor:
                continue
            # Blocked-pair veto: never reunite two pids across a human
            # not_match verdict — the vetoed pid stays separate.
            try:
                _cross_blocked = any(
                    _is_blocked_pair(a, b)
                    for a in _pid_members.get(pid, [])
                    for b in _pid_members.get(survivor, [])
                )
            except Exception:
                _cross_blocked = False
            if _cross_blocked:
                continue
            for _lk in _pid_members.pop(pid, []):
                assignments[_lk] = survivor
                _pid_members.setdefault(survivor, []).append(_lk)
            product_meta.pop(pid, None)

    # 4c. Merge consistency guard (Sep 2026): never auto-merge across a
    # hard spec conflict, and flag same-MPN title disagreements instead
    # of silently concatenating them (see the Phase-1 chimera fix).
    # Runs on MPN/SKU-tier groups only — manual and model-tier merges
    # are human/explicit and out of scope.
    # - Naming conflict: offers disagree on one model slot (same core,
    #   different token: 1PC "B850-F" vs TMS/Ivory "B850M-F" on
    #   90MB1N90-M0EAY0) with one identical compact MPN. Kept merged
    #   (user decision) but flagged: attribute_conflicts["model_titles"]
    #   + product["naming_conflict"] + a naming_conflict QA case.
    #   Presence/absence (a SKU code one vendor prints) and unit
    #   phrasing ("5600MT" vs "5600MHZ") never flag — see
    #   _model_token_conflict.
    # - Split: differing compact MPNs inside one group PLUS a
    #   critical_conflict (extended: board size letter, WiFi) between
    #   the pair — those listings fall through to singletons.
    _naming_flagged: dict[str, list[str]] = {}
    _e_by_lk = {e["listing_key"]: e for e in enriched_listings}
    _auto_pids = {
        pid for pid, meta in product_meta.items()
        if meta.get("matched_by") in ("mpn", "sku")
    }
    _guard_members: dict[str, list[str]] = {}
    for _lk, _pid in assignments.items():
        if _pid in _auto_pids:
            _guard_members.setdefault(_pid, []).append(_lk)
    for _pid, _members in list(_guard_members.items()):
        if len(_members) < 2:
            continue
        _mes = [_e_by_lk[lk] for lk in _members if lk in _e_by_lk]
        if len(_mes) < 2:
            continue
        _to_split: set[str] = set()
        for _i, _a in enumerate(_mes):
            for _b in _mes[_i + 1:]:
                _ma, _mb = _a.get("mpn"), _b.get("mpn")
                if (_ma and _mb
                        and mpn_part_key(_ma) != mpn_part_key(_mb)
                        and critical_conflict(_a, _b)):
                    _to_split.add(_a["listing_key"])
                    _to_split.add(_b["listing_key"])
        for _lk in _to_split:
            assignments.pop(_lk, None)
        _survivors = [lk for lk in _members if lk not in _to_split]
        if not _survivors:
            product_meta.pop(_pid, None)
            continue
        if _to_split:
            _mes = [_e_by_lk[lk] for lk in _survivors if lk in _e_by_lk]
            if len(_mes) < 2:
                continue
        _mpns = {e.get("mpn") for e in _mes if e.get("mpn")}
        if _mpns and len({mpn_part_key(m) for m in _mpns}) == 1:
            _sets = []
            for e in _mes:
                _toks = _offer_model_tokens(e)
                if _toks:
                    _sets.append(_toks)
            if len(_sets) >= 2 and _model_token_conflict(_sets):
                _naming_flagged[_pid] = sorted({
                    str(e.get("title_raw") or "").strip()
                    for e in _mes
                    if str(e.get("title_raw") or "").strip()
                })

    # 4d. Identity reconciliation (fixes D-2).
    #
    # The identity tier mints `model:` pids while the part-number tiers mint
    # `mpn:`/`sku:` pids, and tier 4b can only reunite pids that share the
    # *same* key suffix — so `model:cpu:245kf-tray` and
    # `mpn:cpu:at8076806414-tray` (the same Intel chip found by two different
    # tiers) could never meet. Compare them now: when both describe one part
    # (same model code, no conflicting axis, no contradictory manufacturer
    # part numbers) the `model:` pid survives because the model code is the
    # physical identity and the part number is only evidence about it. The
    # absorbed pid is kept in the alias map (§3.6) so product URLs and price
    # history keep resolving.
    #
    # When the evidence cannot be reconciled (different axis value, or two
    # manufacturer part numbers that disagree) both products stay and the
    # pair is public in the QA page as `split_candidate`.
    if _identity_info:
        _rec_members: dict[str, list[str]] = {}
        for _lk, _pid in assignments.items():
            _rec_members.setdefault(_pid, []).append(_lk)

        _model_by_code: dict[tuple[str, str], list[str]] = {}
        for _pid, _info in _identity_info.items():
            _model_by_code.setdefault(
                (_info["category"], _info["code"]), []).append(_pid)

        def _absorb(source_pid: str, survivor: str) -> bool:
            """Move every listing of source_pid onto survivor (with the same
            guards the other unification tiers use)."""
            source = [_e_by_lk[lk] for lk in _rec_members.get(source_pid, [])
                      if lk in _e_by_lk]
            target = [_e_by_lk[lk] for lk in _rec_members.get(survivor, [])
                      if lk in _e_by_lk]
            if not source:
                return False
            if any(_is_blocked_pair(a["listing_key"], b["listing_key"])
                   for a in source for b in target):
                return False
            for _lk in _rec_members.pop(source_pid, []):
                assignments[_lk] = survivor
                _rec_members.setdefault(survivor, []).append(_lk)
            product_meta.pop(source_pid, None)
            _pid_aliases[source_pid] = survivor
            return True

        # Two curated groups made at different times for one part number
        # (Kingston SNV3S-1000G: a KSP+TMS group and a 1PC+Ivory one) are one
        # product. Both keep the curator's grouping; only the split goes.
        _curated: dict[tuple[str, str], list[str]] = {}
        for _pid, _meta in product_meta.items():
            _members = [_e_by_lk[lk] for lk in _rec_members.get(_pid, []) if lk in _e_by_lk]
            if _meta.get("matched_by") != "manual" or not _members:
                continue
            _category = str(_members[0].get("category_normalized"))
            _member_pns = {identity.part_number_key(e.get("mpn")) if identity.part_number_class(
                e.get("mpn"), e, shared_pns.get(_category, ())) == "manufacturer" else None for e in _members}
            if len(_member_pns) == 1 and (_pn := next(iter(_member_pns))):
                _curated.setdefault((_category, _pn), []).append(_pid)
        for (_category, _pn), _pids in sorted(_curated.items()):
            _survivor = min(_pids, key=lambda pid: (-len(_rec_members[pid]), pid))
            for _pid in sorted(_pids):
                if _pid != _survivor and not any(
                        identity.variant_conflict(_category, _e_by_lk[a], _e_by_lk[b])
                        for a in _rec_members[_pid] for b in _rec_members[_survivor]
                        if a in _e_by_lk and b in _e_by_lk):
                    _absorb(_pid, _survivor)

        for _pid in list(product_meta):
            if _pid in _identity_info:
                continue
            _meta = product_meta.get(_pid)
            if not _meta:
                continue
            if _meta.get("matched_by") not in ("mpn", "sku", "singleton", "manual"):
                continue
            _members = [_e_by_lk[lk] for lk in _rec_members.get(_pid, [])
                        if lk in _e_by_lk]
            if not _members:
                continue
            _category = _members[0].get("category_normalized")
            if _category not in identity.IDENTITY_CATEGORIES:
                continue
            # A vendor's model text is not stable ("O11 Dynamic V2" vs "O11
            # Dynamic V2 Tower Case"), so a product can carry more than one
            # code. Every code it carries is a way to meet its identity.
            _codes = {code for e in _members if (code := identity.model_code(_category, e)) is not None}
            _targets = sorted({
                target
                for code in _codes
                for target in _model_by_code.get((str(_category), code), [])
            })
            if not _targets:
                continue
            # A human-curated product keeps its pid (URL, history, saved
            # builds); the identity pid is the newcomer and moves onto it.
            _manual = _meta.get("matched_by") == "manual"
            _merged = False
            for _target_pid in _targets:
                _info = _identity_info.get(_target_pid)
                if not _info:
                    continue
                _target_members = [_e_by_lk[lk]
                                   for lk in _rec_members.get(_target_pid, [])
                                   if lk in _e_by_lk]
                if not _target_members:
                    continue
                if any(identity.variant_conflict(_category, a, b)
                       for a in _members for b in _target_members):
                    continue
                if identity.brands_conflict(_category, _members, _target_members):
                    continue
                _pns = {identity.part_number_key(e.get("mpn"))
                        for e in _members + _target_members
                        if identity.part_number_class(
                            e.get("mpn"), e, shared_pns.get(str(_category), ()))
                        == "manufacturer"}
                if len(_pns) > 1:
                    continue
                _survivor, _absorbed = (
                    (_pid, _target_pid) if _manual else (_target_pid, _pid))
                if _absorb(_absorbed, _survivor):
                    if _manual:
                        # The curated pid now holds the identity product;
                        # re-key its facts so later loose pids can meet it.
                        for _code in _codes:
                            _bucket = _model_by_code.setdefault(
                                (str(_category), _code), [])
                            if _survivor not in _bucket:
                                _bucket.append(_survivor)
                        _identity_info.setdefault(_survivor, _identity_info[_target_pid])
                        _identity_info.pop(_target_pid, None)
                    if len(_pns) != 1:
                        _identity_cases.append(_identity_qr_case(
                            str(_category), _members + _target_members,
                            kind="identity_merge", pid=_survivor,
                            extra={
                                "model_code": _dominant_code(
                                    str(_category), _members + _target_members),
                                "merged_from": _absorbed,
                                **(_auto_resolution("same_part", _reason) if (
                                    _reason := _proven_same_part(str(_category), _members + _target_members))
                                   else {}),
                            },
                        ))
                    _merged = True
                    break
            if _merged or not _targets:
                continue
            # Same code, evidence that cannot be reconciled: both products
            # stay, and the pair is worth a human look (D3).
            extra: dict[str, object] = {"model_code": sorted(_codes)[0] if _codes else None}
            if all(identity.variant_conflict(_category, a, _e_by_lk[lk])
                   for target in _targets for lk in _rec_members.get(target, []) if lk in _e_by_lk
                   for a in _members):
                # A 500GB and a 1TB drive of one series share the series code
                # and nothing else to reconcile.
                extra.update(_auto_resolution("distinct_products", "every_listing_states_another_variant"))
            if _category == "cpu":
                target_members = [_e_by_lk[lk] for lk in _rec_members.get(_targets[0], []) if lk in _e_by_lk]
                packages = {_confirmed_cpu_packaging(_members), _confirmed_cpu_packaging(target_members)}
                if packages == {"boxed", "tray"}:
                    extra.update(auto_resolved=True, resolution={
                        "state": "auto_resolved", "reason": "titles_and_ordering_codes_confirm_box_tray_split",
                        "rule": "distinct_cpu_packages",
                    })
            _identity_cases.append(_identity_qr_case(
                str(_category), _members,
                kind="split_candidate", pid=_targets[0],
                extra=extra,
            ))

    # 5. Singletons.
    for enriched in enriched_listings:
        if enriched["listing_key"] in assignments:
            continue

        category = enriched.get("category_normalized", "other")
        vendor = enriched.get("vendor_id", "unknown")
        pid = f"{category}:{vendor}:{slug(enriched['listing_key'])}"

        assignments[enriched["listing_key"]] = pid
        product_meta.setdefault(
            pid,
            {
                "product_id": pid,
                "matched_by": "singleton",
                "category": category,
            },
        )

    # 5b. EAN/barcode unification (Oct 2026).
    #
    # An EAN/UPC/GTIN identifies one physical product globally, so two products
    # that share one ARE the same product even when their vendor SKUs and MPNs
    # share nothing (1PC stores the EAN as its MPN while the same number is
    # another vendor's barcode or SKU). Runs AFTER every other tier — including
    # singletons — so a product whose own MPN/SKU already named it keeps that
    # pid (and URL/history); only genuinely different products that share a
    # barcode are reunited, preferring a manual/MPN-derived survivor.
    _lk_cat_eans: dict[str, set[str]] = {}
    for enriched in enriched_listings:
        category = enriched.get("category_normalized")
        if category in ("other", "", None):
            continue
        eans = _listing_eans(enriched)
        if eans:
            _lk_cat_eans[enriched["listing_key"]] = {f"{category}|{e}" for e in eans}

    _ean_to_pids: dict[str, list[str]] = {}
    for _lk, ean_keys in _lk_cat_eans.items():
        _pid = assignments.get(_lk)
        if not _pid:
            continue
        for ean_key in ean_keys:
            bucket = _ean_to_pids.setdefault(ean_key, [])
            if _pid not in bucket:
                bucket.append(_pid)

    _ean_members: dict[str, list[str]] = {}
    for _lk, _pid in assignments.items():
        _ean_members.setdefault(_pid, []).append(_lk)

    for _key, pids in _ean_to_pids.items():
        if len(pids) < 2:
            continue
        survivor = min(pids, key=_pid_rank)
        for pid in pids:
            if pid == survivor:
                continue
            if pid not in _ean_members:
                continue
            # Never reunite across a human not_match verdict, and never across
            # a hard spec conflict (a shared barcode with contradictory facts
            # is a vendor data error, not a link to trust).
            _members_pid = [_e_by_lk.get(lk) for lk in _ean_members.get(pid, [])]
            _members_surv = [_e_by_lk.get(lk) for lk in _ean_members.get(survivor, [])]
            _members_pid = [e for e in _members_pid if e is not None]
            _members_surv = [e for e in _members_surv if e is not None]
            if any(_is_blocked_pair(a["listing_key"], b["listing_key"])
                   for a in _members_pid for b in _members_surv):
                continue
            if any(critical_conflict(a, b)
                   for a in _members_pid for b in _members_surv):
                continue
            for _lk in _ean_members.pop(pid, []):
                assignments[_lk] = survivor
                _ean_members.setdefault(survivor, []).append(_lk)
            product_meta.pop(pid, None)

    # 5c. Manufacturer model-code unification (Oct 2026).
    #
    # TMS/1PC "GB850AORUSELITEWIFI7", Ivory "B850AELITEWF7" and Yahav
    # "B850-AORUS-ELITE-WIFI7" are one Gigabyte board under three
    # distributor codes; each listing's verified model code (manufacturer_model_code:
    # read verbatim from vendor text, accepted only when it spells that
    # listing's own code) is the shared identity. Same guards and placement
    # as the EAN tier: last, never across a human not_match or a hard spec
    # conflict, never merging a curated manual product away. Survivor: a
    # manual pid, else the pid already carrying the most vendors (its
    # URL/history is the one people use), then _pid_rank.
    _code_to_pids: dict[str, list[str]] = {}
    for enriched in enriched_listings:
        code = enriched.get("model_code")
        category = enriched.get("category_normalized")
        _pid = assignments.get(enriched["listing_key"])
        if not code or not _pid or category in ("other", "", None):
            continue
        key = f"{category}|{enriched.get('brand')}|{model_code_key(code)}"
        bucket = _code_to_pids.setdefault(key, [])
        if _pid not in bucket:
            bucket.append(_pid)
    # A listing whose own part number IS a verified model code (Yahav's
    # "B760-DS3H-DDR4" vs TMS's verified "B760 DS3H DDR4", while Yahav's
    # title splits the words around "LGA1700") is that identifier too. It
    # only joins a code some other listing verified; it never seeds one.
    for enriched in enriched_listings:
        if enriched.get("model_code") or not enriched.get("mpn"):
            continue
        if enriched.get("brand") not in _MODEL_CODE_BRANDS:
            continue
        category = enriched.get("category_normalized")
        _pid = assignments.get(enriched["listing_key"])
        key = f"{category}|{enriched.get('brand')}|{mpn_part_key(enriched['mpn'])}"
        if _pid and key in _code_to_pids and _pid not in _code_to_pids[key]:
            _code_to_pids[key].append(_pid)

    _code_members: dict[str, list[str]] = {}
    for _lk, _pid in assignments.items():
        _code_members.setdefault(_pid, []).append(_lk)

    def _is_manual(pid: str) -> bool:
        return (product_meta.get(pid) or {}).get("matched_by") == "manual"

    def _vendor_count(pid: str) -> int:
        return len({_e_by_lk[lk].get("vendor_id")
                    for lk in _code_members.get(pid, []) if lk in _e_by_lk})

    for _key, pids in _code_to_pids.items():
        pids = [p for p in pids if p in _code_members]
        if len(pids) < 2:
            continue
        survivor = min(pids, key=lambda p: (
            not _is_manual(p), -_vendor_count(p), _pid_rank(p)))
        for pid in pids:
            if pid == survivor or pid not in _code_members or _is_manual(pid):
                continue
            _members_pid = [_e_by_lk[lk] for lk in _code_members[pid] if lk in _e_by_lk]
            _members_surv = [_e_by_lk[lk] for lk in _code_members.get(survivor, [])
                             if lk in _e_by_lk]
            if any(_is_blocked_pair(a["listing_key"], b["listing_key"])
                   for a in _members_pid for b in _members_surv):
                continue
            if any(critical_conflict(
                    a, b, title_wifi=not (a.get("model_code") and b.get("model_code")))
                   for a in _members_pid for b in _members_surv):
                continue
            # A listing whose own model code disagrees with the survivor's
            # (both verified, different boards) is a conflict too.
            _codes = {model_code_key(e.get("model_code"))
                      for e in _members_pid + _members_surv if e.get("model_code")}
            if len(_codes) > 1:
                continue
            for _lk in _code_members.pop(pid, []):
                assignments[_lk] = survivor
                _code_members.setdefault(survivor, []).append(_lk)
            product_meta.pop(pid, None)

    # 6. Vendor packaging conflicts (plan §3.3 — the KSP case), flag only.
    #
    # One vendor occasionally lists a single part twice and labels one copy
    # Box and the other Tray (KSP 340400/340404, both 690 NIS, identical
    # spec tags). Box and Tray are two products and a CPU offer sits where
    # its own vendor's label puts it (audit 2026-11-10 D, owner Q3): equal
    # price and tags, or one shared maker PN, only make the pair suspect, so
    # it goes to the QA page and nothing moves.
    _packaging_cases: list[dict] = []
    if "packaging" in identity.variant_axes("cpu"):
        _vendor_code: dict[tuple[str, str, str], list[dict]] = {}
        for enriched in enriched_listings:
            if enriched.get("category_normalized") != "cpu":
                continue
            code = identity.model_code("cpu", enriched)
            if not code:
                continue
            _vendor_code.setdefault(
                (str(enriched.get("vendor_id")),
                 str(enriched.get("category_normalized")), code),
                [],
            ).append(enriched)

        def _packaging_tag_fingerprint(listing: dict) -> tuple | None:
            """The vendor's own spec tags, minus the ones that name packaging."""
            meta = listing.get("vendor_meta") or {}
            tags = meta.get("tags")
            if not isinstance(tags, dict) or not tags:
                return None
            ignore = ("תכונות", "אריזה", "אריזת מעבד", "packaging", "box",
                      "package", "type")
            return tuple(sorted(
                (str(key), str(value)) for key, value in tags.items()
                if str(key).strip().lower() not in ignore
            )) or None

        def _has_consistent_package_title(listing: dict) -> bool:
            if listing.get("packaging_basis") != "title":
                return False
            stated = listing_title_packaging(listing.get("title_raw") or "")
            return all(part_number_packaging(listing.get(key)) in (None, stated)
                       for key in ("mpn", "vendor_sku"))

        for (vendor, category, code), items in sorted(_vendor_code.items()):
            if len(items) < 2:
                continue
            pairs: list[tuple[dict, dict]] = []
            for index, left in enumerate(items):
                for right in items[index + 1:]:
                    left_pack = identity.variant_values("cpu", left).get("packaging")
                    right_pack = identity.variant_values("cpu", right).get("packaging")
                    if not left_pack or not right_pack or left_pack == right_pack:
                        continue
                    if assignments.get(left["listing_key"]) == assignments.get(
                            right["listing_key"]):
                        continue
                    pairs.append((left, right))
            for left, right in pairs:
                left_pn = left.get("mpn")
                right_pn = right.get("mpn")
                cpu_shared = shared_pns.get("cpu", frozenset())
                left_mfr = (identity.part_number_class(left_pn, left, cpu_shared)
                            == "manufacturer")
                right_mfr = (identity.part_number_class(right_pn, right, cpu_shared)
                             == "manufacturer")
                shared_pn = (
                    left_mfr and right_mfr
                    and identity.part_number_key(left_pn)
                    == identity.part_number_key(right_pn)
                )
                # Two different manufacturer part numbers are two genuine
                # variants of one model — never move either one.
                contradicting_pn = (
                    left_mfr and right_mfr and not shared_pn
                )
                same_price = (
                    left.get("price_ils") is not None
                    and left.get("price_ils") == right.get("price_ils")
                )
                left_tags = _packaging_tag_fingerprint(left)
                right_tags = _packaging_tag_fingerprint(right)
                same_tags = bool(left_tags) and left_tags == right_tags
                corroborated = shared_pn or (same_price and same_tags)
                # Keep the observation and its case ID for review history.
                labelled_variants = not corroborated and all(
                    _has_consistent_package_title(listing) for listing in (left, right))

                if contradicting_pn:
                    reason = "different manufacturer part numbers"
                elif corroborated:
                    reason = ("same part number" if shared_pn else "same price and spec tags") + (
                        ": one label may be wrong; each stays where its own label puts it")
                else:
                    reason = "price/spec tags disagree"
                _packaging_cases.append(_identity_qr_case(
                    category, [left, right],
                    kind="packaging_conflict",
                    pid=assignments.get(left["listing_key"]),
                    extra={
                        "vendor": vendor,
                        "model_code": code,
                        "resolved": False,
                        "reason": reason,
                        **({"auto_resolved": True, "resolution": {
                            "state": "auto_resolved",
                            "reason": "explicit_box_and_tray_titles",
                            "rule": "distinct_cpu_packages",
                        }} if labelled_variants else {}),
                    },
                ))

        # A placement on weak evidence is public too: the retailer's code
        # letter, no packaging at all (Box by default), or a title that beat
        # its own vendor attribute. One case per product.
        _weak_basis = {
            "title_over_attribute": "the title beats its own vendor attribute",
            "retailer_code": "packaging read from the retailer code letter",
            "default": "no packaging stated: Box by default",
        }
        _weak_by_pid: dict[str, list[dict]] = {}
        for enriched in enriched_listings:
            if (enriched.get("category_normalized") == "cpu"
                    and enriched.get("packaging_basis") in _weak_basis
                    and assignments.get(enriched["listing_key"])):
                _weak_by_pid.setdefault(assignments[enriched["listing_key"]], []).append(enriched)
        # Box by default only places a listing. The product still publishes "not
        # stated", so the guess matters only when some listing of the same
        # processor does state Box or Tray and this one could belong there.
        _stated_codes = {identity.model_code("cpu", e) for e in enriched_listings
                         if e.get("category_normalized") == "cpu" and identity.stated_packaging(e)}
        for _pid, _weak in sorted(_weak_by_pid.items()):
            if all(e["packaging_basis"] == "default" and not e.get("packaging_retailer_code")
                   and identity.model_code("cpu", e) not in _stated_codes for e in _weak):
                continue
            _packaging_cases.append(_identity_qr_case(
                "cpu", _weak,
                kind="packaging_conflict", pid=_pid,
                extra={
                    "model_code": identity.model_code("cpu", _weak[0]) or _pid.rsplit(":", 1)[-1],
                    "resolved": False,
                    "reason": "; ".join(
                        f"{e['listing_key']}: {_weak_basis[e['packaging_basis']]}"
                        + (f" (retailer code {e['packaging_retailer_code']} not read as packaging)"
                           if e.get("packaging_retailer_code") else "")
                        for e in _weak),
                    "packaging_basis": {e["listing_key"]: e["packaging_basis"] for e in _weak},
                },
            ))

    # Build product objects (indexed once — was a full listings scan per
    # product, i.e. O(products × listings)).
    products = []
    product_sizes: dict[str, int] = {}
    _by_listing_key = {e["listing_key"]: e for e in enriched_listings}
    _groups: dict[str, list[dict]] = {}
    for _lk, _pid in assignments.items():
        _e = _by_listing_key.get(_lk)
        if _e is not None:
            _groups.setdefault(_pid, []).append(_e)

    for pid, meta in product_meta.items():
        group = _groups.get(pid, [])
        product_sizes[pid] = len(group)

        if not group:
            continue

        offers = [offer_from_listing(e) for e in group]
        offers.sort(
            key=lambda o: (
                o.get("vendor_id", ""),
                o.get("price_ils") is None,
                o.get("price_ils") if o.get("price_ils") is not None else 0,
            )
        )

        category = meta.get("category") or group[0].get("category_normalized", "other")
        # Title-only vote: match_text carries the vendor SKU, and SKUs name
        # whole model lines ("Frozen-Warframe-...") that collide with the
        # air-cooler families — e.g. Thermalright Frozen (AIO) vs ID-Cooling
        # Frozn (air). The per-listing pass already folded any SKU-only
        # signal it trusts into category_normalized; re-voting with the SKU
        # here only reintroduces the collision.
        title_categories = {title_category(e.get("title_raw", "")) for e in group}
        # Product-level backstop: every offer's title re-voted after the
        # per-listing pass, so a stale vendor bucket cannot hold a product
        # in the wrong cooling family (e.g. TMS HydroShift singletons filed
        # as cooler_air before the Hebrew/liquid fixes, or a Plonter air
        # cooler that slipped into aio via one bad title). Only fires when
        # the titled offers unanimously agree — mixed groups keep the
        # matched (MPN/SKU) category.
        _mapped_titles = {
            ("accessories" if tc in ACCESSORY_CATEGORIES else tc)
            for tc in title_categories if tc
        }
        if category in ("case_fan", "cooler_air", "aio", "cooling_other",
                        "accessories") and len(_mapped_titles) == 1:
            _voted = next(iter(_mapped_titles))
            if _voted in ("case_fan", "cooler_air", "aio", "accessories",
                          "cooling_other") and _voted != category:
                category = _voted
        elif category in ("case_fan", "cooling_other"):
            if "aio" in title_categories:
                category = "aio"
            elif "cooler_air" in title_categories:
                category = "cooler_air"
            elif "case_fan" in title_categories:
                category = "case_fan"

        merged_attributes, attribute_conflicts = merge_offer_attributes(group)

        mpns: set[str] = {
            mpn for e in group if (mpn := e.get("mpn"))
        }
        # Dash-variant twins ("90MB1N90-M0EAY0" vs "90MB1N90M0EAY0") match
        # identically via mpn_part_key but compare as 2 raw strings, which
        # left model None. Fold via mpn_part_key; when all compact forms
        # agree, keep the dashed-preferred form (prefer "-", then longest,
        # then lexicographic) so display MPN/model and cellSpec readers see
        # one canonical value.
        mpn_chosen: str | None = None
        if mpns:
            if len(mpns) == 1:
                mpn_chosen = next(iter(mpns))
            else:
                try:
                    compact_forms = {mpn_part_key(m) for m in mpns}
                except Exception:
                    compact_forms = set()
                if len(compact_forms) == 1:
                    def _mpn_rank(m: object) -> tuple[int, int, str]:
                        s = str(m)
                        return (0 if "-" in s else 1, -len(s), s)
                    mpn_chosen = sorted(mpns, key=_mpn_rank)[0]
            if mpn_chosen is not None:
                merged_attributes["mpn"] = mpn_chosen

        # Surface the real manufacturer part number as the product model so
        # the site shows "AK-H81MEL-VS" instead of a vendor-internal id
        # ("126902") or a product-id slug. Attributes' own model (parsed
        # from titles, e.g. "Ryzen 3 4100") wins when present.
        model = meta.get("model") or merged_attributes.get("model")
        if not model and mpn_chosen is not None:
            model = mpn_chosen
        # GTIN/EAN/UPC barcodes are identifiers, not model names — a bare
        # 8/12/13/14-digit number ("4711377465847") must never surface as
        # the SKU line on the site.
        if isinstance(model, str) and re.fullmatch(
                r"\d{8}|\d{12,14}", model.strip()):
            model = None
        # Nor a Hebrew title fragment ("ספק כוח Antec CSK 750 DC +"): the
        # product-level spec merge rejects those, so the top-level copy must
        # too, or the site's SKU/variant logic reads it.
        if isinstance(model, str) and re.search(r"[֐-׿]", model):
            model = mpn_chosen

        if any(e.get("bundle_only") for e in group):
            merged_attributes["bundle_only"] = True

        attributes = {
            **merged_attributes,
            **meta.get("attributes", {}),
        }
        normalize_cpu_legacy_attrs(attributes)

        canonical_name = (
            meta.get("canonical_name")
            or name_from_attributes(category, merged_attributes, group)
            or best_name(group)
        )
        # Vendor spec prose (Plonter's dash-dump title when present): kept
        # only when it adds information beyond the name, so the site payload
        # doesn't pay ~bytes for an echo of the title.
        description = build_description(group)
        if description and len(description) <= len(canonical_name or "") + 30:
            description = None

        product = {
            "product_id": meta.get("product_id", pid),
            "canonical_name": canonical_name,
            "description": description,
            "category": category,
            "brand": meta.get("brand") or next(
                (e.get("brand") for e in group if e.get("brand")),
                None,
            ),
            "model": model,
            "attributes": attributes,
            "matched_by": meta.get("matched_by", "auto"),
            "vendor_count": len({o.get("vendor_id") for o in offers if o.get("vendor_id")}),
            "offers": offers,
        }

        # Cover photo: the best candidate across the group's offers, not the
        # first one that carries any URL. See scraper/image_score.py — an
        # audited 657 TMS covers on disk were 228px listing tiles because
        # "first" won, while the same product page served a 1500px original,
        # and the offer list order is not a quality signal in any case.
        # Deterministic scoring means the pick only moves when the data does.
        # No local-file metrics here on purpose: the matcher must never touch
        # data/images (the download step runs after it).
        image_candidates: list[dict] = []
        for e in group:
            for url in candidate_urls(str(e.get("image_url") or "")):
                image_candidates.append({
                    "url": url,
                    "vendor": e.get("vendor_id"),
                    "in_stock": bool(e.get("in_stock")),
                })
        img = pick_image(image_candidates, category=str(category))
        if img:
            product["image_url"] = img["url"]

        if pid in _naming_flagged:
            attribute_conflicts.setdefault(
                "model_titles", _naming_flagged[pid])
        if attribute_conflicts:
            product["attribute_conflicts"] = attribute_conflicts

        # Duplicate-vendor flag (public): one vendor contributing ≥2 offers
        # with different vendor_skus to the same product (e.g. 1PC Box+Tay
        # twins landing together). Same-SKU dedupe in
        # dedupe_enriched_listings stays unflagged — only genuinely distinct
        # listings trip this.
        collapse_vendor_twins(offers, category)
        dup_vendors: list[str] = []
        by_vendor: dict[str, list[dict]] = {}
        for o in offers:
            by_vendor.setdefault(str(o.get("vendor_id") or ""), []).append(o)
        for vendor, olist in by_vendor.items():
            if not vendor or len(olist) < 2:
                continue
            skus = {str(o.get("vendor_sku") or "").strip() for o in olist}
            if len(skus) > 1:
                dup_vendors.append(vendor)
        if dup_vendors:
            product["duplicate_vendors"] = sorted(dup_vendors)

        # Merge-consistency flag (see tier 4c): same compact MPN, but
        # the offers' titles disagree on the model. Kept merged by
        # decision; surfaced for human review via qa.json.
        if pid in _naming_flagged:
            product["naming_conflict"] = True

        unflagged = sorted(
            str(o.get("listing_key"))
            for o in offers
            if not is_conditional_offer(o)
            and DEAL_PHRASE_RE.search(str(o.get("title_raw") or ""))
        )
        if unflagged:
            product["unflagged_deals"] = unflagged

        product["best_offer"] = choose_best_offer(offers)
        products.append(product)

    # Reference specs are merged by scraper/specs/build.py (Tier 0)
    # inside build_product_specs(); nothing to attach here anymore.
    enrich_products_with_pckombo(products)

    products.sort(key=lambda p: p.get("product_id", ""))

    return {
        "products": products,
        "assignments": assignments,
        "product_sizes": product_sizes,
        # §3.6: old pid -> surviving pid, so product URLs, the saved-build
        # rows (insert-only) and the price-history series keep resolving.
        "pid_aliases": _pid_aliases,
        # §3.5: identity decisions worth a human look (identity_merge,
        # variant_conflict, split_candidate, packaging_conflict).
        "identity_cases": list(_identity_cases) + list(_packaging_cases),
    }


CLEARANCE_TITLE_RE = re.compile(r"^\s*מציאון(?:\s+ועודפים\s*[-–:|]?|\s*[-–:|])\s*")
_PC_SKU_SUFFIX_RE = re.compile(r"-PC$", re.I)


def offer_decoration(offer: dict) -> str | None:
    """How a vendor marks a second listing of a part it already sells.

    ``"bundle"``: the price needs a whole PC (Yahav's ``-PC`` SKU twins).
    ``"clearance"``: KSP/Ivory "מציאון ועודפים" / "מציאון - " outlet listings
    (Ivory sells refurbished parts there). None: plain.
    """
    if is_conditional_offer(offer) or _PC_SKU_SUFFIX_RE.search(str(offer.get("vendor_sku") or "")):
        return "bundle"
    if CLEARANCE_TITLE_RE.search(str(offer.get("title_raw") or "")):
        return "clearance"
    return None


def _offer_code(offer: dict) -> str | None:
    """`identity._listing_code` with the vendor's ``-PC`` decoration removed."""
    mpn = _PC_SKU_SUFFIX_RE.sub("", str(offer.get("mpn") or "").strip())
    if mpn:
        return identity.part_number_key(mpn) or None
    sku = _PC_SKU_SUFFIX_RE.sub("", str(offer.get("vendor_sku") or "").strip())
    return identity.sku_part_number_key(sku) if sku else None


def _twin_rank(offer: dict) -> tuple:
    price = offer.get("price_ils")
    priced = isinstance(price, (int, float))
    return (
        not priced,
        offer_decoration(offer) is not None,
        bool(offer.get("stale")),
        offer.get("in_stock") is not True,
        price if priced else 0,
        str(offer.get("listing_key") or ""),
    )


def collapse_vendor_twins(offers: list[dict], category) -> None:
    """One offer per vendor per part (audit 2026-11-10 P, owner 2026-11-10).

    A vendor's listings inside one product that differ in no identifier (no
    two maker PNs / EANs of one kind, ``-PC`` stripped) and no variant axis
    are one part listed twice: a ``-PC`` whole-PC twin, a clearance copy, or
    a re-listing. The best plain listing stays the offer; every other one
    gets ``alias_of`` = its listing key. Aliases stay in the catalog (and in
    the `duplicate_vendor` QA case) but never set the best offer; the site
    shows their price as a chip on the offer (`site_data._trim_product`).
    """
    by_vendor: dict[str, list[dict]] = {}
    for offer in offers:
        offer.pop("alias_of", None)
        offer.pop("alias_kind", None)
        vendor = str(offer.get("vendor_id") or "")
        # An Eilat-only listing has no regular price to fold into a chip; it
        # stays its own offer (the site shows it as "Eilat only").
        if vendor and not (offer.get("eilat_only") or offer.get("regional_listing")):
            by_vendor.setdefault(vendor, []).append(offer)
    for olist in by_vendor.values():
        if len(olist) < 2:
            continue
        codes: dict[str, set[str]] = {}
        for offer in olist:
            code = _offer_code(offer)
            if code and (kind := identity._code_kind(code, category)):
                codes.setdefault(kind, set()).add(code)
        if any(len(found) > 1 for found in codes.values()):
            continue
        if any(identity.variant_conflict(category, a, b)
               for i, a in enumerate(olist) for b in olist[i + 1:]):
            continue
        # One vendor's titles differing on a colour / lighting / GPU chip
        # word are two items (A2) unless both print one code.
        if any(identity.title_axis_differs(category, a, b)
               and not (_offer_code(a) and _offer_code(a) == _offer_code(b))
               for i, a in enumerate(olist) for b in olist[i + 1:]):
            continue
        primary = min(olist, key=_twin_rank)
        for offer in olist:
            if offer is not primary:
                offer["alias_of"] = primary.get("listing_key")
                offer["alias_kind"] = offer_decoration(offer) or "relisting"


def twin_resolution(category, offers: list[dict]) -> dict:
    """Close a folded pair whose sameness the shop itself states.

    Every folded listing must be marked as an outlet or whole-PC copy, print
    the kept listing's code, or be a CPU with its processor number and package.
    """
    kept = [offer for offer in offers if not offer.get("alias_of")]
    if len(kept) != 1 or len(offers) < 2:
        return {}
    if all(offer is kept[0] or offer_decoration(offer)
           or (_offer_code(offer) and _offer_code(offer) == _offer_code(kept[0]))
           or _proven_same_part(str(category), [offer, kept[0]]) for offer in offers):
        return _auto_resolution("folded_shop_copy", "shop_lists_one_part_twice")
    return {}


def find_cross_product_twin_cases(products: list[dict]) -> list[dict]:
    """`duplicate_vendor` QA cases for vendor twins split across products.

    Same vendor, same code once its ``-PC`` decoration is stripped (codes of
    5+ characters), or same title once the clearance prefix is stripped, but
    two products. Flag only: sellers reuse one title for two parts (a 14600K
    Tray at 1188 and 1938 under one title), so a title never merges.
    """
    keyed: dict[tuple, list[tuple[dict, dict]]] = {}
    for product in products:
        for offer in product.get("offers") or []:
            vendor = str(offer.get("vendor_id") or "")
            if not vendor:
                continue
            decoration = offer_decoration(offer)
            code = _offer_code(offer)
            if code and len(code) >= 5 and decoration:
                keyed.setdefault((vendor, "code", code), []).append((product, offer))
            if decoration == "clearance":
                title = re.sub(r"\s+", " ", CLEARANCE_TITLE_RE.sub("", offer.get("title_raw") or "")).strip().lower()
                keyed.setdefault((vendor, "title", title), []).append((product, offer))
    plain_twins: dict[tuple, list[tuple[dict, dict]]] = {}
    title_keys = {key for key in keyed if key[1] == "title"}
    code_keys = {key for key in keyed if key[1] == "code"}
    for product in products:
        for offer in product.get("offers") or []:
            if offer_decoration(offer):
                continue
            vendor = str(offer.get("vendor_id") or "")
            title = re.sub(r"\s+", " ", offer.get("title_raw") or "").strip().lower()
            code = _offer_code(offer)
            for key in ((vendor, "title", title), (vendor, "code", code)):
                if key in title_keys or key in code_keys:
                    plain_twins.setdefault(key, []).append((product, offer))
    cases: list[dict] = []
    seen: set[frozenset] = set()
    for key in sorted(keyed, key=lambda k: (k[0], k[1], str(k[2]))):
        members = [(product, offer) for product, offer in keyed[key] + plain_twins.get(key, [])
                   if product.get("product_id")]
        pids = sorted({product["product_id"] for product, _ in members})
        if len(pids) < 2:
            continue
        listing_keys = frozenset(o.get("listing_key") for _, o in members)
        if listing_keys in seen:
            continue
        seen.add(listing_keys)
        cases.append({
            "kind": "duplicate_vendor",
            "product_id": pids[0],
            "product_ids": pids,
            "category": members[0][0].get("category"),
            "vendor": key[0],
            "reason": f"same vendor, same {key[1]} without decoration, {len(pids)} products",
            "offers": [
                {
                    "listing_key": o.get("listing_key"),
                    "product_id": p.get("product_id"),
                    "vendor_sku": o.get("vendor_sku"),
                    "title": o.get("title_raw"),
                    "price": o.get("price_ils"),
                }
                for p, o in sorted(members, key=lambda m: str(m[1].get("listing_key")))
            ],
        })
    return cases


def find_duplicate_vendor_cases(products: list[dict]) -> list[dict]:
    """Public QA cases for products with duplicate same-vendor listings.

    One entry per (product, vendor) with ≥2 offers under different
    vendor_skus. Entries carry kind="duplicate_vendor" so the #/qa page can
    filter them; legacy fuzzy entries have no kind and are unaffected.
    """
    cases: list[dict] = []
    for product in products:
        dup_vendors = product.get("duplicate_vendors") or []
        if not dup_vendors:
            continue
        by_vendor: dict[str, list[dict]] = {}
        for o in product.get("offers", []):
            by_vendor.setdefault(str(o.get("vendor_id") or ""), []).append(o)
        for vendor in sorted(dup_vendors):
            olist = by_vendor.get(vendor, [])
            cases.append(
                {
                    "kind": "duplicate_vendor",
                    "product_id": product.get("product_id"),
                    "category": product.get("category"),
                    "vendor": vendor,
                    # collapse_vendor_twins folded them into one offer.
                    "collapsed": sum(1 for o in olist if not o.get("alias_of")) == 1,
                    "offers": [
                        {
                            "listing_key": o.get("listing_key"),
                            "vendor_sku": o.get("vendor_sku"),
                            "title": o.get("title_raw"),
                            "price": o.get("price_ils"),
                            **({"alias_of": o["alias_of"]} if o.get("alias_of") else {}),
                        }
                        for o in olist
                    ],
                }
            )
    return cases


def find_naming_conflict_cases(products: list[dict]) -> list[dict]:
    """Public QA cases for same-MPN products whose offer titles disagree
    on the model (tier-4c flag). One entry per product; same offer shape
    as find_duplicate_vendor_cases plus the conflicting titles, so the
    #/qa page renders both kinds uniformly.
    """
    cases: list[dict] = []
    for product in products:
        if not product.get("naming_conflict"):
            continue
        cases.append(
            {
                "kind": "naming_conflict",
                "product_id": product.get("product_id"),
                "category": product.get("category"),
                "vendor": "",
                "titles": list(
                    (product.get("attribute_conflicts") or {}).get(
                        "model_titles", [])
                ),
                "offers": [
                    {
                        "listing_key": o.get("listing_key"),
                        "vendor_sku": o.get("vendor_sku"),
                        "title": o.get("title_raw"),
                        "price": o.get("price_ils"),
                    }
                    for o in product.get("offers", [])
                ],
            }
        )
    return cases


# --------------------------------------------------------------------------
# Optional fuzzy review suggestions
# --------------------------------------------------------------------------

def extract_critical_attributes(text: str) -> dict:
    """
    Very rough critical attribute extraction.

    This is only used to prevent obvious bad fuzzy merges.
    """
    t = _clean(text).lower()
    compact = re.sub(r"\s+", "", t)

    out: dict = {
        "ddr": None,
        "total_gb": None,
        "speed_mhz": None,
        "wattage": None,
        "pack_size": None,
        "revs": re.findall(r"\b[vr]\d+\b", t),
    }

    m = re.search(r"ddr([3-5])", compact)
    if m:
        out["ddr"] = m.group(1)

    m = re.search(r"(\d+)gb", compact)
    if m:
        out["total_gb"] = m.group(1)

    m = re.search(r"(\d{3,4})mhz", compact)
    if m:
        out["speed_mhz"] = m.group(1)

    m = re.search(r"(\d{3,4})w\b", t)
    if m:
        out["wattage"] = m.group(1)

    m = re.search(r"\b(\d+)\s*(?:pack|pcs|pieces)\b", t)
    if not m:
        m = re.search(r"\bpack of\s*(\d+)\b", t)
    if m:
        out["pack_size"] = m.group(1)

    return out


def _board_wifi_signals(enriched: dict) -> tuple[list[str], bool | None]:
    """Title-only board identity signals for the tier-4c split check.

    Letter-led digit tokens ("B850M", "X870E") plus a WiFi mention flag.
    Title-only on purpose: match_text carries vendor SKU/box codes
    (Intel "BX80715..." vs tray codes) that differ across vendors for
    one chip and must never split a merge. CPU digit-led models
    ("14700K", "5600X") yield no board tokens by construction, so the
    CPU model tier is untouched.
    """
    try:
        up = _clean(enriched.get("title_raw") or "").upper()
    except Exception:
        return [], None
    boards = sorted({
        tok for tok in _MODEL_TOKEN_RE.findall(up)
        if re.match(r"^[A-Z]+\d", tok)
    })
    wifi: bool | None = None
    if re.search(r"\bWI-?FI(\dE?)?\b", up):
        wifi = True
    elif boards:
        wifi = False
    return boards, wifi


def critical_conflict(a: dict, b: dict, *, title_wifi: bool = True) -> bool:
    """Hard spec conflict between two listings (never auto-merge).

    `title_wifi=False` skips only the WiFi-mention test, for pairs whose
    verified model codes already agree (tier 5c): WiFi is part of a
    Gigabyte model ("B650 EAGLE" vs "B650 EAGLE AX"), so equal codes settle
    it, while a retailer's marketing suffix ("X870E Aorus Master WiFi 7"
    vs TMS "X870E AORUS MASTER", the same board) would split them.
    """
    ca = extract_critical_attributes(a.get("match_text", ""))
    cb = extract_critical_attributes(b.get("match_text", ""))

    if ca["ddr"] and cb["ddr"] and ca["ddr"] != cb["ddr"]:
        return True

    if ca["total_gb"] and cb["total_gb"] and ca["total_gb"] != cb["total_gb"]:
        return True

    if ca["speed_mhz"] and cb["speed_mhz"] and ca["speed_mhz"] != cb["speed_mhz"]:
        return True

    if ca["wattage"] and cb["wattage"] and ca["wattage"] != cb["wattage"]:
        return True

    if ca["pack_size"] and cb["pack_size"] and ca["pack_size"] != cb["pack_size"]:
        return True

    if ca["revs"] and cb["revs"] and not set(ca["revs"]) & set(cb["revs"]):
        return True

    # Motherboard form-factor letter ("B850M" vs "B850") and WiFi
    # presence: different boards that must never auto-merge. Title-only
    # signals (see _board_wifi_signals) — the CPU model tier only ever
    # pairs digit-led CPU models, which yield no board tokens.
    ba, wa = _board_wifi_signals(a)
    bb, wb = _board_wifi_signals(b)
    if ba and bb:
        if not set(ba) & set(bb):
            return True
        if title_wifi and wa is not None and wb is not None and wa != wb:
            return True

    return False


def suggest_fuzzy_matches(
    enriched_listings: list[dict],
    manual_path: Path | str | None = None,
    threshold: int = 88,
    exclude_multi_keys: set[str] | None = None,
    assignments: dict[str, str] | None = None,
) -> list[dict]:
    """
    Generate fuzzy match candidates for manual review.

    This does not merge anything automatically.

    Requires:
        pip install rapidfuzz

    If rapidfuzz is not installed, this returns an empty list.
    """
    if fuzz is None:
        return []

    _, _, blocked_pairs = load_manual(manual_path)
    exclude_multi_keys = set(exclude_multi_keys or [])

    buckets: dict[tuple[str, str], list[dict]] = {}

    for enriched in enriched_listings:
        category = enriched.get("category_normalized")
        brand = enriched.get("brand")

        if category in ("other", "", None):
            continue

        # Unknown-brand fuzzy matching is too noisy for Phase 2A.
        if not brand:
            continue

        buckets.setdefault((category, brand), []).append(enriched)

    suggestions = []

    for (category, brand), items in buckets.items():
        if len(items) < 2:
            continue

        for i in range(len(items)):
            for j in range(i + 1, len(items)):
                a = items[i]
                b = items[j]

                a_key = a["listing_key"]
                b_key = b["listing_key"]

                if not a.get("match_text") or not b.get("match_text"):
                    continue

                if (
                    assignments
                    and assignments.get(a_key)
                    and assignments.get(a_key) == assignments.get(b_key)
                ):
                    continue

                # If both are already in multi-vendor merged products, skip.
                if a_key in exclude_multi_keys and b_key in exclude_multi_keys:
                    continue

                if frozenset((a_key, b_key)) in blocked_pairs:
                    continue

                # If both have MPNs and they differ, do not suggest. Compared
                # on the compact key: "MZ-V9P2T0BW" vs "MZV9P2T0BW" is one
                # part number spelled two ways, not a conflict.
                if (a.get("mpn") and b.get("mpn")
                        and mpn_part_key(a["mpn"]) != mpn_part_key(b["mpn"])):
                    continue

                if critical_conflict(a, b):
                    continue

                score = fuzz.token_set_ratio(
                    a.get("match_text", ""),
                    b.get("match_text", ""),
                )

                if score >= threshold:
                    suggestions.append(
                        {
                            "score": int(score),
                            "category": category,
                            "brand": brand,
                            "listing_a": a_key,
                            "listing_b": b_key,
                            "title_a": a.get("title_raw"),
                            "title_b": b.get("title_raw"),
                            "match_text_a": a.get("match_text"),
                            "match_text_b": b.get("match_text"),
                        }
                    )

    suggestions.sort(key=lambda x: -x["score"])
    return suggestions
