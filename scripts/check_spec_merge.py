"""Offline regression for the spec MERGE layer (Sep 2026).

The typed spec system already has two gates: scripts/check_spec_sync.py
(schema <-> generated TypeScript drift) and the golden fixtures
(hand-verified values for 13 real products, run after a normalize). Neither
pins the merge RULES themselves, which is how this regression reached data:
Ivory's product pages keep the manufacturer part number in their "דגם"
(model) row, that vendor-tier fact outranked the title-derived lineup name,
a product shipped `model: 100-1000001084WOF`, and its identity key flipped
from `model:cpu:ryzen79800x3d-tray` to `sku:cpu:100000001084-tray` — only the
golden fixture noticed, and only because it pins that id.

So this script asserts the layer directly, with no catalog, no network and
no fixtures: tier order, the model-is-a-name rule, validation drops, unknown
keys, conflict recording, and the list/value equality helpers the rest of the
pipeline leans on.

Run: python scripts/check_spec_merge.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scraper.specs.merge import (  # noqa: E402
    TIER_CATALOG,
    TIER_MANUFACTURER,
    TIER_OVERRIDE,
    TIER_REFERENCE,
    TIER_TITLE,
    TIER_VENDOR,
    Fact,
    merge_facts,
    same_value,
)
from scraper.specs.values import looks_like_part_number  # noqa: E402

PART_NUMBERS = [
    "100-1000001084WOF",
    "100-000001084",
    "ACFRE00161A",
    "MZ-V9P2T0BW",
    "GB550XEAGLEWF6E",
]
MODEL_NAMES = [
    "Ryzen 7 9800X3D",
    "9800X3D",
    "B650M-A",
    "B650M-A WIFI",
    "RTX 4070",
    "O11DMIV2W",
    "970 EVO Plus",
    "RM850x",
    "KFGX",
]


class Checks:
    def __init__(self) -> None:
        self.count = 0
        self.failures: list[str] = []

    def ok(self, condition: bool, label: str, detail: str = "") -> None:
        self.count += 1
        if not condition:
            self.failures.append(f"{label}{(' — ' + detail) if detail else ''}")

    def eq(self, actual, expected, label: str) -> None:
        self.ok(actual == expected, label, f"got {actual!r}, want {expected!r}")


def check_part_number_shape(c: Checks) -> None:
    for value in PART_NUMBERS:
        c.ok(looks_like_part_number(value), f"{value!r} is a part number")
    for value in MODEL_NAMES:
        c.ok(not looks_like_part_number(value), f"{value!r} is a model name")
    c.ok(not looks_like_part_number(None), "None is not a part number")
    c.ok(not looks_like_part_number(""), "an empty string is not a part number")


def check_model_prefers_a_name(c: Checks) -> None:
    # The audited case: a higher tier carries the code, a lower tier the name.
    facts = {
        "model": [
            Fact(value="100-1000001084WOF", tier=TIER_VENDOR, source="vendor:detail"),
            Fact(value="Ryzen 7 9800X3D", tier=TIER_TITLE, source="title"),
        ]
    }
    merged = merge_facts("cpu", facts)
    c.eq(merged.specs.get("model"), "Ryzen 7 9800X3D",
         "a title-derived name beats a vendor part number for `model`")
    c.ok(any(conflict.field == "model" for conflict in merged.conflicts),
         "the displaced part number is still recorded as a conflict")

    # 88 products in the real catalog legitimately carry a code as their only
    # model value (an accessory, a bare MPN-only listing): keep it.
    only_code = merge_facts("cpu", {
        "model": [Fact(value="ACFRE00161A", tier=TIER_VENDOR, source="vendor:detail")],
    })
    c.eq(only_code.specs.get("model"), "ACFRE00161A",
         "a lone part-number model is kept, not nulled")

    # Two names: tier order still decides.
    two_names = merge_facts("cpu", {
        "model": [
            Fact(value="Ryzen 7 9800X3D", tier=TIER_TITLE, source="title"),
            Fact(value="Ryzen 7 9800X3D series", tier=TIER_REFERENCE, source="reference"),
        ]
    })
    c.eq(two_names.specs.get("model"), "Ryzen 7 9800X3D series",
         "among names the better tier still wins")

    # A numberless lineup name must not outrank a numbered precise name
    # on tier alone (audited case: vendor "AMD Ryzen 9 Processor" beat
    # title "Ryzen 9 9950X3D" and the product shipped a model with no
    # model in it).
    numbered = merge_facts("cpu", {
        "model": [
            Fact(value="AMD Ryzen 9 Processor", tier=TIER_VENDOR, source="vendor:detail"),
            Fact(value="Ryzen 9 9950X3D", tier=TIER_TITLE, source="title"),
        ]
    })
    c.eq(numbered.specs.get("model"), "Ryzen 9 9950X3D",
         "a numbered name beats a numberless lineup name for `model`")
    c.ok(any(conflict.field == "model" for conflict in numbered.conflicts),
         "the displaced lineup name is still recorded as a conflict")


def check_tier_order(c: Checks) -> None:
    merged = merge_facts("cpu", {
        "socket": [
            Fact(value="AM5", tier=TIER_VENDOR, source="vendor:detail"),
            Fact(value="AM4", tier=TIER_TITLE, source="title"),
        ]
    })
    c.eq(merged.specs.get("socket"), "AM5", "vendor tier beats title tier")
    c.ok(any(conflict.field == "socket" for conflict in merged.conflicts),
         "the losing socket is recorded as a conflict")

    overridden = merge_facts("cpu", {
        "socket": [
            Fact(value="AM5", tier=TIER_REFERENCE, source="reference"),
            Fact(value="AM4", tier=TIER_OVERRIDE, source="override"),
        ]
    })
    c.eq(overridden.specs.get("socket"), "AM4", "an override beats every other tier")

    # Tier 0.5: the brand's own page outranks the retailer's payload, but never
    # the reference rows or a manual override.
    primary = merge_facts("case", {
        "max_gpu_length_mm": [
            Fact(value=330, tier=TIER_VENDOR, source="vendor:detail"),
            Fact(value=405, tier=TIER_MANUFACTURER, source="manufacturer:antec"),
        ],
        "max_cooler_height_mm": [
            Fact(value=170, tier=TIER_MANUFACTURER, source="manufacturer:antec"),
            Fact(value=165, tier=TIER_REFERENCE, source="reference"),
        ],
    })
    c.eq(primary.specs.get("max_gpu_length_mm"), 405, "manufacturer tier beats the vendor tier")
    c.eq(primary.sources.get("max_gpu_length_mm"), "manufacturer",
         "a manufacturer-sourced cell is labelled manufacturer")
    c.eq(primary.specs.get("max_cooler_height_mm"), 165, "reference tier still beats manufacturer")

    # Tier 0.75: an Open Icecat sheet sits between the brand's own page and
    # the retailer.
    from scraper.specs.merge import TIER_CATALOG
    catalog = merge_facts("gpu", {
        "fan_count": [Fact(value=2, tier=TIER_VENDOR, source="vendor:detail"),
                      Fact(value=3, tier=TIER_CATALOG, source="catalog:icecat:gigabyte")],
        "memory_gb": [Fact(value=16, tier=TIER_MANUFACTURER, source="manufacturer:asus"),
                      Fact(value=12, tier=TIER_CATALOG, source="catalog:icecat:asus")],
    })
    c.eq(catalog.specs.get("fan_count"), 3, "an Icecat sheet beats the retailer")
    c.eq(catalog.sources.get("fan_count"), "catalog", "an Icecat cell is labelled catalog")
    c.eq(catalog.specs.get("memory_gb"), 16, "the brand's own page beats its Icecat sheet")

    # cross_check ranks every label merge can write. A manufacturer socket must
    # beat a title chipset that implies another socket (it ranked 99 until Oct 2026).
    from scraper.specs.merge import TIER_NAMES
    from scraper.specs.validate import _TIER_ORDER, cross_check
    for name in set(TIER_NAMES.values()):
        c.ok(name in _TIER_ORDER, f"cross_check ranks the {name!r} tier")
    specs = {"socket": "AM5", "chipset": "B550", "memory_type": None}
    sources = {"socket": "manufacturer", "chipset": "title"}
    cross_check("motherboard", specs, sources)
    c.eq((specs["socket"], specs["chipset"]), ("AM5", None),
         "a manufacturer socket beats a contradicting title chipset")
    specs = {"socket": "AM4", "chipset": "B650", "memory_type": None}
    sources = {"socket": "derived:cpu.socket", "chipset": "vendor"}
    cross_check("motherboard", specs, sources)
    c.eq((specs["socket"], specs["chipset"]), (None, "B650"),
         "a vendor chipset beats a derived socket")


def check_title_witness(c: Checks) -> None:
    """Audit 2026-11-10 F/G, owner Q4: two independent sources may correct a
    value against the product's titles; one source only flags it."""
    from scraper.specs.validate import cross_check, validate_fact
    from scraper.specs.schema import field_map
    from scraper.specs.witness import apply_title_witness, refine_chipset_suffix

    def board(vendor: str, title: str, chipset: str | None = None):
        own = {"chipset": [Fact(value=chipset, tier=TIER_VENDOR, source="vendor:detail")]} if chipset else {}
        return {"vendor_id": vendor, "title_raw": title}, own

    pairs = [board("1pc", "Gigabyte Z890 AORUS ELITE", "Z790"),
             board("tms", "Gigabyte Z890 AORUS ELITE WIFI7")]
    specs, sources = {"chipset": "Z790", "socket": "LGA1851"}, {"chipset": "vendor", "socket": "vendor"}
    issues, supported = apply_title_witness("motherboard", specs, sources, pairs, {})
    c.eq((specs["chipset"], sources["chipset"]), ("Z890", "witness"),
         "two vendors' titles correct a vendor chipset")
    c.ok("chipset" in supported and bool(issues) and issues[0].get("rule") == "title_witness",
         "the correction is logged as a title-witness QA case")

    pairs = [board("1pc", "Gigabyte Z890 AORUS ELITE", "Z790")]
    specs, sources = {"chipset": "Z790"}, {"chipset": "vendor"}
    issues, _ = apply_title_witness("motherboard", specs, sources, pairs, {})
    c.eq(specs["chipset"], "Z790", "one vendor's title alone never changes a value")
    c.ok(any("one source" in str(i.get("detail")) for i in issues), "a single source is a QA flag")

    pairs = [board("1pc", "Gigabyte Z890 AORUS ELITE"), board("tms", "Gigabyte Z890 AORUS ELITE")]
    specs, sources = {"chipset": "Z790"}, {"chipset": "override"}
    apply_title_witness("motherboard", specs, sources, pairs, {})
    c.eq(specs["chipset"], "Z790", "a manual override is never corrected by titles")

    pairs = [({"vendor_id": "yahav", "title_raw": "Lexar THOR DDR4 32GB 6000MHz"},
              {"memory_type": [Fact(value="DDR5", tier=TIER_VENDOR, source="vendor:detail")]})]
    specs, sources = {"memory_type": "DDR5"}, {"memory_type": "vendor"}
    apply_title_witness("memory", specs, sources, pairs, {})
    c.eq(specs["memory_type"], "DDR5", "Lexar Thor: one vendor's title against its attribute is kept")

    facts = {"chipset": [Fact(value="B650", tier=TIER_VENDOR, source="vendor:detail"),
                         Fact(value="B650E", tier=TIER_TITLE, source="title")]}
    refine_chipset_suffix("motherboard", facts)
    c.eq(facts["chipset"][0].value, "B650E", "a base-chipset label takes its own title's E (F09)")
    facts = {"chipset": [Fact(value="B650", tier=TIER_VENDOR, source="vendor:detail"),
                         Fact(value="B650", tier=TIER_TITLE, source="title")]}
    refine_chipset_suffix("motherboard", facts)
    c.eq(facts["chipset"][0].value, "B650", "a plain B650 board stays B650")

    # A chipset's trailing letter is part of it (review 2, 2026-11-12): C621A
    # titles state C621A, not C621, so two of them never flip a C621A board.
    from scraper.specs.witness import title_chipsets
    c.eq(title_chipsets("Supermicro X12SPi-TF C621A ATX"), {"C621A"},
         "a title's C621A reads as C621A")
    c.eq(title_chipsets("MSI PRO B650M-A WIFI"), {"B650"}, "a form-factor M is not a chipset letter")
    c.eq(title_chipsets("ASUS TUF GAMING B650E-E"), {"B650E"}, "B650E stays B650E")
    pairs = [board("1pc", "Supermicro X12SPi-TF C621A"), board("tms", "Supermicro X12SPi-TF C621A")]
    specs, sources = {"chipset": "C621A", "socket": "LGA4189"}, {"chipset": "vendor", "socket": "vendor"}
    apply_title_witness("motherboard", specs, sources, pairs, {})
    c.eq((specs["chipset"], specs["socket"]), ("C621A", "LGA4189"),
         "two C621A titles never flip a C621A board to C621")

    from scraper.specs.witness import capacity_agrees
    for shipped, stated in ((1000, 1024), (1024, 1000), (2000, 2048), (4096, 4000), (2000, 2000)):
        c.ok(capacity_agrees(shipped, stated),
             f"capacity {shipped} vs title {stated}: the 1.024x gap counts both ways")
    c.ok(not capacity_agrees(1000, 2000), "1 TB is not 2 TB")
    c.ok(not capacity_agrees(8000, 7680), "8 TB is not 7.68 TB")

    # `only=` re-checks just the fields inference filled (witness after derive).
    pairs = [board("1pc", "Gigabyte Z890 AORUS ELITE"), board("tms", "Gigabyte Z890 AORUS ELITE")]
    specs = {"chipset": "Z790", "socket": "LGA1851"}
    sources = {"chipset": "derived:mb.example", "socket": "vendor"}
    apply_title_witness("motherboard", specs, sources, pairs, {}, only={"socket"})
    c.eq(specs["chipset"], "Z790", "only= leaves the other fields alone")
    apply_title_witness("motherboard", specs, sources, pairs, {}, only={"chipset"})
    c.eq(specs["chipset"], "Z890", "a derived value two titles contradict is replaced")

    # Drive cache against the titles (audit 05 F07).
    from scraper.specs.witness import title_cache_mb
    c.eq(title_cache_mb('Seagate BarraCuda ST20000DM001 20TB 7200RPM 256MB SATA 3.5"'), {256},
         "an HDD title's MB value is its cache")
    c.eq(title_cache_mb("Samsung 990 Pro Series 7450MB 1TB M.2 NVMe"), set(),
         "an SSD speed in MB is no cache")
    c.eq(title_cache_mb("Sandisk Optimus 5100 500GB 6,600Mbs M.2 NVMe"), set(), "6,600 is no 600")
    c.eq(title_cache_mb('Seagate 2.5" 16MB Cache'), {16}, "an explicit cache word")
    pairs = [({"vendor_id": "ksp", "title_raw": "Seagate HDD 900GB 10K 16MB SAS 6G 2.5"}, {}),
             ({"vendor_id": "ivory", "title_raw": 'כונן קשיח פנימי Seagate 2.5" 16MB Cache'}, {})]
    specs, sources = {"cache_mb": 64}, {"cache_mb": "catalog"}
    apply_title_witness("storage", specs, sources, pairs, {})
    c.eq(specs["cache_mb"], 16, "two vendors' titles correct a catalog cache size")
    pairs = pairs[:1]
    specs, sources = {"cache_mb": 64}, {"cache_mb": "catalog"}
    issues, _ = apply_title_witness("storage", specs, sources, pairs, {})
    c.eq(specs["cache_mb"], 64, "one title against the cache size is a QA flag only")

    # includes_cooler reads a cooler IN THE BOX, not advice (review 2).
    from scraper.specs.resolvers.title_parse import parse_title
    for category, title, field, expected in (
            ("motherboard", "MAXSUN Terminator B760M D5 WiFi V2", "memory_type", "DDR5"),
            ("motherboard", "B760M WiFi V2", "memory_type", None),
            ("psu", "Gigabyte AORUS P1600W Titanium GP-AP1600TM AI TOP", "wattage_w", 1600)):
        parsed = parse_title(category, title).get(field) or []
        c.eq(parsed[0].value if parsed else None, expected, title)
    for title, want in (
            ("מעבד AMD Ryzen 7 9800X3D מומלץ לשלב עם קירור נוזלי", None),
            ("Intel Core i9-14900K - recommended with liquid cooling", None),
            ("מעבד AMD Ryzen 5 9600 עם קירור Wraith Stealth", True),
            ("מעבד AMD Ryzen 7 7700 כולל קירור", True),
            ("Intel Core i5-14400F Box - ללא קירור באריזה", False)):
        facts = parse_title("cpu", title).get("includes_cooler") or []
        got = facts[0].value if facts else None
        c.eq(got, want, f"includes_cooler from {title!r}")

    specs = {"socket": "LGA1851", "chipset": "B760", "memory_type": None}
    sources = {"socket": "vendor", "chipset": "reference"}
    cross_check("motherboard", specs, sources, title_supported={"socket"})
    c.eq((specs["socket"], specs["chipset"]), ("LGA1851", None),
         "the side no title supports loses a socket/chipset fight")

    specs = {"core_count": 14, "thread_count": 12}
    sources = {"core_count": "reference", "thread_count": "reference"}
    cross_check("cpu", specs, sources)
    c.eq((specs["core_count"], specs["thread_count"]), (14, None),
         "threads below cores: the thread count goes on a tie")

    memory = field_map("gpu")["memory_type"]
    c.ok(validate_fact("gpu", memory, "GDDR4") is not None, "GDDR4 is not a GPU memory standard")
    c.ok(validate_fact("gpu", memory, "DDR6") is not None, "DDR6 is not a GPU memory standard")
    c.ok(validate_fact("gpu", memory, "DDR4") is None, "a DDR4 card is valid")

    speed = field_map("memory")["speed_mhz"]
    c.ok(validate_fact("memory", speed, 5066) is None, "DDR4-5066 is a sold XMP step")
    c.ok(validate_fact("memory", speed, 5067) is not None, "an arbitrary speed is still refused")


