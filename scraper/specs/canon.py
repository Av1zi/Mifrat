"""
specs/canon.py — canonical forms for known-value fields.

Vendors spell the same fact many ways ("Full Modular" / "full-modular" /
"yes", "mATX" / "Micro ATX" / "MATX", "gold" / "80+ Gold", "NVMe" / "SSD").
Without one canonical form the filter rail splits a single choice into
three checkboxes — that is exactly the mess this overhaul removes.

Rules:
- Canonicalization is applied *before* type coercion + range/enum checks
  (values.coerce calls canonicalize first).
- A value we cannot recognize confidently is returned unchanged (coercion
  then rejects it) — never guessed.
- Maps are keyed by (category, field name) with a generic fallback, because
  `form_factor` means different things for a board and an SSD.
"""

from __future__ import annotations

import re

from .schema import CHIPSET_INFO
from .text import NUMERIC_SOCKET, clean_text

# --------------------------------------------------------------------------
# Colors
# --------------------------------------------------------------------------

COLOR_WORDS = (
    "black", "white", "silver", "gray", "grey", "charcoal", "blue", "midnight",
    "red", "pink", "purple", "brown", "gold", "titanium", "green", "yellow",
    "orange",
)
_COLOR_DISPLAY = {"grey": "Gray", "charcoal": "Charcoal", "midnight": "Midnight"}

# Israeli vendors write colors in Hebrew ("שחור | כסוף"). Translating the word
# to its English equivalent first means one color vocabulary downstream, and
# `specs.labels` reuses the same table when cleaning Hebrew detail values.
HE_COLOR_WORDS = {
    "שחור": "black", "לבן": "white", "כסוף": "silver", "אפור": "gray",
    "אדום": "red", "כחול": "blue", "ירוק": "green", "ורוד": "pink",
    "כתום": "orange", "צהוב": "yellow", "סגול": "purple", "חום": "brown",
    "זהב": "gold", "טיטניום": "titanium", "שקוף": "transparent",
}


def translate_hebrew_colors(text: str) -> str:
    for hebrew, english in HE_COLOR_WORDS.items():
        if hebrew in text:
            text = text.replace(hebrew, english)
    return text


# Machine-translated Hebrew colour cells: כסף (silver) came through as
# "Money." and חום (brown) as "Heat.", and shipped as colours.
_MISTRANSLATED_COLORS = {"money": "silver", "heat": "brown"}


def canon_color(value) -> str:
    """Recognized color words in a value ('Black / Silver' -> 'Black / Silver').

    A two-tone case really is two colors, so both are kept (canonical order)
    instead of splitting the filter into two extra single-color options.
    """
    text = translate_hebrew_colors(str(value).strip())
    text = re.sub(r"[A-Za-z]+", lambda m: _MISTRANSLATED_COLORS.get(m.group(0).lower(),
                                                                     m.group(0)), text)
    words = re.findall(r"[A-Za-z]+", text.lower())
    found: list[str] = []
    for word in words:
        for color in COLOR_WORDS:
            # Exact word, or the color with a harmless suffix ("silvers",
            # "blackish") — never a substring of a longer word ("greenhouse"
            # is not Green).
            suffix = word[len(color):] if word.startswith(color) else None
            if word == color or suffix in ("s", "es", "ish"):
                display = _COLOR_DISPLAY.get(color, color.title())
                if display not in found:
                    found.append(display)
                break
    if not found:
        return text
    if len(found) == 1:
        return found[0]
    # Every stated color is kept: truncating a three-color cell to two
    # invents a two-tone fact the vendor never claimed.
    return " / ".join(found)


# --------------------------------------------------------------------------
# Brands
# --------------------------------------------------------------------------

# Carried over verbatim from the pre-overhaul extractors (GPU board partners,
# memory lines, cooling/case/PSU/storage brands) so display names don't churn.
BRANDS = {
    "asus": "ASUS", "gigabyte": "Gigabyte", "aorus": "Gigabyte",
    "msi": "MSI", "inno3d": "Inno3D", "inno3": "Inno3D",
    "arktek": "ARKTEK", "zotac": "ZOTAC", "pny": "PNY",
    "sapphire": "Sapphire", "xfx": "XFX", "asrock": "ASRock",
    "palit": "Palit", "gainward": "Gainward", "evga": "EVGA",
    "galax": "GALAX", "kfa2": "KFA2", "leadtek": "Leadtek",
    "maxsun": "Maxsun", "colorful": "Colorful", "powercolor": "PowerColor",
    "nvidia": "NVIDIA", "amd": "AMD", "intel": "Intel",
    # memory
    "g.skill": "G.Skill", "gskill": "G.Skill", "ripjaws": "G.Skill",
    "trident": "G.Skill", "flare": "G.Skill",
    "corsair": "Corsair", "vengeance": "Corsair",
    "kingston": "Kingston", "fury": "Kingston", "beast": "Kingston",
    "hyperx": "Kingston", "samsung": "Samsung", "crucial": "Crucial",
    "ballistix": "Crucial", "micron": "Crucial", "adata": "ADATA", "xpg": "ADATA",
    "teamgroup": "TeamGroup", "t-force": "TeamGroup", "tforce": "TeamGroup",
    "silicon power": "Silicon Power", "siliconpower": "Silicon Power",
    "patriot": "Patriot", "viper": "Patriot", "sk hynix": "SK Hynix",
    "hynix": "SK Hynix", "klevv": "Klevv", "apacer": "Apacer",
    "transcend": "Transcend", "oscoo": "OSCOO", "gloway": "Gloway",
    "thermaltake": "Thermaltake", "timetec": "Timetec", "lexar": "Lexar",
    "geil": "GeIL", "v-color": "V-Color", "vcolor": "V-Color",
    # cooling / cases / power / storage
    "noctua": "Noctua", "be quiet": "be quiet!", "bequiet": "be quiet!",
    "arctic": "ARCTIC", "arctic cooling": "ARCTIC",
    "thermalright": "Thermalright", "deepcool": "DeepCool",
    "cooler master": "Cooler Master", "coolermaster": "Cooler Master",
    "lian li": "Lian Li", "lianli": "Lian Li", "nzxt": "NZXT",
    "fractal design": "Fractal Design", "fractal": "Fractal Design",
    "phanteks": "Phanteks", "montech": "Montech", "antec": "Antec",
    "seasonic": "Seasonic", "super flower": "Super Flower", "fsp": "FSP",
    "silverstone": "SilverStone", "chieftec": "Chieftec", "gigant": "Gigant",
    "sandisk": "SanDisk", "seagate": "Seagate",
    "western digital": "Western Digital", "wd": "Western Digital",
    "toshiba": "Toshiba", "hiksemi": "Hiksemi", "netac": "Netac",
    "kingbank": "KingBank", "sapphire tech": "Sapphire",
}


