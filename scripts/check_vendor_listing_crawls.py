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


def yahav_product_page(category, title, price="400", breadcrumb=True):
    crumbs = (f'<ol class=breadcrumb><li class=breadcrumb-item>'
              f'<a href=/category/{category}/cat>Category</a></li></ol>'
              if breadcrumb else "")
    if price is None:
        price_block = '<span itemprop=price>התקשרו</span>'
    else:
        price_block = f'<span itemprop=price content={price}>{price} ₪</span>'
    return (f'<html><body>{crumbs}'
            f'<h1 itemprop=name class=p-name>{title}</h1>'
            f'<p itemprop=offers class=p-price>{price_block}</p>'
            f'<img itemprop=image src="/img/p/1/g1.png"></body></html>')


def yahav_sitemap(ids):
    locs = "".join(
        f'<url><loc>https://yahavpc.co.il/product/{pid}/slug-{pid}</loc></url>'
        for pid in ids
    )
    return ('<?xml version="1.0" encoding="UTF-8"?>'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            '<url><loc>https://yahavpc.co.il/</loc></url>'
            '<url><loc>https://yahavpc.co.il/category/12/cpu</loc></url>'
            f'{locs}</urlset>')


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
        elif parsed.netloc == "yahavpc.co.il" and parsed.path == "/sitemap.xml":
            if case == "challenge":
                return TextResponse(request.url, status=403, request=request,
                                    headers={"cf-mitigated": "challenge"})
            if case == "blocked":
                return TextResponse(request.url, status=403, request=request, body=b"forbidden")
            if case == "sitemap-error":
                return TextResponse(request.url, status=503, request=request, body=b"error")
            ids = [] if case == "sitemap-empty" else ["1", "2", "3"]
            return TextResponse(request.url, status=200, request=request,
                                body=yahav_sitemap(ids).encode(), encoding="utf8",
                                headers={"Content-Type": "application/xml"})
        elif parsed.netloc == "yahavpc.co.il" and parsed.path.startswith("/product/"):
            pid = parsed.path.split("/")[2]
            if (case == "redirect" and pid == "1"
                    and parsed.path in ("/product/1", "/product/1/slug-1")):
                return TextResponse(request.url, status=301, request=request,
                                    headers={"Location": "/product/1/slug"})
            if case == "page-error" and pid == "2":
                return TextResponse(request.url, status=503, request=request, body=b"error")
            if pid == "1":
                html = yahav_product_page(12, "Yahav CPU", 200)
            elif pid == "2":
                html = yahav_product_page(
                    14, "Yahav Board", None if case == "missing-price" else 300,
                    breadcrumb=case != "missing-breadcrumb")
            elif pid == "3":
                html = yahav_product_page(114, "Yahav Bag", 500)
            else:
                html = yahav_product_page(11, "Yahav Seed CPU", 250)
            return HtmlResponse(request.url, request=request, body=html.encode(), encoding="utf8")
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
    def test_yahav_product_requests(self):
        spider = yahav.YahavSpider()
        start = next(spider.start_requests())
        self.assertEqual(start.method, "GET")
        self.assertEqual(start.url, yahav.SITEMAP_URL)
        self.assertFalse(start.meta.get("dont_redirect"))
        product = spider._product_request("11270")
        self.assertEqual(product.method, "GET")
        self.assertEqual(product.url, "https://yahavpc.co.il/product/11270")
        self.assertEqual(product.callback.__name__, "parse_product")
        self.assertFalse(product.meta.get("dont_redirect"))
        canonical = spider._product_request(
            "11270", "https://yahavpc.co.il/product/11270/slug")
        self.assertEqual(canonical.url,
                         "https://yahavpc.co.il/product/11270/slug")

    def test_yahav_previous_snapshot_seed(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp)
            (raw / "detail").mkdir()
            (raw / "detail" / "yahav.jsonl").write_text(
                '{"vendor_sku": "999"}\n', encoding="utf-8")
            (raw / "2026-12-13").mkdir()
            (raw / "2026-12-13" / "yahav.jsonl").write_text(
                '{"vendor_id": "yahav", "vendor_sku": "11270"}\n'
                '{"vendor_id": "yahav", "vendor_sku": "10957"}\n'
                '{"vendor_id": "tms", "vendor_sku": "x"}\n', encoding="utf-8")
            self.assertEqual(yahav.previous_product_ids(raw), {"11270", "10957"})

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
            (yahav.YahavSpider, "complete", 2, 4, "ok"),
            (yahav.YahavSpider, "redirect", 2, 5, "ok"),
            (yahav.YahavSpider, "missing-price", 1, 4, "ok"),
            (yahav.YahavSpider, "missing-breadcrumb", 1, 4, "partial"),
            (yahav.YahavSpider, "page-error", 1, 4, "partial"),
            (yahav.YahavSpider, "sitemap-error", 0, 1, "partial"),
            (yahav.YahavSpider, "sitemap-empty", 0, 1, "partial"),
            (yahav.YahavSpider, "blocked", 0, 1, "blocked"),
            (yahav.YahavSpider, "challenge", 0, 1, "blocked"),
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
            patch.object(yahav, "previous_product_ids", return_value=set()),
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
                if case == "complete" and crawler.spider.name == "yahav":
                    cpu = next(i for i in listings if i["vendor_sku"] == "1")
                    self.assertIsNone(cpu["in_stock"])
                    self.assertEqual(cpu["price_ils"], 200)
                    self.assertEqual(cpu["category_guess"], "cpu")
                    self.assertEqual(cpu["url"], "https://yahavpc.co.il/product/1")
                    self.assertTrue(cpu["image_url"].endswith("/img/p/1/g1.png"))
                    self.assertEqual(
                        {i["vendor_sku"] for i in listings}, {"1", "2"})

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
        # 1PC/Yahav listing prices: negative, zero and unreadable prices are
        # no price.
        onepc_spider = object.__new__(onepc.OnePcSpider)
        row = onepc_spider._to_listing({"id": "123", "name": "Widget", "price": -50}, "cpu")
        assert row is not None
        self.assertIsNone(row["price_ils"])
        self.assertEqual(yahav._parse_price(["1,200"]), 1200)
        self.assertEqual(yahav._parse_price(["440 ₪"]), 440)
        self.assertIsNone(yahav._parse_price(["0"]))
        self.assertIsNone(yahav._parse_price(["-50"]))
        self.assertIsNone(yahav._parse_price(["לא זמין"]))
        self.assertEqual(
            yahav._product_id("https://yahavpc.co.il/product/11270/slug"), "11270")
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
