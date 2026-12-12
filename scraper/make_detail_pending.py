"""
Pending-work + ledger bookkeeping for the detail-page scrape.
The detail spiders deliberately don't do this themselves (same logic
4x over otherwise); this is the single place that knows what "already
scraped" means.

Usage:
    python -m scraper.make_detail_pending make [vendor ...] [--limit N]
        Diff listing output (data/raw/<vendor>.jsonl) against the ledger
        (data/detail_scraped/<vendor>.json) and write
        data/detail_pending/<vendor>.json. --limit N caps the list so the
        initial backfill can be chunked (important for TMS on the Nano ΓÇö
        never batch-request the whole catalog in one run, ┬º7).
        A SKU is skipped only when the ledger says done AND its specs are still
        present in the current detail file; a ledger entry whose rows are gone
        goes back on the queue instead of being stranded forever.
    python -m scraper.make_detail_pending mark [vendor ...]
        Append to the ledger every vendor_sku that appears in
        data/raw/detail/<vendor>.jsonl. Run ONLY after the detail spider
        succeeds ΓÇö a crash partway through must not mark products whose
        spec rows were never written.

        NOTE (Sep 2026): the ledger means "specs scraped", NOT "specs +
        image". Image presence deliberately does NOT gate marking: products
        with no vendor photo (Plonter emits a bare directory URL for
        these), 404s and truncated files would otherwise stay pending
        forever and burn a Playwright page load every single day. Photos
        resolve independently ΓÇö download_images.py retries missing files
        on every run (it skips files already on disk), and the normalizer
        falls back to the listing thumbnail when no detail image exists.
        A detail row is marked only when it contains usable specs. Empty
        rows and common challenge/error payloads are rejected; leaving them
        pending allows a later run (or a parser fix) to retry them instead
        of permanently losing specification coverage.

Vendor keys everywhere here: onepc / plonter / ivory / tms (matches the
spider names and the _load_pending() keys in detail_pages.py; run
download_images with the same key so image paths line up).
"""
import json
import re
import sys
from collections import Counter
from pathlib import Path
try:
    from scraper.eilat import ivory_requested_id
    from scraper.text_hygiene import clean_text
except ModuleNotFoundError:
    from eilat import ivory_requested_id
    from text_hygiene import clean_text

# Plonter dropped 2026-09-29 (see decisions.md) — no new plonter detail is
# queued or marked. Explicit `plonter` args still work (no validation against
# this list) for a possible future re-scrape; existing plonter ledgers/files
# on disk are left untouched.
# KSP (home IP) is queued only by name from nano/run_ksp_detail.sh, never by
# the no-argument default the cloud job could reach.
VENDORS = ["onepc", "ivory", "tms", "yahav"]
VENDOR_ALIASES = {
    "onepc": ["onepc", "1pc"],
    "1pc": ["1pc", "onepc"],
}


def _normalize_vendor(v: str) -> str:
    return "onepc" if v in {"1pc", "onepc"} else v


def _candidate_names(v: str) -> list[str]:
    v = _normalize_vendor(v)
    return VENDOR_ALIASES.get(v, [v])


def _latest_listing_path(v: str) -> Path:
    names = _candidate_names(v)
    flat = Path(f"data/raw/{_normalize_vendor(v)}.jsonl")
    if flat.exists():
        return flat

    raw_root = Path("data/raw")
    newest = None
    for child in sorted(raw_root.glob("*"), reverse=True):
        if not child.is_dir():
            continue
        # 'detail' is the detail-spider OUTPUT dir, not a dated snapshot —
        # without this guard it sorts before YYYY-MM-DD names (reverse
        # alphabetical) and its (often empty) files masquerade as listings,
        # silently producing 0 pending for every vendor.
        if child.name == "detail":
            continue
        for name in names:
            candidate = child / f"{name}.jsonl"
            if candidate.exists():
                newest = candidate
                break
        if newest:
            break
    return newest or flat


def _listing(v):
    return _latest_listing_path(v)


def _pending(v):
    v = _normalize_vendor(v)
    return Path(f"data/detail_pending/{v}.json")


def _ledger(v):
    v = _normalize_vendor(v)
    return Path(f"data/detail_scraped/{v}.json")

def _detail(v):
    v = _normalize_vendor(v)
    return Path(f"data/raw/detail/{v}.jsonl")

def _image(v, sku):
    v = _normalize_vendor(v)
    return Path(f"data/images/{v}/{sku}.webp")

