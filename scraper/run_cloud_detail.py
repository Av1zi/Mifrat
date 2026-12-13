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
from scraper.eilat import ivory_price_refresh_queue
from scraper.spiders.detail_pages import IvoryDetailSpider, OnePcDetailSpider, YahavDetailSpider
from scraper.make_detail_pending import _listing, _load_jsonl, _pending, _usable_specs

SPIDERS = {"ivory": IvoryDetailSpider, "onepc": OnePcDetailSpider, "yahav": YahavDetailSpider}
# Ivory shares one budget between specs and observed regional prices.
# Two nightly passes can cover the current catalog before the 72h expiry.
IVORY_DETAIL_LIMIT = 330


def run(vendor: str) -> int:
    pending = _pending(vendor)
    entries = json.loads(pending.read_text(encoding="utf-8")) if pending.exists() else []
    output = Path(f"data/raw/detail/{vendor}.jsonl")
    refresh = []
    if vendor == "ivory":
        pending_count = len(entries)
        entries = entries[:IVORY_DETAIL_LIMIT]
        listings = _load_jsonl(_listing(vendor))
        prices = {row.get("url"): row.get("price_ils") for row in listings}
        entries = [{**entry, "listing_regular_price_ils": prices.get(entry["url"])} for entry in entries]
        metrics = {"pending_specs": pending_count, "spec_overflow": max(0, pending_count - len(entries))}
        refresh = ivory_price_refresh_queue(
            listings, _load_jsonl(output), entries,
            datetime.now(timezone.utc), IVORY_DETAIL_LIMIT - len(entries),
            metrics=metrics,
        )
        print(f"ivory Eilat refresh queue: {json.dumps(metrics, sort_keys=True)}", flush=True)
    if not (entries or refresh):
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
    samples: Counter[str] = Counter()

    def accepted(item, response, spider):
        nonlocal usable
        if _usable_specs(item.get("specs")):
            usable += 1
        extra = item.get("extra") or {}
        check = extra.get("ivory_eilat_check") or {}
        if check.get("ivory_refresh_reason") == "unchanged_sample":
            observed = extra.get("eilat_listing_price") or {}
            if observed.get("regular_price_ils") != check.get("listing_regular_price_ils"):
                samples[str(check.get("outcome") or "unknown") if not observed else "regular_changed_during_visit"] += 1
            elif observed.get("price_ils") == check.get("previous_eilat_price_ils"):
                samples["same_eilat_price"] += 1
            else:
                samples["changed_eilat_price"] += 1

    crawler.signals.connect(accepted, signal=signals.item_scraped, weak=False)
    if vendor == "ivory":
        process.crawl(crawler, entries=[*entries, *refresh])
    else:
        process.crawl(crawler)
    process.start()
    if vendor == "ivory":
        print(f"ivory unchanged-price sample: {dict(samples)}", flush=True)
    stats = crawler.stats.get_stats() if crawler.stats else {}
    count = int(stats.get("item_scraped_count", 0))
    result = outcome(stats, count)
    if result == "ok" and entries and not usable:
        result = "partial"
    write_result(f"{vendor}_detail", result, count)
    return 0 if result == "ok" else 3 if result == "blocked" else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("vendor", choices=SPIDERS)
    raise SystemExit(run(parser.parse_args().vendor))
