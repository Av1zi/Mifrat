"""Offline regression for the photo pipeline (Sep 2026).

Covers, with no network and no dependency on the real image corpus:

- scraped URL vocabulary: which shapes are originals, which are resized
  derivatives, which are site furniture (scraper/image_urls.py)
- candidate capture from real detail-page markup (the gallery selectors in
  scraper/spiders/detail_pages.py, pinned against the markup verified live)
- scoring + best-photo picking + incumbent stability (scraper/image_score.py)
- the refetch rule that fixes the audited 228px-tile covers
  (scraper/download_images.py)
- site-side resolution: local WebP covers, candidate fallback, dark-tile
  rerouting, no image ever blanked (scraper/site_data.py)

Run: python scripts/check_image_pick.py
"""
from __future__ import annotations

import json
import sys
import tempfile
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PIL import Image  # noqa: E402

from scraper import download_images, image_score, image_urls  # noqa: E402
from scraper.image_pixels import rgb_of  # noqa: E402
from scraper.image_quality import DARK_SHARE, border_black_share  # noqa: E402
from scraper.download_images import (  # noqa: E402
    COVER_MAX_BYTES,
    _row_candidate_urls,
    build_image_plan,
    encode_cover,
    flatten_on_white,
)

TMS_ORIGINAL = "https://tms.co.il/image/catalog/products/ST28000NM003K/D9kz8CXkiv.jpg"
TMS_1000 = "https://tms.co.il/image/cache/catalog/products/ST28000NM003K/D9kz8CXkiv-1000x1000.jpg"
TMS_TILE = "https://tms.co.il/image/cache/catalog/products/ST28000NM003K/D9kz8CXkiv-228x228.jpg"
ONEPC_510 = "https://1pc.co.il/images/thumbs/0063041_antec-p20ce-case_510.jpeg"
ONEPC_FULL = "https://1pc.co.il/images/thumbs/0063041_antec-p20ce-case.jpeg"
PLONTER_FULL = "https://www.plonter.co.il/graphics/product_images/full/MG10SCA20TE.jpg"
IVORY_ORG = "https://www.ivory.co.il/files/catalog/org/1770291675f75Lv.webp"
# YahavPC serves one shot at three sizes: xs1/sm1 (listing) and g1 (full).
YAHAV_FULL = "https://www.yahavpc.co.il/img/p/11270/g1.png"
LOGO = "https://1pc.co.il/images/thumbs/0076482_logo.e8a255e0.png"
MENU = "https://tms.co.il/catalog/view/theme/default/image/site/menu-sale.jpg"
FLAG = "https://1pc.co.il/images/flags/il.png"


class Checks:
    def __init__(self) -> None:
        self.count = 0
        self.failures: list[str] = []

    def ok(self, condition: bool, label: str, detail: str = "") -> None:
        self.count += 1
        if not condition:
            self.failures.append(f"{label}{(' — ' + detail) if detail else ''}")

    def eq(self, actual, expected, label: str) -> None:
        self.ok(actual == expected, label, f"got {actual!r}, want {expected!r}")

    def lt(self, a, b, label: str) -> None:
        self.ok(a < b, label, f"{a!r} is not < {b!r}")

    def gt(self, a, b, label: str) -> None:
        self.ok(a > b, label, f"{a!r} is not > {b!r}")


