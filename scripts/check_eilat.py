"""Gate: Eilat prices are scraped, attached and kept out of regular prices.

Offline (code level). Pins:
  1. the Ivory tile parser on saved category tiles (Eilat price, sale price,
     a tile with no Eilat price gives no row);
  2. the KSP bms parser (an item not sold in Eilat and the "Error Code: 851"
     no-session answer are told apart);
  3. TMS Eilat-branch stock and the Eilat-mode URL;
  4. `eilat.attach`: twins get the Eilat price, an implausible one is
     dropped, a thin crawl is partial, Eilat-only items come only from a
     fresh, complete TMS crawl and never carry a regular price;
  5. the site row: `eilat_min_price` never changes `min_price`, and an
     Eilat-only offer never sets it;
  6. price history ignores Eilat rows, Eilat files and Eilat-only offers.

    python scripts/check_eilat.py
"""

from __future__ import annotations

import json
import contextlib
import io
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
if isinstance(sys.stdout, io.TextIOWrapper):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from scrapy.http import HtmlResponse, Request  # noqa: E402

from scraper import build_price_history, eilat  # noqa: E402
from scraper.matching import enrich_listing, offer_from_listing  # noqa: E402
from scraper.site_data import _trim_product  # noqa: E402
from scraper.spiders.detail_pages import IvoryDetailSpider, ivory_detail_eilat_price  # noqa: E402
from scraper.spiders.ivory_eilat import parse_tiles  # noqa: E402
from scraper.spiders.ksp import _as_int  # noqa: E402
from scraper.spiders.ksp_eilat import parse_bms, snapshot_uins  # noqa: E402
from scraper.spiders.tms_eilat import eilat_branch_stock, eilat_url  # noqa: E402
from datetime import datetime, timezone
from unittest.mock import patch

FIXTURES = ROOT / "scraper" / "fixtures" / "eilat"
problems: list[str] = []


def expect(label: str, got, want) -> None:
    if got != want:
        problems.append(f"{label}: got {got!r}, want {want!r}")


def tiles(name: str) -> dict[str, dict]:
    body = (FIXTURES / name).read_bytes()
    resp = HtmlResponse(url="https://www.ivory.co.il/catalog.php?act=cat&id=1", body=body, encoding="utf-8")
    return {t["id"]: t for t in parse_tiles(resp)}


def check_ivory() -> None:
    case = tiles("ivory_tiles.html")
    expect("ivory plain Eilat tile", (case.get("157396") or {}).get("eilat"), 372)
    sale = tiles("ivory_tiles_sale.html")
    expect("ivory sale tile reads the Eilat sale price", (sale.get("37837") or {}).get("eilat"), 419)
    cpu = tiles("ivory_tiles_cpu.html")
    expect("ivory Eilat tile", (cpu.get("45329") or {}).get("eilat"), 507)
    expect("ivory regular price beside it", (cpu.get("45329") or {}).get("regular"), 599)
    expect("ivory tile without an Eilat price gives no row", "85530" in cpu, False)


def check_ivory_queue() -> None:
    from datetime import timedelta

    now = datetime(2026, 12, 19, 5, tzinfo=timezone.utc)
    expect("every Ivory page is visited nightly (owner: accuracy first)", eilat.IVORY_RECHECK_NIGHTS, 1)
    with patch.object(eilat, "IVORY_RECHECK_NIGHTS", 7), patch.object(eilat, "DETAIL_MAX_AGE", timedelta(days=10)):
        check_ivory_rotation(now, 7)
    row = {"vendor_id": "ivory", "vendor_sku": "1", "price_ils": 135, "url": "https://www.ivory.co.il/catalog.php?id=1"}
    yesterday = {**row, "scraped_at": (now - timedelta(hours=24)).isoformat(),
                 "extra": {"eilat_listing_price": {"price_ils": 114, "regular_price_ils": 135},
                           "ivory_eilat_check": {"requested_catalog_id": "1", "outcome": "price_observed"}}}
    expect("an unchanged price checked last night is checked again tonight",
           len(eilat.ivory_detail_queue([row], [yesterday], [], now)), 1)