def check_applicability_gates(c: Checks) -> None:
    from scraper.specs.schema import applies
    c.ok(not applies("gpu", "fan_count", {"cooling": "Passive"}), "a passive GPU has no fan count")
    c.ok(applies("gpu", "fan_count", {"cooling": "Liquid"}), "a hybrid/liquid GPU keeps its fans")
    c.ok(applies("gpu", "fan_count", {"cooling": None}), "unknown cooling leaves fan_count applicable")
    c.ok(not applies("cooler_air", "noise_db", {"fanless": True}), "a fanless cooler has no noise figure")
    c.ok(applies("cooler_air", "noise_db", {"fanless": None}), "unknown fanless leaves noise applicable")
    c.ok(applies("aio", "fan_rpm_max", {}), "AIO has no fanless gate field: still applicable")
    c.ok(not applies("storage", "rpm", {"type": "SSD"}), "an SSD has no RPM")


def check_validation_and_unknowns(c: Checks) -> None:
    junk = merge_facts("cpu", {
        "model": [Fact(value="\u05dc\u05d7\u05e5/\u05d9 \u05dc\u05e8\u05db\u05d9\u05e9\u05d4",
                       tier=TIER_VENDOR, source="vendor:detail")],
    })
    c.eq(junk.specs.get("model"), None, "Hebrew prose never becomes a model value")
    c.ok(any("Hebrew" in item.reason or "promo" in item.reason
             for item in junk.invalid),
         "the dropped prose is recorded as invalid")

    unknown = merge_facts("cpu", {
        "definitely_not_a_field": [
            Fact(value="x", tier=TIER_VENDOR, source="vendor:detail")],
    })
    c.ok(all(item.field == "definitely_not_a_field" for item in unknown.invalid),
         "an unknown field key is recorded as invalid")
    c.eq(unknown.specs.get("definitely_not_a_field"), None,
         "an unknown field key never enters the sheet")

    out_of_range = merge_facts("psu", {
        "wattage_w": [Fact(value=99999, tier=TIER_TITLE, source="title")],
    })
    c.eq(out_of_range.specs.get("wattage_w"), None,
         "a value outside the field's range is dropped")

    c.ok(schema_keys_are_fixed(), "every category ships its full fixed key set")