def check_url_vocabulary(c: Checks) -> None:
    """Derivation: the same photo's original must be nameable from a render."""
    c.eq(image_urls.strip_size_suffix(TMS_1000), TMS_ORIGINAL,
         "TMS cached render derives its unsuffixed original")
    c.eq(image_urls.strip_size_suffix(TMS_TILE), TMS_ORIGINAL,
         "TMS 228px tile derives the same original")
    c.eq(image_urls.strip_size_suffix(ONEPC_510), ONEPC_FULL,
         "1PC _510 render derives the unsuffixed file the page links")
    c.eq(image_urls.strip_size_suffix(TMS_ORIGINAL), None,
         "an original URL has nothing to strip")
    c.eq(image_urls.strip_size_suffix(IVORY_ORG), None,
         "Ivory's org URLs are already originals")
    c.eq(image_urls.strip_size_suffix(""), None, "empty URL derives nothing")
    # 2026-12-10 audit: query/fragment ride through the derivation intact
    # (and no longer defeat the $-anchored TMS suffix match).
    c.eq(image_urls.strip_size_suffix(ONEPC_510 + "?v=2#frag"), ONEPC_FULL + "?v=2#frag",
         "1PC derivation keeps query and fragment")
    c.eq(image_urls.strip_size_suffix(TMS_1000 + "?v=2"), TMS_ORIGINAL + "?v=2",
         "TMS derivation keeps the query string")
    c.eq(image_urls.strip_size_suffix(TMS_1000.replace("/image/cache/", "/image/") + "?v=2"),
         TMS_ORIGINAL + "?v=2", "TMS non-cache render with query still strips")

    c.eq(image_urls.candidate_urls(TMS_TILE), [TMS_ORIGINAL, TMS_TILE],
         "candidates put the original first and keep the tile as fallback")
    c.eq(image_urls.candidate_urls(LOGO), [], "furniture yields no candidates")
    c.eq(image_urls.candidate_urls(MENU), [], "menu art yields no candidates")

    c.ok(image_urls.is_probably_not_a_photo(LOGO), "logo rejected as furniture")
    c.ok(image_urls.is_probably_not_a_photo(FLAG), "flag icon rejected")
    c.ok(image_urls.is_probably_not_a_photo(MENU), "menu banner rejected")
    c.ok(image_urls.is_probably_not_a_photo("https://x/img.svg"), "svg rejected")
    c.ok(not image_urls.is_probably_not_a_photo(TMS_ORIGINAL),
         "a real TMS original is not furniture")
    c.ok(not image_urls.is_probably_not_a_photo(IVORY_ORG),
         "a real Ivory original is not furniture")

    c.eq(image_urls.photo_key(TMS_TILE), image_urls.photo_key(TMS_ORIGINAL),
         "tile and original are the same photo")
    c.eq(image_urls.photo_key(ONEPC_510), image_urls.photo_key(ONEPC_FULL),
         "1PC render and original are the same photo")
    c.ok(image_urls.photo_key(TMS_ORIGINAL) != image_urls.photo_key(PLONTER_FULL),
         "different vendors' photos are different photos")

    c.gt(image_urls.url_shape_score(TMS_ORIGINAL), image_urls.url_shape_score(TMS_1000),
         "original outranks its own cached render")
    c.gt(image_urls.url_shape_score(TMS_1000), image_urls.url_shape_score(TMS_TILE),
         "cached render outranks the 228px tile")
    c.lt(image_urls.url_shape_score(LOGO), 0, "furniture scores below zero")
    c.eq(image_urls.best_of([TMS_TILE, TMS_ORIGINAL]), TMS_ORIGINAL,
         "best_of picks the original regardless of input order")
    c.eq(image_urls.best_of([]), None, "best_of of nothing is None")


