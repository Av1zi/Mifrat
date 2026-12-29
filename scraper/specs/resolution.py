"""Recomputed QA proof decisions, never permanent dismissal-ledger entries.

Eligible families are exact-key manufacturer fan performance and reviewed
case clearances shared by explicitly matched variants.
"""
from __future__ import annotations

import math
import re

from . import schema
from .merge import TIER_MANUFACTURER, same_value

RULE_MODES = {"manufacturer_fan_performance": "enabled",
              "manufacturer_case_clearance": "enabled",
              "manufacturer_memory_profile": "enabled"}
CASE_CLEARANCES = frozenset({"max_gpu_length_mm", "max_cooler_height_mm"})
FAN_FIELDS = frozenset({"rpm_max", "airflow_cfm", "noise_db", "static_pressure_mmh2o"})
MEMORY_PROFILE_FIELDS = frozenset({"voltage_v", "speed_mhz"})
# JEDEC default (non-XMP/EXPO) voltage per generation. speed_mhz has no
# single default (it depends on the JEDEC speed bin), so it fails closed
# until a stated default table exists.
JEDEC_MEMORY_DEFAULTS = {"DDR5": {"voltage_v": 1.1},
                         "DDR4": {"voltage_v": 1.2}}


def case_clearance_resolution(category: str, field: str, selected, source: str | None,
                              conflicts: list[dict], *, uncertain: bool = False) -> dict | None:
    """A reviewed exact shared sheet can support a physical clearance."""
    rule = "manufacturer_case_clearance"
    mode = RULE_MODES[rule]
    if (mode == "off" or uncertain or category != "case" or field not in CASE_CLEARANCES
            or selected is None or source != "manufacturer" or not conflicts):
        return None
    proofs = []
    for conflict in conflicts:
        kept = conflict["kept"]
        loser = conflict["dropped"]
        evidence = kept.get("evidence") or {}
        shared_proof = (evidence.get("scope") == "shared_variants"
                        and evidence.get("matched_key") in (evidence.get("variants") or [])
                        and evidence.get("label") and evidence.get("raw"))
        exact_proof = (evidence.get("scope") != "shared_variants"
                       and evidence.get("match_method") in {"exact_key", "barcode"}
                       and evidence.get("matched_key") in (evidence.get("sku_keys") or []))
        metric_unit = schema.field_map(category)[field].unit
        unit_ok = (evidence.get("unit") == metric_unit
                   or (metric_unit is None and evidence.get("unit") == "mm"))
        if (kept.get("tier") != source or not same_value(kept.get("value"), selected, field=field)
                or evidence.get("match_method") != "exact_key" and not exact_proof
                or evidence.get("meaning") != field or not unit_ok
                or not (shared_proof or exact_proof)
                or evidence.get("complete") is not True
                or not str(evidence.get("source_url") or "").startswith("https://")
                or not re.fullmatch(r"[0-9a-f]{64}", str(evidence.get("fingerprint") or ""))
                or not isinstance(loser.get("rank"), (int, float))
                or isinstance(loser.get("rank"), bool)
                or not math.isfinite(loser["rank"])
                or loser["rank"] <= TIER_MANUFACTURER):
            return None
        proofs.append(evidence["fingerprint"])
    if len(set(proofs)) != 1:
        return None
    return {"state": "auto_resolved" if mode == "enabled" else "shadow",
            "reason": "exact_manufacturer_clearance", "rule": rule, "evidence_ref": proofs[0]}


def fan_resolution(category: str, field: str, selected, source: str | None,
                   conflicts: list[dict], *, uncertain: bool = False) -> dict | None:
    """Require current final-value proof and inspect every competing claim."""
    rule = "manufacturer_fan_performance"
    mode = RULE_MODES[rule]
    if (mode == "off" or uncertain or category != "case_fan" or field not in FAN_FIELDS
            or selected is None or source != "manufacturer" or not conflicts):
        return None
    from .validate import validate_fact
    if validate_fact(category, schema.field_map(category)[field], selected):
        return None
    for conflict in conflicts:
        kept, dropped = conflict.get("kept"), conflict.get("dropped")
        if not isinstance(kept, dict) or not isinstance(dropped, dict):
            return None
        evidence = kept.get("evidence")
        if not isinstance(evidence, dict):
            return None
        keys = evidence.get("sku_keys")
        if not isinstance(keys, (list, tuple)) or not all(isinstance(key, str) for key in keys):
            return None
        if (kept.get("tier") != "manufacturer"
                or not same_value(selected, kept.get("value"), field=field)
                or evidence.get("match_method") != "exact_key"
                or evidence.get("complete") is not True
                or evidence.get("meaning") != field
                or evidence.get("unit") != schema.field_map(category)[field].unit
                or not str(evidence.get("source_url") or "").startswith("https://")
                or not isinstance(evidence.get("fingerprint"), str)
                or not re.fullmatch(r"[0-9a-f]{64}", str(evidence.get("fingerprint") or ""))
                or not isinstance(evidence.get("origin"), str) or not evidence.get("origin")
                or not isinstance(evidence.get("matched_key"), str) or not evidence.get("matched_key")
                or evidence.get("matched_key") not in keys):
            return None
        # Missing rank in legacy input grants no new authority. Reference
        # and other manufacturer contradictions always require review.
        rank = dropped.get("rank")
        if (not isinstance(rank, (int, float)) or isinstance(rank, bool)
                or not math.isfinite(rank) or rank <= TIER_MANUFACTURER):
            return None
    proof = conflicts[0]["kept"]["evidence"]
    return {"state": "auto_resolved" if mode == "enabled" else "shadow",
            "reason": "exact_manufacturer_spec", "rule": rule,
            "evidence_ref": proof["fingerprint"]}