def schema_keys_are_fixed() -> bool:
    """A field no tier supplies must still exist as null (null-first schema)."""
    from scraper.specs import schema

    empty = schema.empty_specs("cpu")
    populated = merge_facts("cpu", {}).specs
    required = schema.field_map("cpu").keys()
    return all(key in empty and key in populated for key in required)


def check_curated_tables(c: Checks) -> None:
    """Every curated-table cell must be a legal value for its schema field
    (scraper/specs/tables/*.json is data: a typo there ships as a derived cell)."""
    from scraper.specs import derive, schema
    from scraper.specs.tables import load
    from scraper.specs.validate import validate_fact

    for table, category in (("gpu_chipsets", "gpu"), ("cpu_models", "cpu")):
        fields = schema.field_map(category)
        rows = load(table)
        c.ok(bool(rows), f"{table} table loads")
        for key, row in rows.items():
            for field, value in row.items():
                if field.startswith("_"):
                    continue
                spec = fields.get(field)
                c.ok(spec is not None, f"{table}[{key}].{field} is a {category} schema field")
                if spec is not None:
                    reason = validate_fact(category, spec, value)
                    c.ok(reason is None, f"{table}[{key}].{field}={value!r} validates",
                         str(reason))
    import re as _re
    fan_spec = schema.field_map("gpu")["fan_count"]
    lines = load("gpu_board_lines")
    c.ok(bool(lines), "gpu_board_lines table loads")
    for key, row in lines.items():
        try:
            _re.compile(row["pattern"])
            compiles = True
        except (KeyError, _re.error):
            compiles = False
        c.ok(compiles, f"gpu_board_lines[{key}] pattern compiles")
        c.ok(validate_fact("gpu", fan_spec, row.get("fan_count")) is None,
             f"gpu_board_lines[{key}].fan_count validates")
        c.ok(bool(row.get("brands")), f"gpu_board_lines[{key}] names its brands")
    specs = {"manufacturer": "Sapphire", "chipset": "Radeon RX 9070 XT", "fan_count": None}
    derive.infer_specs("gpu", specs, {}, context={"title": "SAPPHIRE PULSE RX 9070 XT 16GB"})
    c.eq(specs["fan_count"], 3, "a chip-keyed board line uses the chip (PULSE 9070 XT)")
    specs = {"manufacturer": "Sapphire", "chipset": "Radeon RX 9070", "fan_count": None}
    derive.infer_specs("gpu", specs, {}, context={"title": "SAPPHIRE PULSE RX 9070 16GB"})
    c.eq(specs["fan_count"], 2, "... and the other chip of that line (PULSE 9070)")
    specs = {"manufacturer": "Gigabyte", "chipset": "GeForce RTX 5080", "fan_count": None}
    derive.infer_specs("gpu", specs, {}, context={"title": "AORUS RTX 5080 XTREME WATERFORCE"})
    c.eq(specs["fan_count"], None, "a liquid card takes no board-line fan count")
    c.eq(derive.cpu_table_key({"model": "Core i5 14400F", "manufacturer": "Intel"}),
         "intel:14400F", "intel model token")
    c.eq(derive.cpu_table_key({"model": "Core Ultra 7 265KF", "manufacturer": "Intel"}),
         "intel:265KF", "core ultra token")
    c.eq(derive.cpu_table_key({"model": "AMD Ryzen 5 5600 AMD Ryzen 5 Processor",
                               "manufacturer": "AMD"}), "amd:5600", "amd model token")
    c.eq(derive.cpu_table_key({"model": "Ryzen 5", "manufacturer": "AMD"}), None,
         "a lineup name with no model number has no table key")


