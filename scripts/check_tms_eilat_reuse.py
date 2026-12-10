"""Offline checks for reusing regular TMS responses in the Eilat pass."""

import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from scrapy import Request, signals
from scrapy.crawler import Crawler, CrawlerProcess
from scrapy.exceptions import IgnoreRequest
from scrapy.http import HtmlResponse, TextResponse
from scrapy.statscollectors import MemoryStatsCollector

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scraper.eilat import tms_lookup_counts
from scraper.spiders.tms import CLARIS_AVAILABILITY_URL, TmsSpider
from scraper.spiders.tms_eilat import TmsEilatSpider, load_regular_eilat_stock

PROFESSIONAL_GPU_PATH = "/computer-hardware-components/video-cards/professional-video-cards"


def tile(code: str, price: int) -> str:
    return f"""
    <div class="product-card">
      <div class="product-card__header">
        <div class="product-card__model"><a>{code}</a></div>
        <div class="product-card__name"><a href="/p/{code}">Product {code}</a></div>
        <div class="product-card__price"><span class="product-card__price-normal">₪ {price}</span></div>
      </div>
      <div class="info-storage-button" data-claris-code="{code}"></div>
    </div>
    """


def html(tiles: str, *, eilat: bool = False) -> HtmlResponse:
    count = tiles.count('class="product-card"')
    footer = f"מציג 1 - {count} מתוך {count} (1 עמודים)"
    page = f'<html><body class="{"eilat" if eilat else "main"}">{tiles}<footer>{footer}</footer></body></html>'
    return HtmlResponse("https://tms.co.il/test", body=page.encode(), encoding="utf-8")


def claris_response(request: Request, rows: list[dict]) -> TextResponse:
    return TextResponse(request.url, request=request,
                        body=json.dumps({"productsData": rows}).encode(), encoding="utf-8")


class FixtureTransport:
    def process_request(self, request):
        if request.method == "POST":
            if request.headers.get("Referer", b"").endswith(b"page=2"):
                raise IgnoreRequest("fixture widget timeout")
            return claris_response(request, [
                {"Code": "SHARED", "AvailabilityStatus": "in_stock"},
                {"Code": "SHARED", "AvailabilityStatus": "out_of_stock"},
            ])
        if "fixture_status" in request.meta and request.meta["fixture_status"] != 200:
            return HtmlResponse(request.url, status=request.meta["fixture_status"], request=request)
        if "fixture_status" in request.meta:
            body = tile("GPU", 100).replace('data-claris-code="GPU"', "")
            body += '<footer>מציג 1 - 1 מתוך 1 (1 עמודים)</footer>'
            return HtmlResponse(request.url, body=body.encode(), request=request, encoding="utf-8")
        end = 2 if "page=2" in request.url else 1
        if end == 2 and "lost" in request.url:
            raise IgnoreRequest("fixture category timeout")
        code = "FIRST" if end == 1 or "repeat" in request.url else "SECOND"
        body = tile(code, 100).replace(f'data-claris-code="{code}"', 'data-claris-code="SHARED"')
        if "wrong-mode" in request.url:
            body = f'<body class="eilat">{body}</body>'
        body += f'<footer>מציג {end} - {end} מתוך 2 (2 עמודים)</footer>'
        return HtmlResponse(request.url, body=body.encode(), request=request, encoding="utf-8")


class FixtureTms(TmsSpider):
    custom_settings = {
        **(TmsSpider.custom_settings or {}),
        "DOWNLOADER_MIDDLEWARES": {"__main__.FixtureTransport": 940},
        "ROBOTSTXT_OBEY": False, "DOWNLOAD_DELAY": 0, "AUTOTHROTTLE_ENABLED": False,
        "TELNETCONSOLE_ENABLED": False, "LOG_LEVEL": "ERROR",
    }

    def __init__(self, *, category: str, gpu_route: str = "", gpu_status: int | None = None, **kwargs):
        super().__init__(**kwargs)
        self.category = category
        self.gpu_route = gpu_route
        self.gpu_status = gpu_status

    def start_requests(self):
        yield self._category_request(f"https://tms.co.il/{self.category}", "cpu")
        if self.gpu_status is not None:
            request = self._category_request(f"https://tms.co.il/{self.gpu_route}", "gpu")
            request.meta["fixture_status"] = self.gpu_status
            yield request


