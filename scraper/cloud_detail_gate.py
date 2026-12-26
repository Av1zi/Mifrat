"""Offline eligibility for a detail attempt against a published scrape night."""
from datetime import datetime
import json
from pathlib import Path
import sys

from scraper.eilat import _stamp
from scraper.night import scrape_night
from scraper.ops.registry import VENDORS
from scripts.scrape_window import allowed, _now


def eligible(vendor: str, now: datetime, root: Path = Path(".")) -> bool:
    if vendor == "yahav" and VENDORS["yahav"].paused:
        return False
    if not allowed(now):
        return False
    path = root / "data" / "raw" / str(scrape_night(now)) / f"{vendor}.jsonl"
    if not path.exists():
        return False
    rows = 0
    try:
        with path.open(encoding="utf-8") as source:
            for line in source:
                row = json.loads(line)
                if (not isinstance(row, dict) or row.get("vendor_id") != vendor
                        or not row.get("url") or not row.get("vendor_sku")
                        or _stamp(row) > now or scrape_night(_stamp(row)) != scrape_night(now)):
                    return False
                rows += 1
    except (ValueError, OSError, OverflowError):
        return False
    return rows > 0


if __name__ == "__main__":
    raise SystemExit(0 if eligible(sys.argv[1], _now()) else 1)
