"""
specs/merge.py — deterministic tiered merge (the accuracy model).

Sources are ranked, and a lower tier NEVER overwrites a higher one:

    -1 override   data/specs/overrides.json (human-edited, always wins)
     0 reference  PCPartPicker/docyx dataset + curated reference rows
   0.5 manufacturer  the brand's own product page (data/mfr/<brand>.json,
                  scraper/mfr/): primary-source facts, above the retailer's
                  payload, below the reference rows and manual overrides
     1 vendor     vendor structured payloads (Ivory cuts/detail, TMS fields,
                  and keys matching.py computes post-match: mpn, accessory_type)
     2 title      typed regex extraction over the listing title/SKU
     3 weak       prose fragments (Plonter dash-dumps, 1PC prose)

Rules (plan §4):
1. Higher tier wins outright.
2. Equal-tier disagreement -> higher confidence wins; a tie keeps the first
   fact (resolvers are called in a fixed order) and is logged as a conflict.
3. A lower-tier value that contradicts the winner is DISCARDED and logged —
   never merged, never silently overwriting.
4. A field no tier supplies ships as `null`. `null` is a real value here:
   wrong specs are worse than missing specs.
5. Every value passes validation before entering the sheet (validate.py);
   rejected candidates are counted in the run report, never kept.

The merge never mutates its inputs: it returns a fresh fixed-key spec dict.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from dataclasses import field as _dc_field
from typing import Any

from . import schema

TIER_OVERRIDE = -1
# What the maker's own part number spells (specs/part_codes.py).
TIER_PART_CODE = -0.5
TIER_REFERENCE = 0
TIER_MANUFACTURER = 0.5
# Open Icecat: the brand's sheet as syndicated by Icecat (scraper/icecat). Below
# the brand's own page (its sheets carry the odd catalogue-entry error), above
# any retailer.
TIER_CATALOG = 0.75
TIER_VENDOR = 1
# Verified AI extraction (scraper/extract): a value quoted verbatim from our own
# listing text and re-parsed from that quote. Below any table a vendor printed,
# above the title parser.
TIER_EXTRACTED = 1.5
TIER_TITLE = 2
# Variant fields (colour, efficiency, modularity) from a reference row linked
# by NAME SIMILARITY (fuzzy / identity-scoped joins) rather than exact-name
# equality: they fill gaps but never override what a vendor page or title
# states (Oct 2026: a fuzzy row for the black 'Antec CSK' overwrote the white
# CSK750DC-W's colour). See reference._FUZZY_VARIANT_FIELDS. Same public name
# as Tier 0.
TIER_REFERENCE_FUZZY = 2.5
TIER_WEAK = 3

TIER_NAMES: dict[float, str] = {
    TIER_OVERRIDE: "override",
    TIER_PART_CODE: "part_number",
    TIER_REFERENCE: "reference",
    TIER_MANUFACTURER: "manufacturer",
    TIER_CATALOG: "catalog",
    TIER_VENDOR: "vendor",
    TIER_EXTRACTED: "extracted",
    TIER_TITLE: "title",
    TIER_REFERENCE_FUZZY: "reference",
    TIER_WEAK: "weak",
}


@dataclass(frozen=True)
class Fact:
    """One typed claim about one field, with its provenance."""

    value: Any
    tier: float
    source: str
    confidence: float = 1.0
    listing_key: str | None = None
    # Optional cached-source proof. Old inputs retain their ranking, but a
    # source tier alone never grants automatic QA-resolution authority.
    evidence: dict | None = None

    @property
    def tier_name(self) -> str:
        return TIER_NAMES.get(self.tier, f"tier{self.tier}")


@dataclass
class Conflict:
    field: str
    kept: Fact
    dropped: Fact
    kind: str  # "cross_tier" | "same_tier"

    def as_dict(self) -> dict:
        return {
            "field": self.field,
            "kind": self.kind,
            "kept": _fact_payload(self.kept),
            "dropped": _fact_payload(self.dropped),
        }


@dataclass
class InvalidFact:
    field: str
    value: Any
    tier: str
    source: str
    reason: str
    listing_key: str | None = None
    evidence: dict | None = None

    def as_dict(self) -> dict:
        return {"field": self.field, "value": self.value, "tier": self.tier,
                "source": self.source, "reason": self.reason,
                **({"listing_key": self.listing_key} if self.listing_key else {}),
                **({"evidence": self.evidence} if self.evidence else {})}


@dataclass
class MergeResult:
    specs: dict[str, Any] = _dc_field(default_factory=dict)
    sources: dict[str, str] = _dc_field(default_factory=dict)
    conflicts: list[Conflict] = _dc_field(default_factory=list)
    invalid: list[InvalidFact] = _dc_field(default_factory=list)
    selected: dict[str, Fact] = _dc_field(default_factory=dict)

    def conflicts_as_dicts(self) -> list[dict]:
        return [c.as_dict() for c in self.conflicts]

    def invalid_as_dicts(self) -> list[dict]:
        return [f.as_dict() for f in self.invalid]


# Fields where a bare affirmative is the least informative value possible.
# TMS's lazy "כרטיס רשת אלחוטי: יש" cell ("Yes") outranked the title's
# precise standard on tier alone, so every board whose version was knowable
# still shipped "Yes" (the 2026-10-17 WiFi6E -> "WiFi" regression). A stable
# sort lifts a standard ("Wi-Fi 6E") above an affirmative; "No" is NOT an
# affirmative and keeps its tier position — a board that reports no wireless
# must never lose that to a title mention of Wi-Fi.
# Lighting's presence-only "Yes" likewise cannot establish RGB vs ARGB.
# Keep an explicit type ahead of that compatible, less informative claim.
_BARE_AFFIRMATIVE_FIELDS = frozenset({"wireless", "lighting", "led"})
_AFFIRMATIVE_VALUES = frozenset(
    {"yes", "y", "true", "1", "wifi", "wi-fi", "wireless", "\u05db\u05df",
     "\u05d9\u05e9"})

_PORT_FIELDS = {
    "case": {"front_usb"},
    "gpu": {"dp_outputs", "hdmi_outputs"},
    "motherboard": {"usb_ports", "onboard_video"},
}


def _bare_affirmative_rank(fact: "Fact") -> int:
    return 1 if str(fact.value).strip().lower() in _AFFIRMATIVE_VALUES else 0


def model_name_preference(fact: "Fact", *, category: str | None = None) -> int:
    """Sort key for the `model` field: 0 for a name, 1 for a part number.

    Kept as a named helper so the rule is greppable from values.py and the
    golden fixture that pinned the bug (model:cpu:ryzen79800x3d-tray).
    """
    from .values import looks_like_part_number

    # Non-CPU marketed model codes (NH-U12S, storage models, board codes)
    # can legitimately have the same shape as a part number. A shape-only
    # heuristic cannot demote a qualified source's model in those categories.
    if category not in (None, "cpu") and fact.tier < TIER_VENDOR:
        return 0
    return 1 if looks_like_part_number(fact.value) else 0


def model_number_preference(fact: "Fact") -> int:
    """Secondary key inside names: 0 when the name carries a model number.

    A vendor "דגם" row often prints the lineup instead of the model
    ("AMD Ryzen 9 Processor"), which then outranks the title's precise
    name ("Ryzen 9 9950X3D") on tier alone and ships a model with no
    model in it. A 3+-digit token is the line: "Ryzen 9" stays
    numberless (rightly — the 9 is the tier), "16GB"/"DDR5" stay
    numberless, while 9950/5070/13600 count.
    """
    return 0 if re.search(r"\d{3,}", str(fact.value or "")) else 1


def _fact_payload(fact: Fact) -> dict:
    payload = {"value": fact.value, "tier": fact.tier_name,
               "rank": fact.tier, "source": fact.source}
    if fact.listing_key is not None:
        payload["listing_key"] = fact.listing_key
    if fact.evidence is not None:
        payload["evidence"] = fact.evidence
    return payload


_SET_FIELDS = frozenset({"sockets", "part_numbers", "chipset_support", "storage_interface",
                         "connectors", "memory_speeds", "m2_slots", "external_power",
                         "mb_form_factors", "front_usb", "psu_support"})


def same_value(a, b, *, field: str | None = None) -> bool:
    """Strict equality, with unordered comparison only for declared set fields.

    Resolvers coerce units before merging. This helper never equates unknown
    with an explicit negative, reorders dimension/timing vectors, or rounds
    nearby measurements into the same fact.
    """
    if a is None or b is None:
        return a is None and b is None
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    if isinstance(a, (int, float)) or isinstance(b, (int, float)):
        try:
            return float(a) == float(b)
        except (TypeError, ValueError):
            return False
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same_value(a[key], b[key]) for key in a)
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        if field in _SET_FIELDS:
            return {_eq_key(value) for value in a} == {_eq_key(value) for value in b}
        return len(a) == len(b) and all(same_value(x, y) for x, y in zip(a, b))
    if isinstance(a, (dict, list, tuple)) or isinstance(b, (dict, list, tuple)):
        return False
    if field == "color" and isinstance(a, str) and isinstance(b, str) and "/" in a and "/" in b:
        def colours(value: str) -> set[str]:
            return {"gray" if token == "grey" else token
                    for token in (part.strip().casefold() for part in value.split("/")) if token}
        return colours(a) == colours(b)
    if field in ("model", "series"):
        # Hyphens between model words are formatting; words, suffixes, dots
        # and digits remain meaningful. No token-subset comparisons.
        return _model_key(a) == _model_key(b)
    # Whitespace is presentation, not content: "65 w" and "65W" are the same
    # claim, and treating them as different wrote a phantom conflict for every
    # product whose two sources spell the unit differently (the docstring has
    # promised this since the overhaul; Sep 2026 made the code match it).
    return _eq_key(a) == _eq_key(b)


def _eq_key(value) -> str:
    return re.sub(r"\s+", "", str(value)).lower()


def _model_key(value) -> str:
    return re.sub(r"[\s_-]+", " ", str(value).strip().lower())


def _rank(fact: Fact, order: int) -> tuple:
    # Lowest tier first; inside a tier, higher confidence first; then the
    # resolver's call order (stable and deterministic across runs).
    return (fact.tier, -fact.confidence, order)


def merge_facts(category: str | None, facts: dict[str, list[Fact]],
                *, run_validators: bool = True) -> MergeResult:
    """Merge per-field fact lists into one fixed-key spec sheet."""
    result = MergeResult(specs=schema.empty_specs(category))

    for name, candidates in facts.items():
        field = schema.field_map(category).get(name)
        if field is None:
            # A resolver emitted a key the schema does not own: drop it.
            for candidate in candidates:
                result.invalid.append(InvalidFact(
                    field=name, value=candidate.value, tier=candidate.tier_name,
                    source=candidate.source, reason="unknown field (not in schema)"))
            continue

        ordered = sorted(enumerate(candidates), key=lambda pair: _rank(pair[1], pair[0]))

        accepted: list[Fact] = []
        for _order, fact in ordered:
            if run_validators:
                from .validate import validate_fact

                reason = validate_fact(category, field, fact.value)
                if reason:
                    result.invalid.append(InvalidFact(
                        field=name, value=fact.value, tier=fact.tier_name,
                        source=fact.source, reason=reason,
                        listing_key=fact.listing_key, evidence=fact.evidence))
                    continue
            accepted.append(fact)

        if not accepted:
            continue

        # `model` is a name, not a code. When several sources answer, a value
        # that is really a manufacturer part number (Ivory's detail page keeps
        # the MPN in its "דגם" row: 100-1000001084WOF for a Ryzen 7 9800X3D)
        # must not outrank a real name just because it arrived at a higher
        # tier — that showed an MPN as the model AND flipped the product's
        # identity key. Stable sort: tier/confidence still order values of the
        # same kind, and a product whose only model value IS a part number
        # keeps it (nothing is dropped, the loser is recorded as a conflict).
        # CPU ordering codes are not model names. Other categories can market
        # code-shaped model names, so shape alone cannot demote qualified
        # evidence. Extra vendor/title digits never displace a qualified name.
        if name == "model" and len(accepted) > 1 and any(
                model_name_preference(fact, category=category) == 0 for fact in accepted):
            accepted.sort(key=lambda fact: (fact.tier != TIER_OVERRIDE,
                                            model_name_preference(fact, category=category),
                                            fact.tier >= TIER_VENDOR,
                                            model_number_preference(fact) if fact.tier >= TIER_VENDOR else 0))

        # A standard beats a bare "Yes" in the fields listed above (tier
        # order stays intact inside both groups; see _BARE_AFFIRMATIVE_FIELDS).
        if name in _BARE_AFFIRMATIVE_FIELDS and len(accepted) > 1:
            accepted.sort(key=lambda fact: (fact.tier != TIER_OVERRIDE,
                                            _bare_affirmative_rank(fact)))

        if name in _PORT_FIELDS.get(category or "", ()):
            # Listing filters and matching copies can fill a missing answer.
            # They cannot replace an original port observation.
            accepted.sort(key=lambda fact: fact.source in {"ivory:cut-label", "matching:computed"})

        if name == "height_mm" and category in {"cooler_air", "aio"}:
            def estimated_height(fact: Fact) -> bool:
                inputs = (fact.evidence or {}).get("inputs") or []
                return (fact.source == "ivory:cut-label"
                        or bool(inputs) and all(c["source"] == "ivory:cut-label" for c in inputs))
            accepted.sort(key=estimated_height)

        # GPU VRAM: a vendor page row can be wrong (Yahav listed 48GB on a
        # 96GB card whose title says 96GB; two of three vendors gave 12GB
        # for a 16GB RX 9070 XT while every title said 16GB). The explicit
        # "NNGB" in a title goes ahead of vendor cells, but never reference,
        # manufacturer, catalog or human evidence. Title witnesses still
        # enforce their independent-source requirements after this merge.
        if category == "gpu" and name == "memory_gb" and len(accepted) > 1:
            accepted.sort(key=lambda fact: (fact.tier >= TIER_VENDOR,
                                            fact.tier != TIER_TITLE if fact.tier >= TIER_VENDOR else False))

        winner = accepted[0]
        result.specs[name] = winner.value
        result.sources[name] = winner.tier_name
        result.selected[name] = winner

        for loser in accepted[1:]:
            if same_value(winner.value, loser.value, field=name):
                continue
            kind = "same_tier" if loser.tier == winner.tier else "cross_tier"
            result.conflicts.append(
                Conflict(field=name, kept=winner, dropped=loser, kind=kind))

    return result


def add_fact(facts: dict[str, list[Fact]], name: str, fact: Fact) -> None:
    """Helper for resolvers: append a Fact to the per-field list."""
    if fact.value is None:
        return
    facts.setdefault(name, []).append(fact)