def canon_brand(value) -> str:
    text = str(value).strip()
    key = re.sub(r"\s+", " ", text.lower())
    if key in BRANDS:
        return BRANDS[key]
    inner = re.sub(r"[^a-z0-9 ]", "", key)
    if inner in BRANDS:
        return BRANDS[inner]
    return text


_CHIP_MAKERS = {"nvidia": "NVIDIA", "amd": "AMD", "ati": "AMD", "intel": "Intel"}


def canon_chip_maker(value) -> str:
    """'nVidia' / 'NVIDIA Corporation' / 'AMD, Inc.' -> the one spelling per maker."""
    text = str(value).strip()
    word = re.match(r"[A-Za-z]+", text)
    if word and word.group(0).lower() in _CHIP_MAKERS:
        return _CHIP_MAKERS[word.group(0).lower()]
    return text


# --------------------------------------------------------------------------
# Form factors (per category: the same field name means different things)
# --------------------------------------------------------------------------

_MB_FORM_FACTORS = {
    "atx": "ATX", "eatx": "EATX", "e-atx": "EATX", "xl-atx": "XL-ATX",
    "matx": "Micro-ATX", "m-atx": "Micro-ATX", "micro-atx": "Micro-ATX",
    "micro atx": "Micro-ATX", "microatx": "Micro-ATX", "uatx": "Micro-ATX",
    "itx": "Mini-ITX", "mini-itx": "Mini-ITX", "mini itx": "Mini-ITX",
    "mini-dtx": "Mini-DTX", "thin mini-itx": "Thin Mini-ITX",
    "ssi-eeb": "SSI-EEB", "ssi eeb": "SSI-EEB", "eeb": "SSI-EEB",
    "ssi-ceb": "SSI-CEB", "ssi ceb": "SSI-CEB", "ceb": "SSI-CEB",
}


# A known form factor leading a longer cell ("ATX – 243.84 × 304.8",
# "micro-ATX Form Factor9.6 inch x 8.7 inch"): the leading token is the fact.
_MB_FORM_FACTOR_LEAD = re.compile(
    r"^(extended atx|e-?atx|xl-atx|micro[- ]?atx|m-?atx|thin mini-itx|mini[- ]?itx|atx|ssi[- ](?:ceb|eeb)|ceb|eeb)"
    r"(?![a-z0-9-])")


def canon_form_factor_mb(value) -> str:
    key = re.sub(r"\s+", " ", str(value).strip().lower()).replace("_", "-")
    if key in _MB_FORM_FACTORS:
        return _MB_FORM_FACTORS[key]
    # "ATX/EATX", "ATX / E-ATX": two form factors in one cell are no single
    # value; returned whole, the enum refuses it (review 2, 2026-11-12).
    if re.search(r"\s*[/|,]\s*(?:extended atx|e-?atx|xl-atx|micro|m-?atx|mini|itx|atx|ssi|ceb|eeb)",
                 key):
        return str(value).strip()
    lead = _MB_FORM_FACTOR_LEAD.match(key)
    if lead:
        token = lead.group(1)
        return _MB_FORM_FACTORS.get(token, "EATX" if token == "extended atx" else str(value).strip())
    return str(value).strip()


_STORAGE_FORM_FACTORS = {
    "m.2": "M.2", "m2": "M.2", "m.2 2280": "M.2-2280", "m2 2280": "M.2-2280",
    "m.2-2280": "M.2-2280", "m2-2280": "M.2-2280", "2.5": '2.5"', '2.5"': '2.5"',
    "2.5 inch": '2.5"', "3.5": '3.5"', '3.5"': '3.5"', "3.5 inch": '3.5"', "u.2": "U.2",
    "u.3": "U.3", "pcie add-in card": "PCIe Add-In Card", "aik": "PCIe Add-In Card",
}


def canon_storage_form_factor(value) -> str:
    # Curly inch quotes (” from vendor CMSs) must not fork the filter value.
    key = re.sub(r"\s+", " ", str(value).strip().lower()).replace("”", '"').replace("“", '"')
    return _STORAGE_FORM_FACTORS.get(key, str(value).strip())


# Vendor pages print the manufacturer inside the lineup name ("AMD EPYC",
# "Intel Core i5"); the site's `series` facet is vendor-free ("EPYC",
# "Core i5"), so a TMS detail row must not fork the filter into two entries.
_SERIES_VENDOR_WORDS = ("AMD", "INTEL", "NVIDIA", "ASUS", "MSI", "GIGABYTE",
                        "ASROCK", "ASROCK RACK")


