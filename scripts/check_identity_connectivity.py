"""A variant removed from a group cannot remain its identity bridge."""
from __future__ import annotations

import copy
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scraper.grouping import match_listings
from check_identity_merge import FAILURES, check_i1


def main() -> int:
    def row(vendor, sku, model, color, pn):
        return {"vendor_id": vendor, "vendor_sku": sku,
                "listing_key": f"{vendor}:{sku}", "category_normalized": "gpu",
                "brand": "ASUS", "mpn": pn, "title_raw": model,
                "attributes": {"model": model, "color": color,
                               "memory_gb": 16, "memory_type": "GDDR7"}}

    black = row("ivory", "black", "Dual GeForce RTX 5060 Ti OC", "Black", "90YV0MH0-M0NA00")
    white_long = row("onepc", "white", "Dual GeForce RTX 5060 Ti OC", "White", "90YV0MH6-M0NA00")
    white_short = row("tms", "white", "Dual RTX 5060 Ti OC", "White", "90YV0MH6-M0NA00")
    ksp = row("ksp", "390282", "Dual RTX 5060 Ti OC", "Black", None)
    with TemporaryDirectory() as tmp:
        manual = Path(tmp) / "manual.json"
        manual.write_text('{"products": [], "blocked_pairs": []}', encoding="utf-8")
        result = match_listings([black, white_long, white_short, ksp], manual_path=manual)
    FAILURES.clear()
    check_i1({"products": result["products"]})
    failures = list(FAILURES)
    assigned = result["assignments"]
    if assigned[black["listing_key"]] == assigned[ksp["listing_key"]]:
        failures.append("black and KSP joined only through white variant's removed bridge")
    if assigned[white_long["listing_key"]] != assigned[white_short["listing_key"]]:
        failures.append("white offers sharing a part number must remain together")
    if len(result["products"]) != 3:
        failures.append(f"expected three directly-connected products, got {len(result['products'])}")
    for failure in failures:
        print(f"[identity-connectivity] FAIL {failure}")
    if failures:
        return 1
    print("[identity-connectivity] pass - removed variant cannot connect surviving offers")
    # A directly shared code or maker PN is still valid evidence. The fix
    # must not turn conservative disconnection into unconditional splitting.
    same = row("ksp", "same", black["attributes"]["model"], "Black", None)
    pn_twin = copy.deepcopy(ksp)
    pn_twin["mpn"] = black["mpn"]
    for label, twin in (("same model", same), ("same part number", pn_twin)):
        with TemporaryDirectory() as tmp:
            manual = Path(tmp) / "manual.json"
            manual.write_text('{"products": [], "blocked_pairs": []}', encoding="utf-8")
            result = match_listings([copy.deepcopy(black), twin], manual_path=manual)
        if len(result["products"]) != 1:
            print(f"[identity-connectivity] FAIL {label} must still connect")
            return 1
    print("[identity-connectivity] pass - surviving model/part-number bridges still join")

    # Barcodes can chain: once B has moved onto A, a third listing that shares
    # B's other barcode must follow it there, not land on B's retired id and
    # drop out of the catalog.
    def boxed(vendor, sku, **barcodes):
        return {"vendor_id": vendor, "vendor_sku": sku, "listing_key": f"{vendor}:{sku}",
                "category_normalized": "other_part", "title_raw": f"part from {vendor}",
                "attributes": barcodes}

    chain = [boxed("aa", "x1", ean="4711377001168"),
             boxed("bb", "x2", ean="4711377001168", upc="0761345100908"),
             boxed("cc", "x3", upc="0761345100908"),
             boxed("dd", "x4", ean="5030917290220")]
    with TemporaryDirectory() as tmp:
        manual = Path(tmp) / "manual.json"
        manual.write_text('{"products": [], "blocked_pairs": []}', encoding="utf-8")
        products = match_listings(chain, manual_path=manual)["products"]
    if sorted(len(p["offers"]) for p in products) != [1, 3]:
        print(f"[identity-connectivity] FAIL chained barcodes gave {[len(p['offers']) for p in products]} offers")
        return 1
    print("[identity-connectivity] pass - chained barcodes keep every offer")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
