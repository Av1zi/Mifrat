"""Fresh-process, in-memory catalog preview for a proposed workbench edit."""
from __future__ import annotations

import json
import sys
from contextlib import redirect_stdout
from datetime import datetime

from . import normalize_and_match, qa_reporting
from .site_data import collect_qa


def compare(catalog: dict, candidate: dict, old_cases: list[dict], new_cases: list[dict]) -> dict:
    before = {p["product_id"]: p for p in catalog["products"]}
    after = {p["product_id"]: p for p in candidate["products"]}
    if before.keys() != after.keys() or catalog["pid_aliases"] != candidate["pid_aliases"]:
        raise ValueError("This edit requires identity review because product ids or aliases changed.")
    def assignments(data):
        return {row["listing_key"]: row["product_id"] for row in data["listings"]}

    if assignments(catalog) != assignments(candidate):
        raise ValueError("The candidate changed listing assignments. Review membership first.")
    products = {}
    for pid, old in before.items():
        new = after[pid]
        if old.get("offers") != new.get("offers"):
            raise ValueError("Offer evidence changed during preview. Rebuild before editing.")
        values = {field: {"before": previous, "after": new["specs"].get(field),
                          "source": new["spec_sources"].get(field)}
                  for field, previous in old["specs"].items() if previous != new["specs"].get(field)}
        sources = {field: new["spec_sources"].get(field)
                   for field in old["spec_sources"].keys() | new["spec_sources"].keys()
                   if old["spec_sources"].get(field) != new["spec_sources"].get(field)}
        names = {field: new.get(field) for field in ("canonical_name", "brand") if old.get(field) != new.get(field)}
        if values or sources or names:
            products[pid] = {"values": values, "sources": sources, **names}

    def opened(cases):
        return {qa_reporting.disagreement_id(case): case for case in cases
                if qa_reporting.disposition(case) == "open"}

    was_open, is_open = opened(old_cases), opened(new_cases)
    return {"products": products,
            "gained": [is_open[key] for key in sorted(is_open.keys() - was_open.keys())],
            "lost": [was_open[key] for key in sorted(was_open.keys() - is_open.keys())]}


def main() -> None:
    proposal = json.load(sys.stdin)
    catalog = qa_reporting.read_json(normalize_and_match.OUTPUT_PATH, {})
    replay = qa_reporting.read_json(qa_reporting.ARTIFACT, {})
    evidence, reason = qa_reporting.override_evidence(replay, catalog, normalize_and_match.OUTPUT_PATH)
    if evidence is None:
        raise ValueError(reason)
    with redirect_stdout(sys.stderr):
        candidate, _, spec = normalize_and_match.build_catalog(
            datetime.fromisoformat(catalog["generated_at"]), overrides=proposal["overrides"])
        result = collect_qa(candidate, spec, decisions=qa_reporting.read_decisions())
    print(json.dumps(compare(catalog, candidate, replay["qa"]["cases"], result["cases"]),
                     ensure_ascii=True))


if __name__ == "__main__":
    main()