def canon_series(value) -> str:
    text = re.sub(r"\s+", " ", str(value).strip())
    # Longest prefix first: "ASROCK RACK" must win over "ASROCK", or the
    # series keeps a dangling "Rack".
    for word in sorted(_SERIES_VENDOR_WORDS, key=len, reverse=True):
        if text.upper().startswith(f"{word} "):
            return text[len(word) + 1:].strip()
    return text


def canon_form_factor_memory(value) -> str:
    key = str(value).strip().lower()
    if "so" in key and "dimm" in key:
        return "SO-DIMM"
    if "dimm" in key:
        return "DIMM"
    return str(value).strip()


FIELD_FORM_FACTOR = {
    "motherboard": canon_form_factor_mb,
    "storage": canon_storage_form_factor,
    "memory": canon_form_factor_memory,
}

# --------------------------------------------------------------------------
# Enums
# --------------------------------------------------------------------------

_PSU_TYPE_CANON = {
    "atx": "ATX", "atx12v": "ATX", "sfx": "SFX", "sfx-l": "SFX-L", "sfxl": "SFX-L",
    "tfx": "TFX", "flex atx": "Flex ATX", "flex": "Flex ATX",
    "micro atx": "Micro ATX", "matx": "Micro ATX", "mini itx": "Mini ITX",
    "1u": "1U", "2u": "2U",
}


def canon_psu_type(value) -> str:
    key = re.sub(r"\s+", " ", str(value).strip().lower())
    # ATX12V is the ATX form factor, including a printed spec revision.
    if re.fullmatch(r"atx\s*(?:ps/2|12v)(?:\s+(?:version\s+)?\d+(?:\.\d+)*)?", key):
        return "ATX"
    return _PSU_TYPE_CANON.get(key, str(value).strip())


_EFFICIENCY_CANON = {
    "white": "80+ White", "80+ white": "80+ White", "80plus white": "80+ White",
    "bronze": "80+ Bronze", "80+ bronze": "80+ Bronze", "80plus bronze": "80+ Bronze",
    "silver": "80+ Silver", "80+ silver": "80+ Silver", "80plus silver": "80+ Silver",
    "gold": "80+ Gold", "80+ gold": "80+ Gold", "80plus gold": "80+ Gold",
    "platinum": "80+ Platinum", "80+ platinum": "80+ Platinum",
    "80plus platinum": "80+ Platinum",
    "titanium": "80+ Titanium", "80+ titanium": "80+ Titanium",
    "80plus titanium": "80+ Titanium",
    # The base certification with no tier word is the one called "White".
    "80+": "80+ White", "80+ plus": "80+ White", "80+ standard": "80+ White",
}

# The tier word inside a longer certification blob ("80 PLUS Gold (according
# to manufacturer, 115V)"). Requires the 80 PLUS lead so a bare "platinum"
# (a legit spelling on its own) still takes the plain-key path.
_EFFICIENCY_TIER_RE = re.compile(
    r"\b80\s?\+?\s*(?:plus\s*)?[®™]?\s*(white|bronze|silver|gold|platinum|titanium)\b", re.I)


def canon_efficiency(value) -> str:
    text = re.sub(r"\s+", " ", str(value).strip())
    # Vendor typo in the explicitly named 80 PLUS grade, not a new rating.
    text = re.sub(r"\bplatinium\b", "Platinum", text, flags=re.I)
    # "80 PLUS Gold (according to manufacturer, 115V), ETA-Gold (…)" — Plonter
    # wraps the tier in vendor commentary; the tier word is the fact.
    tier = _EFFICIENCY_TIER_RE.search(text)
    if tier:
        return _EFFICIENCY_CANON.get(tier.group(1).lower(), text)
    key = text.lower()
    # A bare "80" is a number, not the 80 PLUS mark: it needs "+" or "plus".
    if re.fullmatch(r"80", key):
        return text
    key = re.sub(r"^80\s?\+?\s*", "80+ ", key).strip() if key.startswith("80") else key
    return _EFFICIENCY_CANON.get(key, text)


def canon_modular(value) -> str:
    """'Full Modular' -> 'full'. A bare 'modular'/'yes' is genuinely
    ambiguous (could be semi), so it stays as-is and fails the enum check
    rather than inventing a fact."""
    key = str(value).strip().lower()
    if key.startswith("full"):
        return "full"
    if key.startswith("semi"):
        return "semi"
    # Word-boundary negatives only: "nominal" must not read as "no".
    if key in ("no", "false", "0") or key.startswith(("no ", "no-", "non ", "non-")):
        return "no"
    return str(value).strip()


_PACKAGING_CANON = {
    "box": "boxed", "boxed": "boxed", "retail": "boxed",
    "tray": "tray", "oem": "oem", "bulk": "bulk", "mpk": "tray",
}


def canon_packaging(value) -> str:
    key = str(value).strip().lower()
    if key in _PACKAGING_CANON:
        return _PACKAGING_CANON[key]
    # Word-boundary facts only (never substrings: "toolbox" is not boxed),
    # and a negated claim ("לא בשקית") or two competing claims ("Boxed
    # (Tray)") stay unchanged for the enum check to refuse — canon.py never
    # guesses between stated alternatives.
    if re.search(r"(^|\s)(לא|ללא)\s", key):
        return str(value).strip()
    found = set()
    if re.search(r"\b(box|boxed|boxes|retail)\b", key):
        found.add("boxed")
    if re.search(r"\b(tray|oem|mpk)\b", key):
        found.add("tray")
    if re.search(r"\bbulk\b", key) or "בשקית" in key:
        found.add("bulk")
    if len(found) == 1:
        return found.pop()
    return str(value).strip()


