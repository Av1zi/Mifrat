"""Run listing completeness fixtures through Scrapy without vendor traffic."""
import json
import sys
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

from scrapy import signals
from scrapy.crawler import CrawlerProcess
from scrapy.http import HtmlResponse, TextResponse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scraper.crawl_outcome import outcome
from scraper.settings import TWISTED_REACTOR
from scraper.spiders import ivory, onepc, yahav

IVORY_ROUTES = [("cpu", "intel", 2674), ("motherboard", "amd", 2676)]
YAHAV_SLOTS = dict(list(yahav.SCOPED_SLOTS.items())[:2])


def candidate_page(offset, items, total, more, next_offset=None):
    return {"ok": True, "slot": "cpu", "offset": offset, "items": items, "total": total,
            "has_more": more, "next_offset": next_offset}


def cards_page(price):
    return (f'<article class="pcard" data-product-id="7"><div class="pcard-name">Fan</div>'
            f'<div class="pcard-prices">{price}</div></article>')


class FixtureDownloader:
    def __init__(self, crawler):
        self.crawler = crawler

    @classmethod
    def from_crawler(cls, crawler):
        return cls(crawler)

    def process_request(self, request):
        case = self.crawler.spider.case
        parsed = urlsplit(request.url)
        query = parse_qs(parsed.query)
        status = 200
        if "source_parent" in query:
            parent = int(query["source_parent"][0])
            product = {"id": parent, "parent": parent, "title": "Ivory part", "price": 100}
            if parent == 2676:
                if case == "http-error":
                    status = 503
                elif case == "wrong-parent":
                    product["parent"] = 2674
            selected = {"source_parent": str(parent), "products": {"item": product}}
            categories = [{"source_parent": 5347, "products": None}, selected,
                          {"source_parent": 2649, "products": None}]
            if parent == 2676:
                if case == "missing-target":
                    categories.remove(selected)
                elif case == "duplicate-target":
                    categories.append(selected.copy())
                elif case == "null-target":
                    selected["products"] = None
                elif case == "list-target":
                    selected["products"] = [product]
                elif case == "empty-target":
                    selected["products"] = []
            body = {"Build": {"categories": categories}}
        elif request.url == yahav.BUILD_INIT_URL:
            slots = list(YAHAV_SLOTS.items())
            if case == "missing-slot":
                slots.pop()
            body = {"categories": [{"ids": key, "name": value[0]} for key, value in slots]}
        elif request.url == yahav.BUILD_SEARCH_URL:
            first = tuple(json.loads(request.body)["Categories"]) == next(iter(YAHAV_SLOTS))
            body = {"products": [{"id": 1, "name": "Yahav part", "price": 200}]} if first else {"products": []}
            if not first and case == "bad-slot":
                body = {"error": "temporary"}
        elif "offset" in query:
            offset = int(query["offset"][0])
            product = {"id": offset + 1, "name": "1PC part", "price": 300}
            body = candidate_page(offset, [product], 2, offset == 0, 1 if offset == 0 else None)
            if offset == 1:
                if case == "wrong-offset":
                    body["offset"] = 0
                elif case == "repeated":
                    product["id"] = 1
                elif case == "http-error":
                    status = 503
            elif case == "missing-next":
                body["next_offset"] = None
            elif case == "blocked":
                status = 423
        elif parsed.path == "/web/cat/428":
            price = '<del>₪600</del> <span class="current-price">₪500</span>'
            if case == "bad-category":
                return HtmlResponse(request.url, request=request, body=b"<p>No product list</p>", encoding="utf8")
            if case == "ambiguous-terminal":
                html = "".join(cards_page(price).replace('data-product-id="7"', f'data-product-id="{i}"')
                               for i in range(10, 10 + onepc.CARDS_PER_PAGE))
                return HtmlResponse(request.url, request=request, body=html.encode(), encoding="utf8")
            return HtmlResponse(request.url, request=request, body=cards_page(price).encode(), encoding="utf8")
        else:
            raise AssertionError("unexpected fixture request")
        return TextResponse(request.url, status=status, request=request, body=json.dumps(body).encode(), encoding="utf8")


