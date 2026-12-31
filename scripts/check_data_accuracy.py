"""Rules from the 2026-12-31 data audit, each with a near miss it must leave alone.

    python scripts/check_data_accuracy.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scraper.matching import _storage_canonical_name, offer_condition, outranked_offer  # noqa: E402
from scraper.specs import chip_rules, part_codes, text, witness  # noqa: E402
from scraper.specs.canon import canon_gpu_interface  # noqa: E402
from scraper.specs.derive import infer_specs  # noqa: E402
from scraper.specs.schema import CASE_PSU_SIZES  # noqa: E402
from scraper.specs.resolvers.vendor_struct import _CASE_NOTE_GPU_RE  # noqa: E402

FAILURES: list[str] = []


def same(name: str, got, want) -> None:
    if got != want:
        FAILURES.append(f"{name}: got {got!r}, want {want!r}")


def part_numbers() -> None:
    def read(*codes, category="memory"):
        return {k: v[0].value for k, v in part_codes.facts_for(category, codes).items()}

    kit = read("CMK32GX5M2B6000C36W")
    same("corsair kit", [kit.get(k) for k in ("memory_type", "speed_mhz", "cas_latency", "module_count",
                                              "module_size_gb", "total_gb", "color", "lighting")],
         ["DDR5", 6000, 36, 2, 16, 32, "White", "No"])
    same("corsair EXPO gray", read("CMK32GX5M2B6000Z30").get("color"), "Gray")
    same("corsair RGB says nothing of light", read("CMH32GX5M2B6000C36W").get("lighting"), None)
    same("kingston 2666 step", read("KF426C16BB-8").get("speed_mhz"), 2666)
    same("kingston white", read("KF560C36BWEAK2-32").get("color"), "White")
    same("unknown code", read("ABC32GX5"), {})
    same("longer code", read("CMK32GX5M2B6000C36WXYZ"), {})
    same("other category", read("CMK32GX5M2B6000C36W", category="storage"), {})
    same("two codes that disagree", read("CMK32GX5M2B6000C36W", "CMK32GX5M2B6000C36").get("color"), None)


def case_power_supplies() -> None:
    products = json.loads((ROOT / "data/specs/overrides.json").read_text(encoding="utf-8"))["products"]
    wrong = {pid: entry["psu_support"] for pid, entry in products.items()
             if not set(entry.get("psu_support") or []) <= set(CASE_PSU_SIZES)}
    same("case power supply sizes in the supplies' own spelling", wrong, {})


def fan_packs() -> None:
    def count(code, category="case_fan"):
        facts = part_codes.facts_for(category, [code])
        return facts["quantity"][0].value if "quantity" in facts else None

    for code, want in (("12SLIN1W3B", 3), ("14ALV21B", 1), ("12P283W", 3), ("12RSLIND1F1W", 1),
                       ("RF-D12TF-W1", 3), ("RF-D14DF-B1", 2), ("RF-D12SF-W1", 1),
                       ("NF-A12X25G2PWMSX2-PP", 2), ("NF-S12AULN", 1),
                       ("CO-9050119-WW", None), ("BL072", None), ("12SLIN1W3", None), ("NH-U12A", None)):
        same(f"fan pack {code}", count(code), want)
    same("only case fans", count("12SLIN1W3B", "case"), None)


def graphics() -> None:
    def fix(specs, sources=None):
        specs = dict(specs)
        chip_rules.correct_gpu(specs, dict(sources or {k: "vendor" for k in specs}))
        return specs

    card = {"chipset": "GeForce RTX 5070 Ti", "memory_gb": 16}
    same("wrong bus dropped", fix({**card, "memory_bus_bit": 192})["memory_bus_bit"], None)
    same("right bus kept", fix({**card, "memory_bus_bit": 256})["memory_bus_bit"], 256)
    pinned = fix({**card, "memory_bus_bit": 192}, {"memory_bus_bit": "override"})
    same("reviewed bus kept", pinned["memory_bus_bit"], 192)
    boost = fix({**card, "core_clock_mhz": 2482})
    same("boost in the core row", (boost["core_clock_mhz"], boost.get("boost_clock_mhz")), (None, 2482))
    same("base clock kept", fix({**card, "core_clock_mhz": 2295})["core_clock_mhz"], 2295)
    same("factory power limit kept", fix({**card, "tdp_w": 330})["tdp_w"], 330)
    same("unknown chip untouched", fix({"chipset": "Mystery 9", "memory_bus_bit": 7})["memory_bus_bit"], 7)
    same("bus spelling", canon_gpu_interface("PCI-Express 5.0 ×16"), "PCIe 5.0 x16")
    same("bus wired narrower", canon_gpu_interface("PCI Express 4.0 x16 (uses x8)"), "PCIe 4.0 x16 (uses x8)")
    same("external box", canon_gpu_interface("Thunderbolt 5"), "Thunderbolt 5")


def processors() -> None:
    def cpu(maker, model, tier="vendor", **specs):
        specs = {"manufacturer": maker, "model": model, **specs}
        sources = {k: tier for k in specs}
        infer_specs("cpu", specs, sources, {"text": f"{maker} {model}".lower(), "title": f"{maker} {model}",
                                            "detail_rows": []})
        return specs

    fixed = cpu("AMD", "Ryzen 7 7800X3D", socket="AM5", chipset_support=["AMD A320"])
    same("other socket's chipset", "AMD A320" in (fixed.get("chipset_support") or []), False)
    pinned = cpu("AMD", "Ryzen 7 7800X3D", "override", socket="AM5", chipset_support=["AMD B650"])
    same("reviewed chipsets kept", pinned.get("chipset_support"), ["AMD B650"])
    hedt = cpu("Intel", "Core i7-7740X", socket="LGA2066", chipset_support=["Intel X299"])
    same("LGA2066 chip keeps X299", hedt.get("chipset_support"), ["Intel X299"])
    same("other maker's graphics", "Intel" in str(cpu(
        "AMD", "Ryzen 5 9600X", socket="AM5", integrated_graphics="Intel UHD 770").get("integrated_graphics")), False)
    same("pulled chip is tray", bool(text.CPU_PACKAGING_TRAY_RE.search("Core i5 (PULL)")), True)


def power_and_cases() -> None:
    def psu(maker, title):
        specs, sources = {"manufacturer": maker}, {"manufacturer": "vendor"}
        infer_specs("psu", specs, sources, {"text": title.lower(), "title": title, "detail_rows": []})
        return specs.get("modular")

    same("focus is modular", psu("Seasonic", "Seasonic Focus GX-850"), "full")
    same("core GM is not known", psu("Seasonic", "Seasonic Core GM-650"), None)
    same("another maker's focus", psu("Antec", "Antec Focus 850W"), None)
    for note, want in (("Max VGA length ≤ 420mm", "420"), ("GPU Max Length 320mm", "320"),
                       ('תאימות לכרטיס מסך 415 מ"מ', "415"), ("Length Top ≤ 410mm / Side ≤ 270mm", None),
                       ("Max CPU cooler height 165mm", None)):
        match = _CASE_NOTE_GPU_RE.search(note)
        same(note, match and (match.group(1) or match.group(2)), want)


def titles() -> None:
    def color(shipped, *listings, source="vendor", category="case"):
        specs, sources = {"color": shipped}, {"color": source}
        witness.apply_color_witness(category, specs, sources,
                                    [{"vendor_id": v, "title_raw": t} for v, t in listings])
        return specs["color"]

    pair = (("tms", "Corsair H100i White"), ("1pc", "Corsair H100i לבן"))
    same("two shops beat the row", color("Black", *pair), "White")
    same("one shop does not", color("Black", pair[0]), "Black")
    same("shops that disagree", color("Black", pair[0], ("1pc", "H100i אדום")), "Black")
    same("reviewed colour", color("Black", *pair, source="override"), "Black")
    same("efficiency is not a colour", witness.title_colors("Antec 80 PLUS White 500W"), set())
    same("drive line is not a colour", witness.title_colors("WD Black SN850X"), set())

    for title, want in (("AMD Ryzen 5 3600 Tray Pull", "used"), ("כרטיס מסך משומש", "used"),
                        ("Cooler (Refurbished)", "refurbished"), ("מוחדש", "refurbished"),
                        ("Arctic P12 push-pull 5 pack", None), ("Fan pull-push kit", None),
                        ("Focused airflow", None)):
        same(title, offer_condition(title), want)
    same("used never beats new", outranked_offer({"condition": "used"}), True)
    same("plain offer ranks", outranked_offer({}), False)

    same("on-die ECC", bool(text.ECC_RE.search("DDR5 On-die ECC")), False)
    same("real ECC", bool(text.ECC_RE.search("DDR5 ECC RDIMM")), True)

    def drive(title, brand):
        row = {"title_raw": title, "brand": brand, "category": "storage"}
        return str(_storage_canonical_name([row], {"capacity_gb": 1000, "brand": brand, "drive_type": "SSD"}))

    same("PRO line in the name", "990 PRO" in drive("Samsung 990 PRO 1TB NVMe", "Samsung"), True)
    same("heatsink version named", "Heatsink" in drive("Samsung 990 PRO 1TB with Heatsink", "Samsung"), True)
    same("plain version", "Heatsink" in drive("Samsung 990 PRO 1TB NVMe", "Samsung"), False)


if __name__ == "__main__":
    for check in (part_numbers, case_power_supplies, fan_packs, graphics, processors, power_and_cases, titles):
        check()
    for failure in FAILURES:
        print("FAIL", failure)
    print("data accuracy rules:", f"{len(FAILURES)} failure(s)" if FAILURES else "ok")
    sys.exit(1 if FAILURES else 0)
