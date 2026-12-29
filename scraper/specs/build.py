"""
specs/build.py — orchestration: raw listings -> typed facts -> merged specs.

Two entry points:

- `build_listing_attributes(listing)` — per-listing pass, called from
  matching.enrich_listing(). Resolves tiers 1-3 for ONE listing and returns
  the derived `attributes` view, so matching keeps working unchanged.
- `build_product_specs(products, listings)` — product-level pass, called from
  normalize_and_match after match_listings(). Merges every offer's facts plus
  Tier-0 reference data and manual overrides into `product["specs"]`, applies
  cross-field validation, sets `spec_sources`, re-derives `attributes`, and
  returns the coverage report.

Order inside the product pass matters and is deliberate:
1. collect per-offer facts (tier 1-3) and the post-match bridge values;
2. provisional merge (no Tier 0) -> anchors + the legacy view;
3. reference matching with those anchors (plan §5), plus overrides;
4. final merge with all tiers -> the authoritative sheet, then the title
   witness (specs/witness.py) against the product's own titles;
5. cross-field checks, fill derived fields, projection to `attributes`.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import replace

from . import legacy, schema
from . import text as text_module
from . import witness
from .derive import infer_specs
from .merge import TIER_MANUFACTURER, TIER_OVERRIDE, TIER_REFERENCE, Fact, _fact_payload, merge_facts, same_value
from .resolvers import reference, title_parse, vendor_struct, weak_vendor
from .validate import cross_check, fill_derived, revalidate_derived

try:  # scraper/mfr is a sibling package; absent only when specs/ runs standalone
    from ..extract import store as extract_store
    from ..icecat import store as icecat_store
    from ..mfr import store as mfr_store
    from ..xref import store as xref_store
except ImportError:  # pragma: no cover
    extract_store = icecat_store = mfr_store = xref_store = None
try:
    from .. import qa_reporting
except ImportError:  # Script-path normalize
    import qa_reporting  # type: ignore[no-redef]

SOURCE_VERIFIED = "verified-answer"


def listing_text(listing: dict) -> str:
    """The text Tier-2 parses: match_text plus Ivory prose (same as before).

    Plus the RAW title when it carries anything cleaning removed: Hebrew
    is stripped by clean_text, so title rules with Hebrew branches
    (SODIMM laptop words, cooler גובה, accessories חברת/דגם) match them
    against text_input — which only works if the Hebrew reaches the
    parsers. Pure-Latin titles are already contained verbatim and are
    not duplicated.
    """
    meta = listing.get("vendor_meta") or {}
    text_value = listing.get("match_text") or text_module.clean_text(
        f"{listing.get('vendor_sku', '')} {listing.get('title_raw', '')}")
    extra = " ".join(
        str(meta[key]) for key in ("title", "description")
        if isinstance(meta.get(key), str)
    )
    if extra:
        text_value = f"{text_value} {text_module.clean_text(extra)}"
    raw_title = str(listing.get("title_raw") or "")
    if raw_title and raw_title not in text_value:
        text_value = f"{text_value} {raw_title}".strip()
    return text_value.strip()


def listing_facts(category: str | None, listing: dict,
                  gaps: dict[str, int] | None = None) -> dict[str, list[Fact]]:
    """Every tier 1-3 fact for one listing (gaps: vendor labels -> count)."""
    facts = vendor_struct.parse_vendor_struct(category, listing, gaps=gaps)
    for key, value in title_parse.parse_title(category, listing_text(listing)).items():
        facts.setdefault(key, []).extend(value)
    for key, value in weak_vendor.parse_weak(category, listing).items():
        facts.setdefault(key, []).extend(value)
    for key, value in vendor_struct.parse_listing_identity(category, listing).items():
        facts.setdefault(key, []).extend(value)
    witness.refine_chipset_suffix(category, facts)
    witness.refine_listing_rows(category, listing, facts)
    witness.resolve_cpu_packaging(category, listing, facts)
    return facts


def build_listing_attributes(listing: dict) -> dict:
    """Derived `attributes` view for one enriched listing (matching's input)."""
    category = listing.get("category_normalized") or ""
    facts = listing_facts(category, listing)
    merged = merge_facts(category, facts, run_validators=False)
    return legacy.to_attributes(category, merged.specs)


def reference_query(product: dict, specs: dict, category: str | None) -> str:
    """Cleanest available query text for a reference lookup."""
    if category in ("cpu", "gpu"):
        parts = (specs.get("manufacturer") or product.get("brand") or "",
                 specs.get("model") if category == "cpu" else specs.get("chipset"))
        combined = " ".join(str(part) for part in parts if part).strip()
        # A bare brand ("AMD", "Gigabyte") matches everything and nothing:
        # fall back to the canonical name unless we have a real model/chip.
        if len(combined.split()) >= 2:
            return combined
    return str(product.get("canonical_name") or "")


def _pckombo_facts(category: str | None, pckombo: dict,
                   known: dict | None = None) -> dict[str, list[Fact]]:
    """Exact-MPN reference facts from the PC Kombo dataset (Tier 0)."""
    specs = pckombo.get("specs") if isinstance(pckombo, dict) else None
    if not isinstance(specs, dict):
        return {}
    facts: dict[str, list[Fact]] = {}
    for key, value in vendor_struct.ingest_computed_attributes(category, specs).items():
        for fact in value:
            facts.setdefault(key, []).append(
                Fact(value=fact.value, tier=TIER_REFERENCE,
                      source="reference:pckombo", confidence=0.95))
    # An exact PN joins the item, not every erroneous fact in the external
    # sheet. Refuse the sheet when its physical anchors contradict facts we
    # already have (e.g. six P-cores misreported as total cores on 14400F).
    anchors = reference._anchors(str(category or ""), known or {})
    typed_specs = {key: values[0].value for key, values in facts.items() if values}
    if reference._anchor_check(str(category or ""), anchors, {"specs": typed_specs})[1]:
        return {}
    return facts


def _evidence_context(listings: list[dict]) -> dict:
    """Raw per-product text the explicit-negative rules (derive.py) read.

    `text` is every title plus every detail-row key and value, lowercased
    elsewhere by the regexes; `detail_rows` is the size of the BEST table, so
    "the page never mentions X" only counts when a full table was published.
    """
    chunks: list[str] = []
    titles: list[str] = []
    rows = 0
    for listing in listings:
        chunks.append(str(listing.get("title_raw") or ""))
        titles.append(str(listing.get("title_raw") or ""))
        detail = (listing.get("vendor_meta") or {}).get("detail_specs")
        if isinstance(detail, dict):
            rows = max(rows, len(detail))
            for key, value in detail.items():
                chunks.append(str(key))
                chunks.append(str(value))
    return {"text": " ".join(chunks), "title": " ".join(titles), "detail_rows": rows}


def _compact(value) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").lower())


def with_model_code(part_numbers, listings: list[dict]):
    """`part_numbers` plus the manufacturer's model code the offers carry.

    matching.manufacturer_model_code only sets `model_code` when the vendor
    printed it and it spells that listing's own retailer code, so this adds
    an identifier, never a guess. Appended (the first entry still drives the
    SKU line and `attributes.mpn`), only when every offer that has one names
    the same code, and only when no entry already spells it ("B650-AORUS-
    PRO-AX" already is "B650 AORUS PRO AX"). The spelling with the fewest
    separators wins so the value is stable run to run.
    """
    codes = {str(listing["model_code"]) for listing in listings
             if listing.get("model_code")}
    if not codes:
        return part_numbers
    keys = {re.sub(r"^gv(?=\w{3})", "", _compact(code)) for code in codes}
    if len(keys) != 1:
        return part_numbers
    code = min(codes, key=lambda v: (len(re.findall(r"[^A-Z0-9]", v)), v))
    current = list(part_numbers or [])
    if any(_compact(value) == _compact(code) for value in current):
        return part_numbers
    return current + [code]


def _extras(product: dict) -> dict:
    """Non-schema attribute keys worth carrying into the derived view."""
    allowed = ("bundle_only",)
    attributes = product.get("attributes") or {}
    return {key: attributes[key] for key in allowed if key in attributes}


def _identity_uncertain(product: dict) -> bool:
    """A caller's explicit uncertainty vetoes automatic spec resolution."""
    return bool(product.get("identity_uncertain"))


def _listing_evidence(fact: Fact, listing: dict, field: str, unit) -> Fact:
    key = listing.get("listing_key")
    evidence = fact.evidence
    if evidence:
        origin = f"{key}:{fact.source}"
        claim = {"origin": origin, "source_url": listing.get("url"), "meaning": field,
                 "unit": unit, "listed_mpn": listing.get("mpn"), **evidence}
        content = [claim.get("label"), claim.get("raw"), fact.value, origin]
        claim["fingerprint"] = hashlib.sha256(
            json.dumps(content, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
        evidence = claim
    return replace(fact, listing_key=key, evidence=evidence)


def _projection_evidence(fact: Fact, inputs: list[Fact], field: str) -> Fact:
    # Keep the matching bridge's rank. Its input observations remain the
    # witnesses, even if matching reformatted or combined their values.
    seen = [claim for claim in inputs if claim.listing_key]
    linked = [claim for claim in seen if same_value(claim.value, fact.value, field=field)]
    evidence = {"match_method": "projection",
                "inputs": [_fact_payload(claim) for claim in linked or seen]}
    return replace(fact, evidence=evidence)


def resolve_product_specs(category: str | None, facts: dict[str, list[Fact]],
                          per_listing: list[tuple[dict, dict[str, list[Fact]]]],
                          offers: list[dict], context: dict,
                          override_facts: dict[str, list[Fact]]):
    """Resolve a matched product from the source facts and a choice of overrides."""
    if override_facts:
        facts = dict(facts)
        for field, values in override_facts.items():
            facts[field] = facts.get(field, []) + values

    merged = merge_facts(category, facts)
    if "part_numbers" in merged.specs:
        merged.specs["part_numbers"] = with_model_code(
            merged.specs.get("part_numbers"), offers)
    # The product's own titles witness the merged value (audit 2026-11-10
    # F/G): two independent sources against it replace it, one flags it.
    issues, title_supported = witness.apply_title_witness(
        category, merged.specs, merged.sources, per_listing, facts)
    fill_derived(category, merged.specs, merged.sources)
    # cross_check FIRST, then inference. The order matters: a consistency
    # rule may null a contradictory value (a tray CPU that claims a bundled
    # cooler), and inference only ever fills nulls — running it before the
    # drop left those fields empty even though the rule that emptied them
    # implies the answer. Inference reads packaging/socket/etc., never the
    # fields cross_check drops, so nothing it writes is checked afterwards.
    issues.extend(cross_check(category, merged.specs, merged.sources,
                              title_supported=title_supported))
    derived_fields = infer_specs(
        category, merged.specs, merged.sources,
        context=context)
    # Inference is intentionally untrusted output: validate both its
    # individual values and any new cross-field relationships.
    issues.extend(revalidate_derived(
        category, merged.specs, merged.sources))
    # Derived values face the titles too (review 2, 2026-11-12): the first
    # witness pass ran before inference filled them. Only the fields a
    # rule wrote are re-checked, so a merged value is witnessed once.
    if derived_fields:
        more, supported_now = witness.apply_title_witness(
            category, merged.specs, merged.sources, per_listing, facts,
            only=set(derived_fields))
        issues.extend(more)
        title_supported |= supported_now
    issues.extend(cross_check(category, merged.specs, merged.sources,
                              title_supported=title_supported))
    return merged, issues, derived_fields


def restore_verified(category: str | None, facts: dict[str, list[Fact]], merged, answers: dict,
                     override_facts: dict[str, list[Fact]]) -> bool:
    """Put back human-verified values that the current sources drifted away from.

    A source that already agrees keeps its own provenance. A manufacturer that
    disagrees is new evidence for a reviewer, so its value stays and the
    departure is reported (`qa_reporting.reconcile`).
    """
    restored = False
    for field, value in answers.items():
        if (field in override_facts or same_value(merged.specs.get(field), value, field=field)
                or any(fact.tier == TIER_MANUFACTURER for fact in facts.get(field, []))):
            continue
        facts[field] = [*facts.get(field, []), Fact(value=value, tier=TIER_OVERRIDE,
                                                    source=SOURCE_VERIFIED, confidence=1.0)]
        restored = True
    return restored


def record_product_specs(product: dict, merged, issues: list[dict], offers: list[dict],
                         ref_info: dict, label_gaps: dict[str, int], report) -> None:
    category = product.get("category")
    product["specs"] = merged.specs
    product["spec_sources"] = merged.sources
    product["attributes"] = legacy.to_attributes(
        category, merged.specs, passthrough=_extras(product))
    # The reference sidecars are redundant now: their facts are merged.
    product.pop("pcpartdb", None)
    product.pop("pckombo", None)

    report.add_product(
        product_id=str(product.get("product_id") or ""),
        category=category,
        specs=merged.specs,
        sources=merged.sources,
        conflicts=merged.conflicts_as_dicts(),
        invalid=merged.invalid_as_dicts(),
        reference=ref_info,
        issues=issues,
        identity_uncertain=_identity_uncertain(product),
        listing_identifiers={listing["listing_key"]: {
            _compact(listing[key]) for key in ("mpn", "vendor_sku") if listing.get(key)
        } for listing in offers if listing.get("listing_key")},
        selected_evidence={field: _fact_payload(fact) for field, fact in merged.selected.items()
                           if fact.evidence and fact.evidence.get("match_method") != "projection"
                           and merged.sources.get(field) == fact.tier_name
                           and same_value(merged.specs.get(field), fact.value, field=field)},
        label_gaps=[{"label": label, "count": count} for label, count
                    in sorted(label_gaps.items(), key=lambda item: -item[1])],
    )


def build_product_specs(products: list[dict], listings: list[dict] | None = None,
                        *, report=None, verbose: bool = True,
                        overrides: dict | None = None, capture=None) -> dict:
    """Merge and validate specs for every product (mutates `products`)."""
    from .report import CoverageReport

    if report is None:
        report = CoverageReport()
    vendor_struct.SCHEMA_MISSES.clear()

    by_product: dict[str, list[dict]] = {}
    for listing in listings or []:
        product_id = listing.get("product_id")
        if product_id:
            by_product.setdefault(str(product_id), []).append(listing)

    derived_total = 0
    answers = qa_reporting.verified_answers(products, qa_reporting.read_decisions())

    for product in products:
        category = product.get("category")
        facts: dict[str, list[Fact]] = {}
        fields = schema.field_map(category)

        label_gaps: dict[str, int] = {}
        per_listing: list[tuple[dict, dict[str, list[Fact]]]] = []
        for listing in by_product.get(str(product.get("product_id")), []):
            own = listing_facts(category, listing, gaps=label_gaps)
            if category == "storage":
                # Detail prose may fill compatibility specs without becoming a
                # matching axis or getting promoted by the computed bridge.
                for key, value in weak_vendor.storage_note_facts(listing).items():
                    own.setdefault(key, []).extend(value)
            if listing.get("listing_key"):
                own = {key: [_listing_evidence(fact, listing, key, fields[key].unit)
                             for fact in observations]
                       for key, observations in own.items()}
            per_listing.append((listing, own))
            for key, value in own.items():
                facts.setdefault(key, []).extend(value)

        # Post-match bridge: `attributes` computed during matching (brand,
        # model, mpn, accessory_type, product-level merges).
        for key, value in vendor_struct.ingest_computed_attributes(
                category, product.get("attributes")).items():
            inputs = facts.setdefault(key, [])
            inputs.extend([_projection_evidence(fact, inputs, key) for fact in value])

        provisional = merge_facts(category, facts).specs
        offers = by_product.get(str(product.get("product_id")), [])
        if "part_numbers" in provisional:
            provisional["part_numbers"] = with_model_code(
                provisional.get("part_numbers"), offers)

        # Tier 0 — anchor-verified reference row + exact-MPN PC Kombo specs.
        query = reference_query(product, provisional, category)
        match = reference.match_reference_row(category, query, provisional)
        reference_row, score, method = match or (None, None, None)
        if reference_row is not None:
            confidence = min(1.0, float(score or 0) / 100.0)
            for key, value in reference.reference_facts(
                    category, reference_row, confidence, method, facts).items():
                facts.setdefault(key, []).extend(value)
        reference_anchors = merge_facts(category, facts).specs
        for key, value in _pckombo_facts(
                category, product.get("pckombo") or {}, reference_anchors).items():
            facts.setdefault(key, []).extend(value)

        # Tier 0.5 - the brand's own product page (data/mfr/<brand>.json).
        # Join on the product brand matching computed, not the provisional
        # manufacturer spec: a vendor detail row can name the chip maker
        # (AMD/Intel) in that column, which would miss the board maker's page.
        join_brand = product.get("brand") or provisional.get("manufacturer")
        if mfr_store is not None:
            for key, value in mfr_store.facts_for(
                    category, join_brand,
                    provisional.get("part_numbers"), product.get("canonical_name")).items():
                facts.setdefault(key, []).extend(value)

        # Tier 0.75 - the brand's sheet as Open Icecat syndicates it.
        if icecat_store is not None:
            for key, value in icecat_store.facts_for(
                    category, join_brand,
                    provisional.get("part_numbers")).items():
                facts.setdefault(key, []).extend(value)

        # Tier 1 - foreign retailers' spec tables (scraper/xref), exact MPN/EAN.
        if xref_store is not None:
            for key, value in xref_store.facts_for(
                    category, join_brand,
                    provisional.get("part_numbers")).items():
                facts.setdefault(key, []).extend(value)

        # Tier 1.5 - verified AI extraction from this product's own listing text.
        if extract_store is not None:
            for key, value in extract_store.facts_for(
                    product.get("product_id"), category, offers).items():
                facts.setdefault(key, []).extend(value)

        ref_info = {"matched": reference_row is not None, "method": method,
                    "score": round(score, 1) if score is not None else None,
                    "name": (reference_row or {}).get("name")}
        context = _evidence_context(offers)
        if capture is not None:
            routes = tuple(reference.override_routes(product, overrides=overrides))
            override_facts = reference.override_facts(category, routes[0].entry) if routes else {}
            if routes:
                capture(product.copy(), routes, facts, per_listing, offers, context, ref_info, label_gaps)
        elif overrides is not None:
            _, entry = reference.override_entry_for(product, overrides=overrides)
            override_facts = reference.override_facts(category, entry)
        else:
            override_facts = reference.overrides_for(product)
        merged, issues, derived_fields = resolve_product_specs(
            category, facts, per_listing, offers, context, override_facts)
        if restore_verified(category, facts, merged, answers.get(str(product.get("product_id")), {}),
                            override_facts):
            merged, issues, derived_fields = resolve_product_specs(
                category, facts, per_listing, offers, context, override_facts)
        derived_total += len(derived_fields)

        record_product_specs(product, merged, issues, offers, ref_info, label_gaps, report)

    report.schema_misses = [
        {"category": category, "field": field, "value": value, "count": count}
        for (category, field, value), count in sorted(vendor_struct.SCHEMA_MISSES.items())]
    if verbose:
        report.print_summary()
        if derived_total:
            print(f"[specs] {derived_total} field(s) filled by rule-based "
                  "inference (source=derived:<rule>)")
    return report.to_dict()