class ListingCrawlTests(unittest.TestCase):
    def test_sections_and_runner_verdicts(self):
        checks = [
            (ivory.IvorySpider, "complete", 2, 2, "ok"),
            (ivory.IvorySpider, "http-error", 1, 2, "partial"),
            (ivory.IvorySpider, "wrong-parent", 1, 2, "partial"),
            (ivory.IvorySpider, "missing-target", 1, 2, "partial"),
            (ivory.IvorySpider, "duplicate-target", 1, 2, "partial"),
            (ivory.IvorySpider, "null-target", 1, 2, "partial"),
            (ivory.IvorySpider, "list-target", 1, 2, "partial"),
            (ivory.IvorySpider, "empty-target", 1, 2, "ok"),
            (yahav.YahavSpider, "complete", 1, 3, "ok"),
            (yahav.YahavSpider, "missing-slot", 1, 2, "partial"),
            (yahav.YahavSpider, "bad-slot", 1, 3, "partial"),
            (onepc.OnePcSpider, "complete", 3, 3, "ok"),
            (onepc.OnePcSpider, "wrong-offset", 2, 3, "partial"),
            (onepc.OnePcSpider, "repeated", 2, 3, "partial"),
            (onepc.OnePcSpider, "http-error", 2, 3, "partial"),
            (onepc.OnePcSpider, "missing-next", 1, 2, "partial"),
            (onepc.OnePcSpider, "bad-category", 2, 3, "partial"),
            (onepc.OnePcSpider, "ambiguous-terminal", 26, 3, "partial"),
            (onepc.OnePcSpider, "blocked", 0, 1, "blocked"),
        ]
        process = CrawlerProcess({"TWISTED_REACTOR": TWISTED_REACTOR, "TELNETCONSOLE_ENABLED": False,
                                  "LOG_ENABLED": False})
        runs = []
        with (
            patch.object(ivory, "CATEGORIES", IVORY_ROUTES),
            patch.object(yahav, "SCOPED_SLOTS", YAHAV_SLOTS),
            patch.object(onepc, "SLOTS", {"cpu": "cpu"}),
            patch.object(onepc, "CAT_PAGES", {428: "case_fans"}),
        ):
            for base, case, items, requests, result in checks:
                settings = {**base.custom_settings, "ROBOTSTXT_OBEY": False, "RETRY_ENABLED": False,
                            "DOWNLOAD_DELAY": 0, "AUTOTHROTTLE_ENABLED": False,
                            "DOWNLOADER_MIDDLEWARES": {"__main__.FixtureDownloader": 940,
                                                       **base.custom_settings["DOWNLOADER_MIDDLEWARES"]}}
                spider = type(f"Fixture{base.__name__}", (base,), {"custom_settings": settings})
                crawler = process.create_crawler(spider)
                listings = []

                def record(item, listings=listings):
                    listings.append(item)

                crawler.signals.connect(record, signal=signals.item_scraped, weak=False)
                runs.append((crawler, case, items, requests, result, listings))
                process.crawl(crawler, case=case)
            process.start(install_signal_handlers=False)

        for crawler, case, items, requests, result, listings in runs:
            with self.subTest(vendor=crawler.spider.name, case=case):
                stats = crawler.stats.get_stats()
                self.assertEqual(len(listings), items)
                if case != "blocked":
                    self.assertEqual(stats.get("downloader/request_count"), requests)
                self.assertEqual(outcome(stats, len(listings)), result)
                if case == "complete" and crawler.spider.name == "onepc":
                    fan = next(i for i in listings if i["category_guess"] == "case_fans")
                    self.assertEqual(fan["price_ils"], 500)

    def test_ambiguous_html_price_stays_unknown(self):
        for text, expected in (("₪600 <span>₪500</span>", None), ("₪1,200", 1200),
                               ("<s>600</s><span>₪499.50</span>", 500)):
            page = HtmlResponse("https://1pc.co.il/web/cat/428", body=cards_page(text).encode(), encoding="utf8")
            self.assertEqual(onepc.OnePcSpider._card_price(page.css("article")[0]), expected)


if __name__ == "__main__":
    unittest.main()