def check_gallery_capture(c: Checks) -> None:
    """The spider's candidate capture, against the markup verified live."""
    from scrapy.http import HtmlResponse, Request
    from scraper.spiders.detail_pages import MAX_GALLERY_CANDIDATES, _gallery_images

    def response(html: str, url: str) -> HtmlResponse:
        return HtmlResponse(url=url, body=html.encode("utf-8"), encoding="utf-8",
                            request=Request(url))

    tms_html = f"""
    <html><head>
      <meta property="og:image" content="{TMS_ORIGINAL}" />
      <meta name="twitter:image" content="{TMS_ORIGINAL}">
    </head><body>
      <a href="{TMS_ORIGINAL}"><img id="product-main-image" src="{TMS_1000}"></a>
      <img src="https://tms.co.il/image/cache/catalog/products/ST28000NM003K/dPAVaGecpf-222x222.jpg">
      <img src="/catalog/view/theme/default/image/site/menu-sale.jpg">
      <img src="/catalog/view/theme/default/image/facebook.png">
    </body></html>
    """
    tms = _gallery_images(response(tms_html, "https://tms.co.il/p/1"))
    c.eq(tms[0], TMS_ORIGINAL, "TMS og:image leads the candidate list")
    c.ok(TMS_TILE not in tms,
         "TMS 228px tile is never a candidate when the original is known")
    c.ok(all("menu-sale" not in u and "facebook" not in u for u in tms),
         "TMS site furniture never reaches the candidate list")
    c.ok(len(tms) <= MAX_GALLERY_CANDIDATES, "TMS candidates are capped")

    onepc_html = f"""
    <html><head><meta property="og:image" content="{ONEPC_510}"></head><body>
      <a data-full-image-url="{ONEPC_FULL}" href="{ONEPC_FULL}">x</a>
      <img src="https://1pc.co.il/images/thumbs/0076482_logo.e8a255e0.png">
    </body></html>
    """
    onepc = _gallery_images(response(onepc_html, "https://1pc.co.il/p/1"))
    c.eq(onepc[0], ONEPC_FULL, "1PC prefers the unsuffixed full-size anchor")
    c.ok(LOGO not in onepc, "1PC logo is not a candidate")

    ivory_html = f"""
    <html><head><meta property="og:image" content="{IVORY_ORG}"></head><body>
      <img class="product__mainImg" data-original-picture="files/catalog/org/1770291675f75Lv.webp"
           src="files/catalog/org/1770291675f75Lv.webp">
      <img src="https://www.ivory.co.il/files/misc/1679917728s28Sg.svg">
    </body></html>
    """
    ivory = _gallery_images(response(ivory_html, "https://www.ivory.co.il/catalog.php?id=1"))
    c.eq(ivory, [IVORY_ORG], "Ivory's repeated main image yields one candidate")

    # YahavPC (Oct 2026) publishes no og:image at all, so the hero <img
    # itemprop=image> + div.p-img[data-src] pair IS the source of the cover.
    yahav_html = """
    <html><head><title>product</title></head><body>
      <div class="p-img product-image" data-src="/img/p/11270/g1.png">
        <img itemprop="image" src="/img/p/11270/g1.png" alt="x">
      </div>
      <img src="https://www.yahavpc.co.il/assets/img/logo_dark.png">
    </body></html>
    """
    yahav = _gallery_images(response(yahav_html, "https://www.yahavpc.co.il/product/11270"))
    c.eq(yahav, [YAHAV_FULL],
         "YahavPC's itemprop hero is captured and deduped to one candidate")
    c.ok(image_urls.url_shape_score(YAHAV_FULL) > 0,
         "YahavPC's full-size PNG scores as a photo")


def check_scoring(c: Checks) -> None:
    table = {"case": ["tms", "plonter", "onepc", "ivory"]}

    tms_detail = image_score.score_candidate(
        {"url": TMS_ORIGINAL, "kind": "detail", "vendor": "tms", "in_stock": True},
        category="case", table=table)
    tms_tile = image_score.score_candidate(
        {"url": TMS_TILE, "kind": "listing", "vendor": "tms", "in_stock": True},
        category="case", table=table)
    onepc_detail = image_score.score_candidate(
        {"url": ONEPC_FULL, "kind": "detail", "vendor": "1pc", "in_stock": True},
        category="case", table=table)
    ivory_detail = image_score.score_candidate(
        {"url": IVORY_ORG, "kind": "detail", "vendor": "ivory", "in_stock": True},
        category="case", table=table)
    furniture = image_score.score_candidate(
        {"url": LOGO, "kind": "detail", "vendor": "1pc", "in_stock": True},
        category="case", table=table)
    local_tile = image_score.score_candidate(
        {"url": TMS_ORIGINAL, "kind": "detail", "vendor": "tms", "in_stock": True,
         "local_edge": 228, "local_bytes": 9000},
        category="case", table=table)

    c.gt(tms_detail, tms_tile, "TMS original beats the listing tile")
    c.gt(tms_detail, onepc_detail, "category priority puts tms above 1pc")
    c.gt(onepc_detail, ivory_detail, "category priority puts 1pc above ivory")
    c.lt(furniture, 0, "furniture is unpickable")
    c.lt(local_tile, tms_detail,
         "a 228px local file is penalised against a full-size one")
    # 2026-10-17 (fix-round P7): the committed table now lists yahav second
    # (tms -> yahav -> onepc -> ivory -> plonter) so the vendor we scrape
    # ourselves leads over the 1PC tiles it was losing to. KSP joined last on
    # 2026-10-30 (300px listing images only). Baseline updated in the same
    # commit as the table, per the rule in this file's header.
    c.eq(image_score.priority_table().get("case"),
          ["tms", "yahav", "onepc", "ivory", "plonter", "ksp"],
          "committed priority table is loaded for 'case' (yahav second, ksp last)")

    # Cross-vendor, same kind: the committed table decides (that is its job),
    # even when the lower-priority vendor's URL shape is nicer.
    picked = image_score.pick_image(
        [{"url": TMS_TILE, "vendor": "tms", "in_stock": True},
         {"url": ONEPC_FULL, "vendor": "1pc", "in_stock": True}],
        category="case", table=table)
    c.eq((picked or {}).get("url"), TMS_TILE,
         "at equal kind the higher-priority vendor wins despite a worse URL shape")

    # Cross-vendor, different kind: a detail-page photo beats a foreign
    # vendor's listing tile (listing tiles are 74-290px thumbnails).
    picked = image_score.pick_image(
        [{"url": TMS_TILE, "kind": "listing", "vendor": "tms", "in_stock": True},
         {"url": ONEPC_FULL, "kind": "detail", "vendor": "1pc", "in_stock": True}],
        category="case", table=table)
    c.eq((picked or {}).get("url"), ONEPC_FULL,
         "a detail photo beats another vendor's listing tile")

    # One priority rank apart is a margin smaller than HYSTERESIS: the site
    # keeps showing what it already shows instead of reshuffling covers.
    incumbent = image_score.pick_image(
        [{"url": ONEPC_FULL, "kind": "detail", "vendor": "1pc", "in_stock": True},
         {"url": IVORY_ORG, "kind": "detail", "vendor": "ivory", "in_stock": True}],
        category="case", table=table, incumbent_url=IVORY_ORG)
    c.eq((incumbent or {}).get("url"), IVORY_ORG,
         "a marginally-better challenger does not displace the incumbent")

    replaced = image_score.pick_image(
        [{"url": TMS_ORIGINAL, "kind": "detail", "vendor": "tms", "in_stock": True},
         {"url": TMS_TILE, "kind": "listing", "vendor": "tms", "in_stock": True}],
        category="case", table=table, incumbent_url=TMS_TILE)
    c.eq((replaced or {}).get("url"), TMS_ORIGINAL,
         "a clearly better shot does displace the incumbent")
    c.eq(image_score.pick_image([], category="case"), None,
         "no candidates means no image")


