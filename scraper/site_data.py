"""
Builds the static site's data layer from the catalog the normalizer just
produced: one small JSON file per category (data/site/<category>.json) plus
an index (data/site/meta.json), instead of shipping the single ~20MB
data/catalog.json to browsers.

data/catalog.json stays exactly as-is (full listings + products, indent=2,
kept for debugging/history/tooling). These are a derived, client-optimized
view of catalog["products"] only — trimmed fields, one file per category,
minified (no indent: these are fetched over the network on every page
view, so transfer size matters more than git-diff readability here; see
decisions.md).

Usage: called from normalize_and_match.py's main() right after catalog.json
is built, so it never has to re-parse the 20MB file.
"""

import json
import os
import tempfile
import time
from collections import defaultdict
from pathlib import Path
from urllib.parse import quote, unquote

try:
    from PIL import Image as _PILImage
except ImportError:  # pragma: no cover - Pillow is a pinned core dep
    _PILImage = None

# Dark-backdrop tripwire for _url_is_dark (kept after the Sep 2026 matte
# revert: routing black tiles to a white-backdrop alternative is pure
# JPEG-to-JPEG quality routing, no transparency involved).
DARK_BORDER_LUM = 100

try:
    from scraper.image_urls import candidate_urls
except ImportError:
    from image_urls import candidate_urls  # type: ignore[no-redef]

try:
    from scraper.image_pixels import load_pixels, rgb_at
    from scraper.ksp_schedule import snapshot_times
except ImportError:
    from image_pixels import load_pixels, rgb_at  # type: ignore[no-redef]
    from ksp_schedule import snapshot_times  # type: ignore[no-redef]

try:
    from scraper.image_score import blocklist as _image_blocklist
except ImportError:
    from image_score import blocklist as _image_blocklist  # type: ignore[no-redef]

try:
    from scraper.specs.report import case_id as qa_case_id
    from scraper.specs.report import qa_cases as spec_qa_cases
except ImportError:
    # Script-path invocation (`python scraper/normalize_and_match.py` puts
    # scraper/ — not the repo root — on sys.path, so `scraper.*` fails and
    # site_data loads as a top-level module): import via the top-level
    # `specs` package instead. A bare relative `from .specs...` breaks that
    # path with "attempted relative import with no known parent package".
    from specs.report import case_id as qa_case_id
    from specs.report import qa_cases as spec_qa_cases

SITE_DIR = Path(__file__).resolve().parent.parent / "data" / "site"
QA_DISMISSED_PATH = (
    Path(__file__).resolve().parent.parent / "data" / "matching" / "qa_dismissed.json"
)

# The public #/qa page is a triage sample, not the work queue (owner decision
# 2026-12-03). A full rebuild carries thousands of representation-level merge
# disagreements; rendering them all made the page read in the hundreds even
# when every root cause was understood. Keep a small representative set per
# category / kind here - the spec report and the local workbench still hold the
# complete queue, and dismissed history is never dropped (the ledger check
# resolves every active dismissal against these cases).
SPEC_CASES_PER_CATEGORY = 2
PUBLIC_OPEN_CAP_PER_KIND = {
    "packaging_conflict": 3,
    "variant_conflict": 3,
    "identity_merge": 3,
    "duplicate_vendor": 3,
    "split_candidate": 3,
    "core_gap": 3,
    "naming_conflict": 3,
    "unflagged_deal": 3,
}


def _load_qa_dismissed(path: Path = QA_DISMISSED_PATH) -> frozenset[str]:
    """Case ids a human marked "looks fine" in the local QA tool."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return frozenset()
    if not isinstance(data, dict):
        return frozenset()
    return frozenset(k for k, v in data.items() if v and not str(k).startswith("fuzzy|"))


def follow_aliases(dismissed: frozenset[str], aliases: dict | None) -> frozenset[str]:
    """`dismissed` plus each key re-pointed at its product's current pid.

    A dismissal is keyed `kind|product_id|field-or-vendor`; a pid that was
    re-keyed or merged (`catalog["pid_aliases"]`) would otherwise reopen the
    case the human already settled (2026-11-15: 4 of 9 stale dismissals)."""
    if not aliases:
        return dismissed
    out = set(dismissed)
    for key in dismissed:
        kind, _, rest = key.partition("|")
        pid, _, extra = rest.partition("|")
        target = aliases.get(pid)
        if target and target != pid:
            out.add(f"{kind}|{target}|{extra}")
    return frozenset(out)


IMAGES_DIR = Path(__file__).resolve().parent.parent / "data" / "images"
REPO_ROOT = Path(__file__).resolve().parent.parent


def _assert_inside_images(dest_path: Path) -> Path:
    """Guard: a cover may only ever be written inside data/images/<vendor>/.

    The SKU is untrusted scraped data and reaches the path builder as a
    string component, so this is the last line of defence against a
    traversal write (a hostile SKU such as "../../evil"). Resolves the
    candidate path (symlinks included) and refuses anything that lands
    outside the vendor's image folder. Returns the resolved path.
    """
    root = IMAGES_DIR.resolve()
    candidate = dest_path if dest_path.is_absolute() else REPO_ROOT / dest_path
    resolved = candidate.resolve()
    if not resolved.is_relative_to(root):
        raise ValueError(
            f"refusing to write cover outside {root}: {dest_path}"
        )
    return resolved


def _image_vendor_key(vendor_id: str | None) -> str:
    """Same normalization as the image downloader's folders on disk."""
    return "onepc" if vendor_id in ("1pc", "onepc") else (vendor_id or "")


# Characters allowed in an on-disk cover filename. Vendor SKUs are untrusted
# scraped data, so the stem is built by REPLACEMENT, never by deletion:
# deleting "." would collapse two distinct real SKUs onto one filename
# (e.g. "NE1000GM-W-ATX3.0" and "NE1000GM-W-ATX30" -> one file, one wrong
# product photo). Replacement keeps the mapping injective on the corpus.
_SAFE_STEM_KEEP = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-"
)