def check_ivory_rotation(now, cycle) -> None:
    from datetime import timedelta

    tonight = eilat.scrape_night(now).toordinal() % cycle

    def listing(i, price=135):
        return {"vendor_id": "ivory", "vendor_sku": str(i), "price_ils": price,
                "url": f"https://www.ivory.co.il/catalog.php?id={i}"}

    def visit(i, age, outcome="price_observed", regular=135, url=None):
        check = {"requested_catalog_id": str(i), "outcome": outcome, "listing_regular_price_ils": regular}
        if url:
            check.update(page_catalog_id=str(i), page_id_source=eilat.IVORY_PAGE_ID_SOURCE)
        extra = {"ivory_eilat_check": check}
        if outcome == "price_observed":
            extra["eilat_listing_price"] = {"price_ils": 114, "regular_price_ils": regular}
        return {**listing(i), **({"url": url} if url else {}),
                "scraped_at": (now - timedelta(hours=age)).isoformat(), "extra": extra}

    def ids(queue):
        return {int(r["url"].split("=")[1]) for r in queue}

    rows = [listing(i) for i in range(1, 701)]
    rows[1]["vendor_sku"] = rows[0]["vendor_sku"]  # shared barcode
    queue = eilat.ivory_detail_queue(rows + [rows[0]], [], [listing(4), listing(3), listing(4), listing(999)], now)
    expect("with no history every current ID is visited once", (len(queue), len(ids(queue))), (700, 700))
    expect("only current pending specs come first, once",
           [r["vendor_sku"] for r in queue if not r.get("price_refresh")], ["4", "3"])
    expect("spec and price visits get the current regular price",
           {r["listing_regular_price_ils"] for r in queue}, {135})

    rota = {i for i in range(1, 701) if i % cycle == tonight}
    settled = [visit(i, 24) for i in range(1, 701)]
    expect("unchanged prices only get their weekly recheck",
           ids(eilat.ivory_detail_queue(rows, settled, [], now)), rota)
    seen_nights = {i: 0 for i in range(1, 701)}
    for day in range(cycle):
        for i in ids(eilat.ivory_detail_queue(rows, settled, [], now + timedelta(days=day))):
            seen_nights[i] += 1
    expect("one full cycle reaches every ID", min(seen_nights.values()) >= 1, True)

    a, b, c, d, e, f = [i for i in range(100, 120) if i % cycle != tonight][:6]
    history = [r for r in settled if ivory_id(r) not in {a, b, c, d, e, f}] + [
        visit(a, 24, "redirect_unverified"), visit(b, 24, "missing_price_field"),
        visit(c, 24, "request_failed"), visit(d, 24, "no_eilat_price"),
        visit(e, 24, regular=150), visit(f, 24 * cycle)]
    due = ids(eilat.ivory_detail_queue(rows, history, [], now)) - rota
    expect("unsettled, repriced and overdue IDs are visited; a settled 'no price' is not", due, {a, b, c, e, f})
    expect("pending specs are visited whatever the price state",
           ids(eilat.ivory_detail_queue(rows, settled, [listing(d)], now)) - rota, {d})
    expect("no second attempt in one scrape night, including pending specs",
           ids(eilat.ivory_detail_queue(rows, history + [visit(a, 1, "request_failed"), visit(d, 1)],
                                        [listing(d)], now)) - rota, {b, c, e, f})

    named = "https://www.ivory.co.il/some-product.html"
    def target(history):
        return [r.get("visit_url") for r in eilat.ivory_detail_queue([listing(a, 150)], history, [], now)]
    expect("a named page is opened without its redirect", target([visit(a, 24, url=named)]), [named])
    expect("after a failed visit the catalog ID is used again",
           target([visit(a, 48, url=named), visit(a, 24, "request_failed")]), [None])


def ivory_id(row) -> int:
    return int(eilat.ivory_requested_id(row))


def check_ivory_sale_page() -> None:
    from scraper.spiders.detail_pages import _ivory_prices

    page = (FIXTURES / "ivory_product_sale.html").read_text(encoding="utf-8")
    start = page.index('    <tr><td class="eilat-sale-price')
    eilat_row = page[start:page.index("</tr>", start) + 5]
    eilat_cell = '<span data-price="211" class="price_product_page">211</span>'

    def read(markup):
        return _ivory_prices(HtmlResponse("https://www.ivory.co.il/x.html", body=markup, encoding="utf-8"))

    expect("Ivory sale page supplies the sale and Eilat prices", read(page),
           ({"price_ils": 211, "regular_price_ils": 250}, "price_observed"))
    expect("Ivory sale page without an Eilat row is an answer", read(page.replace(eilat_row, "")),
           ({"regular_price_ils": 250}, "no_eilat_price"))
    for label, markup, outcome in (
        ("an Eilat row with no amount", page.replace(eilat_cell, ""), "missing_price_field"),
        ("two tables that disagree", page.replace(eilat_cell, eilat_cell.replace("211", "212"), 1),
         "ambiguous_price_field"),
        ("an Eilat row in one table only", page.replace(eilat_row, "", 1), "ambiguous_price_field"),
        ("a box that disagrees with the table", page.replace('data-price="250" data-totalprice', 'data-price="350" data-totalprice'),
         "unreadable_price"),
        ("an Eilat price above the sale price", page.replace(">211<", ">260<"), "unreadable_price"),
    ):
        expect(f"Ivory sale page rejects {label}", read(markup), (None, outcome))