def check_refetch_rules(c: Checks) -> None:
    c.ok(image_score.should_refetch(TMS_ORIGINAL),
         "a missing file is always worth downloading")
    c.ok(image_score.should_refetch(TMS_ORIGINAL, existing_edge=228, existing_bytes=9000),
         "a 228px tile is refetched from the 1500px original")
    c.ok(not image_score.should_refetch(TMS_ORIGINAL, existing_edge=800, existing_bytes=40000),
         "a full-size file is never re-downloaded")
    c.ok(not image_score.should_refetch(LOGO, existing_edge=228, existing_bytes=2000),
         "furniture is never downloaded")

    row = {"image_urls": [TMS_1000, ONEPC_510], "image_url": TMS_TILE}
    urls = _row_candidate_urls(row)
    c.eq(urls[0], TMS_ORIGINAL,
         "detail-row candidates lead with the derived original")
    c.ok(ONEPC_FULL in urls, "every candidate URL is expanded to its original")
    c.eq(_row_candidate_urls({"image_url": LOGO}), [],
         "a furniture-only row yields no download target")
    c.eq(_row_candidate_urls({"image_url": ""}), [],
         "a row without an image yields no target")


def check_site_resolution(c: Checks) -> None:
    from scraper import site_data

    with tempfile.TemporaryDirectory() as tmp:
        images = Path(tmp) / "images"
        (images / "tms").mkdir(parents=True)
        (images / "tms" / "A.webp").write_bytes(b"j")
        (images / "tms" / "B.webp").write_bytes(b"j")
        (images / "plonter").mkdir(parents=True)
        (images / "plonter" / "C.webp").write_bytes(b"j")

        original = site_data.IMAGES_DIR
        site_data.IMAGES_DIR = images
        try:
            image = site_data._local_image_path("tms", "A")
            c.eq(image, "/images/tms/A.webp",
                 "the scraped WebP cover resolves")
            c.eq(site_data._local_image_path("tms", "ZZZ"), None,
                 "an unknown SKU resolves to nothing")

            product = {
                "image_url": TMS_TILE,
                "offers": [
                    {"vendor_id": "tms", "vendor_sku": "ZZZ", "image_url": TMS_TILE},
                    {"vendor_id": "tms", "vendor_sku": "A", "image_url": TMS_TILE},
                ],
            }
            image, _thumb = site_data._resolve_image(product, product["offers"])
            c.eq(image, "/images/tms/A.webp",
                 "resolution falls through to the first offer with a local file")

            ordered = {
                "image_url": PLONTER_FULL,
                "offers": [
                    {"vendor_id": "tms", "vendor_sku": "A", "image_url": TMS_TILE},
                    {"vendor_id": "plonter", "vendor_sku": "C",
                     "image_url": PLONTER_FULL},
                ],
            }
            image, _thumb = site_data._resolve_image(ordered, ordered["offers"])
            c.eq(image, "/images/plonter/C.webp",
                 "the stored cover's offer leads the resolution order")

            none = {
                "image_url": PLONTER_FULL,
                "offers": [{"vendor_id": "plonter", "vendor_sku": "MISSING",
                            "image_url": PLONTER_FULL}],
            }
            c.eq(site_data._resolve_image(none, none["offers"])[0], None,
                 "a product with no local file resolves to nothing, never a remote URL")

            (images / "onepc").mkdir(parents=True)
            (images / "onepc" / "BAD.webp").write_bytes(b"j")
            blocked = {
                "image_url": None,
                "offers": [{"vendor_id": "1pc", "vendor_sku": "BAD",
                            "image_url": "https://1pc.co.il/images/thumbs/0333830_strip_510.jpeg"}],
            }
            c.eq(site_data._resolve_image(blocked, blocked["offers"])[0], None,
                 "a blocklisted photo is never served, even as the only candidate")
        finally:
            site_data.IMAGES_DIR = original


