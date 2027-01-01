"""Where every reviewed decision was last seen, so vendor churn cannot lose it.

Overrides and dismissals are keyed by product id, and a product id changes (or
disappears) whenever a shop joins, leaves or renames a listing. The catalog
therefore carries a small memory of the listings behind each decision:

    products  decision pid -> category and the listing keys it last covered
    settled   dismissal whose product is live but whose dispute is gone ->
              what was published when it went quiet

When a remembered listing comes back under another id, `reattach` turns the
memory into a pid alias and the decision applies again by itself. A listing
set now spread over several products has no single successor and stays
detached, which `scripts/check_ledgers.py` reports as a failure.

`data/matching/decision_anchors.json` seeds the memory for ids retired before
the catalog carried it. An override's own `listing_keys` do the same for a pin
whose product was already off sale when the pin was added.
"""

from __future__ import annotations

from pathlib import Path

from scraper import qa_reporting

ROOT = Path(__file__).resolve().parents[1]
SEED = ROOT / "data/matching/decision_anchors.json"
OVERRIDES = ROOT / "data/specs/overrides.json"
DISMISSED = ROOT / "data/matching/qa_dismissed.json"
EMPTY: dict = {"products": {}, "settled": {}}


def _parts(key: str) -> tuple[str, str, str]:
    kind, _, rest = key.partition("|")
    pid, _, extra = rest.partition("|")
    return kind, pid, extra


def decision_pids(overrides: dict | None = None, dismissed: dict | None = None) -> set[str]:
    """Product ids that a human decision names."""
    if overrides is None:
        overrides = qa_reporting.read_json(OVERRIDES, {}).get("products") or {}
    if dismissed is None:
        dismissed = qa_reporting.read_json(DISMISSED, {})
    pids = {str(key) for key in overrides if not str(key).startswith(("mpn:", "sku:"))}
    pids |= {_parts(key)[1] for key, active in dismissed.items() if active and not key.startswith("fuzzy|")}
    return pids - {""}


def override_anchors(listing_keys: dict) -> dict[str, dict]:
    """Memory entries from the listings each override says it was written for."""
    anchors = {}
    for pid, keys in listing_keys.items():
        kind, _, rest = pid.partition(":")
        if kind in {"mpn", "sku"} or not keys:
            continue
        category = rest.partition(":")[0] if kind in {"model", "manual"} else kind
        anchors[pid] = {"category": category, "listing_keys": sorted(keys)}
    return anchors


def load(previous: dict | None, seed: dict | None = None, listing_keys: dict | None = None) -> dict:
    """The previous build's memory, over the committed seed, over the overrides' own anchors."""
    if seed is None:
        seed = qa_reporting.read_json(SEED, {})
    if listing_keys is None:
        listing_keys = qa_reporting.read_json(OVERRIDES, {}).get("listing_keys") or {}
    carried = (previous or {}).get("decision_memory") or {}
    memory = {part: {**(seed.get(part) or {}), **(carried.get(part) or {})} for part in EMPTY}
    memory["products"] = {**override_anchors(listing_keys), **memory["products"]}
    return memory


def _holders(products: list[dict]) -> dict[str, dict]:
    return {str(offer["listing_key"]): product for product in products
            for offer in product.get("offers") or [] if offer.get("listing_key")}


def reattach(memory: dict, products: list[dict], aliases: dict) -> dict[str, str]:
    """New aliases for remembered ids whose listings are back in one product."""
    live = {str(product.get("product_id")) for product in products}
    holders = _holders(products)
    found = {}
    for pid, anchor in memory["products"].items():
        if pid in live or aliases.get(pid) in live:
            continue
        targets = {str(holders[key]["product_id"]) for key in anchor["listing_keys"] if key in holders
                   and holders[key].get("category") == anchor["category"]}
        if len(targets) == 1:
            found[pid] = targets.pop()
    return found


def update(memory: dict, catalog: dict, cases: list[dict], *,
           pids: set[str] | None = None, dismissed: frozenset[str] = frozenset()) -> dict:
    """Refresh what is live, keep what is dormant, forget removed decisions."""
    pids = decision_pids() if pids is None else pids
    products = {str(p.get("product_id")): p for p in catalog.get("products") or []}
    aliases = catalog.get("pid_aliases") or {}
    anchors = {}
    for pid in sorted(pids):
        product = products.get(pid) or products.get(str(aliases.get(pid)))
        if product is not None:
            anchors[pid] = {"category": product.get("category"), "listing_keys": sorted(
                offer["listing_key"] for offer in product.get("offers") or [] if offer.get("listing_key"))}
        elif pid in memory["products"]:
            anchors[pid] = memory["products"][pid]
    disputed = {qa_reporting.case_id(case) for case in cases if case.get("dismissed")}
    blocked = {qa_reporting.case_id(case) for case in cases} - disputed
    settled = {}
    for key in sorted(dismissed):
        kind, pid, extra = _parts(key)
        product = products.get(pid) or products.get(str(aliases.get(pid)))
        target = f"{kind}|{product['product_id']}|{extra}" if product else key
        if product is None or target in blocked:
            if key in memory["settled"]:
                settled[key] = memory["settled"][key]
        elif target not in disputed:
            settled[key] = memory["settled"].get(key) or _quiet_state(kind, extra, product)
    return {"products": anchors, "settled": settled}


def _quiet_state(kind: str, field: str, product: dict) -> dict:
    if kind == "spec_conflict":
        return {"published": published_digest(product, field)}
    return {"listing_keys": sorted(offer["listing_key"] for offer in product.get("offers") or []
                                   if offer.get("listing_key"))}


def published_digest(product: dict, field: str) -> str:
    value = (product.get("specs") or {}).get(field)
    return qa_reporting.digest(qa_reporting._canonical(field, value))[:16]


def outdated(memory: dict | None, catalog: dict, dismissed: frozenset[str]) -> frozenset[str]:
    """Quiet dismissals that must not close a dispute that came back different.

    A field decision holds for the answer published when the dispute ended; a
    grouping decision holds for the listings it covered.
    """
    if not memory or not memory.get("settled"):
        return frozenset()
    products = {str(p.get("product_id")): p for p in catalog.get("products") or []}
    aliases = catalog.get("pid_aliases") or {}
    changed = set()
    for key in dismissed & memory["settled"].keys():
        kind, pid, extra = _parts(key)
        product = products.get(pid) or products.get(str(aliases.get(pid)))
        if product is None:
            continue
        state = memory["settled"][key]
        if kind == "spec_conflict":
            same = published_digest(product, extra) == state.get("published")
        else:
            same = {offer.get("listing_key") for offer in product.get("offers") or []} <= set(
                state.get("listing_keys") or [])
        if not same:
            changed.update({key, f"{kind}|{product['product_id']}|{extra}"})
    return frozenset(changed)