def check_ivory_detail() -> None:
    from scraper.normalize_and_match import _attach_eilat

    markup = (FIXTURES / "ivory_product_prices.html").read_bytes()
    catalog_id = "109936"
    sku = "4710000000000"
    url = f"https://www.ivory.co.il/catalog.php?id={catalog_id}"
    request = Request(url, meta={"vendor_sku": sku, "ivory_catalog_id": catalog_id})

    def response(body=markup):
        return HtmlResponse(url, body=body, request=request, encoding="utf-8")

    want = {"price_ils": 114, "regular_price_ils": 135}
    expect("Ivory normal PDP supplies both displayed prices",
           ivory_detail_eilat_price(response(), catalog_id), want)
    item = dict(next(IvoryDetailSpider().parse_detail(response())))
    expect("Ivory ordinary detail item keeps observed prices",
           item.get("extra"), {"eilat_listing_price": want, "ivory_eilat_check": {
               "outcome": "price_observed", "requested_catalog_id": catalog_id, "page_catalog_id": catalog_id}})
    slug_response = response(markup + b'<div id="panel2"><li><div>Model</div><div>Fixture</div></li></div>')
    slug_response = slug_response.replace(url="https://www.ivory.co.il/example-product.html")
    slug_item = dict(next(IvoryDetailSpider().parse_detail(slug_response)))
    expect("Ivory SEO redirect preserves ordinary specs", slug_item.get("specs", {}).get("Model"), "Fixture")
    expect("Ivory SEO redirect records rejection", slug_item.get("extra"), {
        "ivory_eilat_check": {"outcome": "redirect_unverified", "requested_catalog_id": catalog_id}})
    refresh_request = request.replace(meta={**request.meta, "price_refresh": True})
    refresh = slug_response.replace(request=refresh_request)
    attempts = [dict(item) for item in IvoryDetailSpider().parse_detail(refresh)]
    expect("a redirected refresh advances the queue without recording a price",
           [(o.get("url"), o.get("price_refresh"), o.get("extra")) for o in attempts],
           [(slug_response.url, True, {"ivory_eilat_check": {
               "outcome": "redirect_unverified", "requested_catalog_id": catalog_id}})])
    # Minimal identity markup from redirected Ivory product 100958. The
    # URL slug itself carries no trustworthy evidence of the catalog ID.
    graph = f'<meta property="og:url" content="{url}">'.encode()
    purchase = f'<input id="iditem" name="id" value="{catalog_id}">'.encode()
    proof = graph + purchase
    verified_response = refresh.replace(body=proof + markup)
    verified = dict(next(IvoryDetailSpider().parse_detail(verified_response)))
    expect("redirect with two exact own-page identifiers supplies both prices",
           verified["extra"].get("eilat_listing_price"), want)
    expect("record the actual destination and verified ID",
           (verified["url"], verified["extra"]["ivory_eilat_check"].get("page_catalog_id")),
           (refresh.url, catalog_id))
    for label, identity in (
        ("only og", graph), ("only form", purchase), ("duplicate form", proof + purchase),
        ("conflicting graph", graph.replace(b"109936", b"1") + purchase),
        ("conflicting form", proof.replace(b'value="109936"', b'value="1"')),
        ("wrong host", proof.replace(b"www.ivory.co.il", b"other.example")),
        ("duplicate graph", proof + graph), ("unrelated data attribute", graph + b'<aside data-id="109936"/>'),
        ("conflicting canonical", proof + b'<link rel="canonical" href="https://www.ivory.co.il/catalog.php?id=42">'),
    ):
        expect(f"redirect rejects {label}",
               ivory_detail_eilat_price(refresh.replace(body=identity + markup), catalog_id), None)
    for dest in ("https://other.example/example.html", "https://www.ivory.co.il/catalog.php?id=1",
                 "https://www.ivory.co.il/other.html?id=1", "https://www.ivory.co.il/"):
        expect(f"redirect cannot use identity at {dest}",
               ivory_detail_eilat_price(verified_response.replace(url=dest), catalog_id), None)
    expect("ambiguous price box on a verified redirect still rejected",
           ivory_detail_eilat_price(refresh.replace(body=proof + markup + markup), catalog_id), None)
    expect("direct URL conflicting with the purchase form rejected",
           ivory_detail_eilat_price(response(proof.replace(b'value="109936"', b'value="1"') + markup),
                                     catalog_id), None)
    other = refresh.replace(url="https://www.ivory.co.il/catalog.php?id=1")
    mismatch = dict(next(IvoryDetailSpider().parse_detail(other)))
    expect("a mismatched ID is only a rejected price attempt", mismatch.get("price_refresh"), True)
    expect("a mismatched catalog ID retains both IDs", mismatch["extra"]["ivory_eilat_check"], {
        "outcome": "redirect_unverified", "requested_catalog_id": catalog_id, "page_catalog_id": "1"})
    offsite = refresh.replace(url="https://example.test/example-product.html")
    offsite_item = dict(next(IvoryDetailSpider().parse_detail(offsite)))
    expect("an offsite redirect cannot supply specs or prices",
           (offsite_item.get("specs"), offsite_item["extra"].get("eilat_listing_price")), (None, None))
    empty = dict(next(IvoryDetailSpider().parse_detail(response(b"<html></html>"))))
    expect("empty ordinary spec page records price failure",
           empty["extra"]["ivory_eilat_check"]["outcome"], "missing_price_box")
    expect("Ivory wrong catalog ID rejected", ivory_detail_eilat_price(response(), "1"), None)
    regular_only = markup.split(b'<div class="eilatprice ')[0] + b"</h3>"
    unpriced = dict(next(IvoryDetailSpider().parse_detail(response(regular_only))))
    expect("a page showing only a regular price is a settled answer",
           (unpriced["extra"]["ivory_eilat_check"]["outcome"], "eilat_listing_price" in unpriced["extra"]),
           ("no_eilat_price", False))
    renamed = dict(next(IvoryDetailSpider().parse_detail(response(markup.replace(b"priceforeilat", b"other")))))
    expect("Eilat markup we cannot read is not 'no Eilat price'",
           renamed["extra"]["ivory_eilat_check"]["outcome"], "missing_price_field")
    expect("missing current price never uses unrelated amount",
           ivory_detail_eilat_price(response(markup.replace(b"priceforeilat", b"other")), catalog_id), None)
    expect("ambiguous Eilat amount rejected",
           ivory_detail_eilat_price(response(markup.replace(b"114 ", b"114-119 ")), catalog_id), None)

    now = datetime(2026, 12, 3, 11, tzinfo=timezone.utc)
    main = listing("ivory", sku, 135, url)
    main.update(stale=False, scraped_at="2026-12-03T10:30:00+00:00")
    with tempfile.TemporaryDirectory() as temp:
        raw = Path(temp)
        path = raw / "detail" / "ivory.jsonl"
        path.parent.mkdir()
        detail = {**item, "scraped_at": "2026-12-03T10:00:00+00:00"}

        def put(rows):
            path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")

        slug_detail = {**verified, "scraped_at": detail["scraped_at"]}
        put([slug_detail])
        expect("a proven slug joins to its requested ID",
               eilat.ivory_detail_rows(path, [main], now).get(main["listing_key"], {}).get("price_ils"), 114)
        expect("a proven slug cannot bypass the listing price check",
               eilat.ivory_detail_rows(path, [{**main, "price_ils": 139}], now), {})
        for update in ({"page_catalog_id": "1"}, {"requested_catalog_id": "1"},
                       {"page_id_source": None}, {"outcome": "redirect_unverified"}):
            extra = slug_detail["extra"]
            put([{**slug_detail, "extra": {**extra, "ivory_eilat_check": {
                **extra["ivory_eilat_check"], **update}}}])
            expect("unproven slug never joins", eilat.ivory_detail_rows(path, [main], now), {})
        put([{**slug_detail, "url": "https://other.example/example.html"}])
        expect("foreign destination with matching metadata rejected",
               eilat.ivory_detail_rows(path, [main], now), {})
        put([detail, {**mismatch, "scraped_at": "2026-12-03T10:15:00+00:00"}])
        expect("rejected foreign ID cannot attach to the redirected product",
               eilat.ivory_detail_rows(path, [listing("ivory", sku, 135,
                   "https://www.ivory.co.il/catalog.php?id=1")], now), {})
        put([detail])
        sibling = listing("ivory", sku, 135, "https://www.ivory.co.il/catalog.php?id=1")
        expect("Ivory shared barcode only attaches on the matching ID",
               list(eilat.ivory_detail_rows(path, [main, sibling], now)), [main["listing_key"]])
        with patch("scraper.normalize_and_match.RAW_DIR", raw), \
             patch("scraper.normalize_and_match.find_latest_snapshot", return_value=None), \
             contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            new, states = _attach_eilat([main], {"ivory": {"stale": False}}, now)
            _, incomplete = _attach_eilat([main.copy(), sibling], {"ivory": {"stale": False}}, now)
            none_here = {**unpriced, "url": sibling["url"], "scraped_at": detail["scraped_at"], "extra": {
                "ivory_eilat_check": {"outcome": "no_eilat_price", "requested_catalog_id": "1",
                                      "page_catalog_id": "1", "listing_regular_price_ils": 135}}}
            put([detail, none_here])
            _, settled = _attach_eilat([main.copy(), sibling], {"ivory": {"stale": False}}, now)
        expect("Ivory detail joins the normal offer", main.get("eilat_price_ils"), 114)
        expect("Ivory detail never guesses Eilat stock from regular stock", main.get("eilat_in_stock"), None)
        expect("same-night price is fresh at offer level", main.get("eilat_stale"), False)
        expect("all Ivory listings have current observed prices", states["ivory"]["state"], eilat.FRESH)
        expect("a missing sibling price keeps Ivory partial", incomplete["ivory"]["state"], eilat.PARTIAL)
        expect("a page that shows no Eilat price completes coverage",
               (settled["ivory"]["state"], settled["ivory"]["measurements"]["checked_count"],
                settled["ivory"]["measurements"]["priced_count"]), (eilat.FRESH, 2, 1))
        expect("Ivory fresh coverage measurement survives site export",
               eilat.site_meta(states)["vendors"]["ivory"].get("measurements"),
               {"listing_count": 1, "attempted_count": 1, "checked_count": 1, "priced_count": 1,
                "fresh_price_count": 1, "detail_matches": 1})
        expect("an active partial Ivory source is not marked dropped",
               "dropped" in eilat.site_meta(incomplete)["vendors"]["ivory"], False)
        expect("Ivory product details can't create Eilat-only listings", new, [])
        unverified = {**slug_item, "scraped_at": detail["scraped_at"]}
        put([unverified, unverified])
        with patch("scraper.normalize_and_match.RAW_DIR", raw), \
             patch("scraper.normalize_and_match.find_latest_snapshot", return_value=None), \
             contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            _, blank = _attach_eilat([main], {"ivory": {"stale": False}}, now)
        status = eilat.site_meta(blank)["vendors"]["ivory"]
        expect("zero prices after an attempted pass stays visible, never dropped",
               (status["state"], status.get("dropped"), status["measurements"]["attempted_count"],
                status["measurements"]["priced_count"]), (eilat.PARTIAL, None, 1, 0))
        put([detail])
        expect("changed regular price invalidates the observed pair",
               eilat.ivory_detail_rows(path, [{**main, "price_ils": 139}], now), {})
        for day, stale in (("2026-12-02", False), ("2026-12-01", True)):
            put([{**detail, "scraped_at": f"{day}T11:00:00+00:00"}])
            prior = eilat.ivory_detail_rows(path, [main], now)[main["listing_key"]]
            expect(f"a {day} visit is current only within the recheck window",
                   (prior["_eilat_stale"], prior["scraped_at"][:10]), (stale, day))
        put([{**detail, "scraped_at": "2026-12-02T11:00:00+00:00"}])
        aged = eilat.ivory_detail_rows(path, [{**main, "stale": True, "scraped_at": "2026-12-02T10:30:00+00:00"}], now)
        expect("a stale regular listing cannot vouch for the pair", aged[main["listing_key"]]["_eilat_stale"], True)
        put([detail, {**detail, "extra": {}, "scraped_at": "2026-12-03T10:15:00+00:00"}])
        expect("newer detail without the regional field does not preserve price",
               eilat.ivory_detail_rows(path, [main], now), {})
        put([{**detail, "scraped_at": "2026-11-29T10:00:00+00:00"}])
        expect("detail older than four days expires", eilat.ivory_detail_rows(path, [main], now), {})


