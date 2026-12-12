"""Compare QA decisions across builds using the previous published catalog."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

from scraper import qa_reporting
from scraper.specs import schema
from scraper.specs.merge import same_value

AUDITS = Path(__file__).resolve().parents[1] / "data/matching/spec_audits.json"


def open_decisions(qa: dict) -> set[tuple[str, str]]:
    return {(case["product_id"], case["field"]) for case in qa["cases"]
            if case["kind"] == "spec_conflict" and case.get("field")
            and qa_reporting.disposition(case) == "open"}


def _audit(catalog: dict, qa: dict, entries: dict) -> tuple[dict, list]:
    if entries and entries.get("version") != 1:
        raise ValueError("unsupported catalog QA audit version")
    listings = {row["listing_key"]: row for row in catalog["listings"] if row.get("listing_key")}
    products = {p["product_id"]: p for p in catalog["products"]}
    closed = {(c["product_id"], c.get("field")) for c in qa["cases"] if c.get("auto_resolved")}
    evidence = []
    found = Counter()
    for entry in entries.get("specs", []):
        current = listings.get(entry["listing_key"])
        if current is None or current.get("mpn") != entry["printed_mpn"]:
            continue
        pid = current["product_id"]
        product = products[pid]
        for field, expected in entry["expected"].items():
            actual = product["specs"].get(field)
            wrong = not same_value(actual, expected, field=field)
            closure = (pid, field) in closed
            found.update(published_decisions=1, wrong_published=int(wrong),
                         automatic_closures=int(closure), false_closures=int(closure and wrong))
            evidence.append({"status": "wrong_published" if wrong else "agrees",
                             "product_id": pid, "category": product["category"], "field": field, "actual": actual,
                             "source": entry["source"], "expected": expected,
                             "automatic_closure": closure})
    live_identity = {c.get("review_id") for c in catalog.get("identity_cases", [])}
    for entry in entries.get("identities", []):
        keys = entry["listing_keys"]
        if any(key not in listings for key in keys):
            continue
        grouped = len({listings[key]["product_id"] for key in keys}) == 1
        expected = entry["expected"]
        # A reviewed split remains a valid audit after the group is corrected.
        # In the original mixed group, the live review guards against key reuse.
        if expected == "distinct" and grouped and entry["review_id"] not in live_identity:
            continue
        wrong = (expected == "distinct" and grouped)
        missed = (expected == "same" and not grouped)
        found.update(identity_pairs=1, incorrect_merges=int(wrong), missed_merges=int(missed))
        evidence.append({"status": "incorrect_merge" if wrong else "missed_merge" if missed else "agrees",
                         "review_id": entry["review_id"], "listings": keys, "sources": entry["sources"]})
    return {
        "published_decisions": found["published_decisions"],
        "wrong_published": found["wrong_published"] if found["published_decisions"] else None,
        "automatic_closures": found["automatic_closures"],
        "false_closures": found["false_closures"] if found["automatic_closures"] else None,
        "identity_pairs": found["identity_pairs"],
        "incorrect_merges": found["incorrect_merges"] if found["identity_pairs"] else None,
        "missed_merges": found["missed_merges"] if found["identity_pairs"] else None,
    }, evidence


def add_metrics(qa: dict, catalog: dict, previous: dict | None,
                spec_report: dict, *, audits: dict | None = None,
                override_effects: dict | None = None) -> None:
    """Persist the minimum previous state needed for reproducible trend counts."""
    previous = previous or {}
    summary = qa["summary"]
    aliases = catalog.get("pid_aliases") or {}
    current_products = {p["product_id"]: p for p in catalog["products"]}
    opened = open_decisions(qa)
    catalog["qa_open_product_fields"] = sorted(opened)
    old_index = previous.get("qa_open_product_fields")
    old_open = {(aliases.get(pid, pid), field) for pid, field in old_index or []}
    groups = Counter()
    reopened = {(r["current_product_id"], r["record"]["metric"])
                for r in qa["reviews"]["scoped"] if r["status"] == "reopened"}
    for pid, field in opened:
        family = current_products[pid]["category"], field
        state = ("reopened" if (pid, field) in reopened
                 else "recurring" if (pid, field) in old_open else "new")
        groups[family, "open"] += 1
        if state == "reopened" or old_index is not None:
            groups[family, state] += 1

    prior_by_pid = {p["product_id"]: p for p in previous.get("products", [])}
    retired_by_target: dict[str, list[str]] = {}
    for old_pid, target in aliases.items():
        if old_pid in prior_by_pid:
            retired_by_target.setdefault(target, []).append(old_pid)
    for pid, product in current_products.items():
        old = prior_by_pid.get(pid)
        if old is None:
            retired = retired_by_target.get(pid, [])
            old = prior_by_pid[retired[0]] if len(retired) == 1 else None
        if not old or old.get("category") != product["category"]:
            continue
        for field, value in (product.get("specs") or {}).items():
            if (value is None and (old.get("specs") or {}).get(field) is not None
                    and schema.applies(product["category"], field, product["specs"])
                    and schema.applies(product["category"], field, old["specs"])
                    and not schema.answered(product["category"], field, product["specs"])):
                groups[(product["category"], field), "newly_unknown"] += 1

    summary["audit"], qa["audit_evidence"] = _audit(
        catalog, qa, audits if audits is not None else qa_reporting.read_json(AUDITS, {}))
    audited = Counter((entry["category"], entry["field"])
                      for entry in qa["audit_evidence"] if entry.get("field"))
    families = []
    for category, field in sorted({family for family, _ in groups} | audited.keys()):
        slot = (spec_report.get("categories", {}).get(category, {}).get("fields", {}).get(field) or {})
        applicable = slot.get("filled", 0) + slot.get("null", 0)
        counts: dict[str, int | None] = {
            state: groups[(category, field), state]
            for state in ("open", "new", "recurring", "reopened", "newly_unknown")
        }
        if old_index is None:
            counts["new"] = counts["recurring"] = None
        if not prior_by_pid:
            counts["newly_unknown"] = None
        families.append({"category": category, "field": field, "applicable": applicable,
                         "audited": audited[category, field],
                         "counts": counts, "per_1000": {state: round(value * 1000 / applicable, 2)
                                                       if value is not None and applicable else None
                                                       for state, value in counts.items()}})
    summary["trends"] = {"previous_generated_at": previous.get("generated_at"), "families": families}
    if override_effects is not None:
        _decision_changes(qa, catalog, previous, spec_report, override_effects)
    summary["confirmed_wrong_shipped"] = summary["audit"]["wrong_published"]
    audited_wrong = {r.get("review_id") for r in qa["audit_evidence"] if r["status"] == "incorrect_merge"}
    critical = [{"key": case["review_id"], "title": "Mixed product needs identity review",
                 "detail": case["reason"]}
                for case in catalog.get("identity_cases", [])
                if case.get("critical") and case.get("review_id") in audited_wrong]
    gaps = sum(case["kind"] == "core_gap" and qa_reporting.disposition(case) == "open"
               for case in qa["cases"])
    if gaps:
        critical.append({"key": "core-compatibility", "title": f"{gaps} products have a core compatibility gap",
                         "detail": "Required compatibility facts are unknown. See the private QA workbench."})
    summary["critical"] = critical


def _decision_changes(qa: dict, catalog: dict, previous: dict, spec: dict, effects: dict) -> None:
    """Track independent evidence changes even where a legacy disposition survives."""
    contested = qa_reporting.evidence_by_field(spec)
    closed = {(c["product_id"], c["field"]) for c in qa["cases"]
              if c["kind"] == "spec_conflict" and qa_reporting.disposition(c) in {"dismissed", "fixed"}}
    overrides = {(data["winner"]["key"], field): row for data in effects.values()
                 for field, row in data["fields"].items()}
    fields = closed | {(pid, field) for pid, effects_at_pid in effects.items()
                       for field in effects_at_pid["fields"]}
    products = {product["product_id"]: product for product in catalog["products"]}
    index = {}
    for pid, field in sorted(fields):
        product = products[pid]
        claims = [claim for claim in contested.get((pid, field), []) if claim.get("tier") != "override"]
        key = (pid, field)
        anchors = sorted({offer["listing_key"] for offer in product.get("offers", []) if offer.get("listing_key")})
        index[key] = qa_reporting.digest([anchors, claims])
    catalog["qa_closed_evidence"] = [[pid, field, hash_value] for (pid, field), hash_value in index.items()]
    catalog["qa_override_assignments"] = [[key, field, qa_reporting.digest(row.get("entered"))]
                                           for (key, field), row in sorted(overrides.items())]
    aliases = catalog.get("pid_aliases") or {}
    previous_groups = {}
    for pid, field, fingerprint in previous.get("qa_closed_evidence", []):
        previous_groups.setdefault((aliases.get(pid, pid), field), set()).add(fingerprint)
    changed = [{"product_id": pid, "field": field, "category": products[pid]["category"]}
               for (pid, field), fingerprint in index.items() if (pid, field) in previous_groups
               and previous_groups[pid, field] != {fingerprint}]
    prior_overrides = {(key, field): fingerprint for key, field, fingerprint
                       in previous.get("qa_override_assignments", [])}
    non_corrections = [{"override": key, "field": field, "effect": row["effect"]}
                       for (key, field), row in overrides.items() if row["effect"] != "correction"
                       and prior_overrides.get((key, field)) != qa_reporting.digest(row.get("entered"))]
    qa["decision_changes"] = {
        "changed_evidence": changed if "qa_closed_evidence" in previous else None,
        "new_overrides_without_shipped_change": non_corrections if "qa_override_assignments" in previous else None,
    }
    qa["summary"]["decision_changes"] = {name: len(entries) if entries is not None else None
                                          for name, entries in qa["decision_changes"].items()}