def _safe_image_stem(vendor_sku: str) -> str:
    """Filename stem for a vendor SKU with invisible/dangerous characters
    stripped. Scraped SKUs occasionally carry Unicode bidi marks or other
    format/control characters (Sep 2026: a TMS SKU starting with U+200E
    LEFT-TO-RIGHT MARK). Such names survive on one OS but become
    uncommittable/unfetchable elsewhere — git silently skipped the file
    entirely, so the product 404'd on every platform except the machine
    that downloaded it. Stripping Cf/Cc keeps the name byte-stable for
    every normal SKU (no churn) while making odd ones portable.

    Path separators are ALSO replaced: a SKU is attacker-shaped data
    (it comes from scraped vendor HTML) and the stem becomes a filesystem
    path component, so "/" or ".." must never reach the path builder.

    MUST stay in sync with the downloader: both sides derive the on-disk
    path through this helper, never from the raw SKU.
    """
    import unicodedata

    clean = "".join(
        ch for ch in vendor_sku if unicodedata.category(ch) not in ("Cf", "Cc")
    )
    stem = "".join(ch if ch in _SAFE_STEM_KEEP else "_" for ch in clean)
    # A stem of only dots would still be a legal-but-meaningless name.
    if not stem.strip("."):
        return "unknown_sku"
    return stem


COVER_EXT = ".webp"
THUMB_SUBDIR = "thumbs"


def _local_image_path(vendor_id: str | None, vendor_sku: str | None,
                      thumb: bool = False) -> str | None:
    """Same-origin /images/... URL when the scraped cover exists on disk.

    Covers are WebP, long edge <= 640px, flattened on white (data/images/
    <vendor>/<sku>.webp). thumb=True addresses the 128px list thumbnail
    (/images/<vendor>/thumbs/<sku>.webp). Thumbnails are NOT stored in the
    repo: site/scripts/copy-data.mjs derives them from the cover at build
    time, so the path is returned whenever the cover itself exists.
    """
    if not vendor_sku:
        return None
    stem = _safe_image_stem(vendor_sku)
    vendor = _image_vendor_key(vendor_id)
    if not (IMAGES_DIR / f"{vendor}/{stem}{COVER_EXT}").is_file():
        return None
    subdir = f"{THUMB_SUBDIR}/" if thumb else ""
    return f"/images/{vendor}/{subdir}{quote(stem)}{COVER_EXT}"


# Remotes dropped by _resolve_image during the current write_site_data()
# run — reported once per run so listing-thumbnail coverage gaps stay
# visible until backfilled (see download_images --from-catalog).
_DROPPED_REMOTES: list[str] = []

# Per-file dark-backdrop verdicts, so a shared cover is sampled once per
# normalize run instead of once per product that references it.
_DARK_CACHE: dict[str, bool] = {}


def _url_is_dark(url: str | None) -> bool:
    """True when a served /images/... file is a dark-backdrop tile.

    Fail-open by design: an unreadable file is served exactly as before —
    this gate must never blank a product, only prefer a white-backdrop
    alternative when one exists. Sampling shrinks the frame first, so a
    full normalize run pays seconds, not minutes.
    """
    if not url or not url.startswith("/images/"):
        return False
    if url in _DARK_CACHE:
        return _DARK_CACHE[url]
    dark = False
    try:
        rel = unquote(url[len("/images/"):])
        path = IMAGES_DIR / rel
        if _PILImage is not None and path.is_file():
            with _PILImage.open(path) as im:
                small = im.convert("RGB").resize((64, 64))
                px = load_pixels(small)
                total = 0
                count = 0
                for x in range(64):
                    for y in list(range(4)) + list(range(60, 64)):
                        r, g, b = rgb_at(px, x, y)
                        total += r + g + b
                        count += 1
                for y in range(4, 60):
                    for x in list(range(4)) + list(range(60, 64)):
                        r, g, b = rgb_at(px, x, y)
                        total += r + g + b
                        count += 1
                dark = (total / count / 3) < DARK_BORDER_LUM if count else False
    except Exception:
        dark = False
    _DARK_CACHE[url] = dark
    return dark


def _ordered_image_candidates(product: dict) -> list[tuple[str, str, str]]:
    """(vendor_id, vendor_sku, image_url) cover candidates, best first.

    Candidate list, in order of preference:
      1. the offer URL behind the stored cover (the matcher's scored pick —
         the site has been showing it, so it leads: a cover only changes for
         a reason), plus that URL's same-photo originals,
      2. every other offer's image and its originals (image_urls.
         candidate_urls turns a 228px listing tile into the vendor's
         original file, which is often already on disk).
    Blocklisted photos are dropped. Shared by _resolve_image and download_images --prune, so the files the
    pruner keeps are exactly the ones the site can choose from.
    """
    current = product.get("image_url")
    raw_offers = product.get("offers", [])
    ordered: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    for offer in raw_offers:
        offer_url = offer.get("image_url")
        sku = str(offer.get("vendor_sku") or "").strip()
        if not offer_url or not sku:
            continue
        vendor = str(offer.get("vendor_id") or "")
        folder = _image_vendor_key(vendor)
        for candidate in candidate_urls(str(offer_url)) or [str(offer_url)]:
            # Known-junk photos (data/matching/image_blocklist.json: banners,
            # vendor logos used as placeholders) are never a cover, even when
            # they are the product's only photo — initials beat a logo.
            if any(folder == bv and fragment in candidate
                   for bv, fragment in _image_blocklist()):
                continue
            key = (candidate, vendor, sku)
            if key not in seen:
                seen.add(key)
                ordered.append(key)
    if current:
        ordered.sort(key=lambda entry: 0 if entry[0] == current else 1)
    return [(vendor, sku, url) for url, vendor, sku in ordered]


