"""Seed data/matching/decision_anchors.json from published catalogs in git.

    python scripts/seed_decision_anchors.py [--since 2026-11-01]

A one-time bootstrap for decisions whose product left the catalog before the
build started to remember them (scraper/decision_memory.py). It records the
listings behind each reviewed product id on the last day the id was published.
Decisions themselves are never changed here.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scraper import decision_memory  # noqa: E402


def git(*args: str) -> bytes:
    return subprocess.check_output(["git", *args], cwd=ROOT)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--since", default="2026-11-01")
    args = parser.parse_args()
    live = json.loads((ROOT / "data/catalog.json").read_text(encoding="utf-8"))
    missing = decision_memory.decision_pids() - {p["product_id"] for p in live["products"]}
    total, seeded = len(missing), {}
    days: set[str] = set()
    for line in git("log", f"--since={args.since}", "--format=%H %cs", "--", "data/catalog.json").decode().splitlines():
        revision, day = line.split()
        if day in days or not missing:
            continue
        days.add(day)
        for product in json.loads(git("show", f"{revision}:data/catalog.json"))["products"]:
            if product["product_id"] in missing:
                missing.remove(product["product_id"])
                seeded[product["product_id"]] = {
                    "category": product["category"], "last_seen": day,
                    "listing_keys": sorted(offer["listing_key"] for offer in product["offers"])}
    decision_memory.write_seed({"products": seeded, "settled": {}})
    print(f"seeded {len(seeded)} of {total}; never published under their id: {sorted(missing)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