def check_equality_helpers(c: Checks) -> None:
    c.ok(same_value("65W", "65 w"), "unit-case noise does not create a conflict")
    c.ok(same_value(["AM4", "AM5"], ["AM5", "AM4"], field="sockets"),
         "socket set order does not create a conflict")
    c.ok(not same_value([120, 160, 70], [160, 120, 70], field="dimensions_mm"),
         "dimension axis order stays meaningful")
    c.ok(not same_value("AM4", "AM5"), "different values are different")
    c.ok(same_value(1000, 1000.0), "int/float spelling compares equal")


def check_model_codes(c: Checks) -> None:
    """Gigabyte model codes: read verbatim, kept only when they spell the
    listing's own retailer code (matching.manufacturer_model_code), then
    appended to part_numbers (build.with_model_code)."""
    from scraper.matching import manufacturer_model_code
    from scraper.specs.build import with_model_code

    def board(mpn, title, detail=None):
        return {"brand": "Gigabyte", "category_normalized": "motherboard",
                "mpn": mpn, "title_raw": title,
                "vendor_meta": {"detail_specs": detail or {}}}

    c.eq(manufacturer_model_code(board("GA520AORUSE", "Gigabyte A520 AORUS ELITE")),
         "A520 AORUS ELITE", "TMS G-code abbreviates ELITE")
    c.eq(manufacturer_model_code(board(
        "GB760GAMINGXD4GEN5", "לוח אם Gigabyte B760 GAMING X DDR4 GEN5 צבע שחור")),
         "B760 GAMING X DDR4 GEN5", "DDR4 -> D4, Hebrew stripped")
    c.eq(manufacturer_model_code(board(
        "Z890-AORUS-ELITE-WIFI7",
        "לוח אם חברת Gigabyte דגם Z890 AORUS ELITE WIFI 7 LGA 1851 DDR5 DP ATX")),
         "Z890 AORUS ELITE WIFI 7", "Yahav title noise after the model is cut")
    c.eq(manufacturer_model_code(board(
        "B850AELITEWF7", "לוח אם Gigabyte B850 AORUS ELITE WIFI7 DDR5 ATX AMD",
        {"דגם": "B850 AORUS ELITE WIFI7"})),
         "B850 AORUS ELITE WIFI7", "Ivory דגם row spells its code")
    c.eq(manufacturer_model_code(board(
        "GB760MDS3HDDR4", "לוח אם Gigabyte B760M DS3H צבע שחור")),
         None, "a title missing a word of the code yields nothing")
    c.eq(manufacturer_model_code(board(
        "GX870AORUSELITEWIFI7", "Gigabyte X870 AORUS ELITE WIFI7 ICE")),
         None, "a title variant word past the code (ICE) is a disagreement")
    c.eq(manufacturer_model_code(board(
        "GX870E-AORUS-XTREME-AI-TOP",
        "לוח אם חברת Gigabyte דגם X870E Aorus Xtreme AI TOP WiFi 7 ATX DDR5")),
         "X870E AORUS XTREME AI TOP", "a spelled-out code ignores title marketing")
    c.eq(manufacturer_model_code(board(
        "GH610IDDR4", 'לוח אם Gigabyte H610I DDR4 מק"ט GH610IDDR4 בצבע שחור')),
         "H610I DDR4", "the vendor code printed after the model is not a variant")
    c.eq(manufacturer_model_code(board(
        "GB650MS2H", "Gigabyte B650 S2H")),
         None, "the chipset line must match verbatim (B650 is not B650M)")
    c.eq(manufacturer_model_code({
        "brand": "Gigabyte", "category_normalized": "gpu",
        "mpn": "N5060AEROOC8GD",
        "title_raw": "Gigabyte GeForce RTX 5060 AERO OC 8G GV-N5060AERO OC-8GD"}),
         "GV-N5060AERO OC-8GD", "GPU: the printed GV- part number")
    c.eq(manufacturer_model_code({**board("GA520AORUSE", "ASUS A520 AORUS ELITE"),
                                  "brand": "ASUS"}),
         None, "only Gigabyte")

    offers = [{"model_code": "Z890 AORUS ELITE WIFI 7"},
              {"model_code": "Z890 AORUS ELITE WIFI7"}, {}]
    c.eq(with_model_code(["GZ890AORUSELITEWIFI7"], offers),
         ["GZ890AORUSELITEWIFI7", "Z890 AORUS ELITE WIFI7"],
         "model code appended after the retailer code, fewest separators")
    c.eq(with_model_code(["Z890-AORUS-ELITE-WIFI7"], offers),
         ["Z890-AORUS-ELITE-WIFI7"], "no duplicate of an entry spelling it")
    c.eq(with_model_code(["X"], [{"model_code": "B760M DS3H"},
                                 {"model_code": "B760M DS3H DDR4"}]),
         ["X"], "offers disagreeing on the code add nothing")