def _resolve_image(product: dict, offers: list[dict]) -> tuple[str | None, str | None]:
    """
    Local-only: return (image, thumb) — our own hosted cover
    (data/images/<vendor>/<sku>.webp, served from /images/...) plus the
    path of its 128px list thumbnail (generated at site build time from
    that cover, served from /images/<vendor>/thumbs/), or None for either.

    No remote-vendor fallback — hotlinking leaks visitor IPs to vendor
    hosts, breaks when vendors move their images, and defeats the
    frontend's same-origin image policy (see safeImageUrl). Products
    without a local photo fall back to the existing initials thumb in
    the UI (thumbHtml/thumbLabel), so None is a safe, renderable state.
    """
    # The first candidate (see _ordered_image_candidates) whose local file
    # exists wins; a candidate with no file (a tile never downloaded, a
    # vendor original that 404'd) falls through to the next instead of
    # blanking the product. Dark-backdrop files are skipped in favor of a
    # white-backdrop alternative, but the first hit is kept as a fallback,
    # so a product whose every photo is dark still shows its cover.
    fallback: tuple[str | None, str | None] | None = None
    for vendor, sku, _url in _ordered_image_candidates(product):
        image = _local_image_path(vendor, sku)
        if not image:
            continue
        if fallback is None:
            fallback = (image, _local_image_path(vendor, sku, thumb=True))
        if not _url_is_dark(image):
            return image, _local_image_path(vendor, sku, thumb=True)
    if fallback is not None:
        return fallback

    _dropped_remote = product.get("image_url")
    if _dropped_remote and isinstance(_dropped_remote, str) and _dropped_remote.startswith("http"):
        _DROPPED_REMOTES.append(str(_dropped_remote))
    return None, None


# --------------------------------------------------------------------------
# Category cover picker (header menu photos)
# --------------------------------------------------------------------------
# The menu shows ONE product photo per category. Picking "the first product"
# meant the cheapest listing (categories are sorted by price), which is often
# an unknown-brand part or a dark studio shot. This scores the candidates on
# brand recognition, a non-bargain price band, a tile-friendly photo and how
# complete the spec sheet is, so the cover is representative. A manual
# override (data/matching/category_covers.json, {category: product_id}) always
# wins. The chosen cover is written to meta.json categories[].cover and served
# as a 256px derivative (site/scripts/copy-data.mjs generates covers256/).

COVERS_OVERRIDE_PATH = (
    Path(__file__).resolve().parent.parent / "data" / "matching" / "category_covers.json"
)

# Brands with clean, well-lit product photography, per category (plus a
# shared tail). Only used as one bonus in the score, never as a hard filter.
_COMMON_HERO_BRANDS = frozenset({
    "asus", "msi", "corsair", "noctua", "nzxt", "samsung", "kingston",
    "g.skill", "gskill", "intel", "amd", "lian li", "lian-li", "gigabyte",
    "asrock", "cooler master", "be quiet!", "seasonic", "western digital",
    "wd", "seagate", "crucial", "adata", "teamgroup", "thermaltake",
    "fractal design", "deepcool", "arctic", "sapphire", "powercolor",
    "zotac", "palit", "gainward", "inno3d", "pny", "evga", "thermalright",
})
_HERO_BRANDS: dict[str, frozenset[str]] = {
    "cpu": frozenset({"intel", "amd"}),
    "gpu": frozenset({"asus", "msi", "gigabyte", "sapphire", "zotac", "powercolor", "asrock", "evga"}),
    "motherboard": frozenset({"asus", "msi", "gigabyte", "asrock"}),
    "memory": frozenset({"corsair", "g.skill", "gskill", "kingston", "crucial", "samsung", "teamgroup", "adata"}),
    "storage": frozenset({"samsung", "western digital", "wd", "seagate", "crucial", "kingston", "adata"}),
    "psu": frozenset({"corsair", "seasonic", "be quiet!", "cooler master", "thermaltake", "asus", "msi"}),
    "case": frozenset({"nzxt", "corsair", "lian li", "lian-li", "fractal design", "cooler master", "thermaltake", "be quiet!"}),
    "aio": frozenset({"corsair", "nzxt", "arctic", "cooler master", "lian li", "deepcool", "thermaltake"}),
    "cooler_air": frozenset({"noctua", "be quiet!", "cooler master", "deepcool", "thermalright", "arctic"}),
    "case_fan": frozenset({"noctua", "corsair", "arctic", "be quiet!", "cooler master", "lian li"}),
    "cpu_cooler": frozenset({"noctua", "be quiet!", "cooler master", "deepcool", "thermalright", "arctic", "corsair", "nzxt", "lian li"}),
}

_COVER_QUALITY_CACHE: dict[str, float] = {}


def _is_hero_brand(category: str, brand: str | None) -> bool:
    name = (brand or "").strip().lower()
    if not name:
        return False
    return name in _HERO_BRANDS.get(category, frozenset()) or name in _COMMON_HERO_BRANDS


def _cover_quality(path: Path) -> float:
    """0..1 tile-friendliness of a cover: near-square shape, white border.

    A mostly-white border means the shot was photographed on a light
    backdrop (composited on white by flatten_on_white), which reads well as a
    small menu tile. Fail-open to 0 for an unreadable file.
    """
    key = str(path)
    if key in _COVER_QUALITY_CACHE:
        return _COVER_QUALITY_CACHE[key]
    score = 0.0
    try:
        if _PILImage is not None and path.is_file():
            with _PILImage.open(path) as im:
                width, height = im.size
                aspect = (width / height) if height else 1.0
                square = 1.0 - min(abs(aspect - 1.0), 1.0)
                small = im.convert("RGB").resize((64, 64))
                px = load_pixels(small)
                white = total = 0
                for x in range(64):
                    for y in list(range(3)) + list(range(61, 64)):
                        r, g, b = rgb_at(px, x, y)
                        total += 1
                        white += 1 if min(r, g, b) >= 232 else 0
                for y in range(3, 61):
                    for x in list(range(3)) + list(range(61, 64)):
                        r, g, b = rgb_at(px, x, y)
                        total += 1
                        white += 1 if min(r, g, b) >= 232 else 0
                border = white / total if total else 0.0
                score = 0.5 * square + 0.5 * border
    except Exception:
        score = 0.0
    _COVER_QUALITY_CACHE[key] = score
    return score


