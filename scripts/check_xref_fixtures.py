#!/usr/bin/env python
"""
check_xref_fixtures.py - offline parser checks on real pages saved from the Nano
(scraper/fixtures/<site>/; the cloud cannot reach these sites).

A parser that stops reading a saved page, or starts joining on the wrong key,
fails here before it can write a wrong value into data/.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scraper.xref import ldlc  # noqa: E402

FIXTURES = ROOT / "scraper" / "fixtures"
failures = 0


def check(label: str, got, want) -> None:
    global failures
    if got != want:
        failures += 1
        print(f"FAIL {label}: got {got!r}, want {want!r}")


def page(site: str, name: str) -> str:
    return (FIXTURES / site / name).read_text(encoding="utf-8", errors="replace")


# LDLC: Noctua NH-U12A (EAN 9010018000160; the "Model" row is "NOCTUA NH-U12A").
parsed = ldlc.parse_page(page("ldlc", "product_NH-U12A.html"))
check("ldlc ean", parsed["ean"], "9010018000160")
check("ldlc model code", parsed["mpn"], "NH-U12A")
check("ldlc join keys", ldlc.page_keys(parsed), {"9010018000160", "NHU12A"})
check("ldlc cooler specs", ldlc.specs_for("cooler_air", parsed["rows"]), {
    "color": "Beige", "lighting": "No", "fan_size_mm": 120, "fan_rpm_min": 450,
    "fan_rpm_max": 2000, "noise_db": 22.6, "airflow_cfm": 60.1, "height_mm": 158,
    "fanless": False})
check("ldlc sockets are never read (one socket printed for many)",
      "sockets" in ldlc.specs_for("cooler_air", parsed["rows"]), False)
check("ldlc search tiles", ldlc.tile_urls(page("ldlc", "search_NH-U12A.html")),
      ["https://www.ldlc.com/en/product/PB00272562.html",
       "https://www.ldlc.com/en/product/PB00467328.html"])
check("ldlc search with no product is a miss", ldlc.tile_urls(page("ldlc", "search_CP-9020247-EU.html")), [])
check("ldlc search url", ldlc.search_url("NH-U12A"), "https://www.ldlc.com/en/search/NH-U12A/")

# LDLC memory: the search for the 1x16GB code CMG16GX4M1E3200C16 listed the 2x8GB kit.
kit = ldlc.parse_page(page("ldlc", "product_CMG16GX4M1E3200C16.html"))
check("ldlc lenient search: the page's keys do not include the code we asked for",
      "CMG16GX4M1E3200C16" in ldlc.page_keys(kit), False)
check("ldlc kit keys", ldlc.page_keys(kit), {"CMG16GX4M2E3200C16", "0840006649007"})
check("ldlc memory specs (RGB LED yes -> lighting not emitted)", ldlc.specs_for("memory", kit["rows"]), {
    "memory_type": "DDR4", "speed_mhz": 3200, "speed": "DDR4-3200", "form_factor": "DIMM",
    "module_count": 2, "module_size_gb": 8, "total_gb": 16, "cas_latency": 16,
    "voltage_v": 1.35, "heat_spreader": True, "registered": False})
fury = ldlc.parse_page(page("ldlc", "product_KF560C36BBE2-32.html"))
check("ldlc fury keys (code printed with the K2 kit suffix)", ldlc.page_keys(fury),
      {"KF560C36BBE2K232", "0740617345841"})
check("ldlc no-LED memory", ldlc.specs_for("memory", fury["rows"]).get("lighting"), "No")

# --- 2026-12-10 edge-audit regressions (pure parsers, no network) ----------
from scraper.icecat import mapping as icecat_mapping  # noqa: E402
from scraper.icecat.runner import _sheet_keys  # noqa: E402
from scraper.mfr import common as mfr_common  # noqa: E402
from scraper.mfr.client import PoliteClient  # noqa: E402
from scraper.xref import overclockers  # noqa: E402

_mpns = ('<span class="product-attributes-label">MPN</span>'
         '<span class="product-attributes-value">FIRST</span>'
         '<span class="product-attributes-label">MPN</span>'
         '<span class="product-attributes-value">SECOND</span>')
check("overclockers MPN first span wins", overclockers.parse_page(_mpns)["mpn"], "FIRST")

try:
    _storage = icecat_mapping.specs_for(
        "storage", {"HDD capacity": "4TB", "Width": "-", "Depth": "80", "Height": "20"})
    _dims_ok = True
except Exception as exc:  # noqa: BLE001 - recorded as a check failure below
    _storage, _dims_ok = {}, False
    print(f"dims-drive raised {type(exc).__name__}: {exc}")
check("icecat dims placeholder does not crash", _dims_ok, True)
check("icecat unbuffered is not registered",
      icecat_mapping.specs_for("memory", {"Buffered memory type": "Unbuffered"}).get("registered"), False)
check("icecat soldered is not SO-DIMM",
      icecat_mapping.specs_for("memory", {"Memory form factor": "Soldered"}).get("form_factor"), None)
check("icecat SO-DIMM still detected (control)",
      icecat_mapping.specs_for("memory", {"Memory form factor": "SO-DIMM"}).get("form_factor"), "SO-DIMM")
check("icecat features_of skips junk groups",
      icecat_mapping.features_of({"FeaturesGroups": ["junk", {"Features": [
          {"Feature": {"Name": {"Value": "Width"}}, "Value": ""},
          {"Feature": {"Name": {"Value": "Width"}}, "Value": "80"}]}]}),
      {"Width": "80"})
check("icecat sheet keys survive null BrandPartCode",
      "1234567890123" in _sheet_keys({"GeneralInfo": {"BrandPartCode": None, "GTIN": ["1234567890123"]}}),
      True)

check("mfr html_rows keeps unclosed-cell rows",
      mfr_common.html_rows("<table><tr><td>L1<td>V1</tr><tr><td>L2<td>V2</tr></table>"),
      [("L1", "V1"), ("L2", "V2")])
check("mfr section spacer does not reset the section",
      mfr_common.html_section_rows(
          "<table><tr><td>Section A</td></tr><tr><td></td></tr><tr><td>L</td><td>V</td></tr></table>"),
      [("section a", "L", "V")])
check("mfr norm_name strips punctuated brand",
      mfr_common.norm_name("be quiet! Pure Base 500", "be quiet!"), "purebase500")
check("mfr strict_name strips punctuated brand",
      mfr_common.strict_name("be quiet! Pure Base 500", "be quiet!"), "pure base 500")
check("mfr clean does not corrupt legacy entity prefixes",
      mfr_common.clean("&amplifier &copy2024 x&amp;y"), "&amplifier &copy2024 x&y")

_client = object.__new__(PoliteClient)
_client.base_url = "https://www.example.com"
setattr(_client, "_fetch", lambda url, cache=True: "OK")  # seam stub, no network
check("mfr client accepts uppercase host", _client.get("https://WWW.EXAMPLE.COM/page"), "OK")
check("mfr client accepts explicit port", _client.get("https://www.example.com:443/page"), "OK")
try:
    _client.get("https://evil.example.net/page")
    _escaped = "no error"
except ValueError:
    _escaped = "ValueError"
check("mfr client still refuses a foreign host", _escaped, "ValueError")

if failures:
    print(f"[xref-fixtures] {failures} failure(s)")
    sys.exit(1)
print("[xref-fixtures] saved pages parse as expected")