_STORAGE_TYPE_CANON = {
    "ssd": "SSD", "nvme": "SSD", "nvme ssd": "SSD", "m.2": "SSD",
    "hdd": "HDD", "hard drive": "HDD", "hard disk": "HDD",
    "sshd": "Hybrid", "hybrid": "Hybrid",
}

# TMS case drive-bay shorthand: "2+2" = 2 dedicated + 2 shared bays -> 4
# (a bay sold as shared can still take a drive, so the sum is the fact).
_BAY_SUM_RE = re.compile(r"^(\d)\s*\+\s*(\d)$")


def canon_bay_count(value):
    if isinstance(value, str):
        match = _BAY_SUM_RE.match(value.strip())
        if match:
            return int(match.group(1)) + int(match.group(2))
    return value


def canon_storage_type(value) -> str:
    key = re.sub(r"\s+", " ", str(value).strip().lower())
    if key in _STORAGE_TYPE_CANON:
        return _STORAGE_TYPE_CANON[key]
    # Hybrid first: "Hybrid SSD" / "NVMe hybrid drive" are Hybrid drives,
    # and an ssd-substring test first would silently make them plain SSDs.
    if "sshd" in key or "hybrid" in key:
        return "Hybrid"
    if "ssd" in key or "nvme" in key:
        return "SSD"
    if "hdd" in key or "hard" in key:
        return "HDD"
    return str(value).strip()


def canon_storage_interface(value) -> str:
    """Vendor interface strings: expand truncated tokens, keep real ones
    ("M.2 PCIe 5.0 x4") untouched so the precise form survives."""
    text = re.sub(r"\s+", " ", str(value).strip())
    # Vendors/datasets print the PCIe lane suffix as "X4"/"X16"; keep one form.
    text = re.sub(r"\bX(\d+)\b", r"x\1", text)
    low = text.lower()
    if low in ("nvm", "nvme", "m.2 nvme", "m2 nvme"):
        return "NVMe"
    if low in ("sata", "sata iii", "sata 6gb/s", "sata 6.0 gb/s", "sata3"):
        return "SATA 6.0 Gb/s"
    # Plain SATA III / 6Gb/s with stray or unbalanced parentheses
    # ("(SATA 6Gb/s (SATA III", "SATA III (6Gb/s)", "SATA III 6Gbps"). An M.2
    # or PCIe/NVMe mention means a different interface, so leave those alone.
    if (re.match(r"^[\s(]*sata\b", low)
            and not re.search(r"m\.?2|pci|nvme|usb", low)
            and re.search(r"6\s*(?:\.0)?\s*gb|sata\s*(?:iii|3)\b", low)):
        return "SATA 6.0 Gb/s"
    if low in ("pcie", "pci-e", "pci express"):
        return "PCIe"
    if low in ("sas",):
        return "SAS"
    return text


def canon_memory_type(value) -> str:
    # Two stated generations ("DDR4/DDR5", "supports DDR5 and DDR4") are
    # ambiguous for a single-valued field: unchanged, so the enum refuses
    # it instead of silently keeping the first hit.
    gens = {m.group(1) for m in re.finditer(r"DDR\s?([345])", str(value), re.I)}
    if len(gens) == 1:
        return f"DDR{gens.pop()}"
    return str(value).strip()


# A socket TOKEN anywhere in the value is the socket; everything else in the
# string is packaging noise. AMD prints the socket name first and its physical
# package second ("AMD AM5 (LGA1718)"), so parentheticals are dropped before
# the search — reading them produced phantom sockets (LGA1718, LGA6096) that
# ranked among the most common CPU sockets on the site.
# The lookahead (not \b) closes the token so "FM2+" keeps its plus sign.
_SOCKET_TOKEN_RE = re.compile(
    r"\b(sTRX\d+|sWRX\d+|sTR\d+|STRX\d+|SWRX\d+|STR\d+|TRX\d+|TR\d|"
    r"SP\d+|AM\d\+?|FM\d\+?|LGA\s?\d{3,4}|BGA\d+|PGA\d+|G\d{1,2})(?![A-Za-z0-9])",
    re.I,
)
_SOCKET_FILLER_RE = re.compile(
    r"\b(?:SOCKET|SOC\w*|CPU|AMD|INTEL|ASUS|MSI|GIGABYTE|ASROCK|BIOSTAR)\b",
    re.I,
)
# "LGA2011-3" vs "LGA2011-0" are different platforms (DDR4 vs DDR3).
# No leading \b: it must also match the canonical "LGA2011-3" (where the
# digit run follows a letter), or canonicalizing twice would erase the suffix.
_SOCKET_LGA_VARIANT_RE = re.compile(r"(?:LGA\s?)?(\d{4})\s*-\s*(\d)\b", re.I)
_SOCKET_ALIASES = (("STRX", "sTRX"), ("STR", "sTR"), ("SWRX", "sWRX"))


def _canon_socket_token(raw: str) -> str:
    text = re.sub(r"\s+", "", raw).upper()
    for alias, display in _SOCKET_ALIASES:
        if text.startswith(alias):
            return display + text[len(alias):]
    return text


def _drop_parentheses(text: str) -> str:
    """Replace each "(...)" with a space. A plain scan: the regex for this
    retries from every "(" when none is closed."""
    out: list[str] = []
    pos = 0
    while (start := text.find("(", pos)) >= 0 and (end := text.find(")", start)) >= 0:
        out += (text[pos:start], " ")
        pos = end + 1
    return "".join(out) + text[pos:]