def _cover_score(product: dict, category: str, price_p70: int | None) -> float:
    score = 0.0
    if _is_hero_brand(category, product.get("brand")):
        score += 30.0
    price = product.get("min_price") or 0
    if price_p70 and price:
        score += 20.0 * max(0.0, 1.0 - abs(price - price_p70) / price_p70)
    image = product.get("image")
    if isinstance(image, str) and image.startswith("/images/"):
        score += 30.0 * _cover_quality(IMAGES_DIR / unquote(image[len("/images/"):]))
    score += min(product.get("vendor_count") or 1, 5) * 2.0
    score += min(len(product.get("specs") or {}), 25) * 0.4
    return score


def _pick_category_cover(category: str, items: list[dict],
                         override_id: str | None = None) -> dict | None:
    """Best cover product for one category, or None when none qualify."""
    if override_id:
        for product in items:
            if product.get("id") == override_id and product.get("image"):
                return product
    prices = sorted(p["min_price"] for p in items if p.get("min_price"))
    p70 = prices[int(len(prices) * 0.7)] if prices else None

    def _eligible(product: dict) -> bool:
        image = product.get("image")
        if not isinstance(image, str) or not image:
            return False
        if not product.get("in_stock"):
            return False
        if (product.get("min_price") or 0) <= 0:
            return False
        if (product.get("vendor_count") or 0) < 2:
            return False
        return not _url_is_dark(image)

    candidates = [p for p in items if _eligible(p)]
    if not candidates:
        # Relax the offer-quality filters but never the local/dark ones: a
        # category whose every product is a single-vendor unknown still
        # deserves its best photo over initials.
        candidates = [
            p for p in items
            if isinstance(p.get("image"), str) and p["image"] and not _url_is_dark(p["image"])
        ]
    if not candidates:
        return None
    return sorted(candidates, key=lambda p: (-_cover_score(p, category, p70), str(p["id"])))[0]


def _cover_256_path(image: str | None) -> str | None:
    """256px derivative path of a cover (/images/<vendor>/covers256/...).

    copy-data.mjs generates it from the same cover, exactly like the thumbs/
    derivative. A legacy per-SKU subpath (Ivory) has no derivation — the full
    cover is used instead.
    """
    if not isinstance(image, str) or not image.startswith("/images/"):
        return None
    parts = image[len("/images/"):].split("/")
    if len(parts) != 2:
        return image
    return f"/images/{parts[0]}/covers256/{parts[1]}"


