"""Actual cloud detail runner, in-memory downloads only; no vendor traffic."""
import json
import os
import re
from datetime import datetime, timedelta, timezone
from dataclasses import replace
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    from scraper.cloud_detail_gate import eligible
    from scraper.ops.registry import VENDORS
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        now = datetime(2026, 12, 13, 1, 47, tzinfo=timezone.utc)
        path = root / "data/raw/2026-12-13/ivory.jsonl"
        assert not eligible("ivory", now, root)
        path.parent.mkdir(parents=True)
        row = {"vendor_id": "ivory", "vendor_sku": "SKU", "url": "https://www.ivory.co.il/catalog.php?id=1",
               "scraped_at": "2026-12-12T23:00:00+00:00"}
        path.write_text(json.dumps(row), encoding="utf-8")
        assert eligible("ivory", now, root)
        yahav_path = path.with_name("yahav.jsonl")
        yahav_path.write_text(json.dumps({**row, "vendor_id": "yahav"}), encoding="utf-8")
        assert eligible("yahav", now, root) == (not VENDORS["yahav"].paused)
        with patch.dict(VENDORS, ivory=replace(VENDORS["ivory"], paused="test")):
            assert not eligible("ivory", now, root), "a pause must hold for every vendor"
        assert not eligible("ivory", now.replace(hour=7), root)
        for stamp in ("2026-12-11T23:00:00+00:00", "2026-12-13T02:00:00+00:00", "invalid"):
            path.write_text(json.dumps({**row, "scraped_at": stamp}), encoding="utf-8")
            assert not eligible("ivory", now, root)
    workflow = (ROOT / ".github/workflows/scrape-cloud.yml").read_text(encoding="utf-8")
    assert 'if: "!cancelled() && steps.blocked.outputs.marker' in workflow, "block marker must survive failed listing"
    detail = workflow.split("  detail-scrape:\n", 1)[1].split("  publish-detail:\n", 1)[0]
    publish = workflow.split("  publish-detail:\n", 1)[1]
    for job in (detail, publish):
        expected = "vendor: [ivory, onepc]" if VENDORS["yahav"].paused else "vendor: [ivory, onepc, yahav]"
        assert "fail-fast: false" in job and expected in job
        assert "publish-detail-${{ matrix.vendor }}" in job, "shared artifact loses vendor isolation"
        assert 'data/raw/detail/$VENDOR.jsonl' in job and 'data/images/$VENDOR/' in job
    assert "python -m scraper.run_cloud_detail" in detail, "workflow bypasses real outcomes"
    assert "steps.crawl.outcome == 'success'" in detail, "failed crawl can still fetch images"
    assert detail.index('make_detail_pending mark') < detail.index('Report failed detail phase')
    assert "!cancelled() && needs.detail-scrape.result != 'skipped'" in publish
    # Syntax-check every shell run block with bash, no execution and no tools
    # from vendor data. This catches indentation/multiline array mistakes.
    blocks = re.findall(r"^        run: \|\n((?:          .*\n|\n)+)", detail + publish, re.M)
    for block in blocks:
        script = "\n".join(line[10:] for line in block.splitlines())
        subprocess.run(["bash", "-n"], input=script, text=True, check=True, capture_output=True)
    for vendor in ("ivory", "onepc", "yahav"):
        cases = ["success", "blocked", "crashed", "empty", "no_specs"]
        if vendor == "ivory":
            cases.extend(["price_refresh", "spec_prices", "request_failed", "unreported", "full_catalog"])
        for case in cases:
            result = subprocess.run([sys.executable, str(Path(__file__)), "--engine", vendor, case],
                                    cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
                                    errors="replace", env={**os.environ, "PYTHONUTF8": "1"})
            if result.returncode:
                print(f"[cloud-detail] FAIL {vendor}/{case}: {result.stdout[-2000:]} {result.stderr[-2000:]}")
                return 1
    print("[cloud-detail] pass - workflow checks and 20 real-engine cases, including Ivory spec prices and failures")
    return 0


