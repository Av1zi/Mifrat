"""Run one cloud detail vendor, preserving append-only rows and real outcomes.

Workflow matrix jobs isolate vendors. A block/callback error fails this run,
but already captured rows remain available for ledger marking/publication.
Never use a successful Scrapy CLI exit as proof the crawl succeeded.
"""
import argparse
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scrapy import signals
from scrapy.crawler import CrawlerProcess
from scrapy.utils.project import get_project_settings
from scraper.crawl_outcome import outcome, write_result
from scraper.ops.registry import VENDORS
from scraper.eilat import NO_EILAT_PRICE, ivory_catalog_id, ivory_detail_queue, ivory_requested_id
from scraper.spiders.detail_pages import IvoryDetailSpider, OnePcDetailSpider, YahavDetailSpider
from scraper.make_detail_pending import _listing, _load_jsonl, _pending, _usable_specs

SPIDERS = {"ivory": IvoryDetailSpider, "onepc": OnePcDetailSpider, "yahav": YahavDetailSpider}


def run(vendor: str) -> int:
    if vendor == "yahav" and VENDORS["yahav"].paused:
        print("[error] YahavPC detail paused; no requests made", file=sys.stderr)
        return 1
    pending = _pending(vendor)
    entries = json.loads(pending.read_text(encoding="utf-8")) if pending.exists() else []
    output = Path(f"data/raw/detail/{vendor}.jsonl")
    spec_count = len(entries)
    expected_ids = set()
    if vendor == "ivory":
        listings = _load_jsonl(_listing(vendor))
        entries = ivory_detail_queue(listings, _load_jsonl(output), entries, datetime.now(timezone.utc))
        spec_count = sum(not entry.get("price_refresh") for entry in entries)
        expected_ids = {ivory_catalog_id(entry["url"]) for entry in entries}
        print(f"ivory Eilat: {len(listings)} listings, {len(entries)} visits planned "
              f"({spec_count} with specs)", flush=True)
    if not entries:
        write_result(f"{vendor}_detail", "ok", 0)
        return 0
    output.parent.mkdir(parents=True, exist_ok=True)
    settings = get_project_settings()
    settings.set("TELNETCONSOLE_ENABLED", False, priority="cmdline")
    settings.set("FEEDS", {str(output): {"format": "jsonlines", "encoding": "utf8",
                 "store_empty": False, "overwrite": False}}, priority="cmdline")
    process = CrawlerProcess(settings)
    crawler = process.create_crawler(SPIDERS[vendor])
    usable = 0
    checks: Counter[str] = Counter()
    checked_ids = set()

    def accepted(item, response, spider):
        nonlocal usable
        if _usable_specs(item.get("specs")):
            usable += 1
        if vendor == "ivory":
            check = (item.get("extra") or {}).get("ivory_eilat_check") or {}
            checks[check.get("outcome", "unknown")] += 1
            checked_ids.add(ivory_requested_id(item))

    crawler.signals.connect(accepted, signal=signals.item_scraped, weak=False)
    if vendor == "ivory":
        process.crawl(crawler, entries=entries)
    else:
        process.crawl(crawler)
    process.start()
    if vendor == "ivory":
        print(f"ivory Eilat: {len(checked_ids & expected_ids)}/{len(expected_ids)} checks recorded, "
              f"outcomes={dict(checks)}", flush=True)
    stats = crawler.stats.get_stats() if crawler.stats else {}
    count = int(stats.get("item_scraped_count", 0))
    result = outcome(stats, count)
    if result == "ok" and checks[NO_EILAT_PRICE] > max(10, count // 4):
        # Normally about 2% of pages. A jump means the price markup moved, so
        # do not let "no Eilat price" quietly empty the column.
        print(f"[error] ivory Eilat: {checks[NO_EILAT_PRICE]}/{count} pages show no Eilat price; "
              "check the page markup", file=sys.stderr)
        result = "partial"
    if result == "ok" and ((spec_count and not usable) or checked_ids != expected_ids):
        result = "partial"
    write_result(f"{vendor}_detail", result, count)
    return 0 if result == "ok" else 3 if result == "blocked" else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("vendor", choices=SPIDERS)
    raise SystemExit(run(parser.parse_args().vendor))
