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
from scraper.spiders import ivory, onepc, tms, yahav
from scraper.spiders.detail_pages import YahavDetailSpider
from scraper.spiders.ksp_detail import parse_specification
from scraper.spiders.tms_eilat import TmsEilatSpider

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
            if case == "challenge":
                return TextResponse(request.url, status=403, request=request,
                                    headers={"cf-mitigated": "challenge"})
            if case == "redirect":
                return TextResponse(request.url, status=301, request=request,
                                    headers={"Location": "/changed-builder"})
            if case == "blocked":
                status = 403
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
    def test_yahav_builder_posts(self):
        spider = yahav.YahavSpider()
        spider._slot_order = list(yahav.SCOPED_SLOTS)
        for request, endpoint in ((next(spider.start_requests()), "BuildInit"),
                                  (spider._slot_request(0), "BuildSearch")):
            self.assertEqual(request.method, "POST")
            self.assertEqual(request.url, "https://yahavpc.co.il/api/" + endpoint)
            self.assertEqual(request.headers["Origin"], b"https://yahavpc.co.il")
            self.assertEqual(request.headers["Referer"], b"https://yahavpc.co.il/build")
            self.assertTrue(request.meta.get("dont_redirect"))

    def test_missing_price_diagnostics(self):
        fixture = Path(__file__).resolve().parents[1] / "scraper/fixtures/eilat/tms_missing_prices.html"
        response = HtmlResponse("https://tms.co.il/fixture", body=fixture.read_bytes(), encoding="utf8")
        for key, reason in (("quote", "explicit_quote"), ("empty", "empty_price_block"),
                            ("unknown", "unreadable_price_text")):
            header = response.css(f"#{key}")
            diagnostic = tms.missing_price_diagnostic(header)
            self.assertEqual(diagnostic["reason"], reason)
            self.assertIsNone(tms.parse_tile_prices("", None, diagnostic["text"])["price_ils"])
            self.assertNotIn("privateScript", json.dumps(diagnostic))
            self.assertNotIn("must-not-survive", json.dumps(diagnostic))
        # Exercise actual tile emission and the per-pass evidence bound.
        tiles = "".join(f'<div class="product-card"><div class="product-card__header">'
                        f'<div class="product-card__model"><a>{i}</a></div>'
                        f'<div class="product-card__name"><a href="/{i}">Fixture</a></div>'
                        '<div class="product-card__price"><span>מחיר מיוחד</span></div></div></div>'
                        for i in range(15))
        response = HtmlResponse("https://tms.co.il/fixture", body=tiles.encode(), encoding="utf8")
        from scrapy.crawler import Crawler
        from scrapy.statscollectors import MemoryStatsCollector
        for base in (tms.TmsSpider, TmsEilatSpider):
            crawler = Crawler(base)
            crawler.stats = MemoryStatsCollector(crawler)
            spider = base.from_crawler(crawler)
            rows = [dict(row) for row in spider._parse_page(response, "cpu") if not hasattr(row, "method")]
            self.assertEqual(len(rows), 15)
            self.assertEqual(crawler.stats.get_value("tms/missing_price/unreadable_price_text"), 15)
            self.assertEqual(sum("text" in row["vendor_meta"]["missing_price"] for row in rows), 1)
            self.assertTrue(all(row["price_ils"] is None for row in rows))

    def test_builder_candidate_is_not_a_price_source(self):
        product = {"id": 123, "parent": 2674, "title": "Fixture", "barcode": "SKU", "price": 100,
                   "eilat_price": 85}
        response = TextResponse("https://www.ivory.co.il/fixture", encoding="utf8", body=json.dumps({
            "Build": {"categories": [{"source_parent": 2674, "products": {"itm-123": product}}]}
        }).encode())
        row = dict(next(ivory.IvorySpider().parse(response, "cpu", 2674)))
        self.assertEqual(row["vendor_meta"]["regional_field_candidates"], {"eilat_price": 85})
        self.assertNotIn("eilat", row["vendor_meta"])
        self.assertEqual(row["price_ils"], 100)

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
            (yahav.YahavSpider, "blocked", 0, 1, "blocked"),
            (yahav.YahavSpider, "challenge", 0, 1, "blocked"),
            (yahav.YahavSpider, "redirect", 0, 1, "partial"),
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
                if result == "blocked" and crawler.spider.name == "yahav":
                    self.assertEqual(stats.get("downloader/request_count"), 1)
                    self.assertEqual(stats.get("crawl/completed_sections"), 0)
                    self.assertEqual(stats.get("crawl/block_status"), 403)
                    self.assertEqual(stats.get("crawl/block_challenge"), case == "challenge")
                if case == "complete" and crawler.spider.name == "onepc":
                    fan = next(i for i in listings if i["category_guess"] == "case_fans")
                    self.assertEqual(fan["price_ils"], 500)

    def test_ambiguous_html_price_stays_unknown(self):
        for text, expected in (("₪600 <span>₪500</span>", None), ("₪1,200", 1200),
                               ("<s>600</s><span>₪499.50</span>", 500)):
            page = HtmlResponse("https://1pc.co.il/web/cat/428", body=cards_page(text).encode(), encoding="utf8")
            self.assertEqual(onepc.OnePcSpider._card_price(page.css("article")[0]), expected)

    def test_parser_edge_cases_2026_12_10(self):
        """Audit regressions: malformed tile/page text drops instead of
        crashing; zero/negative vendor prices are no price; repeated spec
        labels keep every occurrence."""
        # TMS tile prices: commas-only captures are not prices.
        self.assertEqual(tms.parse_tile_prices("", ",,,", "")["price_ils"], None)
        self.assertEqual(tms.parse_tile_prices("", None, "₪,,,")["price_ils"], None)
        self.assertEqual(tms.parse_tile_prices("", "₪1,299", "")["price_ils"], 1299)
        # TMS page identity: a junk page param reads as page 1, never raises.
        self.assertEqual(tms.TmsSpider._page_id("https://tms.co.il/cat?page=abc"), ("/cat", 1))
        self.assertEqual(tms.TmsSpider._page_id("https://tms.co.il/cat?page=3"), ("/cat", 3))
        # TMS claris keys: RLM entities strip like LRM ones.
        self.assertEqual(tms.TmsSpider._claris_key("&rlm;CODE123"), "CODE123")
        self.assertEqual(tms.TmsSpider._claris_key("&#8207;CODE123"), "CODE123")
        self.assertEqual(tms.TmsSpider._claris_key("&#x200F;CODE123"), "CODE123")
        # 1PC/Yahav listing prices: negative is no price (Yahav still drops
        # its documented ₪0 builder inclusions outright).
        onepc_spider = object.__new__(onepc.OnePcSpider)
        row = onepc_spider._to_listing({"id": "123", "name": "Widget", "price": -50}, "cpu")
        assert row is not None
        self.assertIsNone(row["price_ils"])
        yahav_spider = object.__new__(yahav.YahavSpider)
        yahav_spider._seen = {}
        row = yahav_spider._to_listing({"id": 7, "name": "Widget", "price": -50}, "cpu")
        assert row is not None
        self.assertIsNone(row["price_ils"])
        yahav_spider._seen = {}
        self.assertIsNone(yahav_spider._to_listing({"id": 8, "name": "Free option", "price": 0}, "cpu"))
        # Yahav detail attributes: a <br> before the value must not swallow
        # the row, and a third repeated label keeps the middle value too.
        detail = object.__new__(YahavDetailSpider)
        page = HtmlResponse(
            "https://yahavpc.co.il/x",
            body=('<div class="p-attr"><span class="p-key">RAM :</span><br>8GB</div>').encode(),
            encoding="utf8")
        self.assertEqual(detail._parse_attributes(page), {"RAM": "8GB"})
        rows = "".join(
            f'<div class="p-attr"><span class="p-key">RAM</span>{v}</div>'
            for v in ("8GB", "16GB", "32GB"))
        page = HtmlResponse("https://yahavpc.co.il/x", body=rows.encode(), encoding="utf8")
        self.assertEqual(detail._parse_attributes(page),
                         {"RAM": "8GB", "RAM 2": "16GB", "RAM 3": "32GB"})
        # KSP detail specification: same per-occurrence suffix rule.
        spec = parse_specification({"result": {"specification": {"items": [
            {"head": "X", "body": "1"}, {"head": "X", "body": "2"}, {"head": "X", "body": "3"}]}}})
        self.assertEqual(spec, {"X": "1", "X 2": "2", "X 3": "3"})


if __name__ == "__main__":
    unittest.main()