def check_yahav_bundle_title(c: Checks) -> None:
    """A literal whole-PC-only Yahav title is a condition, even without -PC."""
    from scraper.matching import enrich_listing

    for vendor, title, sku, want in (
        ("yahav", "Kingston FURY Beast RGB DDR5 64GB - ברכישה עם 3 רכיבים נוספים\\מחשב שלם בלבד", "KF560C30BBEA-32X2", True),
        ("yahav", "Kingston FURY Beast RGB DDR5 64GB מתאים למחשב שלם", "KF560C30BBEA-32X2", False),
        ("tms", "Kingston FURY Beast RGB DDR5 64GB ברכישת מחשב שלם", "KF560C30BBEA-32X2", False),
    ):
        row = enrich_listing({"vendor_id": vendor, "vendor_sku": sku,
                              "title_raw": title, "category_guess": "memory",
                              "price_ils": 4790})
        c.eq(row.get("bundle_only"), want, f"whole-PC-only title: {vendor} {title}")
        c.eq(row.get("price_ils"), 4790, "bundle flag never invents a regular price")


def check_psu_atx_revision(c: Checks) -> None:
    from scraper.specs.resolvers.vendor_struct import parse_detail_specs

    revision = merge_facts("psu", parse_detail_specs("psu", {"תצורת ספק": "ATX 3.1"})).specs
    c.eq(revision["atx_version"], "ATX 3.1", "ATX revision from the vendor's mixed-use label")
    c.eq(revision["type"], None, "the electrical revision does not name a PSU form factor")
    form = merge_facts("psu", parse_detail_specs("psu", {"תצורת ספק": "SFX-L"})).specs
    c.eq(form["type"], "SFX-L", "physical form factor from the same label")


