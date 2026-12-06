"""
Shared Item schema across all vendor spiders.

Every spider (tms.py, ivory.py, onepc.py, yahav.py, plonter.py)
yields ListingItem instances. Keep this schema stable — the normalizer/matcher
(normalize_and_match.py) and everything downstream depends on it, and per the
plan (§7) adding/removing a vendor should never require touching this file.
"""
import scrapy

class DetailItem(scrapy.Item):
    vendor_id = scrapy.Field()
    vendor_sku = scrapy.Field()
    url = scrapy.Field()
    specs = scrapy.Field()        # dict[str, str]
    image_url = scrapy.Field()    # source URL, downloaded separately
    # Ordered photo candidates from the same page: og:image first, then the
    # gallery elements (best-first). image_url stays the primary, back-compat
    # choice; this list is what the picker chooses *from* — an audited 657 TMS
    # covers on disk were 228px listing tiles while the product page carried a
    # 1500x1500 original that the old single-URL shape could not express.
    # Additive + optional (schema-stability rule): old rows without it keep
    # working (see normalize_and_match._merge_detail_specs).
    image_urls = scrapy.Field()
    scraped_at = scrapy.Field()
    extra = scrapy.Field()        # optional, vendor-specific bonus fields
    price_refresh = scrapy.Field()  # Ivory product-price observation without spec or image data

class ListingItem(scrapy.Item):
    # Identity of this raw listing
    vendor_id = scrapy.Field()  # e.g. "tms", "ivory", "1pc", "plonter"
    vendor_sku = scrapy.Field()  # vendor's own SKU/model code if exposed (prefer over title matching)
    url = scrapy.Field()

    # Raw signal — do NOT try to clean/parse this in the spider.
    # Title parsing belongs in normalize_and_match.py (§8), not here, so all
    # vendors feed the matcher identical raw material.
    title_raw = scrapy.Field()

    # Pricing / availability
    price_ils = scrapy.Field()
    in_stock = scrapy.Field()

    # Conditional promo side-price (TMS "new PC" deal tiles): price_ils stays
    # the standalone regular price; price_promo_ils is the whole-PC-
    # conditional deal amount. Downstream min_price/sorting/history must use
    # the regular price only.
    price_promo_ils = scrapy.Field()
    # Store-wide sale (TMS "-N%" sticker): price_ils is the current price
    # everyone pays, price_was_ils the crossed-out old price (2026-11-12).
    price_was_ils = scrapy.Field()
    promo_kind = scrapy.Field()
    # TMS tile-price parser version (spiders/tms.TILE_PARSER_VERSION).
    tile_parser = scrapy.Field()
    promo_text_raw = scrapy.Field()

    # Best-effort category guess from the vendor's own site structure
    # (breadcrumb / URL path). The canonical `category` lives in products.json
    # after matching — this is just a hint for the matcher.
    category_guess = scrapy.Field()

    # Optional structured specs harvested from vendor payloads (Phase 2B).
    # Ivory's PC-builder API carries per-product compatibility/features data
    # (description, parent, qty, cuts, properCuts); spiders may attach the raw
    # subset here for the extractor to prefer over title parsing.
    # Additive + optional: the schema-stability rule stands.
    vendor_meta = scrapy.Field()

    # Optional listing-level cover image harvested without opening the
    # product page (1PC tile <img>, Ivory API `picture`, Plonter feed
    # `image_file`, TMS tile <img>). Detail-scraped og:image (see
    # _merge_detail_specs) wins when both exist — it is full-resolution
    # while listing thumbnails are small — but this fallback takes photo
    # coverage from ~10% (detail-only) to near-100% for free.
    image_url = scrapy.Field()

    # Which counter the price is from: absent (or "main") for the normal
    # stores, "eilat" for the VAT-free Eilat price scraped by the *_eilat
    # spiders (scraper/eilat.py). Additive + optional: old rows are "main".
    channel = scrapy.Field()

    # Bookkeeping
    scraped_at = scrapy.Field()  # ISO 8601 UTC timestamp, set by the spider/pipeline