def canon_socket(value) -> str:
    """One spelling per socket: 'AMD AM5 (LGA1718)' -> 'AM5', '1851' -> 'LGA1851'.

    Unknown tokens return '' (the fact is dropped downstream): vendors print
    splinters and typos ('\\\\ 1954', a cut fragment, not a socket), and a
    wrong socket on the product page is worse than none. The Intel 115X
    family shorthand ('115X', 'LGA 115X', 'LGA115X') converges to 'LGA115X'.
    """
    text = re.sub(r"\s+", " ", str(value).strip()).upper()
    if not text:
        return text
    # A manufacturer-stated soldered processor has no interchangeable
    # socket. Keep that explicit answer instead of presenting a missing fact.
    if re.fullmatch(r"(?:ON[- ]?BOARD|SOLDERED)(?:\s*\(SOLDERED\))?", text):
        return "On-board"
    prefix = ""
    count = re.match(r"^(\d)\s*X\s+", text)
    if count:
        # "2 x LGA2011" is a dual-socket board, a different slot than LGA2011.
        prefix = f"{count.group(1)} x "
        text = text[count.end():]
    text = _SOCKET_FILLER_RE.sub(" ", _drop_parentheses(text))
    text = re.sub(r"\s+", " ", text).strip()
    # "LGA2011-v3" / "LGA 2011 v3" / "LGA2011V3" are Intel's names for the
    # canonical LGA2011-3 (review 2, 2026-11-12: the v3 was dropped).
    text = re.sub(r"\b(?:LGA\s?)?2011 ?-? ?V3\b", "LGA2011-3", text)
    text = re.sub(r"\bLGA\s?115\s?X\b", "LGA115X", text)
    text = re.sub(r"\b115\s?X\b", "LGA115X", text)
    if re.search(r"\bLGA115X\b", text):
        return prefix + "LGA115X"
    variant = _SOCKET_LGA_VARIANT_RE.search(text)
    if variant and variant.group(1) in NUMERIC_SOCKET:
        return f"{prefix}LGA{variant.group(1)}-{variant.group(2)}"
    token = _SOCKET_TOKEN_RE.search(text)
    if token:
        return prefix + _canon_socket_token(token.group(1))
    digits = re.search(r"\b(\d{3,4})\b", text)
    if digits and digits.group(1) in NUMERIC_SOCKET:
        return prefix + NUMERIC_SOCKET[digits.group(1)]
    return ""


def canon_socket_list(value) -> list[str]:
    """Cooler socket lists are sold as groups ('1150/1151/1155/1156/1200',
    'AM2/AM2+/AM3/AM3+'). Split them so the compatibility filter offers one
    entry per real socket instead of a dozen vendor groupings."""
    parts = [str(part) for part in value] if isinstance(value, (list, tuple)) else [str(value)]
    out: list[str] = []
    for part in parts:
        for piece in re.split(r"[/,;|]|\s\s", part):
            piece = piece.strip()
            if not piece:
                continue
            socket = canon_socket(piece)
            if socket and socket not in out:
                out.append(socket)
    return out


# Vendor prefixes glued onto a chipset token (Plonter prints "AMDB850",
# "INTELB760"). Stripped only when the remainder is a known chipset, so a
# genuine token is never mangled.
_CHIPSET_VENDOR_PREFIXES = ("AMDRYZEN", "AMDPROM", "AMD", "INTEL", "ASUS", "MSI")


def _chipset_candidates(text: str):
    """Ordered candidate readings of a normalized chipset token."""
    yield text
    # Strip a form-factor/suffix letter the vendor glued on ("B760M" -> B760).
    if len(text) > 3:
        yield text[:-1]
    for prefix in _CHIPSET_VENDOR_PREFIXES:
        if text.startswith(prefix) and len(text) > len(prefix):
            rest = text[len(prefix):]
            yield rest
            if len(rest) > 3:
                yield rest[:-1]


def canon_chipset(value) -> str:
    # Soldered mobile platforms print "SoC (System-on-Chip)" instead of a
    # chipset code — that IS the honest value (no socketed PCH exists),
    # and compacting it to SOCSYSTEMONCHIP only fed the shape rejector.
    if re.search(r"\bSoC\b|System\s*-?\s*on\s*-?\s*Chip", str(value), re.I):
        return "SoC"
    text = re.sub(r"[^A-Za-z0-9]", "", str(value)).upper()
    for candidate in _chipset_candidates(text):
        if candidate in CHIPSET_INFO:
            return candidate
    # Vendors concatenate the supported-chipset list into one cell
    # ("AMDB850AMDX670", "INTELH810INTELH610", "Z890INTELZ890",
    # "C612PCH", "B760EXPRESS"). Split on the glued brand/suffix words and
    # take the first segment that is a known chipset — a board carries one,
    # and vendors list the board's own chipset first.
    segments = re.split(r"AMD|INTEL|ASUS|MSI|EXPRESS|PCH|CHIPSET", text)
    for segment in segments:
        for candidate in _chipset_candidates(segment):
            if candidate in CHIPSET_INFO:
                return candidate
    return text


def canon_wireless(value) -> str:
    """Board wireless: 'yes'/'no' become 'Yes'/'No'; standards are kept.

    "No" rather than "None" for the same reason as canon_lighting: "none" is
    a values.coerce placeholder, so a canonical "None" was re-read as "no
    data" and every board that reports no wireless shipped a null row.
    """
    text = str(value).strip()
    low = text.lower()
    # Negations outrank the standard they negate ("No Wi-Fi 6" is No, and
    # "no wifi" is No, not a forked spelling of it).
    if low in ("no", "n", "false", "0", "none", "without") or re.match(
            r"(no|not|without)(\s|-|$)", low):
        return "No"
    match = re.search(r"wi-?fi\s?([67])(e)?(?![0-9])", low)
    if match:
        return f"Wi-Fi {match.group(1)}{(match.group(2) or '').upper()}"
    if low in ("yes", "y", "true", "1", "wifi", "wi-fi", "wireless"):
        return "Yes"
    return text