def check_ksp() -> None:
    payload = {"result": {
        "390282": {"uin": 390282, "price": 2999, "eilat_price": 2542, "is_eilat": True},
        "396383": {"uin": 396383, "price": 106, "eilat_price": None, "is_eilat": False},
        "369217": {"uin": 369217, "price": 4160, "eilat_price": 3525, "is_eilat": True,
                   "discount": {"value": 4110, "value_eilat": 3483}},
    }}
    rows = parse_bms(payload)
    expect("ksp Eilat item", (rows or {}).get("390282", {}).get("eilat"), 2542)
    expect("ksp item not sold in Eilat gives no row", "396383" in (rows or {}), False)
    expect("ksp Eilat sale price kept aside", (rows or {}).get("369217", {}).get("eilat_sale"), 3483)
    expect("ksp no-session answer is a failure, not 'not in Eilat'",
           parse_bms({"result": "Error Code: 851"}), None)
    # 2026-12-10 audit: KSP numeric coercion — thousands commas are marks,
    # signs survive for the <=0 gates, non-finite floats drop (never crash),
    # and a bool sale value invents no ₪1 discount.
    expect("ksp _as_int thousands", _as_int("1,299"), 1299)
    expect("ksp _as_int keeps the sign", _as_int("-50"), -50)
    expect("ksp _as_int rounds fractions", _as_int(499.6), 500)
    expect("ksp _as_int drops NaN", _as_int(float("nan")), None)
    expect("ksp _as_int drops inf", _as_int(float("inf")), None)
    bool_sale = parse_bms({"result": {"42": {
        "eilat_price": 1507, "is_eilat": True, "price": 1600,
        "discount": {"value_eilat": True}}}})
    expect("ksp bool sale value is no sale", (bool_sale or {}).get("42", {}).get("eilat_sale"), None)
    inf_sale = parse_bms({"result": {"42": {
        "eilat_price": 1507, "is_eilat": True, "price": 1600,
        "discount": {"value_eilat": float("inf")}}}})
    expect("ksp inf sale value drops instead of crashing",
           (inf_sale or {}).get("42", {}).get("eilat_sale"), None)
    with tempfile.TemporaryDirectory() as tmp:
        snap = Path(tmp) / "snap.jsonl"
        snap.write_text('[1,2,3]\n"hello"\n{"vendor_sku": "42"}\nnot json\n', encoding="utf-8")
        expect("snapshot_uins skips non-object lines", snapshot_uins(snap), ["42"])