def check_storage_detail_note(c: Checks) -> None:
    from scraper.specs.build import build_listing_attributes, build_product_specs

    def form(note, detail=None):
        listing = {"vendor_id": "1pc", "vendor_sku": "MZ-V9V1T0BW",
                   "product_id": "ssd-1", "category_normalized": "storage",
                   "title_raw": "כונן SSD SAMSUNG MZ-V9V1T0BW",
                   "vendor_meta": {"detail_specs": {"הערה": note, **(detail or {})}}}
        attributes = build_listing_attributes(listing)
        if not detail:
            c.ok("form_factor" not in attributes, "detail prose cannot change the identity input")
        product = {"category": "storage", "product_id": "ssd-1", "attributes": attributes}
        build_product_specs([product], [listing], verbose=False)
        return product["specs"]["form_factor"], product["spec_sources"].get("form_factor")

    note = "כונן Samsung 990 1TB M.2 2280 SSD. ממשק PCIe 4.0 x4 NVMe 2.0."
    c.eq(form(note), ("M.2-2280", "weak"), "explicit form factor in a 1PC detail note")
    c.eq(form(note, {"Form Factor": "M.2 2230"})[0], "M.2 2230", "structured detail outranks prose")
    c.eq(form("כונן Samsung 990 1TB SSD. Compatible with M.2 2280 SSD slots."), (None, None),
         "a compatibility mention later in the note does not describe the drive")
    c.eq(form("כונן Samsung 990 1TB M.2 2280 SSD / M.2 2230 SSD."), (None, None),
         "multiple drive formats are ambiguous")


def check_values_coercion(c: Checks) -> None:
    """2026-12-10 edge audit (values.py): coercion never guesses, scales
    stated units, and drops (InvalidValue) instead of crashing."""
    from scraper.specs.schema import field_for_key
    from scraper.specs.values import InvalidValue, coerce, first_number, parse_range, to_bool, to_int

    def field(cat, name):
        found = field_for_key(cat, name)
        assert found is not None, (cat, name)
        return found

    def invalid(fn, label):
        try:
            fn()
        except InvalidValue:
            c.ok(True, label)
        except Exception as exc:  # wrong exception type is a failure too
            c.ok(False, label, f"raised {type(exc).__name__}, want InvalidValue")
        else:
            c.ok(False, label, "accepted, want InvalidValue")

    # Junk padding from a vendor page stays cheap (CodeQL py/polynomial-redos):
    # the old patterns needed minutes for these.
    from scraper.specs.canon import canon_power_plug, canon_socket
    from scraper.specs.values import strip_unit
    pad = "\t" * 50_000
    c.eq(strip_unit(f"a{pad}!"), f"a{pad}!", "padded unit text unchanged")
    c.eq(canon_power_plug(f"1x8{pad}!"), f"1x8{pad}!", "padded plug text unchanged")
    c.eq(canon_socket("AM5 " + "(" * 50_000), "AM5", "unclosed parentheses")

    # Non-finite / overflow inputs drop as InvalidValue, never OverflowError.
    invalid(lambda: to_int(float("inf")), "to_int(inf) drops")
    invalid(lambda: to_int(float("nan")), "to_int(nan) drops")
    invalid(lambda: to_int(10**400), "to_int(huge int) drops")
    c.eq(first_number(float("inf")), None, "first_number(inf) is None")

    # Thousands commas are marks; a lone comma stays a decimal comma.
    c.eq(coerce(field("storage", "mtbf_hours"), "2,000,000"), 2000000, "thousands MTBF")
    c.eq(coerce(field("memory", "speed_mhz"), "5,600MHz"), 5600, "thousands speed")
    c.eq(first_number("1,5"), 1.5, "decimal comma stays decimal")

    # Signs and ranges: never collapse to the first unsigned endpoint.
    invalid(lambda: coerce(field("cpu", "tdp_w"), "-65W"), "negative TDP drops (below lo)")
    invalid(lambda: coerce(field("memory", "voltage_v"), "1.2-1.35V"), "voltage range drops")
    invalid(lambda: coerce(field("memory", "cas_latency"), "16-18"), "CL range drops")

    # Stated convertible units scale into the field unit.
    invalid(lambda: coerce(field("storage", "capacity_gb"), "512MB"), "512MB is not 512GB")
    c.eq(coerce(field("storage", "weight_g"), "0.5kg"), 500, "kg scales to g")
    c.eq(coerce(field("cooler_air", "fan_size_mm"), "12cm"), 120, "cm scales to mm")
    c.eq(coerce(field("cooler_air", "fan_size_mm"), '12 ס"מ'), 120, "Hebrew cm scales to mm")
    c.eq(coerce(field("memory", "speed_mhz"), "5.6GHz"), 5600, "GHz scales to MHz")
    c.eq(coerce(field("memory", "voltage_v"), "1350mV"), 1.35, "mV scales to V")
    invalid(lambda: coerce(field("storage", "weight_g"), "512MB"), "foreign unit drops")

    # Negated prose is False, not True via the negated word.
    c.eq(to_bool("not included in box"), False, "not included is False")
    c.eq(to_bool("not true"), False, "not true is False")
    c.eq(to_bool("yes"), True, "plain yes stays True")

    # Placeholder punctuation / invisible marks do not smuggle a value.
    invalid(lambda: coerce(field("cpu", "model"), "None."), "'None.' is a placeholder")
    invalid(lambda: coerce(field("cpu", "model"), "‏None"), "RLM-prefixed None is a placeholder")

    # Structural garbage is dropped, never stringified into a spec.
    invalid(lambda: coerce(field("cpu", "model"), ["Ryzen"]), "list model drops")
    invalid(lambda: coerce(field("cpu", "model"), {"a": 1}), "dict model drops")
    invalid(lambda: coerce(field("cpu", "part_numbers"), [True]), "bool part number drops")
    invalid(lambda: coerce(field("gpu", "dp_outputs"), [{"HDMI": 2}]), "dict dp element drops")

    # Ranges keep zero endpoints, signs and thousands marks.
    c.eq(parse_range("0-1500 RPM"), (0.0, 1500.0), "range keeps the 0 endpoint")
    c.eq(parse_range("-5 - -1"), (-5.0, -1.0), "range keeps signs")
    c.eq(parse_range("1,000-2,000"), (1000.0, 2000.0), "range keeps thousands")

    # Control values still coerce exactly as before.
    c.eq(coerce(field("storage", "cache_mb"), "256MB"), 256, "MB field keeps MB (no foreign-unit drop)")
    c.eq(coerce(field("cpu", "tdp_w"), "65W"), 65, "plain TDP control")
    c.eq(coerce(field("storage", "capacity_gb"), "2TB"), 2000, "TB control")
    c.eq(coerce(field("storage", "capacity_gb"), "512GB"), 512, "GB control")


