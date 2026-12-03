"""Offline checks for reusing regular TMS responses in the Eilat pass."""

import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from scrapy import Request
from scrapy.http import HtmlResponse, TextResponse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scraper.eilat import tms_lookup_counts
from scraper.spiders.tms import CLARIS_AVAILABILITY_URL, TmsSpider
from scraper.spiders.tms_eilat import TmsEilatSpider, load_regular_eilat_stock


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
    page = f'<html><body class="{"eilat" if eilat else "main"}">{tiles}</body></html>'
    return HtmlResponse("https://tms.co.il/test", body=page.encode(), encoding="utf-8")


def claris_response(request: Request, rows: list[dict]) -> TextResponse:
    return TextResponse(request.url, request=request,
                        body=json.dumps({"productsData": rows}).encode(), encoding="utf-8")


class ReuseTests(unittest.TestCase):
    def test_regular_records_branch_bool_separately_from_regular_stock(self):
        spider = TmsSpider()
        request, = spider.parse(html(tile("XN", 118)), "cpu")
        items = list(spider.parse_availability(claris_response(request, [{
            "Code": "xn", "AvailabilityStatus": "in_stock", "BranchAvailability": [
                {"name": "נתניה", "inStock": True}, {"name": "אילת", "inStock": False},
            ],
        }])))
        self.assertEqual(items[0]["price_ils"], 118)
        self.assertIs(items[0]["in_stock"], True)
        self.assertEqual(items[0]["vendor_meta"]["claris_eilat_stock"], {
            "code": "XN", "in_stock": False,
        })

    def test_eilat_only_uncached_code_hits_claris(self):
        spider = TmsEilatSpider()
        spider._regular_stock = {"CACHE_F": False, "CACHE_T": True}
        out = list(spider.parse(html(
            tile("CACHE_F", 100) + tile("CACHE_T", 101) + tile("REGION_ONLY", 102), eilat=True
        ), "cpu"))
        req, = (o for o in out if isinstance(o, Request))
        self.assertEqual(req.url, CLARIS_AVAILABILITY_URL)
        self.assertEqual(json.loads(req.body), {"models": ["REGION_ONLY"]})
        cached = [o for o in out if not isinstance(o, Request)]
        extra, = list(spider.parse_availability(claris_response(req, [{
            "Code": "region_only", "AvailabilityStatus": "out_of_stock",
            "BranchAvailability": [{"name": "אילת", "inStock": True}],
        }])))
        self.assertEqual(tms_lookup_counts([*cached, extra]), {
            "codes_reused": 2, "codes_requested": 1, "posts_avoided": 0, "posts_planned": 1,
        })
        self.assertEqual([(i["price_ils"], i["in_stock"], i["channel"]) for i in (
            *cached, extra,
        )], [(100, False, "eilat"), (101, True, "eilat"), (102, True, "eilat")])

    def test_fully_cached_page_makes_no_claris_post(self):
        spider = TmsEilatSpider()
        spider._regular_stock = {"SKU": False}
        item, = spider.parse(html(tile("SKU", 100), eilat=True), "cpu")
        self.assertIs(item["in_stock"], False)
        self.assertEqual(item["channel"], "eilat")
        self.assertEqual(tms_lookup_counts([item]), {
            "codes_reused": 1, "codes_requested": 0, "posts_avoided": 1, "posts_planned": 0,
        })

    def test_loader_uses_only_recent_explicit_unambiguous_same_night_stock(self):
        night = "2026-12-03"
        now = datetime(2026, 12, 3, 3, tzinfo=timezone.utc)

        def row(key, value, stamp="2026-12-03T02:00:00Z", **kwargs):
            return {"vendor_id": "tms", "scraped_at": stamp, "vendor_meta": {
                "claris_eilat_stock": {"code": key, "in_stock": value},
            }, **kwargs}

        rows = [row(" A ", False), row("b", True, "2026-12-02T23:15:00Z"),
                row("C", "true"), row("D", True, "2026-12-02T20:59:00Z"),
                row("E", True, "2026-12-03T03:01:00Z"), row("F", True, channel="eilat"),
                row("G", True), row("g", False), row("H", True, "2026-12-03T00:00:00"),
                {"vendor_id": "tms", "in_stock": True, "scraped_at": "2026-12-03T00:00:00Z"}]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tms.jsonl"
            self.assertEqual(load_regular_eilat_stock(path, night, now), {})
            path.write_text("invalid json\n" + "\n".join(map(json.dumps, rows)), encoding="utf-8")
            self.assertEqual(load_regular_eilat_stock(path, night, now), {"A": False, "B": True})


if __name__ == "__main__":
    unittest.main()
