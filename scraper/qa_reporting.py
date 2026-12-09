"""Uncapped catalog QA and evidence-scoped spec dismissals."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from collections import Counter, defaultdict
from pathlib import Path

try:
    from scraper.specs.merge import _SET_FIELDS, _eq_key, _model_key
    from scraper.specs.report import case_id
except ImportError:  # Script-path normalize
    from specs.merge import _SET_FIELDS, _eq_key, _model_key
    from specs.report import case_id

ROOT = Path(__file__).resolve().parents[1]
ARTIFACT = ROOT / "tmp/qa-replay.json"
DECISIONS = ROOT / "data/matching/qa_dismissal_evidence.json"
VERSION = 1


def read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def read_decisions(path: Path | None = None) -> list[dict]:
    path = DECISIONS if path is None else path
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    if not isinstance(payload, dict):
        raise ValueError("QA dismissal evidence must be an object")
    if payload and payload.get("version") != VERSION:
        raise ValueError("unsupported QA dismissal evidence version")
    decisions = payload.get("decisions", [])
    if not isinstance(decisions, list):
        raise ValueError("QA dismissal evidence requires a decisions array")
    return decisions


def encode(value) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def digest(value) -> str:
    return hashlib.sha256(encode(value).encode("utf-8")).hexdigest()


def _canonical(field, value):
    if isinstance(value, str):
        return _model_key(value) if field in {"model", "series"} else _eq_key(value)
    if isinstance(value, list):
        if field in _SET_FIELDS:
            return sorted({_eq_key(item) for item in value})
        return [_canonical(None, item) for item in value]
    if isinstance(value, dict):
        return {key: _canonical(None, item) for key, item in value.items()}
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def _values(case: dict) -> dict:
    return {key: _canonical(case.get("field"), case.get(key))
            for key in ("kept", "dropped", "detail", "rule")}


def disagreement_id(case: dict) -> str:
    return f'{case_id(case)}|{digest(_values(case))}'


def case_order(case: dict) -> tuple:
    return (str(case.get("category") or ""), str(case.get("product_id") or ""),
            str(case.get("kind") or ""), str(case.get("field") or ""),
            str(case.get("vendor") or ""), encode(case))


def disposition(case: dict) -> str:
    for state in ("dismissed", "fixed", "auto_resolved", "audit_only"):
        if case.get(state):
            return state
    return "open"


def distinct_cases(cases: list[dict]) -> list[dict]:
    """Give each canonical spec disagreement one row and one review action."""
    def priority(case):
        state = disposition(case)
        return (state != "open", state == "audit_only", bool(case.get("derived")))

    others: list[dict] = []
    specs: dict[str, dict] = {}
    for case in sorted(cases, key=case_order):
        if case["kind"] != "spec_conflict":
            others.append(case)
            continue
        key = disagreement_id(case)
        previous = specs.get(key)
        # Equivalent formats can carry different metadata. Keep open work
        # visible and prefer the version backed by direct observations.
        if previous is None or priority(case) < priority(previous):
            specs[key] = case
    return sorted([*others, *specs.values()], key=case_order)


def open_counts(cases: list[dict]) -> dict[str, int]:
    return dict(sorted(Counter(case["kind"] for case in cases
                               if disposition(case) == "open").items()))


def evidence_by_field(spec_report: dict) -> dict:
    evidence = defaultdict(dict)
    for row in spec_report.get("conflicts", []):
        key = (row.get("product_id"), row.get("field"))
        for side in ("kept", "dropped"):
            fact = row.get(side)
            if not isinstance(fact, dict) or "value" not in fact:
                fact = {"value": fact}
            claim = {**fact, "value": _canonical(key[1], fact["value"])}
            evidence[key][encode(claim)] = claim
    for row in spec_report.get("issues", []):
        if row.get("kind") == "spec_conflict":
            key = (row.get("product_id"), row.get("field"))
            issue = {"consistency": {k: v for k, v in row.items()
                                     if k not in {"product_id", "fixed"}}}
            evidence[key][encode(issue)] = issue
    return {key: [group[item] for item in sorted(group)] for key, group in evidence.items()}


def review_record(case: dict, catalog: dict, evidence: dict, product: dict) -> dict:
    field = case["field"]
    pid = case["product_id"]
    scope = evidence.get((pid, field), [])
    return {
        "case_id": case_id(case),
        "values": _values(case),
        "category": case.get("category"),
        "metric": field,
        "listing_keys": sorted({offer["listing_key"] for offer in product.get("offers", [])
                                if offer.get("listing_key")}),
        "reviewed_scope": scope,
        "published": {"value": _canonical(field, (product.get("specs") or {}).get(field)),
                      "source": (product.get("spec_sources") or {}).get(field)},
        "reviewed_at_build": catalog.get("generated_at"),
        "source_revision": catalog.get("source_revision"),
    }


def same_review(a: dict, b: dict) -> bool:
    """The reviewed evidence can survive a new build clock or product id."""
    return all(encode(a[key]) == encode(b[key]) for key in
               ("values", "category", "metric", "listing_keys", "reviewed_scope", "published"))


def reconcile(cases: list[dict], spec_report: dict, catalog: dict,
              decisions: list[dict]) -> dict:
    """Evaluate a versioned receipt against current, alias-resolved evidence."""
    by_field = defaultdict(list)
    for case in cases:
        if case["kind"] == "spec_conflict":
            by_field[case_id(case)].append(case)
    products = {p["product_id"]: p for p in catalog["products"]}
    live_keys = {row["listing_key"] for row in catalog.get("listings", []) if row.get("listing_key")}
    aliases = catalog.get("pid_aliases") or {}
    evidence = evidence_by_field(spec_report) if decisions else {}
    history = []
    active = set()
    active_fields = set()
    for record in decisions:
        kind, old_pid, field = record["case_id"].split("|", 2)
        pid = aliases.get(old_pid, old_pid)
        candidates = by_field[f"{kind}|{pid}|{field}"]
        values = encode(record["values"])
        matched = next((case for case in candidates if encode(_values(case)) == values), None)
        if set(record["listing_keys"]) - live_keys:
            status, reason = "inactive", "listing_absent"
        elif matched is not None:
            current = review_record(matched, catalog, evidence, products[pid])
            same_evidence = same_review(current, record)
            status = "dismissed" if same_evidence else "reopened"
            reason = ("rekeyed" if old_pid != pid else "unchanged") if same_evidence else "changed_evidence"
            if same_evidence:
                matched["dismissed"] = True
                active.add(disagreement_id(matched))
                active_fields.add((pid, field))
        elif candidates:
            status, reason = "reopened", "different_values"
        else:
            status, reason = "inactive", "disagreement_absent"
        history.append({"record": record, "status": status, "reason": reason,
                        "current_product_id": pid,
                        "current_disagreement": disagreement_id(matched) if matched is not None else None})
    for review in history:
        if review["status"] != "reopened":
            continue
        current_id = review["current_disagreement"]
        field_key = (review["current_product_id"], review["record"]["metric"])
        if current_id in active or (current_id is None and field_key in active_fields):
            review["status"] = "superseded"
    return {"scoped": history,
            "legacy_unverified": sorted({case_id(case) for case in cases
                                         if case["kind"] == "spec_conflict"
                                         and case.get("dismissed")
                                         and disagreement_id(case) not in active})}


def summarize(cases: list[dict], sample: dict, spec_report: dict, reviews: dict) -> dict:
    dimensions = Counter((case["kind"], case.get("category") or "",
                          case.get("field") or "", disposition(case)) for case in cases)
    applicable = {(category, field): slot.get("filled", 0) + slot.get("null", 0)
                  for category, bucket in spec_report.get("categories", {}).items()
                  for field, slot in bucket["fields"].items()}
    open_decisions = {(case.get("category"), case.get("field"), case.get("product_id"))
                      for case in cases if case["kind"] == "spec_conflict"
                      and disposition(case) == "open"}
    open_fields = Counter((category, field) for category, field, _ in open_decisions)
    audit_reasons = Counter(case["audit_only"] for case in cases
                            if case["kind"] == "spec_conflict" and disposition(case) == "audit_only")
    open_by_kind = open_counts(cases)
    return {
        "raw_spec_observations": {kind: len(spec_report.get(kind, []))
                                  for kind in ("conflicts", "issues", "invalid")},
        "distinct_disagreements": sum(case["kind"] == "spec_conflict" for case in cases),
        "distinct_product_fields": len({case_id(case) for case in cases
                                         if case["kind"] == "spec_conflict"}),
        "open_product_fields": len(open_decisions),
        "audit_only_spec_comparisons": sum(audit_reasons.values()),
        "audit_only_by_reason": dict(sorted(audit_reasons.items())),
        "confirmed_wrong_shipped": None,  # Requires independent review.
        "open_total": sum(open_by_kind.values()),
        "open_by_kind": open_by_kind,
        "sampled_open_by_kind": sample,
        "reopened_reviews": len({(review["current_product_id"], review["record"]["metric"])
                                for review in reviews["scoped"] if review["status"] == "reopened"}),
        "legacy_unverified": len(reviews["legacy_unverified"]),
        "by_scope": [{"kind": kind, "category": category, "field": field,
                      "disposition": state, "count": count}
                     for (kind, category, field, state), count in sorted(dimensions.items())],
        "open_fields": [{"category": category, "field": field, "decisions": count,
                         "applicable": applicable.get((category, field)),
                         "per_1000": round(count * 1000 / applicable[(category, field)], 2)
                         if applicable.get((category, field)) else None}
                        for (category, field), count in sorted(open_fields.items())],
    }


def source_revision() -> str | None:
    if rev := os.environ.get("MIFRAT_CATALOG_SOURCE_REV"):
        return rev
    try:
        return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT,
                                       text=True, stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def input_hashes() -> dict[str, str]:
    """Fingerprint snapshot/spec inputs, ledgers and previous output state before writes."""
    folders = ("raw", "detail_scraped", "extract", "matching", "mfr", "icecat",
               "pckombo", "pcpartdb", "specs", "xref", "site/history")
    data = ROOT / "data"
    paths = [data / entry for entry in ("catalog.json", "ivory_cut_labels.json")]
    paths += [path for folder in folders for path in (data / folder).rglob("*")
              if path.name.endswith((".json", ".jsonl", ".csv", ".csv.gz"))
              and not any(part.startswith(".") for part in path.relative_to(data).parts)]
    paths += list((ROOT / "scraper").rglob("*.py"))
    result = {}
    for path in sorted(paths):
        if path.is_file():
            with path.open("rb") as stream:
                result[path.relative_to(ROOT).as_posix()] = hashlib.file_digest(stream, "sha256").hexdigest()
    return result


def artifact_matches(report: dict, catalog: dict) -> bool:
    return bool(catalog.get("generated_at") and report.get("schema") == VERSION
                and report.get("generated_at") == catalog.get("generated_at")
                and report.get("source_revision") == catalog.get("source_revision")
                and isinstance(report.get("qa"), dict))


def write_artifact(catalog: dict, spec: dict, qa: dict, inputs: dict, write) -> None:
    previous = read_json(ARTIFACT, {})
    old_inputs = previous.get("input_hashes")
    changes = None
    if isinstance(old_inputs, dict):
        paths = sorted(path for path in inputs.keys() | old_inputs.keys()
                       if inputs.get(path) != old_inputs.get(path))
        changes = {
            "rules": [path for path in paths if path.startswith("scraper/")],
            "previous_build_state": [path for path in paths if path == "data/catalog.json"
                                     or path.startswith("data/site/history/")],
            "evidence": [path for path in paths if path.startswith("data/")
                         and path != "data/catalog.json" and not path.startswith("data/site/history/")],
        }
    write(ARTIFACT, {
        "schema": VERSION, "generated_at": catalog["generated_at"],
        "source_revision": catalog["source_revision"], "input_hashes": inputs,
        "previous_generated_at": previous.get("generated_at"), "input_changes": changes,
        "qa": qa, "spec_report": spec,
    })