def check_derive_guards(c: Checks) -> None:
    """2026-12-10 edge audit (derive.py): architecture rules outrank count
    arithmetic, mobile suffixes are never guessed desktop, PRO APUs do not
    inherit the Athlon microarchitecture by token collision."""
    from scraper.specs.derive import (cpu_generation, expected_microarchitecture,
                                      infer_specs)

    def infer(category, specs):
        out = dict(specs)
        infer_specs(category, out, {})
        return out

    arrow = infer("cpu", {"model": "Core Ultra 7 265K", "core_count": 8, "thread_count": 16})
    c.eq(arrow.get("smt"), False, "Arrow Lake has no SMT even when counts claim 2x threads")
    gen13 = infer("cpu", {"model": "Core i5-13600K", "core_count": 14, "thread_count": 14})
    c.eq(gen13.get("smt"), True, "desktop 13th gen ships HT even when counts claim 1x")
    for mobile in ("Core i7-13700P", "Core i7-13700H"):
        got = infer("cpu", {"model": mobile})
        c.eq(got.get("socket"), None, f"{mobile}: no desktop socket guessed")
        c.eq(got.get("includes_cooler"), None, f"{mobile}: no boxed-cooler guess")
    c.eq(infer("cpu", {"model": "Core i5-13600K"}).get("socket"), "LGA1700",
         "desktop 13600K still gets its platform socket (control)")
    c.eq(expected_microarchitecture("Ryzen 5 PRO 3000G"), "Zen+",
         "Ryzen PRO 3000G is Picasso, not the Athlon Zen-token collision")
    c.eq(expected_microarchitecture("Athlon 3000G"), "Zen", "Athlon 3000G stays Zen (control)")
    c.eq(cpu_generation("Core i5-13600K"), "Gen 13", "hyphenated Intel model keeps its generation")
    c.eq(cpu_generation("Core i5 13600K"), "Gen 13", "spaced Intel model generation (control)")
    c.eq(infer("storage", {"interface": "PCIe Gen4 x4"}).get("pcie_gen"), 4,
         "'PCIe Gen4' spelling infers the generation")
    c.eq(infer("storage", {"interface": "PCIe 4.0 x4"}).get("pcie_gen"), 4,
         "'PCIe 4.0' spelling (control)")


def check_reference_score_guards(c: Checks) -> None:
    """2026-12-10 edge audit (pcpartdb._score): the strong-match shortcut
    must not fire when the query carries tokens the row lacks ("ti" against
    a plain RTX 4070 would otherwise tie with the real Ti at 95)."""
    from scraper.pcpartdb import _norm_name, _score

    def score(query, name):
        return _score(_norm_name(query), {"name": name})

    c.ok(score("rtx 4070 ti", "GeForce RTX 4070") < 95.0,
         "unmatched 'ti' token blocks the 95 shortcut")
    c.eq(score("4070", "GeForce RTX 4070"), 95.0, "bare model token still shortcuts (control)")
    c.eq(score("ryzen 7 7800x3d", "AMD Ryzen 7 7800X3D"), 98.0,
         "full containment still shortcuts (control)")


