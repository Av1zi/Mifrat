"""Summarize launch QA replay counts and review queue coverage.

Run with python -m scripts.launch_review from the repository root.
"""
import json
from collections import Counter, defaultdict
from pathlib import Path

from scraper import qa_reporting
from scripts import check_ledgers

ROOT = Path(__file__).resolve().parents[1]
REPLAY = ROOT / "tmp/qa-replay.json"
CATALOG = ROOT / "data/catalog.json"
QUEUE = ROOT / "data/review_queue.json"
DECISIONS = ROOT / "data/matching/review_decisions.json"


def _pair(record):
    if not isinstance(record, dict):
        raise ValueError("pair records must be mappings")
    listing_a = record.get("listing_a")
    listing_b = record.get("listing_b")
    if (not isinstance(listing_a, str) or not isinstance(listing_b, str)
            or not listing_a.strip() or not listing_b.strip()):
        raise ValueError("pair identifiers must be non-empty strings")
    return listing_a, listing_b


def _listing_keys(record):
    offers = record.get("offers")
    if not isinstance(offers, list) or not offers:
        return None
    keys = []
    for offer in offers:
        if not isinstance(offer, dict):
            return None
        key = offer.get("listing_key")
        if not isinstance(key, str) or not key.strip():
            return None
        keys.append(key)
    return tuple(sorted(keys))


def _has_offers(record):
    offers = record.get("offers")
    return offers is not None and offers != []


def _load(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SystemExit(f"could not read {path.relative_to(ROOT)}") from exc


def inventory(cases, summary, queue, decisions):
    if not isinstance(queue, list):
        raise ValueError("review queue must be a list")
    open_by_kind = qa_reporting.open_counts(cases)
    if not isinstance(decisions, dict):
        raise ValueError("review decisions must be a mapping")
    if open_by_kind != summary["open_by_kind"]:
        raise ValueError("open_by_kind does not match uncapped QA cases")
    names = ("open_total", "open_product_fields", "legacy_unverified",
             "audit_only_spec_comparisons", "reopened_reviews")
    reported = {name: summary[name] for name in names}
    if reported["open_total"] != sum(open_by_kind.values()):
        raise ValueError("open_total does not match open_by_kind")
    decided_pairs = {}
    for record in decisions.values():
        pair = _pair(record)
        decision = record.get("decision")
        if decision not in ("match", "not_match"):
            raise ValueError("decision must be match or not_match")
        if pair in decided_pairs and decided_pairs[pair] != decision:
            raise ValueError("conflicting decisions for the same ordered pair")
        decided_pairs[pair] = decision
    cases_by_key = defaultdict(list)
    for case in cases:
        key = case.get("kind"), case.get("product_id"), case.get("vendor") or ""
        cases_by_key[key].append(case)
    queue_pairs = {}
    decision_totals = Counter()
    unmatched = Counter()
    by_disposition = Counter()
    ambiguous = missing = 0
    for row in queue:
        if not isinstance(row, dict):
            raise ValueError("review queue rows must be mappings")
        if "listing_a" in row or "listing_b" in row:
            pair = _pair(row)
            category = row.get("category")
            if not isinstance(category, str) or not category.strip():
                raise ValueError("pair category must be a non-empty string")
            if pair in queue_pairs:
                continue
            queue_pairs[pair] = category
            if pair not in decided_pairs:
                unmatched[category] += 1
            else:
                decision_totals[decided_pairs[pair]] += 1
            continue
        kind = row.get("kind")
        product_id = row.get("product_id")
        vendor = row.get("vendor")
        if not isinstance(kind, str) or not kind.strip():
            raise ValueError("queue kind must be a non-empty string")
        if not isinstance(product_id, str) or not product_id.strip():
            raise ValueError("queue product_id must be a non-empty string")
        if vendor is not None and not isinstance(vendor, str):
            raise ValueError("queue vendor must be a string")
        offers = row.get("offers")
        if offers is not None and not isinstance(offers, list):
            raise ValueError("queue offers must be a list")
        key = kind, product_id, vendor or ""
        matches = cases_by_key.get(key, ())
        if not matches:
            missing += 1
        elif len(matches) > 1:
            row_keys = _listing_keys(row)
            if row_keys is None:
                ambiguous += 1
            else:
                exact = [
                    case for case in matches if _listing_keys(case) == row_keys
                ]
                if len(exact) == 1:
                    by_disposition[qa_reporting.disposition(exact[0])] += 1
                else:
                    ambiguous += 1
        else:
            row_keys = _listing_keys(row)
            case_keys = _listing_keys(matches[0])
            if row_keys is None and case_keys is None:
                if not _has_offers(row) and not _has_offers(matches[0]):
                    by_disposition[qa_reporting.disposition(matches[0])] += 1
                else:
                    ambiguous += 1
            elif row_keys == case_keys:
                by_disposition[qa_reporting.disposition(matches[0])] += 1
            else:
                ambiguous += 1
    return {
        "qa": {"open_by_kind": open_by_kind, **reported},
        "fuzzy_queue": {
            "total": len(queue_pairs),
            "match": decision_totals["match"],
            "not_match": decision_totals["not_match"],
            "unmatched": sum(unmatched.values()),
            "unmatched_by_category": dict(sorted(unmatched.items())),
        },
        "case_queue": {
            "by_disposition": dict(sorted(by_disposition.items())),
            "ambiguous": ambiguous,
            "missing": missing,
        },
    }


def main():
    report = _load(REPLAY)
    catalog = _load(CATALOG)
    cases, error = check_ledgers.replay_cases(report, catalog, CATALOG)
    if error:
        raise SystemExit(error)
    try:
        summary = report["qa"]["summary"]
        queue = _load(QUEUE)
        decisions = _load(DECISIONS)
        if not isinstance(queue, list):
            raise ValueError("review queue must be a list")
        if "review_queue_count" in catalog and len(queue) != catalog["review_queue_count"]:
            raise ValueError("review queue length does not match catalog review_queue_count")
        result = inventory(cases, summary, queue, decisions)
    except (KeyError, TypeError, ValueError) as exc:
        raise SystemExit(str(exc)) from exc
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