class ReuseTests(unittest.TestCase):
    def test_main_and_eilat_request_both_gpu_category_routes(self):
        for spider, suffix in ((TmsSpider(), ""), (TmsEilatSpider(), "?eilat=1")):
            routes = {spider._page_id(request.url)[0]: request.url for request in spider.start_requests()}
            self.assertTrue({"/nvidia-cards", "/amd-cards"} <= routes.keys())
            self.assertNotIn("/intel-video-cards", routes)
            self.assertEqual(routes[PROFESSIONAL_GPU_PATH], f"https://tms.co.il{PROFESSIONAL_GPU_PATH}{suffix}")
            self.assertNotIn("/professional-cards", routes)
            self.assertNotIn("/professional-video-cards", routes)

    def test_category_without_results_or_pagination_has_specific_diagnostics(self):
        for cards, failure in (("", "missing_product_cards"), (tile("GPU", 100), "missing_pagination_evidence")):
            with self.subTest(failure=failure):
                spider = TmsSpider()
                response = HtmlResponse("https://tms.co.il/test?page=2", body=f"<body>{cards}</body>".encode(),
                                        encoding="utf-8")
                list(spider._parse_page(response, "gpu"))
                self.assertEqual(spider._validation_failure, f"/test page 2 {failure}")

    def test_single_repeated_card_tolerated_when_range_agrees(self):
        spider = TmsSpider()
        card = tile("MOBO-A", 500).replace("data-claris-code", "data-fixture-code")
        page1 = HtmlResponse("https://tms.co.il/motherboards",
                             body=f"<body>{card}<footer>מציג 1 - 1 מתוך 2 (2 עמודים)</footer></body>".encode(),
                             encoding="utf-8")
        list(spider._parse_page(page1, "motherboard"))
        page2 = HtmlResponse("https://tms.co.il/motherboards?page=2",
                             body=f"<body>{card}<footer>מציג 2 - 2 מתוך 2 (2 עמודים)</footer></body>".encode(),
                             encoding="utf-8")
        with self.assertLogs(level="WARNING") as logs:
            list(spider._parse_page(page2, "motherboard"))
        joined = "\n".join(logs.output)
        self.assertIn("tolerated_repeated_cards", joined)
        self.assertIn("MOBO-A", joined)
        self.assertIn("range=", joined)
        self.assertIsNone(spider._validation_failure)
        self.assertEqual(spider._tolerated_repeats, 1)

    def test_large_repeated_overlap_still_rejected(self):
        spider = TmsSpider()

        def cards(codes):
            return "".join(tile(code, 500).replace("data-claris-code", "data-fixture-code")
                           for code in codes)

        page1 = HtmlResponse("https://tms.co.il/motherboards",
                             body=f"<body>{cards('ABCDE')}<footer>מציג 1 - 5 מתוך 10 (2 עמודים)</footer></body>".encode(),
                             encoding="utf-8")
        list(spider._parse_page(page1, "motherboard"))
        page2 = HtmlResponse("https://tms.co.il/motherboards?page=2",
                             body=f"<body>{cards('ABCDF')}<footer>מציג 6 - 10 מתוך 10 (2 עמודים)</footer></body>".encode(),
                             encoding="utf-8")
        list(spider._parse_page(page2, "motherboard"))
        self.assertEqual(spider._validation_failure, "/motherboards page 2 repeated_product_cards")
        self.assertEqual(spider._tolerated_repeats, 0)

    def test_short_server_psu_landing_page_without_pagination(self):
        for spider in (TmsSpider(), TmsEilatSpider()):
            with self.subTest(region=spider.region):
                card = tile("SERVER-PSU", 500).replace("data-claris-code", "data-fixture-code")
                response = HtmlResponse(spider._mode_url("https://tms.co.il/server-psu"),
                                        body=f"<body>{card}</body>".encode(), encoding="utf-8")
                row, = spider._parse_page(response, "psu")
                self.assertEqual(row["price_ils"], 500)
                self.assertIsNone(spider._validation_failure)

    def test_short_workstation_gpu_landing_page_without_pagination(self):
        for spider, body_class in ((TmsSpider(), "main"), (TmsEilatSpider(), "eilat")):
            with self.subTest(region=spider.region):
                cards = (tile("GPU-A", 100) + tile("GPU-B", 200)).replace("data-claris-code", "data-fixture-code")
                response = HtmlResponse(spider._mode_url(f"https://tms.co.il{PROFESSIONAL_GPU_PATH}"),
                                        body=f'<body class="{body_class}">{cards}</body>'.encode(),
                                        encoding="utf-8")
                rows = list(spider._parse_page(response, "gpu"))
                self.assertEqual([(row["vendor_sku"], row["price_ils"]) for row in rows],
                                 [("GPU-A", 100), ("GPU-B", 200)])
                self.assertIsNone(spider._validation_failure)

    def test_workstation_gpu_route_still_rejects_incomplete_pages(self):
        for count, page, extra, reason in (
            (0, 1, "", "missing_product_cards"),
            (30, 1, "", "missing_pagination_evidence"),
            (2, 2, "", "missing_pagination_evidence"),
            (2, 1, '<ul class="pagination"><li><a href="?page=2">2</a></li></ul>',
             "missing_pagination_evidence"),
            (2, 1, "<footer>תוצאות 1 - 2 מתוך 3</footer>", "pagination_range_mismatch"),
            (2, 1, tile("GPU-0", 100), "duplicate_or_malformed_product_card"),
        ):
            with self.subTest(count=count, page=page, extra=extra):
                cards = "".join(tile(f"GPU-{i}", 100) for i in range(count))
                spider = TmsSpider()
                suffix = f"?page={page}" if page > 1 else ""
                response = HtmlResponse(f"https://tms.co.il{PROFESSIONAL_GPU_PATH}{suffix}",
                                        body=f"<body>{cards}{extra}</body>".encode(), encoding="utf-8")
                list(spider._parse_page(response, "gpu"))
                self.assertEqual(spider._validation_failure, f"{PROFESSIONAL_GPU_PATH} page {page} {reason}")

    def test_scrapy_keeps_both_pages_when_widget_requests_have_identical_bodies(self):
        from scrapy.settings import Settings
        from scraper.crawl_outcome import outcome
        from scraper.settings import TWISTED_REACTOR

        process = CrawlerProcess(Settings({"TWISTED_REACTOR": TWISTED_REACTOR, "LOG_ENABLED": False}))
        good = process.create_crawler(FixtureTms)
        repeated = process.create_crawler(FixtureTms)
        lost = process.create_crawler(FixtureTms)
        wrong_mode = process.create_crawler(FixtureTms)
        cases = [
            (PROFESSIONAL_GPU_PATH.lstrip("/"), 200, "empty", "ok"),
            (PROFESSIONAL_GPU_PATH.lstrip("/"), 404, "empty", "partial"),
        ]
        probe_runs = []
        items = []

        def record(item):
            items.append(item)

        good.signals.connect(record, signal=signals.item_scraped, weak=False)
        with tempfile.TemporaryDirectory() as tmp:
            feed = Path(tmp) / "tms_test.jsonl"
            good.settings.set("FEEDS", {str(feed): {"format": "jsonlines"}})
            process.crawl(good, category="unique")
            process.crawl(repeated, category="repeat")
            process.crawl(lost, category="lost")
            process.crawl(wrong_mode, category="wrong-mode")
            for route, status, baseline, expected in cases:
                probe = process.create_crawler(FixtureTms)
                probe_runs.append((route, status, baseline, expected, probe))
                process.crawl(probe, category="unique", gpu_route=route, gpu_status=status)
            process.start(install_signal_handlers=False)
            exported = [json.loads(line) for line in feed.read_text(encoding="utf-8").splitlines()]
            self.assertEqual({item["vendor_sku"] for item in exported}, {"FIRST", "SECOND"})
        self.assertEqual({item["vendor_sku"] for item in items}, {"FIRST", "SECOND"})
        self.assertTrue(all(item["in_stock"] is None for item in items))
        good_stats, repeated_stats, lost_stats, wrong_mode_stats = (
            crawler.stats for crawler in (good, repeated, lost, wrong_mode)
        )
        assert good_stats is not None and repeated_stats is not None
        assert lost_stats is not None and wrong_mode_stats is not None
        self.assertEqual(good_stats.get_value("downloader/request_method_count/POST"), 2)
        self.assertEqual(outcome(good_stats.get_stats(), len(items)), "ok")
        self.assertEqual(outcome(repeated_stats.get_stats(), 1), "ok")
        self.assertEqual(outcome(lost_stats.get_stats(), 1), "partial")
        self.assertIsNone(repeated_stats.get_value("tms/validation_failure"))
        self.assertEqual(repeated_stats.get_value("tms/tolerated_repeated_cards"), 1)
        self.assertEqual(lost_stats.get_value("tms/validation_failure"),
                         "/lost page 2 page_not_parsed")
        self.assertEqual(outcome(wrong_mode_stats.get_stats(), 0), "partial")
        for route, status, baseline, expected, probe in probe_runs:
            with self.subTest(route=route, status=status, baseline=baseline):
                assert probe.stats is not None
                stats = probe.stats.get_stats()
                self.assertEqual(stats["item_scraped_count"], 3 if status == 200 else 2)
                self.assertEqual(outcome(stats, stats["item_scraped_count"]), expected)

    def test_regular_records_branch_bool_separately_from_regular_stock(self):
        spider = TmsSpider()
        request, = spider._parse_page(html(tile("XN", 118)), "cpu")
        items = list(spider.parse_availability(claris_response(request, [{
            "Code": "xn", "AvailabilityStatus": "in_stock", "BranchAvailability": [
                {"name": "נתניה", "inStock": True}, {"name": "אילת", "inStock": False},
            ],
        }])))
        self.assertEqual(items[0]["price_ils"], 118)
        self.assertIs(items[0]["in_stock"], True)
        stock = items[0]["vendor_meta"]["claris_eilat_stock"]
        self.assertEqual((stock["code"], stock["in_stock"]), ("XN", False))
        self.assertIsNotNone(datetime.fromisoformat(stock["observed_at"]).tzinfo)

    def test_partial_cache_uses_the_existing_direct_page_request(self):
        spider = TmsEilatSpider()
        spider._reuse = True
        now = datetime.now(timezone.utc)
        spider._regular_stock = {"CACHE_F": (False, now, "CACHE_F"), "CACHE_T": (True, now, "CACHE_T")}
        out = list(spider._parse_page(html(
            tile("CACHE_F", 100) + tile("CACHE_T", 101) + tile("REGION_ONLY", 102), eilat=True
        ), "cpu"))
        req, = (o for o in out if isinstance(o, Request))
        self.assertEqual(req.url, CLARIS_AVAILABILITY_URL)
        self.assertEqual(json.loads(req.body), {"models": ["CACHE_F", "CACHE_T", "REGION_ONLY"]})
        items = list(spider.parse_availability(claris_response(req, [{
            "Code": "region_only", "AvailabilityStatus": "out_of_stock",
            "BranchAvailability": [{"name": "אילת", "inStock": True}],
        }])))
        self.assertEqual(tms_lookup_counts([dict(item) for item in items]), {
            "codes_reused": 0, "codes_requested": 3, "posts_avoided": 0, "posts_planned": 1,
            "eligible_posts": 0, "control_posts": 0, "compared": 0, "disagreed": 0, "direct_unknown": 2,
        })
        self.assertEqual([(i["price_ils"], i["in_stock"], i["channel"]) for i in (
            *items,
        )], [(100, None, "eilat"), (101, None, "eilat"), (102, True, "eilat")])

    def test_fully_cached_page_makes_no_claris_post(self):
        spider = TmsEilatSpider()
        spider._regular_stock = {"SKU": (False, datetime.now(timezone.utc), "SKU")}
        spider._reuse = True
        with patch("scraper.spiders.tms_eilat.sha256") as digest:
            digest.return_value.digest.return_value = b"\xff"
            item, = spider._parse_page(html(tile("SKU", 100), eilat=True), "cpu")
        self.assertIs(item["in_stock"], False)
        self.assertEqual(item["channel"], "eilat")
        self.assertEqual(tms_lookup_counts([item]), {
            "codes_reused": 1, "codes_requested": 0, "posts_avoided": 1, "posts_planned": 0,
            "eligible_posts": 1, "control_posts": 0,
        })

    def test_control_disagreement_invalidates_a_run_that_already_reused_stock(self):
        crawler = Crawler(TmsEilatSpider)
        spider = TmsEilatSpider.from_crawler(crawler)
        stats = MemoryStatsCollector(crawler)
        crawler.stats = stats
        now = datetime.now(timezone.utc)
        spider._regular_stock = {"A": (True, now, "A"), "B": (True, now, "B")}
        spider._reuse = True
        with patch("scraper.spiders.tms_eilat.sha256") as digest:
            digest.return_value.digest.return_value = b"\xff"
            first, = spider._parse_page(html(tile("A", 100), eilat=True), "cpu")
            self.assertIs(first["in_stock"], True)
            self.assertFalse(spider._incomplete)
            digest.return_value.digest.return_value = b"\x00"
            other = html(tile("B", 100), eilat=True).replace(url="https://tms.co.il/other")
            request, = spider._parse_page(other, "cpu")
        direct, = spider.parse_availability(claris_response(request, [{
            "Code": "B", "BranchAvailability": [{"name": "אילת", "inStock": False}],
        }]))
        self.assertIs(direct["in_stock"], False)
        self.assertTrue(spider._incomplete)
        self.assertFalse(spider._reuse)
        self.assertEqual(stats.get_value("tms/stock_disagreements"), 1)

    def test_loader_uses_only_recent_explicit_unambiguous_same_night_stock(self):
        night = "2026-12-03"
        now = datetime(2026, 12, 3, 3, tzinfo=timezone.utc)

        def row(key, value, stamp="2026-12-03T02:45:00Z", **kwargs):
            return {"vendor_id": "tms", "vendor_sku": key.strip().upper(), "vendor_meta": {
                "tms_run": "run",
                "claris_eilat_stock": {"code": key, "in_stock": value, "observed_at": stamp},
            }, **kwargs}

        rows = [row(" A ", False), row("b", True, "2026-12-03T02:31:00Z"),
                row("C", "true"), row("D", True, "2026-12-02T20:59:00Z"),
                row("E", True, "2026-12-03T03:01:00Z"), row("F", True, channel="eilat"),
                row("G", True), row("g", False), row("H", True, "2026-12-03T00:00:00"),
                {"vendor_id": "tms", "in_stock": True, "vendor_meta": {"tms_run": "run"}}]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tms.jsonl"
            self.assertEqual(load_regular_eilat_stock(path, night, now, "run"), {})
            path.write_text("invalid json\n" + "\n".join(map(json.dumps, rows)), encoding="utf-8")
            loaded = load_regular_eilat_stock(path, night, now, "run")
            self.assertEqual({key: stock for key, (stock, _, _) in loaded.items()}, {"A": False, "B": True})
            self.assertEqual(load_regular_eilat_stock(path, night, now, "other"), {})


if __name__ == "__main__":
    unittest.main()