def check_tms() -> None:
    row = {"BranchAvailability": [{"name": "נתניה", "inStock": True}, {"name": "אילת", "inStock": False}]}
    expect("tms Eilat branch stock", eilat_branch_stock(row), False)
    expect("tms no branch list", eilat_branch_stock({}), None)
    expect("tms Eilat URL", eilat_url("https://tms.co.il/hard-drives?page=2"),
           "https://tms.co.il/hard-drives?page=2&eilat=1")
    expect("tms Eilat URL is idempotent", eilat_url("https://tms.co.il/x?eilat=1"), "https://tms.co.il/x?eilat=1")


def listing(vendor: str, sku: str, price: int, url: str | None = None) -> dict:
    return enrich_listing({"vendor_id": vendor, "vendor_sku": sku, "url": url or f"https://{vendor}.example/{sku}",
                           "title_raw": f"Part {sku}", "price_ils": price, "in_stock": True,
                           "category_guess": "ssd", "scraped_at": "2026-11-16T01:00:00+00:00"})


def eilat_row(vendor: str, sku: str, price: int | None, stock=None) -> dict:
    return {"vendor_id": vendor, "vendor_sku": sku, "url": f"https://{vendor}.example/{sku}",
            "title_raw": f"Part {sku}", "price_ils": price, "in_stock": stock, "channel": "eilat",
            "category_guess": "ssd", "scraped_at": "2026-11-16T02:00:00+00:00"}


def check_attach() -> None:
    regular = [listing("tms", f"S{i}", 1000) for i in range(4)]
    rows = {e["listing_key"]: eilat_row("tms", e["vendor_sku"], 847, True) for e in regular[:3]}
    rows["tms:S1"]["price_ils"] = 400                        # implausible: dropped
    only = eilat_row("tms", "ONLY", 500, True)
    rows["tms:ONLY"] = only
    out = eilat.attach("tms", regular, rows, eilat_stale=False, main_stale=False,
                       seen_day="2026-11-16", snapshot_day="2026-11-16", paired=True)
    expect("attach state", out.state, eilat.FRESH)
    expect("attach matched", out.matched, 2)
    expect("attach implausible", out.implausible, 1)
    expect("twin gets the Eilat price", regular[0].get("eilat_price_ils"), 847)
    expect("twin keeps its regular price", regular[0].get("price_ils"), 1000)
    expect("implausible price not attached", "eilat_price_ils" in regular[1], False)
    expect("item missing from Eilat has no Eilat price", "eilat_price_ils" in regular[3], False)
    expect("one Eilat-only item", len(out.eilat_only or []), 1)
    o = (out.eilat_only or [{}])[0]
    expect("Eilat-only has no regular price", o.get("price_ils"), None)
    expect("Eilat-only row is no Eilat-channel row any more", "channel" in o, False)

    # A missing pair retains the regional offer without an exclusivity claim.
    again = [listing("tms", f"S{i}", 1000) for i in range(2)]
    rows2 = {e["listing_key"]: eilat_row("tms", e["vendor_sku"], 847) for e in again}
    rows2["tms:ONLY"] = only
    out = eilat.attach("tms", again, rows2, eilat_stale=False, main_stale=True,
                       seen_day=None, snapshot_day="2026-11-15")
    expect("stale regular snapshot retains regional listing", len(out.eilat_only), 1)
    expect("stale regular snapshot cannot assert exclusivity", out.eilat_only[0]["eilat_only"], False)
    expect("unknown branch stock is distinct from regular stock", again[0]["eilat_in_stock"], None)
    ivory = [listing("ivory", "A", 600, "https://www.ivory.co.il/catalog.php?id=1")]
    out = eilat.attach("ivory", ivory, {"ivory:2": {**eilat_row("ivory", "", 400),
                                                   "url": "https://www.ivory.co.il/catalog.php?id=2"}},
                       eilat_stale=False, main_stale=False, seen_day=None, snapshot_day=None)
    expect("ivory never discovers Eilat-only", len(out.eilat_only or []), 0)
    expect("ivory with no twin matched is partial", out.state, eilat.PARTIAL)

    # A thin Eilat crawl: partial, and no Eilat-only items.
    many = [listing("tms", f"M{i}", 1000) for i in range(10)]
    thin = {many[0]["listing_key"]: eilat_row("tms", "M0", 847), "tms:ONLY": only}
    out = eilat.attach("tms", many, thin, eilat_stale=False, main_stale=False,
                       seen_day=None, snapshot_day=None)
    expect("thin crawl is partial", out.state, eilat.PARTIAL)
    expect("partial crawl cannot assert exclusivity", out.eilat_only[0]["eilat_only"], False)
    expect("partial crawl cannot assert absence", "eilat_presence" in many[1], False)
    thin["tms:UNPRICED"] = eilat_row("tms", "UNPRICED", None, True)
    out = eilat.attach("tms", many, thin, eilat_stale=True, main_stale=False,
                       seen_day=None, snapshot_day="2026-11-16", paired=True)
    expect("a stale regional offer retains its own price", out.eilat_only[0]["eilat_price_ils"], 500)
    expect("a stale regional offer is marked stale", out.eilat_only[0]["eilat_stale"], True)
    expect("unpriced regional offers retain positive stock", out.eilat_only[1]["eilat_in_stock"], True)
    expect("unpriced regional offers retain presence", out.eilat_only[1]["eilat_presence"], True)