def check_reference_pool(c: Checks) -> None:
    """The indexed scorer (pcpartdb._Pool) must give what `_score` gives each
    row: the row-by-row rule is the definition, the pool only skips work."""
    from scraper.pcpartdb import _Pool, _norm_name, _score

    names = ["GeForce RTX 4070", "GeForce RTX 4070 Ti", "GeForce RTX 4070 Ti SUPER",
             "AMD Ryzen 7 7800X3D", "AMD Ryzen 7 7700X", "Intel Core i5-13600K",
             "Corsair Vengeance LPX 32 GB", "Corsair Vengeance RGB 32 GB",
             "Lian Li UNI FAN SL120 V2", "Noctua NH-D15 chromax.black", "4070", ""]
    parts = [{"name": name, "cat": "any"} for name in names]
    pool = _Pool(parts)
    for query in [*names, "rtx 4070 ti", "ryzen 7800x3d", "7800x3d", "msi rtx 4070 ventus",
                  "corsair vengeance 32gb ddr5", "black noctua cooler nh-d15", "i5"]:
        wanted = _norm_name(query)
        if not wanted:
            continue
        for threshold in (0.0, 75.0, 90.0):
            row_by_row = {i: score for i, part in enumerate(parts)
                          if part["name"] and (score := _score(wanted, part)) >= max(threshold, 0.01)}
            pooled = {i: s for i, s in pool.scores(wanted, threshold).items() if s > 0}
            c.eq(list(pooled.items()), list(row_by_row.items()),
                 f"pool scores {query!r} at {threshold} like the row-by-row rule")


def check_manufacturer_name_join(c: Checks) -> None:
    """Both title regexes once held a literal backspace where \\b was meant,
    so they matched nothing."""
    from scraper.mfr import corsair, thermalright

    assassin = {"slug": "peerless-assassin-120-se"}
    c.eq(thermalright.match({"k": assassin}, {"canonical_name": "Thermalright Peerless Assassin 120 SE"}),
         assassin, "the brand word is dropped before the slug is compared")
    c.eq(thermalright.match({"k": assassin}, {"canonical_name": "Thermalright Phantom Spirit 120 SE"}),
         None, "another cooler does not match (near miss)")

    rs120 = {"url": "https://www.corsair.com/us/en/p/case-fans/x/rs120-pwm-fan", "path_category": "case-fans"}
    group = next(k for k, v in corsair._PATH_CATEGORY.items() if v == "case-fans")
    c.eq(corsair.match({"k": rs120}, {"category": group, "canonical_name": "Corsair RS120 PWM Fan 120 x 25"}),
         rs120, "a size in the title is not a model number")
    c.eq(corsair.match({"k": rs120}, {"category": group, "canonical_name": "Corsair RS140 PWM Fan 140 x 25"}),
         None, "another fan does not match (near miss)")


def check_catalog_only_fills_blanks(c: Checks) -> None:
    """A single 16GB module was sold as a 32GB kit because the Icecat sheet
    outranked the shop (Jan 2027)."""
    from unittest.mock import patch

    from scraper.icecat import store
    from scraper.specs.derive import infer_specs
    from scraper.specs.resolvers.title_parse import parse_title

    def sheet(category: str, brand: str, **values):
        facts = {k: [Fact(value=v, tier=TIER_CATALOG, source="catalog:icecat", confidence=0.85)]
                 for k, v in values.items()}
        with patch.object(store, "facts_from", return_value=facts), \
                patch.object(store, "load_index", return_value={}):
            return store.facts_for(category, brand, ["X"])

    def merged(category: str, *sources):
        facts: dict[str, list[Fact]] = {}
        for source in sources:
            for field, items in source.items():
                facts.setdefault(field, []).extend(items)
        return merge_facts(category, facts).specs

    kit = sheet("memory", "Klevv", module_count=2, module_size_gb=16, total_gb=32, cas_latency=30)
    shop = parse_title("memory", "KLEVV BOLT V DDR5 16GB (1x16GB) 6000 CL30 KD5AGU880-60A300K")
    sized = merged("memory", kit, shop)
    c.eq([sized["module_count"], sized["module_size_gb"], sized["total_gb"]], [1, 16, 16],
         "the shop's kit size beats the catalog sheet")
    blank = merged("memory", kit)
    c.eq([blank["module_count"], blank["total_gb"]], [2, 32], "a blank kit size is still filled")

    c.eq(parse_title("memory", "DDR4 16GB (2\u00d78GB) 3200")["module_count"][0].value, 2,
         "a multiplication sign is a kit size")

    def drive(title: str):
        specs: dict = {"capacity_gb": 2000}
        infer_specs("storage", specs, {}, {"title": title})
        return specs.get("type")

    c.eq(drive("דיסק קשיח Toshiba S300 2TB"), "HDD", "a Hebrew hard disk title names the type")
    c.ok(not drive("כונן פנימי Kingston 1TB"),
         "a drive of unstated type stays blank (near miss)")

    speeds = ["DDR5-8600", "DDR5-5600"]
    c.ok(merged("motherboard", sheet("motherboard", "Gigabyte", memory_speeds=speeds))["memory_speeds"],
         "Gigabyte's sheet fills blank board speeds")
    c.ok("memory_speeds" not in sheet("motherboard", "ASUS", memory_speeds=speeds),
         "another brand's sheet does not (near miss)")


def main() -> int:
    checks = Checks()
    for group in (check_part_number_shape, check_model_prefers_a_name,
                  check_tier_order, check_title_witness, check_applicability_gates,
                  check_validation_and_unknowns,
                  check_curated_tables, check_equality_helpers,
                  check_model_codes, check_yahav_bundle_title, check_psu_atx_revision,
                  check_storage_detail_note, check_values_coercion, check_derive_guards,
                  check_reference_score_guards, check_reference_pool,
                  check_manufacturer_name_join, check_catalog_only_fills_blanks):
        group(checks)

    if checks.failures:
        print(f"[spec-merge] FAIL — {len(checks.failures)} of {checks.count} "
              f"assertions failed")
        for failure in checks.failures:
            print(f"  - {failure}")
        return 1
    print(f"[spec-merge] pass — {checks.count} assertions")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