# --------------------------------------------------------------------------
# GPU chipsets
# --------------------------------------------------------------------------

# The reference data spells a GPU chip PCPP-style ("GeForce RTX 5070",
# "Radeon RX 9070 XT", "RTX A4000"); vendors spell the same chip
# "GEFORCE RTX5070", "RTX 5070" or "NVIDIA GeForce RTX 5070". Without one
# canonical form the filter rail showed three separate chips for one part.
_GPU_FAMILY = {
    "RTX": "GeForce RTX", "GTX": "GeForce GTX", "GTS": "GeForce GTS",
    "GT": "GeForce GT", "MX": "GeForce MX",
    "RX": "Radeon RX", "HD": "Radeon HD",
    "R9": "Radeon R9", "R7": "Radeon R7", "R5": "Radeon R5",
    "RADEON": "Radeon", "ARC": "Arc", "QUADRO": "Quadro",
    "TESLA": "Tesla", "FIREPRO": "FirePro",
}
# Pro/compute parts stay prefixless in the reference data: "RTX A4000".
_GPU_PREFIXLESS_RE = re.compile(r"^(?:A\d{3,4}|PRO\b|(?:2000|4000|4500|5000|5880|6000)\b|T\d{1,2}\b|GV\s?\d|M\s?\d{4})", re.I)
# "RTX A 4000"/"R9 Nano" style: re-glue a single-letter model prefix that the
# letter/digit split above pulled apart.
_GPU_SINGLE_LETTER_RE = re.compile(r"\b([A-Z]) (\d{1,4})(?![0-9A-Za-z])")
_GPU_WORD_CASE = {"TI": "Ti", "ADA": "Ada", "SUPER": "Super", "MAX-Q": "Max-Q", "NANO": "Nano",
                  "PRO": "Pro", "SE": "SE", "XT": "XT", "XTX": "XTX",
                  "GRE": "GRE", "OC": "OC", "LP": "LP", "D": "D", "G": "G"}
_GPU_VENDOR_WORDS = ("NVIDIA", "GEFORCE", "AMD", "ATI", "INTEL", "VGA")


def canon_gpu_chipset(value) -> str:
    text = re.sub(r"[^A-Za-z0-9.+\- ]", " ", str(value)).upper()
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return str(value).strip()
    if re.search(r"\bR\s?9700\b", text):
        # AMD's 2025 workstation card, not a Radeon R9 with a glued "700".
        return "Radeon AI Pro R9700"
    if re.search(r"\bRTX\s?2000(?:\s+ADA(?:\s+GENERATION)?)?$", text):
        return "RTX 2000 Ada"  # the only RTX 2000 NVIDIA sold before the PRO line
    for word in _GPU_VENDOR_WORDS:
        if text.startswith(word + " "):
            text = text[len(word) + 1:].strip()
    # Glued model numbers: "RTX5070" -> "RTX 5070", "RX9070XT" -> "RX 9070 XT".
    text = re.sub(r"(?<=[A-Z]{2})(?=\d)", " ", text)
    # Split a glued suffix ("RX9070XT" -> "RX 9070 XT") but never a VRAM
    # suffix ("GTX 1060 6GB" stays one token).
    text = re.sub(r"(?<=\d)(?=(?:TI|SUPER|XTX|XT|GRE|SE)\b)", " ", text)
    text = _GPU_SINGLE_LETTER_RE.sub(r"\1\2", text)
    text = re.sub(r"\s+", " ", text).strip()
    # Anything that still looks like a listing dump (a second brand word, five
    # tokens, no model number) is left alone so validation can drop it.
    if len(text) > 32 or not re.search(r"\d", text) or len(text.split()) > 5:
        return str(value).strip()
    if any(re.search(rf"\b{word}\b", text) for word in _GPU_VENDOR_WORDS):
        return str(value).strip()
    words = text.split()
    head, model_words = words[0], words[1:]
    family = _GPU_FAMILY.get(head)
    if family is None:
        # A family token with the model glued on ("RTXA4000" -> RTX + A4000).
        for key in sorted(_GPU_FAMILY, key=len, reverse=True):
            if head.startswith(key) and len(head) > len(key):
                family, model_words = _GPU_FAMILY[key], [head[len(key):]] + model_words
                head = key
                break
    if family is None:
        return text
    model = " ".join(_GPU_WORD_CASE.get(word, word) for word in model_words)
    model = _GPU_SINGLE_LETTER_RE.sub(r"\1\2", model)
    if not model or len([word for word in model.split() if word.isdigit()]) > 2:
        return str(value).strip()
    if _GPU_PREFIXLESS_RE.match(model):
        # Pro/compute parts keep the reference spelling: "RTX A4000", not
        # "GeForce RTX A4000".
        return f"{head} {model}"
    return f"{family} {model}"


_PCIE_GEN_RE = re.compile(r"\bPCI\s*-?\s*E(?:x(?:press)?)?(?![a-z]|(?<=x)\d)\W*(?:gen\W*)?([1-6])(?:\.\d)?\b", re.I)
_PCIE_GEN_LAST_RE = re.compile(r"\bPCI\s*-?\s*E(?:x(?:press)?)?\s*x\d{1,2}\s+([1-6])\.\d\b", re.I)
_PCIE_LANES_RE = re.compile(r"(?<![a-z0-9])[x\u00d7]\s?(1|2|4|8|16)(?![\d.])", re.I)