def memory_profile_resolution(category: str, field: str, selected, source: str | None,
                              conflicts: list[dict], *, memory_type: str | None = None,
                              uncertain: bool = False) -> dict | None:
    """Exact manufacturer proof over a JEDEC-default dropped profile value.

    Mirrors fan_resolution proof guards, plus: every dropped value must be
    the JEDEC default voltage for the product's memory generation, so a
    rated (XMP/EXPO) manufacturer value is never auto-resolved against a
    different rated value, and speed_mhz fails closed (no default table).
    """
    rule = "manufacturer_memory_profile"
    mode = RULE_MODES[rule]
    if (mode == "off" or uncertain or category != "memory" or field not in MEMORY_PROFILE_FIELDS
            or selected is None or source != "manufacturer" or not conflicts):
        return None
    default = (JEDEC_MEMORY_DEFAULTS.get(memory_type, {}).get(field)
               if isinstance(memory_type, str) else None)
    if default is None:
        return None
    from .validate import validate_fact
    if validate_fact(category, schema.field_map(category)[field], selected):
        return None
    proofs = []
    for conflict in conflicts:
        kept, dropped = conflict.get("kept"), conflict.get("dropped")
        if not isinstance(kept, dict) or not isinstance(dropped, dict):
            return None
        evidence = kept.get("evidence")
        if not isinstance(evidence, dict):
            return None
        keys = evidence.get("sku_keys")
        if not isinstance(keys, (list, tuple)) or not all(isinstance(key, str) for key in keys):
            return None
        if (kept.get("tier") != "manufacturer"
                or not same_value(selected, kept.get("value"), field=field)
                or evidence.get("match_method") != "exact_key"
                or evidence.get("complete") is not True
                or evidence.get("meaning") != field
                or evidence.get("unit") != schema.field_map(category)[field].unit
                or not str(evidence.get("source_url") or "").startswith("https://")
                or not isinstance(evidence.get("fingerprint"), str)
                or not re.fullmatch(r"[0-9a-f]{64}", str(evidence.get("fingerprint") or ""))
                or not isinstance(evidence.get("origin"), str) or not evidence.get("origin")
                or not isinstance(evidence.get("matched_key"), str) or not evidence.get("matched_key")
                or evidence.get("matched_key") not in keys
                or not same_value(dropped.get("value"), default, field=field)):
            return None
        rank = dropped.get("rank")
        if (not isinstance(rank, (int, float)) or isinstance(rank, bool)
                or not math.isfinite(rank) or rank <= TIER_MANUFACTURER):
            return None
        proofs.append(evidence["fingerprint"])
    if len(set(proofs)) != 1:
        return None
    return {"state": "auto_resolved" if mode == "enabled" else "shadow",
            "reason": "exact_manufacturer_memory_profile", "rule": rule,
            "evidence_ref": proofs[0]}


def reopen_uncertain(report: dict, identity_cases: list[dict],
                     dismissed: frozenset[str] | set[str] = frozenset()) -> None:
    """Final grouping flags are computed after specs; they veto resolution.

    A grouping flag a human already dismissed no longer vetoes: the reviewer
    settled that grouping, so manufacturer-backed spec proof may proceed. The
    same holds for a grouping the build itself proved.
    """
    def case_key(case: dict) -> str:
        extra = case.get("field") or case.get("review_id") or case.get("vendor") or ""
        return f"{case.get('kind')}|{case.get('product_id')}|{extra}"

    identity_cases = [case for case in identity_cases if not case.get("auto_resolved") and case_key(case) not in dismissed]
    uncertain = {case.get("product_id") for case in identity_cases}
    for case in identity_cases:
        # Cross-product findings name a representative AND every implicated
        # product. None of those products can inherit automatic authority.
        uncertain.update(case.get("product_ids") or [])
    for conflict in report.get("conflicts") or []:
        if conflict.get("product_id") in uncertain:
            conflict.pop("resolution", None)
            conflict.pop("auto_resolved", None)
            if conflict.get("audit_only") in {"ranked_source", "compatible_filter", "exact_primary_source"}:
                conflict.pop("audit_only")