def check_dark_skip(c: Checks) -> None:
    """Resolution skips dark-backdrop tiles for a white alternative.

    Sep 2026: a black TMS tile kept winning on vendor priority over 1PC's
    white shot of the same board. The matcher never touches disk by design,
    so the fallback happens here at resolve time: first non-dark local
    file wins, first hit overall stays the fallback (never blank).
    """
    from scraper import site_data

    with tempfile.TemporaryDirectory() as tmp:
        images = Path(tmp) / "images"
        (images / "tms").mkdir(parents=True)
        (images / "onepc").mkdir(parents=True)
        Image.new("RGB", (200, 200), (8, 8, 8)).save(images / "tms" / "D.webp")
        Image.new("RGB", (200, 200), (250, 250, 250)).save(images / "onepc" / "W.webp")

        original = site_data.IMAGES_DIR
        site_data.IMAGES_DIR = images
        site_data._cover_thumbnail.cache_clear()
        try:
            c.ok(site_data._url_is_dark("/images/tms/D.webp"),
                 "a black tile reads dark")
            c.ok(not site_data._url_is_dark("/images/onepc/W.webp"),
                 "a white studio shot does not read dark")
            c.ok(not site_data._url_is_dark("/images/tms/MISSING.webp"),
                 "an unreadable file fails open (served as before)")

            # 2026-12-10 audit: a malformed dark-cover allowlist ledger
            # falls back to empty instead of crashing the publish check.
            from scraper import image_quality
            original_allowlist = image_quality.DARK_COVER_ALLOWLIST
            try:
                for payload, label in (("{not json", "malformed JSON"),
                                       ('["x"]', "non-object JSON")):
                    bad = Path(tmp) / "allow.json"
                    bad.write_text(payload, encoding="utf-8")
                    image_quality.DARK_COVER_ALLOWLIST = bad
                    c.eq(image_quality.load_dark_cover_allowlist(), {},
                         f"allowlist with {label} falls back to empty")
            finally:
                image_quality.DARK_COVER_ALLOWLIST = original_allowlist

            product = {
                "image_url": "https://tms.co.il/dark",
                "offers": [
                    {"vendor_id": "tms", "vendor_sku": "D",
                     "image_url": "https://tms.co.il/dark"},
                    {"vendor_id": "onepc", "vendor_sku": "W",
                     "image_url": "https://1pc.co.il/white"},
                ],
            }
            image, _thumb = site_data._resolve_image(product, product["offers"])
            c.eq(image, "/images/onepc/W.webp",
                 "a white alternative displaces the dark incumbent pick")

            dark_only = {
                "image_url": "https://tms.co.il/dark",
                "offers": [
                    {"vendor_id": "tms", "vendor_sku": "D",
                     "image_url": "https://tms.co.il/dark"},
                ],
            }
            image, _thumb = site_data._resolve_image(dark_only, dark_only["offers"])
            c.eq(image, "/images/tms/D.webp",
                 "an only-dark product still shows its cover, never initials")
        finally:
            site_data.IMAGES_DIR = original
            site_data._cover_thumbnail.cache_clear()


