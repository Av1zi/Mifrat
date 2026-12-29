"""Local QA workbench: see every data problem and fix it from one page.

Run from the repository root:
    python -m scraper.qa_tool        # then open http://127.0.0.1:8766

Cases come from the matching normalize run's tmp/qa-replay.json, with
the public sample as a fallback, plus fuzzy pairs from data/review_queue.json.
Fixes are written to the tracked ledgers:

- spec value            -> data/specs/overrides.json (tier -1, always wins)
- different products    -> data/matching/manual_products.json blocked_pairs
- same product (fuzzy)  -> data/matching/review_decisions.json, then promoted
                           into manual_products.json (scraper.promote_decisions)
- spec "looks fine"     -> data/matching/qa_dismissal_evidence.json
- other "looks fine"    -> data/matching/qa_dismissed.json

Nothing changes on the site until the pipeline is rebuilt (button on the
page runs scraper/normalize_and_match.py).

Only the page this process served may change anything (security audit E-2,
2026-11-10): every request must carry a Host of 127.0.0.1/localhost on the
bound port (DNS rebinding), and every POST must be same-origin JSON carrying
the per-run X-QA-Token embedded in the page (CSRF). scripts/check_qa_tool.py
pins this offline.
"""
from __future__ import annotations

import hmac
import json
import os
import secrets
import subprocess
import sys
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import combinations

from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scraper import qa_reporting
from scraper.site_data import _write_json_atomic, follow_aliases

CATALOG = ROOT / "data" / "catalog.json"
QA = ROOT / "data" / "site" / "qa.json"
QUEUE = ROOT / "data" / "review_queue.json"
OVERRIDES = ROOT / "data" / "specs" / "overrides.json"
MANUAL = ROOT / "data" / "matching" / "manual_products.json"
DECISIONS = ROOT / "data" / "matching" / "review_decisions.json"
DISMISSED = ROOT / "data" / "matching" / "qa_dismissed.json"
PORT = 8766
TOKEN = secrets.token_urlsafe(32)

_lock = threading.Lock()
_rebuild = {"running": False, "log": ""}