def check_inline() -> None:
    from scraper.normalize_and_match import _attach_eilat
    now = datetime(2026, 11, 21, 4, tzinfo=timezone.utc)

    def regular(price: int | str | None = 847, available: bool | None = True, stale=False):
        e = listing("ksp", "123", 1000)
        e.update(scraped_at="2026-11-21T01:00:00+00:00", stale=stale)
        e["vendor_meta"] = {"eilat": {"price_ils": price, "available": available}}
        return e

    def attach(items, stale=False):
        with patch("scraper.normalize_and_match.find_latest_snapshot", return_value=None), \
             contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return _attach_eilat(items, {"ksp": {"stale": stale}}, now)[1]["ksp"]

    e = regular()
    expect("inline source fresh without separate snapshot", attach([e])["state"], eilat.FRESH)
    expect("inline positive reaches offer", offer_from_listing(e).get("eilat_price_ils"), 847)
    expect("inline keeps regular price", e["price_ils"], 1000)
    e = regular(stale=True)
    expect("inline old listing state stays stale", attach([e], True)["state"], eilat.STALE)
    expect("inline old offer stays stale", e.get("eilat_stale"), True)
    e = regular(847, False)
    expect("explicit no Eilat is a complete observation", attach([e])["state"], eilat.FRESH)
    expect("explicit no Eilat ignores contradictory price", e.get("eilat_price_ils"), None)
    e = regular(None, None)
    expect("inline null is unknown", attach([e])["state"], eilat.MISSING)
    unknown = regular(None, None)
    unknown["listing_key"] = "ksp:456"
    expect("inline partial must not imply unknown products unavailable",
           attach([regular(), unknown])["state"], eilat.PARTIAL)
    for value in (True, "nan", "inf", "-inf", 0, -1, 400, 1001):
        e = regular(value)
        expect(f"invalid inline price {value!r}", attach([e])["state"], eilat.MISSING)

    # Same key, two sources: newest observation wins, including an explicit
    # negative; a stale positive must not replace a newer inline negative.
    older = {**eilat_row("ksp", "123", 850), "scraped_at": "2026-11-20T01:00:00+00:00"}
    for main, separate, want, state in (
        (regular(), older, 847, eilat.FRESH),
        (regular(847, False), older, None, eilat.FRESH),
        (regular(), {**older, "scraped_at": "2026-11-21T02:00:00+00:00", "price_ils": 849}, 849, eilat.FRESH),
    ):
        path = ROOT / "unused-test-snapshot"
        def find(name, today):
            return (path, separate["scraped_at"][:10]) if name == "ksp_eilat" else None
        with patch("scraper.normalize_and_match.find_latest_snapshot", side_effect=find), \
             patch("scraper.normalize_and_match.load_listings", return_value=[separate]), \
             contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            _, states = _attach_eilat([main], {"ksp": {"stale": False}}, now)
        expect("newest inline/separate price wins", main.get("eilat_price_ils"), want)
        expect("newest inline/separate state", states["ksp"]["state"], state)
    # A current inline price for one product cannot refresh another product's
    # stale legacy price, or the vendor-wide absence verdict.
    second = regular(None, None)
    second.update(vendor_sku="456", listing_key="ksp:456")
    older_second = {**older, "vendor_sku": "456"}
    with patch("scraper.normalize_and_match.find_latest_snapshot", side_effect=lambda name, today:
               (ROOT / "unused-test-snapshot", "2026-11-20") if name == "ksp_eilat" else None), \
         patch("scraper.normalize_and_match.load_listings", return_value=[older, older_second]), \
         contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        first = regular()
        _, states = _attach_eilat([first, second], {"ksp": {"stale": False}}, now)
    expect("fresh inline offer stays fresh in mixed age vendor", first.get("eilat_stale"), False)
    expect("old legacy offer stays stale in mixed age vendor", second.get("eilat_stale"), True)
    expect("mixed vendor cannot infer fresh absences", states["ksp"]["state"], eilat.STALE)