if __name__ == "__main__":
    if sys.argv[1:2] != ["--engine"]:
        raise SystemExit(main())
    from scrapy.crawler import Crawler, CrawlerProcess
    from scrapy.http import HtmlResponse
    from twisted.internet.defer import succeed
    from scraper import run_cloud_detail as runner
    from scraper.ops.registry import VENDORS, collection_paused
    from scraper.eilat import ivory_catalog_id, ivory_detail_rows
    from scraper.items import DetailItem
    vendor, case = sys.argv[2:]
    requests = []
    # The transport fixtures still test the active code path after a pause.
    if collection_paused(vendor):
        with patch.object(runner, "CrawlerProcess", side_effect=AssertionError("network runner created")):
            assert runner.run(vendor) == 1
        VENDORS[vendor] = replace(VENDORS[vendor], paused=None)

    class Handler:
        @classmethod
        def from_crawler(cls, crawler):
            return cls()

        def close(self):
            return succeed(None)

        def download_request(self, request, spider=None):
            requests.append(request.url)
            catalog_id = ivory_catalog_id(request.url)
            status = 403 if case == "blocked" and (request.url.endswith("/2") or catalog_id == "2") else 200
            body = b"<html>fixture</html>"
            if case in {"price_refresh", "spec_prices", "request_failed", "full_catalog"}:
                if case == "full_catalog" and catalog_id == "2":
                    return succeed(HtmlResponse(request.url, request=request, status=301, headers={
                        "Location": "https://www.ivory.co.il/named-product.html"}))
                if case == "request_failed":
                    return succeed(HtmlResponse(request.url, request=request, status=404, body=b"missing"))
                regional = (b'<div class="eilatprice_product"><span id="priceforeilat">850</span></div>'
                            if catalog_id == "2" or case == "full_catalog" else b"")
                body = (b'<div id="pricetotalitemjs"><span class="print-actual-price">1000</span>'
                         + regional + b"</div>")
                if case == "full_catalog" and not catalog_id:
                    body += (b'<meta property="og:url" content="https://www.ivory.co.il/catalog.php?id=2">'
                             b'<input id="iditem" name="id" value="2">')
                if case == "spec_prices" or (case == "full_catalog" and catalog_id == "1"):
                    body += b'<div id="panel2"><li><div>Model</div><div>Fixture</div></li></div>'
            return succeed(HtmlResponse(request.url, request=request, status=status,
                                        body=body, encoding="utf-8"))

    base = runner.SPIDERS[vendor]

    class FixtureSpider(base):
        custom_settings = {**base.custom_settings, "DOWNLOAD_HANDLERS": {
            "http": "__main__.Handler", "https": "__main__.Handler"},
            "DOWNLOAD_DELAY": 0, "AUTOTHROTTLE_ENABLED": False, "LOG_LEVEL": "ERROR"}

        def parse_detail(self, response):
            if case in {"price_refresh", "spec_prices", "request_failed", "full_catalog"}:
                yield from super().parse_detail(response)
                return
            if case == "unreported" and ivory_catalog_id(response.url) == "2":
                return
            if case == "crashed":
                raise ValueError("fixture callback failed")
            yield DetailItem(vendor_id=vendor, vendor_sku=response.meta["vendor_sku"],
                             specs={} if case == "no_specs" else {"model": "fixture"}, url=response.url)

    class Process(CrawlerProcess):
        def create_crawler(self, cls):
            return super().create_crawler(cls if isinstance(cls, Crawler) else FixtureSpider)

    with tempfile.TemporaryDirectory() as tmp:
        os.environ["SCRAPY_SETTINGS_MODULE"] = "scraper.settings"
        old = Path.cwd()
        os.chdir(tmp)
        try:
            pending = Path(f"data/detail_pending/{vendor}.json")
            pending.parent.mkdir(parents=True)
            entries = [{"vendor_sku": str(i), "url": f"https://{base.allowed_domains[0]}/{i}"}
                       for i in (1, 2, 3)]
            if vendor == "ivory":
                entries = [{"vendor_sku": str(i), "url": f"https://www.ivory.co.il/catalog.php?id={i}",
                            "vendor_id": vendor, "price_ils": 1000}
                           for i in range(1, 684 if case == "full_catalog" else 4)]
                if case == "empty":
                    entries = []
                listing = Path(f"data/raw/{datetime.now(timezone.utc).date()}/ivory.jsonl")
                listing.parent.mkdir(parents=True)
                listing.write_text("\n".join(map(json.dumps, entries)), encoding="utf-8")
            pending.write_text(json.dumps([] if case in {"empty", "price_refresh"} else
                                          entries[:1] if case == "full_catalog" else entries))
            output = Path(f"data/raw/detail/{vendor}.jsonl")
            output.parent.mkdir(parents=True)
            existing = '{"vendor_sku":"old","specs":{"model":"existing"}}\n'
            output.write_text(existing)
            if case == "full_catalog":
                with patch.object(runner, "CrawlerProcess", Process):
                    assert runner.run(vendor) == 0
                saved = [json.loads(line) for line in output.read_text()[len(existing):].splitlines()]
                assert len(saved) == len(entries) == 683
                assert sum(not item.get("price_refresh") for item in saved) == 1
                assert len(requests) == 684, "only the single 301 should cause an extra request"
                priced = ivory_detail_rows(output, [dict(row, listing_key=row["vendor_sku"]) for row in entries],
                                           datetime.now(timezone.utc))
                assert len(priced) == len(entries) and priced["2"]["price_ils"] == 850
                raise SystemExit(0)
            if case in {"spec_prices", "request_failed"}:
                with patch.object(runner, "CrawlerProcess", Process):
                    assert runner.run(vendor) == (0 if case == "spec_prices" else 1)
                saved = [json.loads(line) for line in output.read_text()[len(existing):].splitlines()]
                assert len(requests) == len(saved) == 3, "missing a pending spec visit"
                assert all(row["extra"]["ivory_eilat_check"]["requested_catalog_id"] for row in saved)
                if case == "spec_prices":
                    assert all(row["specs"] and not row.get("price_refresh") for row in saved)
                    assert sum("eilat_listing_price" in row["extra"] for row in saved) == 1
                else:
                    assert all(row["extra"]["ivory_eilat_check"]["outcome"] == "request_failed" for row in saved)
                    assert all(not row.get("specs") for row in saved)
                raise SystemExit(0)
            if case == "price_refresh":
                now = datetime.now(timezone.utc)
                listings = [
                    {"vendor_id": vendor, "vendor_sku": str(i), "price_ils": 1000,
                     "url": f"https://www.ivory.co.il/catalog.php?id={i}"}
                    for i in range(1, 5)
                ]
                listing = Path(f"data/raw/{now.date()}/ivory.jsonl")
                listing.write_text("\n".join(map(json.dumps, listings)), encoding="utf-8")
                history = [dict(listings[i - 1], specs={"model": "previous specs"},
                                scraped_at=(now - age).isoformat())
                           for i, age in [(1, timedelta(days=4)), (3, timedelta()), (4, timedelta(days=1))]]
                existing += "".join(json.dumps(row) + "\n" for row in history)
                output.write_text(existing, encoding="utf-8")
                with patch.object(runner, "CrawlerProcess", Process):
                    assert runner.run("ivory") == 0
                assert sorted(requests) == [listings[i - 1]["url"] for i in (1, 2, 4)], requests
                text = output.read_text(encoding="utf-8")
                assert text.startswith(existing), "recorded specs were overwritten"
                refreshed = [json.loads(line) for line in text[len(existing):].splitlines()]
                assert len(refreshed) == 3
                assert all(row.get("price_refresh") and "specs" not in row for row in refreshed)
                by_sku = {item["vendor_sku"]: item["extra"] for item in refreshed}
                assert by_sku["2"]["eilat_listing_price"] == {
                    "price_ils": 850, "regular_price_ils": 1000,
                }
                assert "eilat_listing_price" not in by_sku["1"], "a page with no price fabricated an observation"
                assert by_sku["1"]["ivory_eilat_check"] == {
                    "outcome": "no_eilat_price",
                    "requested_catalog_id": "1", "page_catalog_id": "1",
                    "listing_regular_price_ils": 1000,
                }
                priced = ivory_detail_rows(output, [dict(row, listing_key=row["vendor_sku"]) for row in listings],
                                           datetime.now(timezone.utc))
                assert set(priced) == {"2"} and priced["2"]["price_ils"] == 850
                raise SystemExit(0)
            with patch.object(runner, "CrawlerProcess", Process):
                code = runner.run(vendor)
            assert code == {"success": 0, "blocked": 3, "crashed": 1, "empty": 0, "no_specs": 1, "unreported": 1}[case], "empty specs reported success"
            text = output.read_text()
            assert text.startswith(existing), "existing detail history overwritten"
            expected = {"success": 4, "blocked": 2, "crashed": 1, "empty": 1, "no_specs": 4, "unreported": 3}[case]
            assert len(text.splitlines()) == expected, "completed rows lost or failed response stored"
            expected_requests = {"success": 3, "blocked": 2, "crashed": 3, "empty": 0, "no_specs": 3, "unreported": 3}[case]
            assert len(requests) == expected_requests, "downloads continued after block"
        finally:
            os.chdir(old)