def canon_gpu_interface(value) -> str:
    """One spelling for the card's bus: 'PCI Express\u00ae Gen 5 x16' and
    'PCI-Express 5.0 \u00d716' -> 'PCIe 5.0 x16'. The generation is required, the
    lane count only when printed, and 'uses x8' (wired narrower than the slot)
    is kept. Anything else is returned as it came."""
    text = " ".join(str(value).split())
    generation = _PCIE_GEN_LAST_RE.search(text) or _PCIE_GEN_RE.search(text)
    if not generation or re.search(r"thunderbolt|usb", text, re.I):
        return text
    out = f"PCIe {generation.group(1)}.0"
    used = re.search(r"\(?uses\s+x(\d{1,2})\)?", text, re.I)
    lanes = _PCIE_LANES_RE.search(text[:used.start()] if used else text)
    if lanes:
        out += f" x{lanes.group(1)}"
        if used:
            out += f" (uses x{used.group(1)})"
    return out


def canon_gpu_memory_type(value) -> str:
    match = re.search(r"(G?DDR\dX?|HBM\d?)", str(value), re.I)
    return match.group(1).upper() if match else str(value).strip()


def canon_lighting(value) -> str:
    """Lighting presence is not a control standard: 'yes' stays 'Yes'.

    Only an explicit addressable designation becomes ARGB. A generic
    affirmative can be refined by a source that actually states the type.

    The negative form is "No", NOT "None": values.coerce drops anything the
    placeholder table lists (and "none" is one of them) right after
    canonicalization, so a canonical "None" was silently re-read as "no data"
    — 101 fan products lost their recorded "ללא תאורה" to that collision, and
    every lighting field in the catalog was missing its negative rows.
    """
    low = str(value).strip().lower()
    if low in ("yes", "y", "true", "1"):
        return "Yes"
    # 1PC appends the plug: "ARGB 5 V, 3 פינים".
    if low in ("argb", "addressable rgb") or re.fullmatch(r"argb\s*5\s*v[\s,]*(?:3\D*)?", low):
        return "ARGB"
    if low in ("no", "n", "false", "0", "none", "without", "non-rgb"):
        return "No"
    return str(value).strip()


def canon_opengl(value) -> str:
    """'OpenGL(R) 4.6' / 'OpenGL4.6' -> '4.6' (the field is the bare version)."""
    match = re.search(r"(\d+(?:\.\d+)?)", str(value))
    return match.group(1) if match else str(value).strip()


def canon_integrated_graphics(value) -> str:
    """CPU iGPU: every spelling of "there is none" becomes "No".

    "No" for the same reason as canon_lighting (a canonical "None" is a
    values.coerce placeholder and was re-read as "no data"). The catalog
    carried both "no" and "No" until Oct 2026 - two filter options for one
    fact.
    """
    low = str(value).strip().lower()
    if low in ("no", "n", "false", "0", "none", "without", "n/a", "no graphics",
               "no igpu", "discrete only"):
        return "No"
    return str(value).strip()


def canon_speed_string(generation: int | str | None, mhz: int | float | None) -> str | None:
    """PCPP-style memory speed label: (5, 6000) or ("DDR5", 6000) -> 'DDR5-6000'."""
    if not mhz:
        return None
    if generation is None:
        return None
    if isinstance(generation, str):
        match = re.search(r"([345])", generation)
        if not match:
            return None
        digit = match.group(1)
    else:
        digit = str(int(generation))
    return f"DDR{digit}-{int(mhz)}"


# "דור 14" / "Generation 4" / "Gen 3" -> "Gen N". Intel Core Ultra's
# "Series N" is a different lineup axis, not legacy Core generation N.
# The explicit label is required; a bare number is not generation evidence.
_GENERATION_RE = re.compile(r"(?:\u05d3\u05d5\u05e8|generation|gen)\s*(\d{1,2})\b",
                             re.I)
_SERIES_NUMBER_RE = re.compile(r"\bseries\s*(\d{1,2})\b", re.I)

# "650W - 1100W" -> "650-1100W" (one shape for the series range column).
_WATTAGE_RANGE_RE = re.compile(
    r"(\d{2,4})\s*w\s*(?:-|\u2013|\u2014|to)\s*(\d{2,4})\s*w", re.I)


def canon_generation(value) -> str:
    """Canonical labels without conflating Core Ultra series with Core gens."""
    text = str(value or "").strip()
    series = _SERIES_NUMBER_RE.search(text)
    if series:
        prefix = "Ultra Series" if re.search(r"\bUltra\b", text, re.I) else "Series"
        return f"{prefix} {int(series.group(1))}"
    match = _GENERATION_RE.search(text)
    if match:
        return f"Gen {int(match.group(1))}"
    return text


def canon_wattage_range(value) -> str:
    """The series' wattage span as one comparable string (never a rating)."""
    text = str(value or "").strip()
    match = _WATTAGE_RANGE_RE.search(text)
    if match:
        low, high = sorted((int(match.group(1)), int(match.group(2))))
        return f"{low}-{high}W"
    return text


def canon_cpu_model(value) -> str:
    """The canonical CPU model name, from any spelling a vendor printed.

    The title resolver already reduces every title to one form through
    `cpu_model()` ('AMD Ryzen 7 7800X3D Gaming Processor' -> 'Ryzen 7
    7800X3D'), but a vendor detail row (Ivory's "דגם" cell) reaches the
    merge unnormalized and can outrank the title fact — shipping the
    raw string on the site and failing the golden check. Running the SAME
    chain here means both sources converge on one name, so which fact wins
    stops mattering.

    A value the chain cannot parse (an MPN like '100-000000910', a
    numberless lineup name like 'AMD Ryzen 9 Processor') passes through
    unchanged — merge.py's part-number preference still needs to see it.
    """
    # Imported here: title_parse imports this module at import time.
    from .resolvers.title_parse import cpu_model

    text_value = clean_text(value)
    if not text_value:
        return value
    _, model = cpu_model(text_value)
    return model or value