def check_site_row() -> None:
    base = listing("tms", "X1", 1000)
    base.update(eilat_price_ils=847, eilat_in_stock=True, eilat_stale=False)
    plain = listing("ksp", "X1", 1100)
    only = enrich_listing({**eilat_row("ivory", "Y", 700), "channel": None})
    only.update(price_ils=None, in_stock=False, eilat_price_ils=700, eilat_in_stock=True, eilat_only=True)
    product = {"product_id": "p1", "category": "storage", "canonical_name": "X",
               "offers": [offer_from_listing(e) for e in (base, plain, only)]}
    row = _trim_product(product)
    expect("min_price stays the regular minimum", row["min_price"], 1000)
    expect("eilat_min_price is the Eilat minimum", row.get("eilat_min_price"), 700)
    expect("mixed product is not Eilat-only", row.get("eilat_only"), None)
    shipped = {o["vendor"]: o for o in row["offers"]}
    expect("site offer carries the Eilat price", shipped["tms"].get("eilat_price"), 847)
    expect("Eilat-only offer has no regular price", shipped["ivory"]["price"], None)
    alone = _trim_product({"product_id": "p2", "category": "storage", "canonical_name": "Y",
                           "offers": [offer_from_listing(only)]})
    expect("Eilat-only product has no min_price", alone["min_price"], None)
    expect("Eilat-only product is flagged", alone.get("eilat_only"), True)
    regular_offer = offer_from_listing(listing("tms", "BASE", 1000))
    distinctive = offer_from_listing(listing("tms", "ALT", 1100))
    distinctive.update(alias_of=regular_offer["listing_key"], eilat_presence=True,
                       eilat_price_ils=900, eilat_in_stock=None)
    row = _trim_product({"product_id": "p3", "category": "storage", "canonical_name": "Z",
                         "offers": [regular_offer, distinctive]})
    expect("regional alias never enters regular pricing", len(row["offers"]), 1)
    expect("regional alias keeps its own URL", row["eilat_alternates"][0]["url"], distinctive["url"])
    expect("regional alias keeps its price", row["eilat_min_price"], 900)
    expect("unknown branch stock is absent from the public flag",
           "eilat_in_stock" in row["eilat_alternates"][0], False)


def check_matching() -> None:
    """End to end through the matcher: an Eilat-only item becomes a product
    (or an offer) of its own and never moves a regular price."""
    from scraper.grouping import match_listings

    def reg(vendor: str, sku: str, price: int) -> dict:
        e = enrich_listing({"vendor_id": vendor, "vendor_sku": sku, "url": f"https://{vendor}.example/{sku}",
                            "title_raw": "Samsung 990 PRO 2TB NVMe SSD MZ-V9P2T0BW", "price_ils": price,
                            "in_stock": True, "category_guess": "ssd",
                            "scraped_at": "2026-11-16T01:00:00+00:00"})
        e.update(last_seen="2026-11-16", seen_day="2026-11-16", stale=False)
        return e

    tms, ksp = reg("tms", "MZ-V9P2T0BW", 800), reg("ksp", "123", 820)
    rows = {"tms:MZ-V9P2T0BW": eilat_row("tms", "MZ-V9P2T0BW", 678, True),
            "tms:ELTPCG03": {**eilat_row("tms", "ELTPCG03", 3000, True),
                             "title_raw": "TMS EILAT AMD PRO - מחשב מורכב", "category_guess": "case"}}
    out = eilat.attach("tms", [tms], rows, eilat_stale=False, main_stale=False,
                       seen_day="2026-11-16", snapshot_day="2026-11-16")
    result = match_listings([tms, ksp] + [enrich_listing(r) for r in out.eilat_only])
    rows_by_offer = {}
    for product in result["products"]:
        row = _trim_product(product)
        for o in row["offers"]:
            rows_by_offer[(o["vendor"], o["url"])] = row
    ssd = rows_by_offer.get(("tms", "https://tms.example/MZ-V9P2T0BW")) or {}
    expect("matched product keeps its regular min", ssd.get("min_price"), 800)
    expect("matched product carries the Eilat min", ssd.get("eilat_min_price"), 678)
    only = rows_by_offer.get(("tms", "https://tms.example/ELTPCG03")) or {}
    expect("Eilat-only item is on the site", bool(only), True)
    expect("Eilat-only item has no regular min", only.get("min_price"), None)
    expect("Eilat-only item has its Eilat min", only.get("eilat_min_price"), 3000)


def check_history() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        day = Path(tmp) / "2026-11-16"
        day.mkdir()
        regular = {"vendor_id": "tms", "vendor_sku": "H1", "url": "u", "price_ils": 1000,
                   "vendor_meta": {"eilat": {"price_ils": 847, "available": True}},
                   "scraped_at": "2026-11-16T01:00:00+00:00"}
        stray = dict(regular, price_ils=847, channel="eilat", scraped_at="2026-11-16T02:00:00+00:00")
        (day / "tms.jsonl").write_text("\n".join(json.dumps(r) for r in (regular, stray)) + "\n", encoding="utf-8")
        (day / "tms_eilat.jsonl").write_text(json.dumps(dict(stray, vendor_sku="H2")) + "\n", encoding="utf-8")
        saved = build_price_history.RAW_DIR
        build_price_history.RAW_DIR = Path(tmp)
        try:
            per_date, _ = build_price_history._load_snapshot_prices(["2026-11-16"])
        finally:
            build_price_history.RAW_DIR = saved
        index = per_date["2026-11-16"]
        expect("history point is the regular price", index.get(("tms", "sku:H1")), 1000)
        expect("history never reads the Eilat file", ("tms", "sku:H2") in index, False)
    expect("Eilat files are not history vendors",
           set(eilat.spider_names()) & set(build_price_history.SNAPSHOT_VENDORS), set())