def check_alpha_flatten(c: Checks) -> None:
    """Oct 2026: Ivory/Yahav/1PC/TMS sources carry alpha. `.convert("RGB")`
    kept the garbage RGB under transparent pixels (black backgrounds);
    covers are composited onto WHITE instead."""
    # Transparent canvas whose hidden RGB is black, with an opaque red square.
    rgba = Image.new("RGBA", (100, 100), (0, 0, 0, 0))
    rgba.paste((200, 30, 30, 255), (30, 30, 70, 70))
    flat = flatten_on_white(rgba)
    c.eq(flat.mode, "RGB", "a flattened cover is plain RGB")
    c.eq(flat.getpixel((2, 2)), (255, 255, 255),
         "transparent pixels become white, not the black RGB under them")
    c.eq(flat.getpixel((50, 50)), (200, 30, 30), "opaque pixels are unchanged")
    half = Image.new("RGBA", (4, 4), (0, 0, 0, 128))
    px = rgb_of(flatten_on_white(half).getpixel((1, 1)))
    c.ok(120 <= px[0] <= 135, "half-transparent black blends toward white (grey)")
    pal = Image.new("P", (8, 8), 0)
    pal.info["transparency"] = 0
    pal_px = flatten_on_white(pal).getpixel((1, 1))
    c.eq(pal_px, (255, 255, 255),
         "palette+tRNS index 0 is transparent, so it flattens to white")
    c.ok(border_black_share(Image.new("RGB", (120, 120), (5, 5, 5))) >= DARK_SHARE,
         "the gate flags an all-black border (the alpha-bug signature)")
    c.eq(border_black_share(Image.new("RGB", (4, 4), (0, 0, 0))), 1.0,
         "a tiny all-black image is all border, not a reassuring 0.0")
    c.eq(border_black_share(Image.new("RGB", (4, 4), (255, 255, 255))), 0.0,
         "a tiny white image has no black border")
    c.ok(border_black_share(flat) < 0.5,
         "a flattened transparent cover has no black border")
    opaque = Image.new("RGB", (10, 10), (12, 34, 56))
    c.eq(flatten_on_white(opaque).getpixel((3, 3)), (12, 34, 56),
         "an opaque image is untouched")

    import shutil
    tmp_dir = Path("data/images/.tmp_check_image_pick")
    shutil.rmtree(tmp_dir, ignore_errors=True)
    try:
        dest = tmp_dir / "x" / "A.webp"
        big = Image.new("RGBA", (1600, 900), (0, 0, 0, 0))
        encode_cover(big, dest)
        with Image.open(dest) as out:
            c.eq(out.format, "WEBP", "covers are written as WebP")
            c.eq(max(out.size), 640, "covers are capped at a 640px long edge")
            c.eq(out.convert("RGB").getpixel((5, 5)), (255, 255, 255),
                 "an all-transparent source encodes as a white cover")
        small = Image.new("RGB", (300, 200), (90, 90, 90))
        encode_cover(small, dest)
        with Image.open(dest) as out:
            c.eq(out.size, (300, 200), "covers are never upscaled")
        # 2026-12-10 audit: an incompressible noise photo must shrink down
        # the ladder instead of writing an over-budget file (which the
        # integrity check would turn into a publish block).
        import os
        noise = Image.frombytes("RGB", (640, 640), os.urandom(640 * 640 * 3))
        encode_cover(noise, dest)
        c.ok(dest.stat().st_size <= COVER_MAX_BYTES,
             f"noise cover stays within budget ({dest.stat().st_size} > {COVER_MAX_BYTES})")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def check_dark_download(c: Checks) -> None:
    """A failed download cannot create a cover or replace a good one."""
    folder = ROOT / "data" / "images"
    with tempfile.TemporaryDirectory(prefix=".check_dark_", dir=folder) as tmp:
        dest = Path(tmp) / "reviewed.webp"
        other = Path(tmp) / "unknown.webp"
        key = dest.relative_to(folder).as_posix()
        good = Image.new("RGB", (120, 120), "white")
        dark = Image.new("RGB", (120, 120), "black")
        dark.paste((160, 160, 160), (25, 25, 95, 95))
        payload = BytesIO()
        dark.save(payload, "WEBP")
        encode_cover(good, dest)
        before = dest.read_bytes()
        with patch.object(download_images, "fetch_image_bytes", return_value=payload.getvalue()):
            with patch.object(download_images, "load_dark_cover_allowlist", return_value={}):
                c.ok(not download_images.download_and_save(ONEPC_FULL, dest),
                     "an unreviewed dark replacement is rejected")
                c.eq(dest.read_bytes(), before, "a rejected replacement preserves the good cover")
            with patch.object(download_images, "load_dark_cover_allowlist", return_value={key: "reviewed"}):
                c.ok(not download_images.download_and_save(ONEPC_FULL, other),
                     "the exception does not apply to other covers")
                c.ok(not other.exists(), "a rejected download does not create a cover")
                c.ok(download_images.download_and_save(ONEPC_FULL, dest),
                     "an explicitly reviewed dark render can be downloaded")
                with Image.open(dest) as result:
                    c.ok(border_black_share(result) >= DARK_SHARE,
                         "an allowed dark render keeps its original background")