def _load_cover_overrides() -> dict:
    try:
        with COVERS_OVERRIDE_PATH.open(encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_json_atomic(path: Path, value: object) -> None:
    """Replace derived output atomically so transient file locks do not truncate it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.stem}.", suffix=".tmp", dir=path.parent)
    temp_path = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(value, f, ensure_ascii=False, separators=(",", ":"))
        for attempt in range(3):
            try:
                os.replace(temp_path, path)
                return
            except OSError:
                if attempt == 2:
                    raise
                time.sleep(0.2 * (attempt + 1))
    finally:
        temp_path.unlink(missing_ok=True)



def _trim_offer(offer: dict) -> dict:
    # min_price/sorting use the regular price only — promo_price is a
    # conditional side-column (whole-PC deal) and must never set the min.
    trimmed = {
        "vendor": offer.get("vendor_id"),
        "url": offer.get("url"),
        "price": offer.get("price_ils"),
        "in_stock": bool(offer.get("in_stock")),
        # The Israeli day of the crawl, not the UTC snapshot folder (a TMS
        # run at 00:03 Israel time sits in the previous UTC day's folder).
        "last_seen": offer.get("seen_day") or offer.get("last_seen"),
        "stale": bool(offer.get("stale")),
    }
    # Local first so the None-guard narrows the type for the checker
    # (a second offer.get() call cannot be narrowed).
    promo_raw = offer.get("price_promo_ils")
    if promo_raw is not None:
        try:
            trimmed["promo_price"] = int(
                float(str(promo_raw).replace(",", "").strip())
            )
        except (TypeError, ValueError):
            pass
    if offer.get("promo_kind"):
        trimmed["promo_kind"] = str(offer.get("promo_kind"))
    # Conditional-offer flags (owner Q1): the site ranks a bundle price after
    # every plain one and labels it; it can only do that if the flag ships.
    if offer.get("bundle_only"):
        trimmed["bundle_only"] = True
    if offer.get("new_pc_deal"):
        trimmed["new_pc_deal"] = True
    # Store-wide sale (owner 2026-11-12): the price is what everyone pays;
    # the chip carries the sticker and, when known, the crossed-out price.
    if offer.get("promo_kind") == "tms-sale":
        if offer.get("promo_text_raw"):
            trimmed["sale_text"] = str(offer["promo_text_raw"]).strip()
        was = offer.get("price_was_ils")
        price = offer.get("price_ils")
        if isinstance(was, (int, float)) and isinstance(price, (int, float)) and was > price:
            trimmed["was_price"] = int(was)
    # The vendor's Eilat-store price (scraper/eilat.py). `price` above stays
    # the regular price; an Eilat-only offer has none.
    eilat_price = _positive_price(offer.get("eilat_price_ils"))
    if eilat_price is not None:
        trimmed["eilat_price"] = int(eilat_price)
    presence = offer.get("eilat_presence")
    if type(presence) is bool and (not presence or eilat_price is None):
        trimmed["eilat_presence"] = presence
    if type(offer.get("eilat_in_stock")) is bool:
        trimmed["eilat_in_stock"] = offer["eilat_in_stock"]
    bundle = offer.get("eilat_bundle_only")
    if type(bundle) is bool and bundle != bool(offer.get("bundle_only")):
        trimmed["eilat_bundle_only"] = bundle
    if offer.get("eilat_last_seen") and offer["eilat_last_seen"] != trimmed["last_seen"]:
        trimmed["eilat_last_seen"] = offer["eilat_last_seen"]
    if offer.get("eilat_fresh_until"):
        trimmed["eilat_fresh_until"] = offer["eilat_fresh_until"]
    if offer.get("eilat_url") and offer["eilat_url"] != offer.get("url"):
        trimmed["eilat_url"] = offer["eilat_url"]
    if offer.get("eilat_stale"):
        trimmed["eilat_stale"] = True
    if offer.get("eilat_only"):
        trimmed["eilat_only"] = True
    return trimmed


# The site shows air coolers and AIOs as ONE "CPU Cooling" page with a
# cooler-type filter. The pipeline keeps the two categories (their spec
# schemas differ); the merge happens only when site files are written.
SITE_CATEGORY = {"aio": "cpu_cooler", "cooler_air": "cpu_cooler"}
_COOLER_TYPE = {"aio": "Water", "cooler_air": "Air"}


def site_category(category: str) -> str:
    return SITE_CATEGORY.get(category, category)


def _positive_price(value) -> int | float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
        return value
    return None


def _site_offers(raw_offers: list[dict]) -> list[dict]:
    """One site offer per vendor per part (audit 2026-11-10 P).

    A listing `matching.collapse_vendor_twins` marked `alias_of` is not
    shipped; its price becomes a chip on the offer it aliases (owner
    2026-11-10): a whole-PC twin's price is the offer's `promo_price` under
    `new_pc_deal`, an in-stock clearance copy's price is `clearance_price`.
    The shown price stays the plain listing's own.
    """
    primaries: dict[str, dict] = {}
    aliases: list[dict] = []
    for offer in raw_offers:
        if offer.get("alias_of"):
            aliases.append(offer)
        else:
            primaries[str(offer.get("listing_key"))] = _trim_offer(offer)
    for alias in aliases:
        target = primaries.get(str(alias.get("alias_of")))
        price = _positive_price(alias.get("price_ils"))
        if target is None or price is None:
            continue
        if alias.get("alias_kind") == "bundle":
            if target.get("bundle_only") or (target.get("promo_price") or 0) > 0:
                continue
            if target["price"] is None or price < target["price"]:
                target["new_pc_deal"] = True
                target["promo_price"] = int(price)
        elif alias.get("alias_kind") == "clearance" and alias.get("in_stock") is True:
            current = target.get("clearance_price")
            if (target["price"] is None or price < target["price"]) and (current is None or price < current):
                target["clearance_price"] = int(price)
    return list(primaries.values())


def eilat_min_price(offers: list[dict]) -> int | None:
    """Cheapest Eilat price over site offers, in-stock first (like min_price).

    Bundle-only offers rank after plain ones, mirroring the regular minimum.
    """
    priced = [o for o in offers if o.get("eilat_price")]
    plain = [o for o in priced if not o.get("eilat_bundle_only", o.get("bundle_only"))]
    ranked = plain or priced
    in_stock = [o["eilat_price"] for o in ranked if o.get("eilat_in_stock")]
    every = [o["eilat_price"] for o in ranked]
    if in_stock:
        return min(in_stock)
    return min(every) if every else None


def _trim_product(product: dict) -> dict:
    offers = _site_offers(product.get("offers", []))
    offers.sort(key=lambda o: (o["price"] is None, o["price"]))

    # A bundle price sets min_price only when no plain offer is priced
    # (mirrors matching.choose_best_offer).
    plain = [o for o in offers if not o.get("bundle_only") and o["price"] is not None]
    ranked = plain or offers
    in_stock_prices = [o["price"] for o in ranked if o["in_stock"] and o["price"] is not None]
    any_prices = [o["price"] for o in ranked if o["price"] is not None]
    min_price = min(in_stock_prices) if in_stock_prices else (min(any_prices) if any_prices else None)
    eilat_alternates = [
        _trim_offer(offer) for offer in product.get("offers", [])
        if offer.get("alias_of") and (offer.get("eilat_presence") is True or offer.get("eilat_price_ils"))
    ]
    eilat_min = eilat_min_price([*offers, *eilat_alternates])

    # 128px list-thumbnail derivative (local-only, like image above).
    # Omitted when the thumb file hasn't been generated yet — callers
    # fall back to image.
    _image, _thumb = _resolve_image(product, product.get("offers", []))

    # Typed spec sheet (scraper/specs/): ships with nulls elided because the
    # frontend knows the full per-category field list from
    # site/src/specSchema.generated.ts and re-expands it in site/src/api.ts
    # (unit-aware values, "Unknown" for what no source supplied).
    #
    # The transitional `attributes` blob is NOT shipped to the browser: the
    # category rail, table columns, variant pills and the compatibility engine
    # now read `specs` directly. catalog.json still carries it (matching/naming
    # read it there) — the frontend no longer does, which is what keeps the
    # payload from doubling (Sep 2026: shipping both tripped the size guard at
    # 1526KB motherboard.json / +32% growth).
    specs = product.get("specs") or {}
    cooler_type = _COOLER_TYPE.get(product["category"])
    if cooler_type:
        specs = {**specs, "cooler_type": cooler_type}

    trimmed = {
        "id": product["product_id"],
        "name": product.get("canonical_name"),
        "category": site_category(product["category"]),
        "brand": product.get("brand"),
        "model": product.get("model"),
        "image": _image,
        "vendor_count": product.get("vendor_count", len(offers)),
        "min_price": min_price,
        "in_stock": any(o["in_stock"] for o in offers),
        "offers": offers,
    }
    if eilat_min is not None:
        trimmed["eilat_min_price"] = eilat_min
    if eilat_alternates:
        trimmed["eilat_alternates"] = eilat_alternates
    # Sold only at a vendor's Eilat store: no regular offer is priced.
    if offers and all(o.get("eilat_only") for o in offers):
        trimmed["eilat_only"] = True
    covered = {key: value for key, value in specs.items() if value is not None}
    if covered:
        trimmed["specs"] = covered
    if _thumb:
        trimmed["thumb"] = _thumb

    # Optional pcpartdb reference-spec block (scraper/matching.py's
    # enrich_products_with_pcpartdb, Aug 2026). Only present on products
    # that got a confident match, so most products don't carry this key at
    # all — cheap to include, and this is exactly the kind of field that's
    # easy to forget here since _trim_product() is an explicit whitelist,
    # not a passthrough.
    # Vendor spec prose (matching.build_description — the long Plonter
    # dash-dump title the short canonical name was cut from). Only present
    # when it adds information beyond the name; the product page renders it
    # under the title.
    description = product.get("description")
    if isinstance(description, str) and description.strip():
        trimmed["description"] = description.strip()

    # The pcpartdb/pckombo reference sidecars no longer exist: their specs are
    # merged into `specs` (Tier 0) by scraper/specs/build.py, and the PDP shows
    # the merged sheet instead of a separate "reference specs" box.

    shown = defaultdict(int)
    for offer in offers:
        shown[offer.get("vendor")] += 1
    dup_vendors = sorted(v for v in product.get("duplicate_vendors") or [] if shown[v] > 1)
    if dup_vendors:
        trimmed["duplicate_vendors"] = dup_vendors

    return trimmed


SCHEMA_MISS_CAP = 300


def _trim_spec_report(report: dict) -> dict:
    """Compact the spec coverage report for the browser (data/site/spec_report.json).

    The raw report carries one entry per dropped value and per conflict, which
    is great for a local run and too big to ship. The site only needs the
    dashboard numbers plus the conflict list the #/qa page renders.
    """
    categories: dict[str, dict] = {}
    for category, bucket in (report.get("categories") or {}).items():
        products = bucket.get("products") or 0
        if not products:
            continue
        fields = {}
        for field, slot in (bucket.get("fields") or {}).items():
            percent = round(slot.get("filled", 0) * 100 / products)
            fields[field] = {
                "filled": percent,
                "null": round(slot.get("null", products - slot.get("filled", 0))
                              * 100 / products),
                "tier0": round(slot.get("tier0", 0) * 100 / products),
                "sources": dict(slot.get("source_distribution") or {}),
                "unknown_reasons": dict(slot.get("unknown_reasons") or {}),
            }
        categories[category] = {
            "products": products,
            "reference_matches": round(bucket.get("tier0", 0) * 100 / products),
            "derived": bucket.get("derived", 0),
            "unknown": bucket.get("unknown", 0),
            "sources": dict(bucket.get("source_distribution") or {}),
            "fields": fields,
        }
    invalid_reasons: dict[str, int] = {}
    # A vendor value the schema does not know (audit 2026-11-10 M): an enum
    # refusal at coercion, or a board chipset the validator rejected.
    misses: dict[tuple, dict] = {
        (m["category"], m["field"], m["value"]): dict(m, products=[])
        for m in report.get("schema_misses") or []}
    for entry in report.get("invalid") or []:
        reason = str(entry.get("reason") or "")
        key = reason.split(":")[0][:60]
        invalid_reasons[key] = invalid_reasons.get(key, 0) + 1
        if entry.get("category") == "motherboard" and entry.get("field") == "chipset":
            slot = misses.setdefault(
                ("motherboard", "chipset", str(entry.get("value"))),
                {"category": "motherboard", "field": "chipset",
                 "value": str(entry.get("value")), "count": 0, "products": []})
            slot["count"] += 1
            if len(slot["products"]) < 5:
                slot["products"].append(entry.get("product_id"))
    return {
        "products": report.get("products", 0),
        "reference": report.get("reference", {}),
        "derived": report.get("derived", 0),
        "sources": dict(report.get("source_distribution") or {}),
        # Keep these explainable, but bounded: the full product report remains
        # available from the normalizer's in-memory output.
        "unknown": (report.get("unknown") or [])[:5000],
        "core_gaps": (report.get("core_gaps") or [])[:5000],
        # Vendor labels that mapped to no schema field, by frequency — the
        # evidence queue for specs/labels.py.
        "label_gaps": (report.get("label_gaps") or [])[:300],
        "schema_misses": sorted(misses.values(), key=lambda m: -m["count"])[:SCHEMA_MISS_CAP],
        "categories": categories,
        "counts": {
            "conflicts": len(report.get("conflicts") or []),
            "invalid": len(report.get("invalid") or []),
            "issues": len(report.get("issues") or []),
            "unknown": len(report.get("unknown") or []),
            "core_gaps": len(report.get("core_gaps") or []),
            # The shipped schema_misses list is capped; the gate compares
            # this total with it so a cut is reported, never silent.
            "schema_misses": len(misses),
        },
        "invalid_reasons": invalid_reasons,
        "conflicts": (report.get("conflicts") or [])[:500],
        "issues": (report.get("issues") or [])[:500],
    }


def _prefer_independent(cases: list[dict]) -> list[dict]:
    """Put real disagreements ahead of a product's own computed echo.

    Stable sort: within each group the report order is unchanged, so the sample
    stays deterministic. Closed history is unaffected because `_cap_open_cases`
    always keeps it.
    """
    return sorted(cases, key=lambda case: bool(case.get("derived")))


def _cap_open_cases(cases: list[dict], cap: int) -> list[dict]:
    """Keep every closed case and at most `cap` open ones.

    Closed means dismissed, fixed or auto-resolved: the public page hides
    those anyway, but the dismissal ledger check still needs their keys, so
    they must survive the public sampling cut.
    """
    kept: list[dict] = []
    open_seen = 0
    for case in cases:
        if (case.get("dismissed") or case.get("fixed")
                or case.get("auto_resolved")):
            kept.append(case)
        elif open_seen < cap:
            kept.append(case)
            open_seen += 1
    return kept


def write_site_data(catalog: dict, site_dir: Path = SITE_DIR,
                    spec_report: dict | None = None,
                    qa_dismissed: frozenset[str] | None = None) -> dict:
    """
    Writes data/site/<category>.json + data/site/meta.json from an
    already-built catalog dict (as returned by normalize_and_match.build_catalog).
    Returns the meta dict that was written, mainly so callers can log a
    summary without re-reading the file.

    `spec_report` (scraper/specs/report.py) adds data/site/spec_report.json —
    the spec coverage dashboard — and its conflict cases to qa.json.
    """
    _DROPPED_REMOTES.clear()
    if qa_dismissed is None:
        qa_dismissed = _load_qa_dismissed()
    qa_dismissed = follow_aliases(qa_dismissed, catalog.get("pid_aliases"))
    by_category: dict[str, list[dict]] = defaultdict(list)

    for product in catalog["products"]:
        by_category[site_category(product["category"])].append(_trim_product(product))

    site_dir.mkdir(parents=True, exist_ok=True)

    categories_meta = []
    cover_overrides = _load_cover_overrides()

    for category, items in by_category.items():
        items.sort(key=lambda x: (x["min_price"] is None, x["min_price"]))

        out_path = site_dir / f"{category}.json"
        _write_json_atomic(out_path, items)

        prices = [x["min_price"] for x in items if x["min_price"] is not None]
        cover_product = _pick_category_cover(category, items, cover_overrides.get(category))
        categories_meta.append(
            {
                "id": category,
                "count": len(items),
                "min_price": min(prices) if prices else None,
                "max_price": max(prices) if prices else None,
                "cover": _cover_256_path(cover_product.get("image")) if cover_product else None,
            }
        )

    categories_meta.sort(key=lambda c: c["id"])

    # Lightweight global lookup (Phase 6): [id, category, min_price,
    # brand, name] per product (~500KB minified vs ~4.4MB of category
    # JSON). Powers instant global search (match on id/brand/category/
    # name without fetching any category file) and build-part resolution
    # (group wanted ids by category, fetch only those files). Built from
    # the trimmed rows so min_price matches the site exactly.
    index_rows: list[list] = []
    for category, items in by_category.items():
        for item in items:
            index_rows.append([
                item["id"],
                category,
                item["min_price"],
                item.get("brand"),
                item.get("name"),
                # Cheapest Eilat price (scraper/eilat.py), null when none.
                item.get("eilat_min_price"),
            ])
    index_rows.sort(key=lambda row: str(row[0]))
    _write_json_atomic(site_dir / "index.json", index_rows)

    meta = {
        "vendor_updated_at": snapshot_times(catalog.get("listings", [])),
        "generated_at": catalog["generated_at"],
        "skipped_vendors": catalog.get("skipped_vendors", []),
        "categories": categories_meta,
        # §3.6: old product id -> surviving id. A bookmarked or saved-build
        # pid resolves through this map (site/src/state.ts); index.json stays
        # the search-row list it always was.
        "pid_aliases": dict(catalog.get("pid_aliases") or {}),
        # Per-vendor Eilat data state: fresh / stale / partial / missing /
        # no_store (scraper/eilat.py). The site tells "not sold in Eilat"
        # from "no data" with it.
        "eilat": catalog.get("eilat") or {"vendors": {}},
    }

    if catalog.get("source_revision"):
        meta["source_revision"] = catalog["source_revision"]
    _write_json_atomic(site_dir / "meta.json", meta)

    # Public QA list for the #/qa page: duplicate same-vendor listings under
    # review. Built from the trimmed products (not review_queue.json, which
    # is never shipped to the site). copy-data.mjs copies the whole
    # directory, so no script change is needed.
    qa_cases: list[dict] = []
    for product in catalog["products"]:
        dup_vendors = product.get("duplicate_vendors") or []
        if not dup_vendors:
            continue
        by_vendor: dict[str, list[dict]] = {}
        for o in product.get("offers", []):
            by_vendor.setdefault(str(o.get("vendor_id") or ""), []).append(o)
        for vendor in sorted(dup_vendors):
            olist = by_vendor.get(vendor, [])
            qa_cases.append(
                {
                    "kind": "duplicate_vendor",
                    "product_id": product.get("product_id"),
                    "category": product.get("category"),
                    "vendor": vendor,
                    # Folded into one offer (matching.collapse_vendor_twins).
                    "collapsed": sum(1 for o in olist if not o.get("alias_of")) == 1,
                    "offers": [
                        {
                            "listing_key": o.get("listing_key"),
                            "vendor_sku": o.get("vendor_sku"),
                            "title": o.get("title_raw"),
                            "price": o.get("price_ils"),
                            **({"alias_of": o["alias_of"]} if o.get("alias_of") else {}),
                        }
                        for o in olist
                    ],
                }
            )
    # Naming-conflict cases (tier-4c flags): same compact MPN, but the
    # offers' titles disagree on the model. Same offer shape plus the
    # conflicting titles, so #/qa renders both kinds uniformly.
    for product in catalog["products"]:
        if not product.get("naming_conflict"):
            continue
        qa_cases.append(
            {
                "kind": "naming_conflict",
                "product_id": product.get("product_id"),
                "category": product.get("category"),
                "vendor": "",
                "titles": list(
                    (product.get("attribute_conflicts") or {}).get(
                        "model_titles", [])
                ),
                "offers": [
                    {
                        "listing_key": o.get("listing_key"),
                        "vendor_sku": o.get("vendor_sku"),
                        "title": o.get("title_raw"),
                        "price": o.get("price_ils"),
                    }
                    for o in product.get("offers", [])
                ],
            }
        )
    # Conditional-price phrase in a title whose offer carries no bundle flag
    # (owner Q1: the vendor flag decides, the phrase only asks for review).
    for product in catalog["products"]:
        keys = set(product.get("unflagged_deals") or [])
        if not keys:
            continue
        qa_cases.append(
            {
                "kind": "unflagged_deal",
                "product_id": product.get("product_id"),
                "category": product.get("category"),
                "vendor": "",
                "offers": [
                    {
                        "listing_key": o.get("listing_key"),
                        "vendor_sku": o.get("vendor_sku"),
                        "title": o.get("title_raw"),
                        "price": o.get("price_ils"),
                    }
                    for o in product.get("offers", [])
                    if o.get("listing_key") in keys
                ],
            }
        )
    # Identity decisions from the identity tier (plan §3.5): a merge held
    # together by the model code alone, an unresolvable split, a vendor's
    # own Box/Tray contradiction. D3 makes them public rather than a manual
    # queue, so they ride the same page and the same offer shape. The public
    # sample per kind is applied below, together with every other kind;
    # dismissed/auto-resolved history is always kept.
    for case in catalog.get("identity_cases") or []:
        kind = str(case.get("kind") or "")
        if not kind:
            continue
        qa_cases.append(
            {
                "kind": kind,
                "product_id": case.get("product_id"),
                "category": case.get("category"),
                "vendor": case.get("vendor") or "",
                "model_code": case.get("model_code"),
                **{
                    key: case[key]
                    for key in ("merged_from", "manufacturer_pn", "resolved",
                                "reason", "moved", "product_ids", "auto_resolved", "resolution",
                                "packaging_basis")
                    if key in case
                },
                "offers": [
                    {
                        "listing_key": offer.get("listing_key"),
                        "vendor_sku": offer.get("vendor_sku"),
                        "title": offer.get("title"),
                        "price": offer.get("price"),
                    }
                    for offer in case.get("offers") or []
                ],
            }
        )

    qa_cases.sort(
        key=lambda c: (str(c.get("category") or ""), str(c.get("product_id") or ""))
    )

    # Spec-QA: cross-tier/equal-tier spec conflicts and cross-field drops from
    # the spec merge (scraper/specs/report.py). Same public page, new kind.
    if spec_report:
        # A full rebuild carries thousands of representation-level merge
        # disagreements. The public page is a triage sample (owner decision
        # 2026-12-03): at most SPEC_CASES_PER_CATEGORY open spec cases per
        # category, enough to show QA is live without turning the page into
        # the work queue. Closed cases are always kept so the dismissal ledger
        # still resolves every active key; the normalizer's full report keeps
        # every conflict, and spec_report.json keeps the totals plus a bounded
        # sample of the list.
        all_spec_cases = spec_qa_cases(spec_report, limit=None, dismissed=qa_dismissed)
        conflict_cases: dict[str, list[dict]] = {}
        for case in all_spec_cases:
            if case.get("kind") == "core_gap":
                continue
            conflict_cases.setdefault(str(case.get("category") or ""), []).append(case)
        for category in sorted(conflict_cases):
            qa_cases.extend(_cap_open_cases(
                _prefer_independent(conflict_cases[category]),
                SPEC_CASES_PER_CATEGORY))
        qa_cases.extend(_cap_open_cases(
            [c for c in all_spec_cases if c.get("kind") == "core_gap"],
            PUBLIC_OPEN_CAP_PER_KIND["core_gap"]))
        qa_cases.sort(
            key=lambda c: (str(c.get("category") or ""), str(c.get("product_id") or ""))
        )
        _write_json_atomic(site_dir / "spec_report.json", _trim_spec_report(spec_report))
    # One sampling pass for every remaining kind (identity decisions and the
    # catalog-built duplicate/naming/deal cases). Spec conflicts were already
    # capped per category above. Closed history stays in the payload for the
    # ledger and the workbench; open cases past the cap do not, because the
    # public page is a triage sample, not the work queue (owner decision
    # 2026-12-03).
    capped_cases: list[dict] = []
    open_by_kind: dict[str, int] = {}
    for case in qa_cases:
        if qa_case_id(case) in qa_dismissed:
            case["dismissed"] = True
        kind = str(case.get("kind") or "")
        closed = (case.get("dismissed") or case.get("fixed")
                  or case.get("auto_resolved"))
        if kind != "spec_conflict" and not closed:
            cap = PUBLIC_OPEN_CAP_PER_KIND.get(kind, 1)
            if open_by_kind.get(kind, 0) >= cap:
                continue
            open_by_kind[kind] = open_by_kind.get(kind, 0) + 1
        capped_cases.append(case)
    qa_cases = capped_cases
    # Per-kind totals for the page's filter buttons: exactly the open cases
    # this run renders. Hidden work is intentionally not advertised here;
    # counting only identity kinds made "duplicate_vendor (1)" sit over 80
    # rendered cases (2026-11-13).
    kind_counts: dict[str, int] = {}
    for case in qa_cases:
        if case.get("dismissed") or case.get("fixed") or case.get("auto_resolved"):
            continue
        kind_counts[case["kind"]] = kind_counts.get(case["kind"], 0) + 1
    _write_json_atomic(
        site_dir / "qa.json",
        {
            "generated_at": catalog["generated_at"],
            "cases": qa_cases,
            # Open cases of each kind among the rendered sample.
            "identity_counts": kind_counts,
        },
    )

    # Categories that existed before this run but no longer do (e.g. a
    # category emptied out) would otherwise leave a stale, orphaned file
    # behind forever since we only ever write, never clean up.
    current_files = {f"{c['id']}.json" for c in categories_meta}
    for existing in site_dir.glob("*.json"):
        if existing.name in ("meta.json", "qa.json", "index.json", "spec_report.json"):
            continue
        if existing.name not in current_files:
            existing.unlink()

    # Local-only regression guard: no built site JSON may reference a
    # remote http(s) image. _resolve_image() already returns None instead
    # of a remote fallback, so any hit here means a new code path is
    # leaking vendor URLs — fail loudly rather than shipping hotlinks.
    remote_hits = _count_remote_images(site_dir)
    total_products = sum(len(v) for v in by_category.values())
    with_local = sum(
        1 for v in by_category.values() for p in v if p.get("image")
    )
    print(
        f"[images] local {with_local}/{total_products} products have a photo; "
        f"{len(_DROPPED_REMOTES)} remotes dropped (no local file yet — "
        f"backfill with: python -m scraper.download_images --from-catalog)"
    )
    if remote_hits:
        raise RuntimeError(
            f"[images] {remote_hits} remote \"image\":\"http\" references in "
            f"{site_dir} — local-only policy violated"
        )

    return meta


def _count_remote_images(site_dir: Path) -> int:
    """Post-write scan: count built files containing a remote image URL."""
    hits = 0
    for path in site_dir.glob("*.json"):
        if path.name == "meta.json":
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        hits += text.count('"image":"http')
        hits += text.count('"thumb":"http')
    history_dir = site_dir / "history"
    if history_dir.is_dir():
        for path in history_dir.glob("*.json"):
            try:
                text = path.read_text(encoding="utf-8")
            except OSError:
                continue
            # History files carry no image fields today; guard anyway so a
            # future field can't reintroduce hotlinks silently.
            hits += text.count('"image":"http')
            hits += text.count('"thumb":"http')
    return hits