def check_site_meta() -> None:
    vendors = eilat.site_meta({"ivory": {"state": eilat.MISSING, "last_seen": None},
                               "tms": {"state": eilat.FRESH, "last_seen": "2026-11-24"}})["vendors"]
    reason = vendors["ivory"].get("dropped") or ""
    expect("retired Eilat channel keeps a dated reason", "2026-11-25" in reason, True)
    expect("retired Eilat channel is not paused", "paused" in vendors["ivory"], False)
    expect("retired channel stays missing, not no_store", vendors["ivory"]["state"], eilat.MISSING)
    expect("active Eilat state is preserved", vendors["tms"],
           {"state": eilat.FRESH, "last_seen": "2026-11-24"})
    expect("no-store vendors stay explicit", vendors["yahav"]["state"], "no_store")


def check_tms_pair() -> None:
    from scraper.normalize_and_match import _attach_eilat

    path = ROOT / "unused-tms-snapshot"
    row = {**eilat_row("tms", "ONLY", 847, False), "vendor_meta": {"tms_run": "verified"}}
    for run_id, hour, expected_state, absent in (
        ("verified", 19, eilat.FRESH, False),
        ("another", 19, eilat.PARTIAL, None),
        ("verified", 21, eilat.STALE, None),
    ):
        main = listing("tms", "MAIN", 1000)
        now = datetime(2026, 11, 16, hour, 1, tzinfo=timezone.utc)
        with (
            patch("scraper.normalize_and_match.find_latest_snapshot", side_effect=lambda name, today:
                  (path, "2026-11-16") if name == "tms_eilat" else None),
            patch("scraper.normalize_and_match.load_listings", return_value=[row.copy()]),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            regional, states = _attach_eilat([main], {
                "tms": {"tms_run": run_id, "snapshot_date": "2026-11-16", "stale": False}
            }, now)
        expect("TMS state respects run identity and night edge", states["tms"]["state"], expected_state)
        expect("TMS infers absence only from a verified current pair", main.get("eilat_presence"), absent)
        expect("regional offer survives a missing or stale pair", regional[0]["eilat_price_ils"], 847)


def check_tms_partial():
    from scraper import normalize_and_match as normalize

    today = datetime(2026, 12, 9, 1, tzinfo=timezone.utc)

    def row(sku, day, price, channel="main"):
        return {"vendor_id": "tms", "vendor_sku": sku, "channel": channel,
                "title_raw": sku, "url": f"https://tms.co.il/{sku}",
                "scraped_at": f"{day}T00:30:00+00:00", "price_ils": price}

    with tempfile.TemporaryDirectory() as tmp:
        raw = Path(tmp)

        def write(day, filename, rows):
            path = raw / day / f"{filename}.jsonl"
            path.parent.mkdir(exist_ok=True)
            path.write_text("\n".join(map(json.dumps, rows)) + "\n", encoding="utf-8")

        write("2026-12-09", "tms_partial", [row("A", "2026-12-09", 1100)])
        write("2026-12-08", "tms_eilat", [row("B", "2026-12-08", 850, "eilat")])
        write("2026-12-09", "tms_eilat_partial", [row("A", "2026-12-09", 930, "eilat")])
        regular = [enrich_listing(row(sku, "2026-12-08", 1100 if sku == "A" else 1000))
                   for sku in ("A", "B", "C")]
        with patch.object(normalize, "RAW_DIR", raw), patch.object(build_price_history, "RAW_DIR", raw):
            partial = normalize._tms_partial_rows("tms", "2026-12-08", today)
            expect("partial marks observed regular row fresh", (partial[0]["last_seen"], partial[0]["stale"]),
                   ("2026-12-09", False))
            expect("complete regular night supersedes partial", normalize._tms_partial_rows("tms", "2026-12-09", today), [])
            _, states = normalize._attach_eilat(regular, {"tms": {"snapshot_date": "2026-12-08"}}, today)
            expect("partial regional state", states["tms"]["state"], eilat.PARTIAL)
            expect("partial regional refresh", (regular[0]["eilat_price_ils"], regular[0]["eilat_stale"]), (930, False))
            expect("unseen regional price retains its date", (regular[1]["eilat_price_ils"], regular[1]["eilat_last_seen"],
                                                               regular[1]["eilat_stale"]), (850, "2026-12-08", True))
            expect("partial regional doesn't imply absence", regular[2].get("eilat_presence"), None)
            prices, _ = build_price_history._load_snapshot_prices(["2026-12-09"])
            expect("partial history records only observed prices", prices["2026-12-09"].get(("tms", "sku:A")), 1100)
            expect("no history from an unseen partial listing", prices["2026-12-09"].get(("tms", "sku:B")), None)


def main() -> int:
    for check in (check_ivory, check_ivory_queue, check_ivory_detail, check_ivory_sale_page, check_ksp, check_tms, check_attach, check_inline, check_site_row, check_matching,
                  check_history, check_site_meta, check_tms_pair, check_tms_partial):
        try:
            check()
        except Exception as exc:  # a crashed case is a failed case
            problems.append(f"{check.__name__} crashed: {type(exc).__name__}: {exc}")
    if problems:
        print(f"[eilat] FAIL - {len(problems)} problem(s)")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    print("[eilat] pass - parsers, attach, site row and history rules")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