# Generic field-name rules (applied for every category unless overridden).
_TOWER_RE = re.compile(r"\b(full|super|mid|midi|mini|micro)[\s-]*tower\b", re.I)
_TOWER_LABEL = {"full": "Full Tower", "super": "Full Tower", "mid": "Mid Tower",
                "midi": "Mid Tower", "mini": "Mini Tower", "micro": "Mini Tower"}


def canon_case_type(value):
    """One spelling per tower class: 'Mid tower' / 'Mid-Tower' / 'Midi Tower'
    / 'ATX Mid Tower' -> 'Mid Tower'; a micro tower is a mini tower class.
    "Micro ATX Tower" names a board size plus "tower", so it reads as a mini
    tower too. Rack heights, SFF and board-size-only values pass through."""
    text = str(value)
    if re.search(r"micro[\s-]*atx[\s-]*tower", text, re.I):
        return "Mini Tower"
    match = _TOWER_RE.search(text)
    if match:
        return _TOWER_LABEL[match.group(1).lower()]
    return value


def canon_resolution(value):
    """'7680 x 4320 pixels' / 'Digital Max Resolution 7680 x 4320' -> '7680x4320'."""
    match = re.search(r"(\d{3,5})\s*[x×*]\s*(\d{3,5})", str(value))
    return f"{match.group(1)}x{match.group(2)}" if match else value


_GENERIC_RULES = {
    "max_resolution": canon_resolution,
    "manufacturer": canon_brand,
    "chip_manufacturer": canon_chip_maker,
    "color": canon_color,
    "series": canon_series,
    "socket": canon_socket,
    "efficiency": canon_efficiency,
    "modular": canon_modular,
    "packaging": canon_packaging,
    "wireless": canon_wireless,
    "lighting": canon_lighting,
    # case_fan spells the same fact `led` (Ivory's "תאורה" row): one canon,
    # so a fan's LED reads "ARGB"/"None" like every other lighting field.
    "led": canon_lighting,
}

# Category-specific overrides: (category, field name) -> rule.
# `chipset` only canonicalizes for motherboards: a GPU chipset is a marketing
# name ("GeForce RTX 5070 Ti") and must keep its spaces and case.
_CATEGORY_RULES = {
    ("case", "type"): canon_case_type,
    ("motherboard", "chipset"): canon_chipset,
    ("motherboard", "memory_type"): canon_memory_type,
    ("memory", "memory_type"): canon_memory_type,
    ("gpu", "memory_type"): canon_gpu_memory_type,
    ("gpu", "chipset"): canon_gpu_chipset,
    ("gpu", "interface"): canon_gpu_interface,
    ("psu", "type"): canon_psu_type,
    ("storage", "type"): canon_storage_type,
    ("storage", "interface"): canon_storage_interface,
    ("storage", "memory_type"): canon_memory_type,
    ("cpu", "generation"): canon_generation,
    # cpu model names, however the vendor spelled the row: one chain for
    # title facts and detail rows alike (see canon_cpu_model).
    ("cpu", "model"): canon_cpu_model,
    ("cpu", "integrated_graphics"): canon_integrated_graphics,
    ("gpu", "opengl"): canon_opengl,
    ("psu", "series_wattage_range"): canon_wattage_range,
    ("accessories", "lighting"): canon_lighting,
    ("case", "drive_bays_35"): canon_bay_count,
    ("case", "drive_bays_25"): canon_bay_count,
}


_POWER_PLUG_RE = re.compile(r"^(\d{1,2}) ?[x×] ?(\d{1,2}) ?-? ?pin$", re.I)


def canon_power_plug(value):
    """GPU power plug: '1x 8-pin' / '3 x 8-pin' / '1 x 16-pin' -> '1x8-pin', the
    spelling the direct rows ship, so one plug kind is one filter value."""
    text = " ".join(str(value).split())
    match = _POWER_PLUG_RE.match(text)
    if not match:
        # "8PINx1" / "16-pin x 1": the count after the plug.
        swapped = re.match(r"^(\d{1,2}) ?-? ?pin ?[x×] ?(\d)$", text, re.I)
        return f"{int(swapped[2])}x{int(swapped[1])}-pin" if swapped else value
    return f"{int(match.group(1))}x{int(match.group(2))}-pin"


def canonicalize(field, value, category: str | None = None):
    """Apply the canonical form for (category, field) to `value`.

    Structural types (lists/dicts/numbers/bools) pass through untouched: they
    have no ambiguous spellings to normalize.
    """
    if field.name == "sockets":
        return canon_socket_list(value)
    if field.name in ("lighting", "led") and isinstance(value, bool):
        return canon_lighting(value)
    if field.name == "external_power" and isinstance(value, (list, tuple)):
        return [canon_power_plug(item) for item in value]
    if isinstance(value, (list, tuple, dict, int, float, bool)):
        return value
    if field.name == "external_power":
        return canon_power_plug(value)
    if field.name == "form_factor":
        rule = FIELD_FORM_FACTOR.get(category or "")
        return rule(value) if rule else value
    rule = _CATEGORY_RULES.get((category or "", field.name)) or _GENERIC_RULES.get(field.name)
    return rule(value) if rule else value