def _load_jsonl(path: Path) -> list:
    if not path.exists():
        return []
    out = []
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def _core_gap_priorities() -> dict[tuple[str, str], int]:
    """Return listing URL priorities for products with missing core specs.

    The normalized site payload is the only persisted join between a product
    id in spec_report.json and the vendor listing URL.  Missing or stale
    reports are deliberately treated as advisory: normal pending generation
    still works, it just falls back to listing order.
    """
    report_path = Path("data/site/spec_report.json")
    if not report_path.exists():
        return {}
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
        gaps = report.get("core_gaps") or []
    except (OSError, json.JSONDecodeError, AttributeError):
        return {}
    gap_counts = Counter(
        str(gap.get("product_id") or "")
        for gap in gaps
        if isinstance(gap, dict) and gap.get("product_id")
    )
    if not gap_counts:
        return {}

    priorities: dict[tuple[str, str], int] = {}
    for path in sorted(Path("data/site").glob("*.json")):
        if path.name in {"spec_report.json", "qa.json", "meta.json", "index.json"}:
            continue
        try:
            products = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(products, list):
            continue
        for product in products:
            if not isinstance(product, dict):
                continue
            score = gap_counts.get(str(product.get("id") or ""), 0)
            if not score:
                continue
            for offer in product.get("offers") or []:
                if not isinstance(offer, dict) or not offer.get("url"):
                    continue
                vendor = _normalize_vendor(str(offer.get("vendor") or ""))
                if vendor:
                    priorities[(vendor, str(offer["url"]))] = score
    return priorities


_CHALLENGE_MARKERS = (
    "access denied", "captcha", "challenge", "cloudflare", "forbidden",
    "incapsula", "just a moment", "robot check", "verify you are human",
    "temporarily blocked", "too many requests",
)
_CHALLENGE_RE = re.compile(r"\b(?:" + "|".join(re.escape(marker) for marker in _CHALLENGE_MARKERS) + r")\b", re.I)
_HTTP_ERROR_RE = re.compile(r"(?:http(?:\s+status)?|status(?:\s+code)?|error(?:\s+code)?)\s*[:=-]?\s*(?:403|429)\b", re.I)


def _usable_specs(specs) -> bool:
    """Reject empty, whitespace-only, and common block-page payloads."""
    if not isinstance(specs, dict) or not specs:
        return False
    values = [str(value).strip() for value in specs.values() if value is not None]
    if not any(values):
        return False
    # Product codes/barcodes contain 403/429; radiator dimensions can be 403
    # mm, and ASRock's model family is Challenger. Those are not block pages.
    # Keep explicit error/status wording and standalone error payloads red.
    errors = {"error", "status", "http status", "status code", "error code", "message"}
    return not any(_CHALLENGE_RE.search(str(value).strip())
                   or _HTTP_ERROR_RE.search(str(value).strip())
                   or (str(key).strip().casefold() in errors and str(value).strip() in {"403", "429"})
                   for key, value in specs.items() if value is not None)


def detail_sku(value) -> str:
    return clean_text(str(value or "")).strip()


def _load_ledger(v: str, *, preserve_spelling: bool = False) -> set[str]:
    p = _ledger(v)
    if not p.exists():
        return set()
    values = json.loads(p.read_text(encoding="utf-8"))
    return set(values) if preserve_spelling else {detail_sku(value) for value in values}


def _detail_key(v: str, item: dict) -> str:
    if v == "ivory":
        catalog_id = ivory_requested_id(item)
        if catalog_id:
            return f"ivory:{catalog_id}"
    return detail_sku(item.get("vendor_sku"))


def accepts_detail_specs(item: dict) -> bool:
    return not item.get("price_refresh") and _usable_specs(item.get("specs"))


def _usable_spec_keys(v: str, observations: list[dict] | None = None) -> set[str]:
    """vendor_skus in the CURRENT detail file that still carry usable specs.

    The ledger means "we scraped this SKU's specs once"; the detail file is the
    only place those specs actually live. When a file is rebuilt, truncated, or
    an append never lands, ledger entries survive pointing at rows that no
    longer exist — and, before this check, such products stayed pending-free and
    permanently empty (Sep 2026: 622 ivory SKUs, 134 detail rows on disk).
    Re-fetching them is cheap; losing them silently is not.
    """
    skus: set[str] = set()
    for item in _load_jsonl(_detail(v)) if observations is None else observations:
        key = _detail_key(v, item)
        if key and accepts_detail_specs(item):
            skus.add(key)
    return skus


def _ivory_spec_keys_with_legacy(listings: list[dict], keys: set[str]) -> set[str]:
    """Use barcode-only spec history when it maps to a single current catalog ID."""
    catalog_ids: dict[str, set[str]] = {}
    for item in listings:
        sku = detail_sku(item.get("vendor_sku"))
        if sku and sku in keys:
            catalog_ids.setdefault(sku, set()).add(_detail_key("ivory", item))
    return keys | {next(iter(ids)) for ids in catalog_ids.values() if len(ids) == 1}


def _ksp_alone_priorities() -> dict[tuple[str, str], int]:
    """KSP listings whose product has no other vendor go first (score 100).

    KSP's detail page is fetched for its part number, and the part number
    only matters where KSP sits alone; a shared product already matched.
    """
    path = Path("data/catalog.json")
    if not path.exists():
        return {}
    try:
        products = json.loads(path.read_text(encoding="utf-8")).get("products") or []
    except (OSError, json.JSONDecodeError, AttributeError):
        return {}
    out: dict[tuple[str, str], int] = {}
    for product in products:
        offers = product.get("offers") or []
        if {o.get("vendor_id") for o in offers} != {"ksp"}:
            continue
        for offer in offers:
            if offer.get("url"):
                out[("ksp", str(offer["url"]))] = 100
    return out