def check_image_plan(c: Checks) -> None:
    """The prune plan keeps the selected cover + one runner-up and drops the
    rest; the daily download gate wants only the catalog's cover."""
    from scraper import site_data

    with tempfile.TemporaryDirectory() as tmp:
        images = Path(tmp) / "images"
        for vendor, name in (("tms", "A"), ("onepc", "B"), ("ivory", "C"),
                             ("plonter", "D")):
            (images / vendor).mkdir(parents=True)
            Image.new("RGB", (40, 40), (250, 250, 250)).save(images / vendor / f"{name}.webp")
        product = {
            "category": "case",
            "image_url": TMS_TILE,
            "offers": [
                {"vendor_id": "tms", "vendor_sku": "A", "image_url": TMS_TILE},
                {"vendor_id": "1pc", "vendor_sku": "B", "image_url": ONEPC_FULL},
                {"vendor_id": "ivory", "vendor_sku": "C",
                 "image_url": "https://www.ivory.co.il/files/catalog/org/1.webp"},
                {"vendor_id": "plonter", "vendor_sku": "D", "image_url": PLONTER_FULL},
            ],
        }
        original = site_data.IMAGES_DIR
        site_data.IMAGES_DIR = images
        site_data._cover_thumbnail.cache_clear()
        try:
            plan = build_image_plan({"products": [product]})
            c.eq(plan.wanted, {("tms", "A")}, "the wanted cover is the stored pick")
            c.ok(("tms", "A") in plan.keep, "the selected cover is kept")
            c.eq(len(plan.runner_ups), 1, "exactly one runner-up per product")
            c.eq(len(plan.keep), 2, "everything else is prunable")
            c.ok(("plonter", "D") not in plan.keep,
                 "the lowest-priority vendor is not the runner-up")
            c.ok(("plonter", "D") in plan.known and ("plonter", "D") not in plan.wanted,
                 "a pruned file is known-but-unwanted, so the daily job skips it")
        finally:
            site_data.IMAGES_DIR = original
            site_data._cover_thumbnail.cache_clear()


def check_priority_file(c: Checks) -> None:
    path = ROOT / "data" / "matching" / "image_vendor_priority.json"
    c.ok(path.is_file(), "the committed priority table exists")
    data = json.loads(path.read_text(encoding="utf-8"))
    priority = data.get("priority") or {}
    c.gt(len(priority), 0, "the priority table lists categories")
    c.ok(all(isinstance(v, list) and v for v in priority.values()),
         "every priority entry is a non-empty list")
    try:
        from scraper.specs.schema import CATEGORIES  # type: ignore[attr-defined]
    except Exception:
        return
    missing = [category for category in CATEGORIES if category not in priority]
    # Categories with no offers can be absent; a missing entry only falls back
    # to the built-in default, so this is a drift *warning* worth pinning.
    c.eq(missing, [], "every schema category has a priority entry")


def main() -> int:
    checks = Checks()
    for group in (check_url_vocabulary, check_gallery_capture, check_scoring,
                  check_refetch_rules, check_site_resolution,
                  check_dark_skip, check_alpha_flatten, check_dark_download, check_image_plan,
                  check_priority_file):
        group(checks)

    if checks.failures:
        print(f"[image-pick] FAIL — {len(checks.failures)} of {checks.count} "
              f"assertions failed")
        for failure in checks.failures:
            print(f"  - {failure}")
        return 1
    print(f"[image-pick] pass — {checks.count} assertions")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
