"""Counterfactuals from the same matched products and facts as normalize."""
from __future__ import annotations

from collections import defaultdict

from .. import qa_reporting
from ..site_data import _trim_product, collect_qa
from .build import record_product_specs, resolve_product_specs, with_model_code
from .report import CoverageReport
from .resolution import reopen_uncertain
from .resolvers.reference import override_facts
from .schema import field_for_key


# A changed name, manufacturer or identifier can affect other products during
# normalization. The local comparison is evidence for scheduling a full replay.
_IDENTITY_FIELDS = {"manufacturer", "part_numbers", "model", "series", "color",
                    "packaging", "memory_type", "chipset", "gpu_chip"}


class OverrideAudit:
    def __init__(self, *, withhold: frozenset[str] = frozenset()):
        self.products = {}
        self.withhold = withhold
        self.group = None

    def capture(self, product, routes, facts, per_listing, offers, context, ref_info, label_gaps):
        self.products[str(product["product_id"])] = (
            product, routes, facts, per_listing, offers, context, ref_info, label_gaps)

    def prepare_group(self, products, spec_report, finalize, identity_cases):
        """Compare a proposed set together before any post-spec catalog operations."""
        coverage = CoverageReport()
        affected = set()
        alternatives = []
        for original in products:
            pid = original["product_id"]
            captured = self.products.get(pid)
            if captured and captured[1][0].key in self.withhold:
                product, routes, facts, per_listing, offers, context, ref_info, label_gaps = captured
                alternate = product.copy()
                category = product.get("category")
                entry = next((route.entry for route in routes if route.key not in self.withhold), {})
                merged, issues, _ = resolve_product_specs(
                    category, facts, per_listing, offers, context, override_facts(category, entry))
                record_product_specs(alternate, merged, issues, offers, ref_info, label_gaps, coverage)
                affected.add(pid)
            else:
                # These are also passed through the catalog-wide corrections,
                # which may change a sibling's name or spelling.
                alternate = {**original, **{key: dict(original[key])
                                           for key in ("specs", "spec_sources", "attributes")}}
            alternatives.append(alternate)
        spec = spec_report.copy()
        candidate_evidence = coverage.to_dict()
        for key in ("conflicts", "invalid", "issues"):
            spec[key] = ([row.copy() for row in spec_report[key] if row["product_id"] not in affected]
                         + candidate_evidence[key])
        spec["selected_evidence"] = {
            pid: fields for pid, fields in spec_report["selected_evidence"].items() if pid not in affected
        } | candidate_evidence["selected_evidence"]
        finalize(alternatives)
        self.group = alternatives, identity_cases(alternatives), spec

    def compare_group(self, catalog, qa, dismissed, decisions):
        """Reconcile the entire counterfactual together with the build's review rules."""
        if self.group is None:
            raise ValueError("No group of override keys was captured for this build")
        products, identity_cases, spec = self.group
        candidate = {**catalog, "products": products, "identity_cases": identity_cases}
        settled = qa_reporting.settled_identity(identity_cases, candidate, decisions)
        reopen_uncertain(spec, [c for c in identity_cases if id(c) not in settled], dismissed)
        alternative = collect_qa(candidate, spec, dismissed, decisions=decisions)
        base = {p["product_id"]: p for p in catalog["products"]}
        old_cases = _open_pairs(qa["cases"])
        new_cases = _open_pairs(alternative["cases"])
        return {
            "withheld": sorted(self.withhold),
            "open_before": qa["summary"]["open_total"], "open_after": alternative["summary"]["open_total"],
            "values": {p["product_id"]: {key: {"with": val, "without": p["specs"].get(key)}
                                        for key, val in base[p["product_id"]]["specs"].items()
                                        if val != p["specs"].get(key)}
                       for p in products if base[p["product_id"]]["specs"] != p["specs"]},
            "qa": _compare_pairs(old_cases, new_cases),
        }

    def compare(self, catalog, qa, spec_report, dismissed, decisions, finalize):
        results = {}
        baseline = {p["product_id"]: p for p in catalog["products"]}
        cases_by_pid = defaultdict(list)
        flags_by_pid = defaultdict(list)
        rejected = {(row["product_id"], row["field"]) for row in spec_report["invalid"]
                    if row["tier"] == "override"}
        dismissals_by_pid = defaultdict(set)
        for key in dismissed:
            parts = key.split("|", 2)
            if len(parts) == 3:
                dismissals_by_pid[parts[1]].add(key)
        for case in qa["cases"]:
            if case["kind"] == "spec_conflict":
                cases_by_pid[case["product_id"]].append(case)
        identity_cases = catalog.get("identity_cases", [])
        settled = qa_reporting.settled_identity(identity_cases, catalog, decisions)
        for case in identity_cases:
            if id(case) in settled:
                continue
            for pid in {case.get("product_id"), *(case.get("product_ids") or [])}:
                flags_by_pid[pid].append(case)

        for pid, capture in self.products.items():
            product, routes, facts, per_listing, offers, context, ref_info, label_gaps = capture
            winner, *shadowed = routes
            category = product.get("category")
            current = baseline[pid]
            local = product.copy()
            merged, issues, _ = resolve_product_specs(category, facts, per_listing, offers, context,
                                                      override_facts(category, winner.entry))
            record_product_specs(local, merged, issues, offers, ref_info, {}, CoverageReport())
            finalize(local, offers)
            local_dismissals = frozenset(dismissals_by_pid[pid])
            fields = {}
            for raw_field, raw_value in winner.entry.items():
                field = field_for_key(category, raw_field)
                single = override_facts(category, {raw_field: raw_value})
                if field is None or not single:
                    fields[raw_field] = {"effect": "invalid", "entered": raw_value}
                    continue
                reduced = {key: value for key, value in winner.entry.items() if key != raw_field}
                comparison = self._compare_entry(
                    catalog, current, local, capture, reduced, cases_by_pid[pid], flags_by_pid[pid],
                    local_dismissals, decisions, finalize)
                entered = single[field.name][0].value
                # Resolution appends a unanimous offer model code after the
                # override wins. Keep the original claim in the audit trail.
                expected = with_model_code(entered, offers) if field.name == "part_numbers" else entered
                shipped = current["specs"].get(field.name)
                comparison.update(entered=entered, shipped=shipped,
                                  source=current["spec_sources"].get(field.name))
                if (pid, field.name) in rejected:
                    comparison["disposition"] = "rejected"
                elif shipped != expected or comparison["source"] != "override":
                    comparison["disposition"] = "overwritten"
                fields[raw_field] = comparison
            removal = self._compare_entry(
                catalog, current, local, capture, shadowed[0].entry if shadowed else {},
                cases_by_pid[pid], flags_by_pid[pid], local_dismissals, decisions, finalize)
            results[pid] = {"winner": {"key": winner.key, "method": winner.method},
                            "shadowed": [{"key": route.key, "method": route.method}
                                         for route in shadowed], "fields": fields,
                            "entry_removal": {**removal, "next_key": shadowed[0].key if shadowed else None}}
        return results

    @staticmethod
    def _compare_entry(catalog, current, local, capture, entry, original_cases, identity_flags,
                       dismissed, decisions, finalize):
        product, _, facts, per_listing, offers, context, ref_info, label_gaps = capture
        category = product.get("category")
        merged, issues, _ = resolve_product_specs(
            category, facts, per_listing, offers, context, override_facts(category, entry))
        alternate = product.copy()
        coverage = CoverageReport()
        record_product_specs(alternate, merged, issues, offers, ref_info, label_gaps, coverage)
        spec = coverage.to_dict()
        finalize(alternate, offers)
        reopen_uncertain(spec, identity_flags, dismissed)
        alternative_cases = collect_qa(
            {"products": [alternate], "generated_at": catalog["generated_at"],
             "pid_aliases": catalog["pid_aliases"], "listings": offers},
            spec, dismissed, decisions=decisions)["cases"]
        qa = _compare_pairs(_open_pairs(original_cases), _open_pairs(alternative_cases))
        values = {key: {"with": current["specs"].get(key), "without": alternate["specs"].get(key)}
                  for key, previous in local["specs"].items() if previous != alternate["specs"].get(key)}
        sources = {key: {"with": current["spec_sources"].get(key), "without": alternate["spec_sources"].get(key)}
                   for key in local["spec_sources"].keys() | alternate["spec_sources"].keys()
                   if local["spec_sources"].get(key) != alternate["spec_sources"].get(key)}
        published = _trim_product(current).get("specs", {})
        alternative_public = _trim_product(alternate).get("specs", {})
        exported = {key: {"with": published.get(key), "without": alternative_public.get(key)}
                    for key in values}
        effect = ("correction" if values else "review_only" if any(qa.values())
                  else "provenance_only" if sources else "no_effect")
        needs_full = (bool(_IDENTITY_FIELDS.intersection(values)) or
                      any(isinstance(value, str) for change in values.values() for value in change.values()) or
                      alternate.get("canonical_name") != local.get("canonical_name") or
                      alternate.get("brand") != local.get("brand"))
        return {"effect": effect, "values": values, "sources": sources, "qa": qa,
                "exported": exported, "requires_full_replay": needs_full, "invalid": spec["invalid"]}


def _open_pairs(cases: list[dict]) -> dict:
    return {qa_reporting.disagreement_id(case): case for case in cases
            if case["kind"] == "spec_conflict" and qa_reporting.disposition(case) == "open"}


def _compare_pairs(before: dict, after: dict) -> dict:
    return {"gained": [after[key] for key in sorted(after.keys() - before.keys())],
            "lost": [before[key] for key in sorted(before.keys() - after.keys())]}