def _read(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write(path: Path, data: Any) -> None:
    _write_json_atomic(path, data, indent=2)
    if _read_for_write(path, None) != data:
        raise OSError(f"Could not verify the write to {path.name}.")


def _read_for_write(path: Path, default: Any) -> Any:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default
    except (OSError, ValueError) as exc:
        raise ValueError(f"Cannot read {path.name}. Fix it before editing.") from exc
    if default is not None and not isinstance(data, type(default)):
        raise ValueError(f"Unexpected structure in {path.name}.")
    return data


@contextmanager
def _write_lock():
    path = ROOT / "tmp/qa-workbench.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with _lock, path.open("a+b") as handle:
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
        # Closing the descriptor releases the OS lock after either success or failure.


def _edit_token(catalog: dict) -> str:
    entries = [CATALOG, QA, QUEUE, OVERRIDES, MANUAL, DECISIONS, DISMISSED,
               qa_reporting.DECISIONS, qa_reporting.ARTIFACT]
    files = [qa_reporting._file_hash(path) if path.is_file() else None for path in entries]
    return qa_reporting.digest([catalog.get("generated_at"), catalog.get("source_revision"), files])


def _ready(catalog: dict) -> bool:
    return qa_reporting.artifact_matches(qa_reporting.read_json(qa_reporting.ARTIFACT, {}), catalog)


def _offer(o: dict) -> dict:
    return {
        "key": o.get("listing_key"), "vendor": o.get("vendor_id"),
        "title": o.get("title_raw"), "price": o.get("price_ils"),
        "url": o.get("url"), "sku": o.get("vendor_sku"),
        "stock": o.get("in_stock"),
    }


def _catalog_cases(catalog: dict, dismissed_ids: frozenset[str]) -> tuple[list[dict], dict, dict]:
    artifact = qa_reporting.read_json(qa_reporting.ARTIFACT, {})
    if not qa_reporting.artifact_matches(artifact, catalog):
        sample = _read(QA, {})
        if sample.get("generated_at") != catalog.get("generated_at"):
            return [], {}, {}
        return qa_reporting.distinct_cases(sample.get("cases", [])), {}, {}
    cases = artifact["qa"]["cases"]
    for case in cases:
        # Re-evaluate human decisions so the open workbench reflects edits
        # immediately, even before the next normalize.
        case.pop("dismissed", None)
        if qa_reporting.case_id(case) in dismissed_ids:
            case["dismissed"] = True
    cases = qa_reporting.distinct_cases(cases)
    spec = artifact["spec_report"]
    reviews = qa_reporting.reconcile(cases, spec, catalog, qa_reporting.read_decisions())
    return cases, qa_reporting.evidence_by_field(spec), reviews


def build_cases() -> list[dict]:
    catalog = _read(CATALOG, {})
    products = {p["product_id"]: p for p in catalog.get("products", [])}
    listings = {l["listing_key"]: l for l in catalog.get("listings", [])
                if l.get("listing_key")}
    overrides = _read(OVERRIDES, {}).get("products", {})
    manual = _read(MANUAL, {})
    blocked = {frozenset(p) for p in manual.get("blocked_pairs", [])}
    decisions = _read(DECISIONS, {})
    dismissed = _read(DISMISSED, {})
    from scraper.specs.resolvers.reference import override_entry_for
    artifact = qa_reporting.read_json(qa_reporting.ARTIFACT, {})
    fresh = qa_reporting.artifact_matches(artifact, catalog)
    effects = (artifact.get("override_audit") or {}).get("products") or {} if fresh else {}
    edit_token = _edit_token(catalog) if fresh else None
    dismissed_ids = follow_aliases(
        frozenset(key for key, active in dismissed.items() if active),
        catalog.get("pid_aliases"))
    cases: list[dict] = []
    catalog_cases, evidence, reviews = _catalog_cases(catalog, dismissed_ids)
    reopened_fields = {(r["current_product_id"], r["record"]["metric"])
                       for r in reviews.get("scoped", []) if r["status"] == "reopened"}

    identity_reviews = {c["review_id"]: c for c in catalog.get("identity_cases", [])
                        if c.get("review_id")}
    for c in catalog_cases:
        pid = c.get("product_id")
        product = products.get(pid, {})
        kind = c["kind"]
        extra = c.get("field") or c.get("review_id") or c.get("vendor") or ""
        cid = f"{kind}|{pid}|{extra}"
        offers = [_offer(o) for o in product.get("offers", [])]
        case = {
            "id": cid, "kind": kind, "category": c.get("category"),
            "product_id": pid, "name": product.get("canonical_name") or pid,
            "offers": offers, "state": "open", "specs": product.get("specs") or {},
            "read_only": not fresh, "edit_token": edit_token,
        }
        if kind == "spec_conflict":
            field = c["field"]
            case.update(field=field, kept=c.get("kept"), dropped=c.get("dropped"),
                        published=(product.get("specs") or {}).get(field),
                        published_source=(product.get("spec_sources") or {}).get(field),
                        legacy_unverified=cid in reviews.get("legacy_unverified", []),
                        reopened=(pid, field) in reopened_fields)
            case["legacy_dismissal"] = cid in dismissed_ids
            if evidence.get((pid, field)):
                receipt = qa_reporting.review_record(c, catalog, evidence, product)
                # Include the reviewed scope in the action id so a click on
                # stale evidence cannot authorize a newer disagreement.
                case["id"] = qa_reporting.disagreement_id(c) + "|" + qa_reporting.digest(receipt)
                case["receipt"] = receipt
            route = effects.get(pid)
            if route:
                key = route["winner"]["key"]
                entry = overrides.get(key, {})
                case["override_route"] = route["winner"]
                case["shadowed_overrides"] = route["shadowed"]
            else:
                _, entry = override_entry_for(
                    product, overrides=overrides, aliases=catalog.get("pid_aliases") or {})
            from scraper.specs.merge import same_value
            if (c["field"] in entry and c.get("fixed")
                    and (product.get("spec_sources") or {}).get(c["field"]) == "override"
                    and same_value((product.get("specs") or {}).get(c["field"]), c.get("kept"), field=c["field"])):
                case["state"], case["fixed_value"] = "fixed", entry[c["field"]]
        elif kind == "identity_review":
            review = identity_reviews.get(c.get("review_id")) or {}
            case["offers"] = [_offer(listings.get(o["listing_key"], {}))
                              for o in review.get("offers", [])]
            case["identity_evidence"] = {
                "reason": review.get("reason"),
                "relation": review.get("relation"),
                "products": review.get("product_ids") or [],
                "listings": [{k: o.get(k) for k in
                              ("listing_key", "listed_mpn", "printed_model_code", "axes", "curated_product")}
                             for o in review.get("offers", [])],
                "blocked_pairs": review.get("blocked_pairs") or [],
            }
        elif kind == "core_gap":
            fields = c.get("fields") or []
            case["fields"] = fields
            if fields and all(f in (overrides.get(pid) or {}) for f in fields):
                case["state"] = "fixed"
        elif kind in ("naming_conflict", "duplicate_vendor"):
            case["vendor"] = c.get("vendor")
            keys = [o["key"] for o in offers if o["key"]]
            if kind == "duplicate_vendor":
                keys = [o["key"] for o in offers
                        if o["key"] and o["vendor"] == c.get("vendor")]
            pairs = [frozenset(p) for p in combinations(keys, 2)]
            if pairs and all(p in blocked for p in pairs):
                case["state"] = "fixed"
        if kind in qa_reporting.IDENTITY_REVIEW_KINDS:
            receipt = qa_reporting.identity_review_record(c, catalog, listings)
            if receipt is not None:
                case["id"] = cid + "|" + receipt["fingerprint"]
                case["identity_receipt"] = receipt
                case["legacy_dismissal"] = cid in dismissed_ids
                case["offers"] = [_offer(listings[key]) for key in receipt["listing_keys"]]
        if cid in dismissed_ids or c.get("dismissed"):
            case["state"] = "dismissed"
        elif case["state"] == "open" and c.get("auto_resolved"):
            case["state"] = "auto_resolved"
            case["resolution"] = c.get("resolution")
        elif case["state"] == "open" and c.get("audit_only"):
            case["state"] = "audit_only"
            case["audit_only"] = c["audit_only"]
        cases.append(case)

    queue = _read(QUEUE, [])
    # Decisions are matched by listing pair, not queue index: the queue is
    # regenerated on every rebuild and its indexes shift.
    by_pair = {frozenset((d.get("listing_a"), d.get("listing_b"))): d.get("decision")
               for d in decisions.values()}
    curated = {key: group.get("product_id") for group in manual.get("products", [])
               for key in group.get("listing_keys", [])}
    for i, item in enumerate(queue):
        key_a, key_b = item.get("listing_a"), item.get("listing_b")
        if not key_a or not key_b or key_a == key_b:
            continue
        a = listings.get(key_a, {})
        b = listings.get(key_b, {})
        pair = frozenset((key_a, key_b))
        decision = ("not_match" if pair in blocked else "match"
                    if curated.get(key_a) and curated[key_a] == curated.get(key_b) else by_pair.get(pair))
        cid = "fuzzy|" + qa_reporting.digest(sorted((key_a, key_b))) + "|"
        state = {"match": "fixed", "not_match": "fixed"}.get(str(decision or ""), "open")
        if dismissed.get(cid) or dismissed.get(f"fuzzy|{i}|"):
            state = "dismissed"
        cases.append({
            "id": cid, "kind": "fuzzy", "category": item.get("category"),
            "name": f"score {item.get('score')}", "state": state,
            "decision": decision, "read_only": not fresh, "edit_token": edit_token,
            "offers": [_offer(a) | {"key": key_a,
                                    "title": a.get("title_raw") or item.get("title_a")},
                       _offer(b) | {"key": key_b,
                                    "title": b.get("title_raw") or item.get("title_b")}],
        })
    return cases


def _coerce_value(category: str, field: str, raw: Any) -> Any:
    """Validate through the same coercion the spec merge uses."""
    from scraper.specs import schema
    from scraper.specs.values import InvalidValue, coerce
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            pass
    spec = schema.field_for_key(category, field) or schema.field_map(category).get(field)
    if spec is None:
        raise ValueError(f"unknown field '{field}' for {category}")
    try:
        coerce(spec, raw, category)
    except InvalidValue as exc:
        raise ValueError(f"invalid value for {field}: {exc}") from exc
    return raw


def _dismiss(cid: str, dismiss: bool, citation: dict | None = None) -> None:
    current = next((case for case in build_cases() if case["id"] == cid), None)
    if current is None:
        raise ValueError("The disagreement changed. Reload the workbench.")
    receipt = current.get("receipt") or current.get("identity_receipt")
    aliases = _read_for_write(CATALOG, {}).get("pid_aliases") or {}
    if not dismiss and current.get("legacy_dismissal"):
        legacy = _read_for_write(DISMISSED, {})
        field_key = receipt["case_id"] if receipt else "|".join(cid.split("|")[:3])
        for key in list(legacy):
            if field_key in follow_aliases(frozenset({key}), aliases):
                legacy.pop(key)
        _write(DISMISSED, legacy)
        return

    if receipt is None:
        raise ValueError("This case needs a current evidence-scoped review.")
    records = qa_reporting.read_decisions()
    identity = receipt.get("scope") == "identity"

    def same_scope(old):
        if identity:
            return old.get("scope") == "identity" and old.get("fingerprint") == receipt["fingerprint"]
        return (old.get("scope") not in {"identity", "answer"}
                and receipt["case_id"] in follow_aliases(frozenset({old["case_id"]}), aliases)
                and qa_reporting.still_settled(receipt, old))

    if dismiss:
        source = citation.get("source", "").strip() if isinstance(citation, dict) else ""
        reason = citation.get("reason", "").strip() if isinstance(citation, dict) else ""
        if not reason or not _citation_matches(source, []) or any(
                source == offer.get("url") for offer in current.get("offers", [])):
            raise ValueError("Cite an independent source URL and state what its evidence confirms.")
        if not identity and current.get("published_source") == "override":
            raise ValueError("Review the natural answer in a replay with the existing override withheld.")
        if not any(same_scope(old) for old in records):
            records.append({**receipt, "citation": {"source": source, "reason": reason}})
    else:
        records = [old for old in records if not same_scope(old)]
    _write(qa_reporting.DECISIONS, {"version": qa_reporting.VERSION, "decisions": records})


def _override_change(body: dict, catalog: dict, *, remove: bool) -> tuple[dict, str, object]:
    from scraper.specs.merge import same_value
    from scraper.specs.resolvers.reference import override_entry_for

    pid, field = body["product_id"], body["field"]
    product = next((p for p in catalog["products"] if p["product_id"] == pid), None)
    if product is None:
        raise ValueError("The product changed. Reload the workbench.")
    data = _read_for_write(OVERRIDES, {})
    entries = data.setdefault("products", {})
    if not isinstance(entries, dict) or any(not isinstance(entry, dict) for entry in entries.values()):
        raise ValueError("Malformed override entries. Fix the ledger before editing.")
    anchors = sorted({row["listing_key"] for row in catalog.get("listings", [])
                      if row.get("product_id") == pid and row.get("listing_key")})
    artifact = qa_reporting.read_json(qa_reporting.ARTIFACT, {})
    effects = (artifact.get("override_audit") or {}).get("products") or {}
    route = effects.get(pid, {}).get("winner")
    key = route["key"] if route else pid
    if route is None:
        apparent, _ = override_entry_for(product, overrides=entries, aliases=catalog.get("pid_aliases"))
        if apparent is not None:
            raise ValueError("Rebuild to verify the effective override before editing it.")
    if remove:
        if field not in entries.get(key, {}):
            raise ValueError("The override field changed. Reload the workbench.")
        entries[key].pop(field)
        data.get("field_evidence", {}).get(key, {}).pop(field, None)
        if not entries[key]:
            del entries[key]
            data.get("listing_keys", {}).pop(key, None)
            data.get("field_evidence", {}).pop(key, None)
        return data, key, None

    if key != pid:
        fields = ", ".join(sorted(entries[key]))
        raise ValueError(f"An exact-id edit would shadow {key} and its fields ({fields}). Review that entry first.")
    value = _coerce_value(product["category"], field, body.get("value"))
    if same_value(value, (product.get("specs") or {}).get(field), field=field):
        raise ValueError("The published answer already has this value. Confirm the disagreement with its evidence.")
    evidence = body.get("evidence")
    required = ("source", "variant", "label", "unit", "conditions", "reason")
    if not anchors or not isinstance(evidence, dict) or any(
            not isinstance(evidence.get(name), str) or not evidence[name].strip() for name in required):
        raise ValueError("Each correction needs listing anchors, exact variant, source, label, unit, conditions and reason.")
    source = evidence["source"].strip()
    if not _citation_matches(source, anchors):
        raise ValueError("Use a source URL or listing:<listing key> for an observation on this product.")
    entries.setdefault(key, {})[field] = value
    data.setdefault("listing_keys", {})[key] = anchors
    data.setdefault("field_evidence", {}).setdefault(key, {})[field] = {
        name: evidence[name].strip() for name in required}
    return data, key, value


def _citation_matches(source: str, anchors: list[str]) -> bool:
    from urllib.parse import urlsplit

    parsed = urlsplit(source)
    return ((parsed.scheme in {"http", "https"} and bool(parsed.hostname))
            or (source.startswith("listing:") and source.removeprefix("listing:") in anchors))


def _preview_signature(data: dict, body: dict, inputs: dict) -> str:
    scope = [body.get(key) for key in ("edit_token", "id", "product_id", "field", "value", "evidence")]
    return hmac.digest(TOKEN.encode(), qa_reporting.encode([scope, data, inputs]).encode(), "sha256").hex()


def _preview_override(body: dict, catalog: dict, *, remove: bool) -> dict:
    data, _, value = _override_change(body, catalog, remove=remove)
    inputs = qa_reporting.input_hashes()
    proc = subprocess.run([sys.executable, "-m", "scraper.qa_override_preview"], cwd=ROOT,
                          input=json.dumps({"overrides": data["products"]}), text=True,
                          encoding="utf-8", capture_output=True, timeout=900)
    if proc.returncode:
        lines = (proc.stderr or "").splitlines()
        raise ValueError(lines[-1] if lines else "Catalog preview failed.")
    diff = json.loads(proc.stdout)
    if inputs != qa_reporting.input_hashes() or body["edit_token"] != _edit_token(catalog):
        raise ValueError("The evidence changed during preview. Reload and preview again.")
    pid, field = body["product_id"], body["field"]
    change = diff["products"].get(pid, {}).get("values", {}).get(field)
    if not remove and (not change or change["after"] != value or change["source"] != "override"):
        raise ValueError("The catalog preview did not ship the proposed correction.")
    if not remove and (diff["products"].keys() - {pid} or
                       diff["products"].get(pid, {}).get("values", {}).keys() - {field}):
        raise ValueError("This correction changes additional answers. Review the dependent fields in a full replay.")
    return {"ok": True, "preview": diff, "signature": _preview_signature(data, body, inputs)}


def _manual_owners(manual: dict, keys: list[str]) -> dict[str, list[str]]:
    owners: dict[str, list[str]] = {key: [] for key in keys}
    for product in manual.get("products", []):
        for key in product.get("listing_keys", []):
            if key in owners:
                owners[key].append(product["product_id"])
    overlap = next((key for key, groups in owners.items() if len(groups) > 1), None)
    if overlap:
        raise ValueError(f"{overlap} appears in more than one manual product. Review its membership first.")
    return owners


def act(body: dict) -> dict:
    kind = body.get("action")
    cid = body.get("id", "")
    with _write_lock():
        if _rebuild["running"]:
            raise ValueError("Wait for the current rebuild before editing decisions.")
        catalog = _read_for_write(CATALOG, {})
        if not _ready(catalog):
            raise ValueError("Public sample is read-only. Rebuild the catalog for the uncapped evidence replay.")
        if not hmac.compare_digest(str(body.get("edit_token") or ""), _edit_token(catalog)):
            raise ValueError("The build, evidence or ledger changed. Reload the workbench.")
        if kind in ("preview_set", "preview_clear", "set", "clear"):
            current = next((c for c in build_cases() if c["id"] == cid), None)
            if (current is None or current.get("product_id") != body.get("product_id")
                    or body.get("field") not in [current.get("field"), *(current.get("fields") or [])]):
                raise ValueError("The product field or its evidence changed. Reload the workbench.")
            remove = kind.endswith("clear")
            if kind.startswith("preview_"):
                return _preview_override(body, catalog, remove=remove)
            data, _, _ = _override_change(body, catalog, remove=remove)
            signature = _preview_signature(data, body, qa_reporting.input_hashes())
            if not hmac.compare_digest(signature, str(body.get("signature") or "")):
                raise ValueError("Review a fresh preview before writing this override.")
            if remove:
                prior = _read_for_write(OVERRIDES, {})
                backup = qa_reporting.digest(prior)
                _write(ROOT / "tmp" / "qa-override-archive" / f"{backup}.json", prior)
            _write(OVERRIDES, data)
        elif kind == "split":
            current = next((c for c in build_cases() if c["id"] == cid), None)
            if current is None or current["kind"] in {"fuzzy", "spec_conflict", "core_gap"}:
                raise ValueError("The identity case changed. Reload the workbench.")
            involved = {o["key"] for o in current["offers"] if o["key"]
                        and (current["kind"] != "duplicate_vendor" or o["vendor"] == current["vendor"])}
            keys = sorted(set(body.get("keys") or []))
            if len(keys) != 2 or not involved.issuperset(keys):
                raise ValueError("Choose one reviewed pair of listings from the current case.")
            manual = _read_for_write(MANUAL, {"products": [], "blocked_pairs": []})
            owners = _manual_owners(manual, keys)
            have = {frozenset(p) for p in manual.setdefault("blocked_pairs", [])}
            for a, b in combinations(keys, 2):
                if owners[a] and owners[a] == owners[b]:
                    raise ValueError("This pair belongs to a manual product. Review and repartition that product.")
                if frozenset((a, b)) not in have:
                    manual["blocked_pairs"].append(sorted((a, b)))
            _write(MANUAL, manual)
        elif kind == "repartition":
            # Explicit correction of a curated merge. Unlike a blocked pair,
            # this must update the manual members (manual grouping wins over
            # old vetoes). Refuse any missing/duplicate member; never discard
            # another curated product or silently move one of its listings.
            import copy
            from scraper.promote_decisions import _manual_product_id

            manual = _read_for_write(MANUAL, {"products": [], "blocked_pairs": []})
            product = next((p for p in manual.get("products", [])
                            if p.get("product_id") == body["product_id"]), None)
            if product is None:
                raise ValueError("manual product not found")
            groups = body.get("groups") or []
            if len(groups) < 2 or any(not isinstance(g, list) or not g for g in groups):
                raise ValueError("repartition needs at least two nonempty groups")
            keys = [key for group in groups for key in group]
            if (len(keys) != len(set(keys))
                    or set(keys) != set(product.get("listing_keys") or [])):
                raise ValueError("groups must preserve every manual listing exactly once")
            _manual_owners(manual, keys)
            new_products = []
            have_ids = {p.get("product_id") for p in manual.get("products", [])}
            for group in groups[1:]:
                new = copy.deepcopy(product)
                new["product_id"] = _manual_product_id(str(product.get("category") or ""), group)
                if new["product_id"] in have_ids:
                    raise ValueError("repartition product id already exists")
                have_ids.add(new["product_id"])
                new["listing_keys"] = group
                new_products.append(new)
            have = {frozenset(pair) for pair in manual.setdefault("blocked_pairs", [])}
            for i, group in enumerate(groups):
                for other in groups[i + 1:]:
                    for a in group:
                        for b in other:
                            if frozenset((a, b)) not in have:
                                manual["blocked_pairs"].append(sorted((a, b)))
                                have.add(frozenset((a, b)))
            product["listing_keys"] = groups[0]
            manual["products"].extend(new_products)
            _write(MANUAL, manual)
        elif kind in ("match", "not_match"):
            queue = _read_for_write(QUEUE, [])
            pair = body.get("keys")
            if not isinstance(pair, list) or len(pair) != 2 or len(set(pair)) != 2:
                raise ValueError("Supply both listing keys for the fuzzy decision.")
            a, b = sorted(pair)
            if not any({a, b} == {row.get("listing_a"), row.get("listing_b")} for row in queue):
                raise ValueError("The listing pair changed. Reload the workbench.")
            from scraper.promote_decisions import apply_decisions

            manual = _read_for_write(MANUAL, {"products": [], "blocked_pairs": []})
            owners = _manual_owners(manual, [a, b])
            veto = any(set(p) == {a, b} for p in manual.get("blocked_pairs", []))
            if (kind == "match" and (veto or any(owners.values()))) or (
                    kind == "not_match" and owners[a] and owners[a] == owners[b]):
                raise ValueError("This pair conflicts with a curated group or blocked pair. Review membership first.")
            listings = {row["listing_key"]: row for row in catalog.get("listings", []) if row.get("listing_key")}
            if a not in listings or b not in listings:
                raise ValueError("One of the listings is missing from the catalog. Rebuild before reviewing the pair.")
            decision = {"0": {"decision": kind, "listing_a": a, "listing_b": b}}
            apply_decisions(manual, decision, listings)
            _write(MANUAL, manual)
        elif kind in ("dismiss", "undismiss"):
            _dismiss(cid, kind == "dismiss", body.get("citation"))
        else:
            raise ValueError("unknown action")
    return {"ok": True}


def start_rebuild() -> None:
    if _rebuild["running"]:
        return

    def run() -> None:
        try:
            with _write_lock():
                proc = subprocess.run(
                    [sys.executable, "scraper/normalize_and_match.py"], cwd=ROOT,
                    capture_output=True, text=True, encoding="utf-8", errors="replace")
                tail = (proc.stdout + proc.stderr).strip().splitlines()[-6:]
                log = ("done" if proc.returncode == 0 else "FAILED") + "\n" + "\n".join(tail)
        except OSError as exc:
            log = f"FAILED: {exc}"
        _rebuild.update(running=False, log=log)

    _rebuild.update(running=True, log="running normalize_and_match…")
    threading.Thread(target=run, daemon=True).start()


PAGE = r"""<!doctype html><meta charset="utf-8"><title>Mifrat QA</title>
<style nonce="__NONCE__">
body{font:14px system-ui;margin:0;background:#15161a;color:#e6e6e6}
header{position:sticky;top:0;background:#1d1f25;padding:8px 14px;border-bottom:1px solid #333;z-index:5;display:flex;gap:10px;flex-wrap:wrap;align-items:center}
select,input,button{background:#262932;color:#e6e6e6;border:1px solid #444;border-radius:4px;padding:4px 8px;font:inherit}
button{cursor:pointer}button:hover{background:#343845}
button.go{background:#1f5f3a;border-color:#2f8f58}button.no{background:#6a2b2b;border-color:#944}
main{padding:10px 14px;max-width:1250px}
.card{border:1px solid #333;border-radius:6px;margin:8px 0;padding:8px 10px;background:#1b1d23}
.card.fixed,.card.auto_resolved{opacity:.45}.card.dismissed{opacity:.3}
.top{display:flex;gap:8px;align-items:baseline;flex-wrap:wrap}
.tag{font-size:11px;padding:1px 6px;border-radius:9px;background:#333}
.k-spec_conflict{background:#4a3b12}.k-core_gap{background:#4a1f3a}.k-naming_conflict{background:#123a4a}
.k-duplicate_vendor{background:#2f2f4a}.k-fuzzy{background:#1f4a2b}
.off{display:grid;grid-template-columns:70px 1fr 80px;gap:6px;padding:2px 0;font-size:13px}
.off a{color:#8cf;text-decoration:none}.dim{color:#999}
.acts{margin-top:6px;display:flex;gap:6px;flex-wrap:wrap;align-items:center}
.val{font-family:ui-monospace,monospace;background:#101216;padding:1px 5px;border-radius:3px}
#msg{color:#fb7;margin-left:8px}
</style>
<header>
<select id="kind"><option value="">all kinds</option></select>
<select id="cat"><option value="">all categories</option></select>
<select id="field"><option value="">all fields</option></select>
<select id="state"><option value="open">open</option><option value="fixed">human-fixed</option><option value="auto_resolved">auto-resolved</option><option value="dismissed">human-dismissed</option><option value="audit_only">audit only</option><option value="">all</option></select>
<input id="q" placeholder="search name / title / id" size="28">
<span id="count"></span>
<button id="prev" type="button">Previous</button><button id="next" type="button">Next</button>
<button id="rebuild" title="runs normalize_and_match.py (~3 min)">Rebuild data</button><span id="rb" class="dim"></span>
<span id="msg"></span>
</header>
<p id="mode" role="status"></p>
<main id="list"></main>
<script nonce="__NONCE__">
let cases=[],page=0;const $=id=>document.getElementById(id);
const TOKEN='__QA_TOKEN__',HDRS={'content-type':'application/json','x-qa-token':TOKEN};
const esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const show=v=>typeof v==='string'?v:JSON.stringify(v);
const link=(u,t)=>/^https?:\/\//i.test(u||'')?`<a href="${esc(u)}" target="_blank" rel="noopener noreferrer">${t}</a>`:`<span>${t}</span>`;
async function post(body){const r=await fetch('/api/act',{method:'POST',headers:HDRS,body:JSON.stringify(body)});
 const j=await r.json().catch(()=>({error:'bad response'}));
 if(!r.ok){$('msg').textContent=j.error||'error';return false}$('msg').textContent='';return j}
async function load(){cases=await (await fetch('/api/cases')).json();$('mode').textContent=cases.some(c=>c.read_only)?'Public sample · read-only until a matching rebuild':'';fill();render()}
function fill(){for(const [id,key] of [['kind','kind'],['cat','category'],['field','field']]){
 const sel=$(id),cur=sel.value,vals=[...new Set(cases.map(c=>c[key]).filter(Boolean))].sort();
 sel.innerHTML='<option value="">all '+id+'</option>'+vals.map(v=>`<option ${v===cur?'selected':''}>${esc(v)}</option>`).join('')}}
function offers(c){return c.offers.map(o=>`<div class="off"><span class="dim">${esc(o.vendor||'')}</span>
 ${link(o.url,esc(o.title||o.key))}<span>${esc(o.price)}₪</span></div>`).join('')}
function acts(c){
 const d=(l,a,cls='')=>`<button class="${cls}" data-a="${a}" data-id="${esc(c.id)}">${l}</button>`;
 let h='';
 if(c.kind==='spec_conflict'){
  h+=`kept <span class="val">${esc(show(c.kept))}</span> · dropped <span class="val">${esc(show(c.dropped))}</span><br>`;
  h+=`published <span class="val">${esc(show(c.published))}</span> · ${esc(c.published_source||'unknown')}<br>`;
  if(c.legacy_unverified)h+='<span class="dim">Legacy dismissal needs evidence review</span><br>';
  if(c.reopened)h+='<span class="dim">Reviewed evidence changed</span><br>';
  if(c.receipt)h+=`<details><summary>Evidence for this field</summary>
    <ul>${c.receipt.reviewed_scope.map(v=>`<li>${esc(show(v.value??v.consistency))}
      · ${esc(v.source??'consistency check')}${v.listing_key?' · '+esc(v.listing_key):''}
      ${v.evidence?`<code>${esc(show(v.evidence))}</code>`:''}</li>`).join('')}</ul>
    <span class="dim">Product listings · ${esc(c.receipt.listing_keys.join(', '))}</span>
  </details>`;
  if(c.state==='audit_only'){
   const why={matching_projection:'Copy from matching',inferred_model:'Model inferred from title',
    ranked_source:'Spec source precedence',compatible_filter:'Filter describes one port already listed',
    compatible_audio_scope:'Channel modes and physical jacks are separate audio facets',
    compatible_fan_detail:'Mount details only, no inference of included fans',
    compatible_storage:'Compatible storage measurements',compatible_bios:'Same firmware, different detail',
    compatible_graphics:'Same graphics family, different detail',compatible_lighting:'RGB in title only states presence',
    calculated_volume:'Volume calculated from outer dimensions',part_number_label:'Part number printed in model field',
    part_number_spelling:'Same identifier with different separators',model_repeats_kit_specs:'Model text repeats verified kit specs',
    exact_primary_source:'Direct maker specification for the exact printed part number',
    compatible_video_scope:'Graphics device or connector presence, rather than a different port count',
    compatible_ethernet:'Compatible network presence, speed or controller information',
    compatible_usb:'USB port summaries that state part of the same ports',
    compatible_model:'Drive model names that abbreviate the same printed name',
    compatible_sockets:'Socket support lists that state part of the same support',
    compatible_expansion:'Expansion slot lists that state part of the same slots',
    compatible_color:'A title-derived single colour inside the fuller finish',
    compatible_generation:'Ordinal generation spellings of the same generation',
    compatible_dimensions:'Dimension triples equal within rounding',
    listing_identifiers:'Retailer and maker codes for the same grouped CPU',
    compatible_nand:'NAND architecture described with or without its cell type',
    compatible_manufacturer:'Same maker under an alias or fuller brand name',
    compatible_cpu_support:'One supported CPU family inside the fuller support list',
    compatible_capacity:'Decimal and binary spellings of the same marketed capacity',
    model_repeats_specs:'Model text repeats verified wattage or colour',
    wrong_brand_filter:'Builder filter names the other CPU vendor’s graphics',
    compatible_case_roles:'Enclosure size versus supported motherboard format',
    compatible_side_panel:'Windowed panel described by its tempered-glass material',
    compatible_series:'Same series with or without its manufacturer prefix',
    estimated_filter:'Rounded builder filter beside the same listing’s exact detail'};
   return h+`<p class="dim">Audit only · ${esc(why[c.audit_only]||'Spec comparison')}</p>`;
  }
  h+=`<div class="acts"><button class="go" data-a="set" data-id="${esc(c.id)}" data-v="kept">Use kept</button>
   <button class="go" data-a="set" data-id="${esc(c.id)}" data-v="dropped">Use dropped</button>
   <input data-in="${esc(c.id)}" placeholder="other value (JSON ok)"><button data-a="setin" data-id="${esc(c.id)}">Set</button>`;
 }else if(c.kind==='core_gap'){
  h+=`missing: <b>${esc(c.fields.join(', '))}</b><div class="acts">`;
  for(const f of c.fields)h+=`<input data-in="${esc(c.id)}|${esc(f)}" placeholder="${esc(f)} value (JSON ok)">`;
  h+=`<button class="go" data-a="setgap" data-id="${esc(c.id)}">Set</button>`;
 }else if(c.kind==='identity_review'){
  h+=`<p>${esc(c.identity_evidence?.reason)}</p>
    <details><summary>Listings and prior decisions</summary>
    <code>${esc(show(c.identity_evidence))}</code></details><div class="acts">`;
 }else if(c.kind==='fuzzy'){
  h+=`<div class="acts">${d('Same product','match','go')}${d('Different','not_match','no')}`;
 }else{
  h+=`<div class="acts">${d('Block a listing pair','split','no')}`;
 }
  if(c.state==='fixed'&&c.kind==='spec_conflict')h+=` ${d('Undo override','clear')} <span class="dim">now ${esc(show(c.fixed_value))}</span>`;
  if(c.state==='auto_resolved')h+=` <span class="dim">${esc(c.resolution?.reason||'')} · ${esc(c.resolution?.rule||'')} · proof ${esc(c.resolution?.evidence_ref||'')}</span>`;
 if(c.kind==='spec_conflict'&&!c.receipt&&!c.legacy_dismissal){
  h+='<span class="dim">Rebuild data to review this disagreement.</span>';
 }else{
  h+=c.state==='dismissed'?d(c.legacy_dismissal?'Reopen legacy field dismissal':'Reopen','undismiss')
   :c.identity_receipt||c.receipt?d('Confirm with evidence','dismiss'):'';
 }

 return c.read_only?h.replace(/<button\b[^>]*>[\s\S]*?<\/button>|<input\b[^>]*>/g,'')+'</div>':h+'</div>'}
function render(){const k=$('kind').value,cat=$('cat').value,f=$('field').value,st=$('state').value,q=$('q').value.toLowerCase();
 const rows=cases.filter(c=>(!k||c.kind===k)&&(!cat||c.category===cat)&&(!f||c.field===f||(c.fields||[]).includes(f))&&(!st||c.state===st)
  &&(!q||(c.name+c.product_id+c.offers.map(o=>o.title).join(' ')).toLowerCase().includes(q)));
 const size=150,last=Math.max(0,Math.ceil(rows.length/size)-1);
 page=Math.min(page,last);
 $('prev').disabled=page===0;$('next').disabled=page===last;
 $('count').textContent=rows.length+' / '+cases.length+(last?' · page '+(page+1)+' / '+(last+1):'');
 $('list').innerHTML=rows.slice(page*size,(page+1)*size).map(c=>`<div class="card ${esc(c.state)}">
  <div class="top"><span class="tag k-${esc(c.kind)}">${esc(c.kind)}${c.field?': '+esc(c.field):''}</span><b>${esc(c.name)}</b>
  <span class="dim">${esc(c.category||'')} ${c.kind==='fuzzy'?'':esc(c.product_id||'')}</span></div>${offers(c)}${acts(c)}</div>`).join('')}
document.addEventListener('click',async e=>{const b=e.target.closest('button[data-a]');if(!b)return;
 const c=cases.find(x=>x.id===b.dataset.id);const a=b.dataset.a;let body={action:a,id:c.id,category:c.category,product_id:c.product_id,edit_token:c.edit_token};
 const inp=n=>document.querySelector(`[data-in="${CSS.escape(n)}"]`);
 if(a==='set'){body.field=c.field;body.value=b.dataset.v==='kept'?c.kept:c.dropped}
 else if(a==='setin'){const v=inp(c.id).value;if(!v)return;body.action='set';body.field=c.field;body.value=v}
 else if(a==='setgap'){for(const f of c.fields){const v=inp(c.id+'|'+f).value;if(v){body.action='set';body.field=f;body.value=v;break}}if(!body.field)return}
 else if(a==='clear'){body.field=c.field}
 else if(a==='match'||a==='not_match'){body.keys=c.offers.map(o=>o.key)}
 else if(a==='split'){
  const keys=c.offers.filter(o=>c.kind!=='duplicate_vendor'||o.vendor===c.vendor).map(o=>o.key);
  body.keys=keys.length===2?keys:prompt('Enter the two listing keys to block, separated by a space.\n'+keys.join('\n'))?.trim().split(/\s+/);
  if(body.keys?.length!==2)return;
 }
 if(body.action==='dismiss'){
  const source=prompt('Independent source URL');if(!source)return;
  const reason=prompt('What does this source confirm about this exact variant?');if(!reason)return;
  body.citation={source,reason};
 }
 if(body.action==='set'){
  body.evidence={};
  for(const [key,label] of Object.entries({source:'Source URL or listing:<listing key>',variant:'Exact variant or part number',label:'Source label',unit:'Unit (use unitless for a label)',conditions:'Measurement conditions or configuration',reason:'Reason for the correction'})){
   const value=prompt(label);if(!value)return;body.evidence[key]=value;
  }
 }
 if(body.action==='set'||body.action==='clear'){
  $('msg').textContent='Building catalog preview…';
  const preview=await post({...body,action:'preview_'+body.action});if(!preview)return;
  if(!confirm('Review the catalog changes before writing.\n'+JSON.stringify(preview.preview,null,2)))return;
  body.signature=preview.signature;
 }
 if(await post(body))await load()});
const resetPage=()=>{page=0;render()};
for(const id of['kind','cat','field','state'])$(id).onchange=resetPage;$('q').oninput=resetPage;
$('prev').onclick=()=>{page--;render()};$('next').onclick=()=>{page++;render()};
$('rebuild').onclick=async()=>{await fetch('/api/rebuild',{method:'POST',headers:HDRS,body:'{}'});poll()};
async function poll(){const s=await (await fetch('/api/status')).json();$('rb').textContent=s.running?'rebuilding…':s.log.split('\n')[0];
 if(s.running)setTimeout(poll,3000);else if(s.log.startsWith('done'))load()}
load();poll();
</script>"""


def _csp(nonce: str) -> str:
    # The page shows no images and loads nothing remote.
    return (f"default-src 'none'; script-src 'nonce-{nonce}'; "
            f"style-src 'nonce-{nonce}'; connect-src 'self'; base-uri 'none'; "
            "form-action 'none'; frame-ancestors 'none'")


class Handler(BaseHTTPRequestHandler):
    def _send(self, code: int, body: bytes, ctype: str = "application/json",
              csp: str = "default-src 'none'; frame-ancestors 'none'") -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Security-Policy", csp)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _deny(self, code: int, why: str) -> None:
        self._send(code, json.dumps({"error": why}).encode("utf-8"))

    def _origins(self) -> tuple[str, ...]:
        port = self.server.server_address[1]  # type: ignore[index]
        return (f"127.0.0.1:{port}", f"localhost:{port}")

    def _host_ok(self) -> bool:
        return (self.headers.get("Host") or "").strip().lower() in self._origins()

    def _post_refusal(self) -> tuple[int, str] | None:
        """Why this POST is refused (code, reason), or None when it may act."""
        site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if site and site != "same-origin":
            return 403, "cross-site request refused"
        origin = self.headers.get("Origin")
        if origin is not None and origin.strip().lower() not in {
                f"http://{o}" for o in self._origins()}:
            return 403, "foreign origin refused"
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            return 415, "content-type must be application/json"
        token = (self.headers.get("X-QA-Token") or "").encode("utf-8", "replace")
        if not hmac.compare_digest(token, TOKEN.encode("ascii")):
            return 403, "missing or wrong X-QA-Token (reload the page)"
        return None

    def do_GET(self) -> None:
        if not self._host_ok():
            self._deny(403, "foreign Host refused")
        elif self.path == "/":
            nonce = secrets.token_urlsafe(16)
            page = PAGE.replace("__NONCE__", nonce).replace("__QA_TOKEN__", TOKEN)
            self._send(200, page.encode("utf-8"), "text/html", _csp(nonce))
        elif self.path == "/api/cases":
            self._send(200, json.dumps(build_cases(), ensure_ascii=False).encode("utf-8"))
        elif self.path == "/api/status":
            self._send(200, json.dumps(_rebuild).encode("utf-8"))
        else:
            self.send_error(404)

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        # Read before refusing: replying over an unread body makes the
        # client see a reset instead of the refusal.
        raw = self.rfile.read(min(max(length, 0), 1_000_000))
        if not self._host_ok():
            self._deny(403, "foreign Host refused")
            return
        refusal = self._post_refusal()
        if refusal:
            self._deny(*refusal)
            return
        try:
            if self.path == "/api/rebuild":
                start_rebuild()
                self._send(200, b'{"ok":true}')
                return
            body = json.loads(raw or b"{}")
            self._send(200, json.dumps(act(body)).encode("utf-8"))
        except Exception as exc:  # shown in the page header
            self._send(400, json.dumps({"error": str(exc)}).encode("utf-8"))

    def log_message(self, format: str, *args: Any) -> None:
        return


if __name__ == "__main__":
    print(f"QA workbench: http://127.0.0.1:{PORT}")
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