def make(vendors: list, limit: int | None) -> None:
    priorities = _core_gap_priorities()
    if "ksp" in vendors:
        for key, score in _ksp_alone_priorities().items():
            priorities[key] = priorities.get(key, 0) + score
    for v in vendors:
        done = _load_ledger(v)
        have_specs = _usable_spec_keys(v)
        listings = _load_jsonl(_listing(v))
        if v == "ivory":
            have_specs = _ivory_spec_keys_with_legacy(listings, have_specs)
        pending, seen = [], set()
        requeued = 0
        for item in listings:
            sku = item.get("vendor_sku")
            url = item.get("url")
            key = _detail_key(v, item)
            if not sku or not url or key in seen:
                continue
            seen.add(key)
            # Ledger-marked AND still on disk with usable specs = done.
            # Anything else is pending, including a ledger entry whose specs
            # are missing from the current detail file (re-queued below).
            marked = detail_sku(sku) in done
            if marked and key in have_specs:
                continue
            if marked:
                requeued += 1
            score = priorities.get((_normalize_vendor(v), str(url)), 0)
            pending.append((score, {"vendor_sku": sku, "url": url}))
        pending.sort(key=lambda entry: -entry[0])
        if limit:
            pending = pending[:limit]
        prioritized = sum(1 for score, _ in pending if score)
        pending_rows = [entry for _, entry in pending]
        _pending(v).parent.mkdir(parents=True, exist_ok=True)
        _pending(v).write_text(
            json.dumps(pending_rows, ensure_ascii=False, indent=1), encoding="utf-8"
        )
        print(
            f"{v}: {len(pending_rows)} pending "
            f"({prioritized} core-coverage priority, {len(done)} in ledger, "
            f"{requeued} re-queued: ledger says done but no usable specs on disk)"
        )


def mark(vendors: list) -> None:
    for v in vendors:
        stored = _load_ledger(v, preserve_spelling=True)
        done = {detail_sku(value) for value in stored}
        added = 0
        rejected = 0
        empty_pages = 0
        unmapped_pages = 0
        for item in _load_jsonl(_detail(v)):
            sku = detail_sku(item.get("vendor_sku"))
            if not sku or item.get("price_refresh"):
                continue
            # A DetailItem can still be emitted for a challenge/error page
            # or a page whose specification selector matched nothing. Such
            # rows must remain pending so they can be retried.
            if not accepts_detail_specs(item):
                rejected += 1
                # Separating "the page had no spec rows" from "the page had
                # rows we could not map" is the difference between a broken
                # selector and an incomplete label vocabulary.
                extra = item.get("extra") if isinstance(item.get("extra"), dict) else {}
                if extra.get("spec_rows"):
                    unmapped_pages += 1
                else:
                    empty_pages += 1
                continue
            if sku in done:
                continue
            done.add(sku)
            stored.add(sku)
            added += 1
        if added:
            _ledger(v).parent.mkdir(parents=True, exist_ok=True)
            _ledger(v).write_text(
                json.dumps(sorted(stored), ensure_ascii=False, indent=1),
                encoding="utf-8",
            )
        dropped = _prune_pending(v, done)
        print(
            f"{v}: +{added} marked done ({len(done)} total in ledger; "
            f"{rejected} rows rejected: {empty_pages} with no spec rows, "
            f"{unmapped_pages} with rows that mapped to nothing; "
            f"{dropped} dropped from pending)"
        )


def _prune_pending(v: str, done: set) -> int:
    """Drop SKUs the ledger now lists from the pending file.

    `make` writes the pending list before the crawl and `mark` runs after it;
    without this the committed pending file still names every SKU the run just
    scraped, and scripts/check_ledgers.py counts each as ledger drift."""
    path = _pending(v)
    if not path.exists():
        return 0
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return 0
    if not isinstance(rows, list):
        return 0
    known_specs = _usable_spec_keys(v)
    if v == "ivory":
        known_specs = _ivory_spec_keys_with_legacy(_load_jsonl(_listing(v)), known_specs)
    keep = [r for r in rows if detail_sku((r or {}).get("vendor_sku")) not in done
            or _detail_key(v, r or {}) not in known_specs]
    if len(keep) != len(rows):
        path.write_text(json.dumps(keep, ensure_ascii=False, indent=1), encoding="utf-8")
    return len(rows) - len(keep)


if __name__ == "__main__":
    args = sys.argv[1:]
    if not args or args[0] not in ("make", "mark"):
        print("Usage: python -m scraper.make_detail_pending <make|mark> [vendor ...] [--limit N]")
        sys.exit(1)
    cmd = args.pop(0)
    limit = None
    if "--limit" in args:
        i = args.index("--limit")
        limit = int(args[i + 1])
        del args[i:i + 2]
    vendors = args or VENDORS
    if cmd == "make":
        make(vendors, limit)
    else:
        mark(vendors)
