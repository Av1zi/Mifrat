"""
specs/golden/check_golden.py — assert the pipeline's output matches hand-verified
specs (plan Phase 5).

The repo has no test framework by design (see PROJECT_OVERVIEW §11), so this is a
plain script:

    python -m scraper.specs.golden.check_golden            # after a normalize run
    python -m scraper.specs.golden.check_golden --catalog path/to/catalog.json

It reads data/catalog.json, resolves each fixture to a product and compares:

- `expect`           — always asserted (title/vendor-sourced facts).
- `expect_reference` — asserted only when the optional pcpartdb index exists,
                       because Tier 0 is off by design without it.
- `expect_null`      — the field MUST be unknown (null or absent). This pins a
                       wrong value as a regression: an air cooler must never
                       claim `water_cooled` / `radiator_size_mm`, a 2 TB drive
                       must never claim `capacity_gb: 2`.

Resolution — a fixture's `product_id` is derived from whichever vendor listings
exist on the day, so it churns. A case therefore carries optional `anchors`
(the listing keys, part numbers and model it was verified against). The lookup
is:

1. the fixture's own `product_id`, if it is in the catalog — and then ONLY it,
   because a live product whose values changed is a regression, not churn;
2. otherwise a reviewed successor in `anchors.ids` that the catalog aliases
   to and all surviving listing anchors agree on, with a part number asserted;
3. otherwise `anchors.ids`;
4. otherwise products owning an `anchors.listing_keys` entry;
5. otherwise products whose `specs.part_numbers` match an anchor / an
   `expect.part_numbers` entry (same category);
6. otherwise products matching `anchors.manufacturer` + `anchors.models`
   (same category).

`expect.part_numbers` is a CONTAINMENT assertion, never equality: a product may
gain a manufacturer model code (`specs.build.with_model_code`), and an extra
alias is not a regression.

Exit codes
----------
0  every case resolved by its own product id or a reviewed successor,
   and every assertion held.
2  no wrong value anywhere, but identity churn was visible: a case resolved
   through an anchor, or a case has no product at all (within the missing
   budget). The catalog still publishes; the workflow turns this into a
   warning annotation.
1  a resolved case has a wrong value, missing cases exceed the budget, a
   category with two or more fixtures lost all of them, or the catalog
   population collapsed. A singleton category's case is an ordinary missing
   case: the population guard, not the fixture count, is what catches a real
   category collapse.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from .. import schema

ROOT = Path(__file__).resolve().parent.parent.parent.parent
FIXTURES_PATH = Path(__file__).resolve().parent / "fixtures.json"
DEFAULT_CATALOG = ROOT / "data" / "catalog.json"
INDEX_PATH = ROOT / "data" / "pcpartdb" / "index.json"

EXIT_OK = 0
EXIT_FAIL = 1
EXIT_CHURN = 2

# A vanished product is churn; a vanished quarter of the fixtures is a matching
# collapse. max(2, 25%) means three of the current 13 cases can go missing
# before the gate goes red — the old behaviour (fail on the first one) is what
# blocked deploys; the old "delete the case" behaviour is what silently
# unpinned the socket-list rule. Both are worse than a bounded budget.
MISSING_BUDGET_RATIO = 0.25
MISSING_BUDGET_FLOOR = 2
# Population guard (only with --baseline). Matched against the previously
# committed catalog, so no extra state is needed. vendor stale-forwarding keeps
# a normal day well inside these numbers.
POPULATION_CATEGORY_DROP = 0.15
POPULATION_TOTAL_DROP = 0.10
POPULATION_MIN_CATEGORY = 10
POPULATION_MIN_TOTAL = 100

# `--update-anchors` writes what it sees. Running it against a catalog that is
# days old records anchors that are already gone (the gate then "repairs" into
# another skip), so refuse an old catalog unless --force.
CATALOG_MAX_AGE_DAYS = 3


# --------------------------------------------------------------------------
# Normalization
# --------------------------------------------------------------------------


def part_key(value: object) -> str:
    """Same key shape as matching.mpn_part_key (compact + Gigabyte GV strip).

    Duplicated rather than imported so the gate keeps its light dependency set
    (`..schema` only); scripts/check_golden_resolution.py asserts parity against
    the real function.
    """
    key = re.sub(r"[^a-z0-9]+", "", str(value or "").lower())
    if len(key) > 5 and key.startswith("gv"):
        rest = key[2:]
        if len(rest) >= 3 and re.search(r"\d", rest):
            return rest
    return key


def _case_label(case: dict) -> str:
    return str(case.get("product_id") or case.get("name") or "<unnamed case>")


# --------------------------------------------------------------------------
# Indexes and resolution
# --------------------------------------------------------------------------


@dataclass
class Indexes:
    by_id: dict[str, dict] = field(default_factory=dict)
    by_listing: dict[str, list[dict]] = field(default_factory=dict)
    by_part: dict[tuple[str, str], list[dict]] = field(default_factory=dict)
    by_model: dict[tuple[str, str, str], list[dict]] = field(default_factory=dict)
    aliases: dict[str, str] = field(default_factory=dict)


def build_indexes(catalog: dict) -> Indexes:
    indexes = Indexes(aliases=catalog.get("pid_aliases") or {})
    for product in catalog.get("products") or []:
        product_id = str(product.get("product_id") or "")
        if not product_id:
            continue
        indexes.by_id[product_id] = product
        category = str(product.get("category") or "")
        specs = product.get("specs") or {}

        for offer in product.get("offers") or []:
            key = offer.get("listing_key")
            if key:
                indexes.by_listing.setdefault(str(key), []).append(product)

        for value in specs.get("part_numbers") or []:
            key = part_key(value)
            if key:
                indexes.by_part.setdefault((category, key), []).append(product)

        model = specs.get("model") or product.get("model")
        manufacturer = specs.get("manufacturer")
        if model and manufacturer:
            indexes.by_model.setdefault(
                (category, part_key(manufacturer), part_key(model)), []
            ).append(product)
    return indexes


def _dedupe(products: list[dict]) -> list[dict]:
    seen: set[str] = set()
    ordered: list[dict] = []
    for product in products:
        key = str(product.get("product_id"))
        if key and key not in seen:
            seen.add(key)
            ordered.append(product)
    return ordered


def resolve_case(case: dict, indexes: Indexes) -> tuple[list[dict], str]:
    """Resolve a live id, reviewed successor, or fallback anchors in order."""
    primary_id = str(case.get("product_id") or "")
    primary = indexes.by_id.get(primary_id)
    if primary is not None:
        return [primary], "primary"

    anchors = case.get("anchors") or {}
    category = str(case.get("category") or "")

    # Fallback levels, most specific first, and the FIRST one that finds anything
    # wins (the "otherwise" in the module docstring). Pooling them let the
    # loosest level, manufacturer + model name, pull in the sibling colour or
    # size of the same model (Flare X5 black + white, Vi550 2TB + 512GB,
    # Frame 4000D white + black), so a case resolved by its own listing keys
    # still read as "2 candidates" and could never be re-anchored.
    def by_ids() -> list[dict]:
        return [p for p in (indexes.by_id.get(str(i)) for i in anchors.get("ids") or [])
                if p is not None]

    def by_listings() -> list[dict]:
        found: list[dict] = []
        for listing_key in anchors.get("listing_keys") or []:
            found.extend(indexes.by_listing.get(str(listing_key), []))
        return found

    def by_parts() -> list[dict]:
        part_anchors = list(anchors.get("part_numbers") or [])
        part_anchors += list((case.get("expect") or {}).get("part_numbers") or [])
        found: list[dict] = []
        for value in part_anchors:
            key = part_key(value)
            if key:
                found.extend(indexes.by_part.get((category, key), []))
        return found

    def by_models() -> list[dict]:
        manufacturer = anchors.get("manufacturer")
        found: list[dict] = []
        if manufacturer:
            for model in anchors.get("models") or []:
                found.extend(indexes.by_model.get(
                    (category, part_key(manufacturer), part_key(model)), []))
        return found

    successor_id = indexes.aliases.get(primary_id)
    successor = indexes.by_id.get(successor_id or "")
    if (successor is not None and successor_id in (anchors.get("ids") or [])
            and part_key_set((case.get("expect") or {}).get("part_numbers"))
            and _dedupe(by_listings()) == [successor]):
        return [successor], "reviewed_successor"

    for level in (by_ids, by_listings, by_parts, by_models):
        found = _dedupe(level())
        if found:
            return found, "anchors"
    return [], "anchors"


# --------------------------------------------------------------------------
# Assertions
# --------------------------------------------------------------------------


def _field_problems(label: str, product: dict, field_name: str, expected) -> list[str]:
    specs = product.get("specs") or {}
    actual = specs.get(field_name)

    if field_name == "part_numbers" and isinstance(expected, list):
        present = part_key_set(actual)
        missing = [value for value in expected if part_key(value) not in present]
        if missing:
            return [
                f"{label}: part_numbers missing {missing!r}, got {actual!r}"
            ]
        return []

    if actual != expected:
        return [f"{label}: {field_name} = {actual!r}, expected {expected!r}"]
    return []


def part_key_set(values) -> set[str]:
    if not isinstance(values, list):
        return set()
    return {part_key(value) for value in values if part_key(value)}


def evaluate(case: dict, product: dict, have_reference: bool) -> list[str]:
    label = _case_label(case)
    problems: list[str] = []

    if case.get("category") and product.get("category") != case["category"]:
        problems.append(
            f"{label}: category {product.get('category')!r} != {case['category']!r}"
        )

    for field_name, expected in (case.get("expect") or {}).items():
        problems.extend(_field_problems(label, product, field_name, expected))

    if have_reference:
        for field_name, expected in (case.get("expect_reference") or {}).items():
            problems.extend(_field_problems(label, product, field_name, expected))

    specs = product.get("specs") or {}
    for field_name in case.get("expect_null") or []:
        actual = specs.get(field_name)
        if actual is not None:
            problems.append(
                f"{label}: {field_name} should be unknown, got {actual!r}"
            )

    return problems


def count_assertions(case: dict, have_reference: bool) -> int:
    total = len(case.get("expect") or {})
    if have_reference:
        total += len(case.get("expect_reference") or {})
    total += len(case.get("expect_null") or [])
    return total


# --------------------------------------------------------------------------
# Population guard
# --------------------------------------------------------------------------


def moved_products(catalog: dict, baseline: dict) -> list[str]:
    """Products whose id changed but whose listing is the same as before."""
    fresh_by_listing: dict[str, dict] = {}
    for product in catalog.get("products") or []:
        for offer in product.get("offers") or []:
            key = offer.get("listing_key")
            if key:
                fresh_by_listing[str(key)] = product

    moved: list[str] = []
    for product in baseline.get("products") or []:
        old = str(product.get("product_id") or "")
        for offer in product.get("offers") or []:
            key = offer.get("listing_key")
            if not key:
                continue
            match = fresh_by_listing.get(str(key))
            if match is None:
                continue
            new = str(match.get("product_id") or "")
            if new and new != old:
                moved.append(f"{old} -> {new}")
            break
    return moved


def _listing_vendor(key: str) -> str:
    name = key.split(":", 1)[0]
    return "onepc" if name == "1pc" else name


def population_pause_losses(catalog: dict, baseline: dict) -> Counter[str]:
    """Count products whose every offer aged out during a reviewed pause."""
    from scraper.night import STALE_LOOKBACK_DAYS, scrape_night
    from scraper.ops.registry import VENDORS

    paused = {name for name in (catalog.get("skipped_vendors") or [])
              if name in VENDORS and VENDORS[name].paused}
    raw_keys = catalog.get("source_listing_keys")
    if not paused or not isinstance(raw_keys, list):
        return Counter()
    try:
        cutoff = scrape_night(datetime.fromisoformat(catalog["generated_at"])) - timedelta(days=STALE_LOOKBACK_DAYS)
    except (KeyError, TypeError, ValueError):
        return Counter()

    # A skip by itself could be a missing input. Verify the previous snapshot
    # actually aged out, and that no listing made it through either boundary.
    paused.difference_update(_listing_vendor(str(key)) for key in raw_keys)
    paused.difference_update(_listing_vendor(row.get("listing_key") or "")
                             for row in catalog.get("listings") or [])
    previous = {name: [] for name in paused}
    for row in baseline.get("listings") or []:
        vendor = _listing_vendor(row.get("listing_key") or "")
        if vendor in previous:
            previous[vendor].append(row)

    expired_keys = set()
    for rows in previous.values():
        if not rows:
            continue
        try:
            newest = max(date.fromisoformat(row["last_seen"]) for row in rows)
        except (KeyError, TypeError, ValueError):
            continue
        if newest < cutoff:
            expired_keys.update(row["listing_key"] for row in rows)

    current_ids = {product.get("product_id") for product in catalog.get("products") or []}
    losses: Counter[str] = Counter()
    for product in baseline.get("products") or []:
        if product.get("product_id") in current_ids:
            continue
        keys = {offer.get("listing_key") for offer in product.get("offers") or []}
        if keys and keys <= expired_keys:
            losses[str(product.get("category") or "")] += 1
    return losses


def population_source_losses(catalog: dict, baseline: dict) -> Counter:
    # A product whose listings all disappeared from an otherwise healthy
    # vendor input is source churn, not a matcher collapsing surviving rows.
    # Never excuse missing evidence, an empty category, or an overall collapse.
    # The source loss is still reported separately as a quality warning.
    # Record at the raw-loader boundary, before filters/enrichment/matching.
    # Normalizer-dropped rows must never be excused as source disappearance.
    source_keys = catalog.get("source_listing_keys")
    if not isinstance(source_keys, list):
        return Counter()
    live_keys = {str(key) for key in source_keys}
    fresh_vendor = Counter(_listing_vendor(key) for key in live_keys)
    old_keys = {str(r.get("listing_key")) for r in baseline.get("listings") or [] if r.get("listing_key")}
    old_vendor = Counter(_listing_vendor(key) for key in old_keys)
    from scraper.ops.lifecycle import SUSPECT_SHARE
    from scraper.ops.registry import VENDORS
    healthy = {name for name, count in old_vendor.items()
               if name in VENDORS and count and
               fresh_vendor[name] >= max(VENDORS[name].min_rows, count * SUSPECT_SHARE)}
    source_losses = Counter()
    for product in baseline.get("products") or []:
        keys = {str(o.get("listing_key")) for o in product.get("offers") or [] if o.get("listing_key")}
        if keys and not keys & live_keys and all(_listing_vendor(key) in healthy for key in keys):
            source_losses[str(product.get("category") or "")] += 1
    return source_losses


def population_problems(catalog: dict, baseline: dict) -> list[str]:
    problems: list[str] = []
    fresh_counts = Counter(
        str(p.get("category") or "") for p in catalog.get("products") or []
    )
    base_counts = Counter(
        str(p.get("category") or "") for p in baseline.get("products") or []
    )
    pause_losses = population_pause_losses(catalog, baseline)
    source_losses = population_source_losses(catalog, baseline) + pause_losses

    for category, before in base_counts.items():
        after = fresh_counts.get(category, 0)
        if before < POPULATION_MIN_CATEGORY:
            continue
        expected = before - source_losses[category] if after else before
        if after < expected * (1 - POPULATION_CATEGORY_DROP):
            problems.append(
                f"category {category!r}: {before} -> {after} products "
                f"(drop > {POPULATION_CATEGORY_DROP:.0%} after "
                f"{source_losses[category]} source-absent products; matching collapse?)"
            )

    before_total = sum(base_counts.values())
    after_total = sum(fresh_counts.values())
    expired = sum(pause_losses.values())
    if before_total >= POPULATION_MIN_TOTAL and after_total < (
        (before_total - expired) * (1 - POPULATION_TOTAL_DROP)
    ):
        adjustment = f" after {expired} products from expired paused snapshots" if expired else ""
        problems.append(
            f"catalog: {before_total} -> {after_total} products "
            f"(drop > {POPULATION_TOTAL_DROP:.0%}{adjustment}; matching collapse?)"
        )
    return problems


# --------------------------------------------------------------------------
# The check
# --------------------------------------------------------------------------


@dataclass
class Result:
    total: int = 0
    checked: int = 0
    resolved: int = 0
    failures: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    churned: list[str] = field(default_factory=list)
    moved: list[str] = field(default_factory=list)
    budget: int = 0

    @property
    def exit_code(self) -> int:
        if self.failures:
            return EXIT_FAIL
        if self.missing or self.churned:
            return EXIT_CHURN
        return EXIT_OK


def missing_budget(total_cases: int) -> int:
    return max(MISSING_BUDGET_FLOOR, round(total_cases * MISSING_BUDGET_RATIO))


def check(
    catalog: dict,
    fixtures: dict,
    have_reference: bool,
    *,
    strict: bool = False,
    baseline: dict | None = None,
) -> Result:
    result = Result()
    cases = list(fixtures.get("cases") or [])
    result.total = len(cases)
    result.budget = missing_budget(result.total)
    indexes = build_indexes(catalog)

    missing_cases: list[dict] = []
    for case in cases:
        label = _case_label(case)
        candidates, mode = resolve_case(case, indexes)

        if not candidates:
            missing_cases.append(case)
            result.missing.append(f"{label} ({case.get('name')})")
            continue

        result.checked += count_assertions(case, have_reference)

        if mode in {"primary", "reviewed_successor"}:
            problems = evaluate(case, candidates[0], have_reference)
            if problems:
                result.failures.extend(problems)
            else:
                result.resolved += 1
            continue

        evaluated = [
            (product, evaluate(case, product, have_reference))
            for product in candidates
        ]
        winner = next(
            (product for product, problems in evaluated if not problems), None
        )
        if winner is not None:
            result.resolved += 1
            result.churned.append(label)
            result.warnings.append(
                f"{label} ({case.get('name')}): its product id is gone; an anchor "
                f"still resolves it to {winner.get('product_id')}"
            )
            continue

        best, best_problems = min(evaluated, key=lambda item: len(item[1]))
        others = [
            str(product.get("product_id"))
            for product in candidates
            if product is not best
        ]
        result.failures.extend(best_problems)
        context = f" (other candidates: {', '.join(others)})" if others else ""
        result.failures.append(
            f"{label}: {len(candidates)} candidate(s), none matched{context}"
        )

    if strict and missing_cases:
        result.failures.append(
            f"strict: {len(missing_cases)} case(s) have no product in the catalog"
        )
    elif len(missing_cases) > result.budget:
        result.failures.append(
            f"{len(missing_cases)} case(s) no longer resolvable, "
            f"budget is {result.budget}"
        )

    missing_ids = {id(case) for case in missing_cases}
    by_category: dict[str, list[dict]] = {}
    for case in cases:
        by_category.setdefault(str(case.get("category") or ""), []).append(case)
    for category, group in by_category.items():
        if len(group) >= 2 and all(id(case) in missing_ids for case in group):
            result.failures.append(
                f"category {category!r}: all {len(group)} fixture(s) are missing "
                "(matching collapse?)"
            )

    if baseline is not None:
        result.failures.extend(population_problems(catalog, baseline))
        result.moved = moved_products(catalog, baseline)

    return result


# --------------------------------------------------------------------------
# Reporting
# --------------------------------------------------------------------------


def report(result: Result, have_reference: bool) -> None:
    for warning in result.warnings:
        print(f"[golden] warn: {warning}")

    if result.moved:
        print(
            f"[golden] note: {len(result.moved)} product(s) were re-keyed "
            "since the previous catalog"
        )
        for line in result.moved[:5]:
            print(f"  - {line}")
        if len(result.moved) > 5:
            print(f"  - ... and {len(result.moved) - 5} more")

    if result.missing:
        print(
            f"[golden] {len(result.missing)} of {result.total} case(s) have no "
            f"product in the catalog (budget {result.budget}):"
        )
        for item in result.missing:
            print(f"  - {item}")
        print(
            "[golden] action: run `python -m scraper.specs.golden.check_golden "
            "--update-anchors --apply` against a fresh normalize run to refresh "
            "anchors, or retire the case with a `_pins` note if the product left."
        )

    if result.failures:
        print(
            f"[golden] FAIL — {len(result.failures)} mismatch(es) over "
            f"{result.total} cases:"
        )
        for failure in result.failures:
            print(f"  - {failure}")
        return

    verdict = "pass" if result.exit_code == EXIT_OK else "pass (identity churn)"
    tier_note = "" if have_reference else " (Tier-0 checks skipped)"
    skipped = f", {len(result.missing)} skipped" if result.missing else ""
    print(
        f"[golden] {verdict} — {result.checked} assertions over "
        f"{result.resolved} product(s){skipped}{tier_note}"
    )
    if result.churned:
        print(
            f"[golden] {len(result.churned)} case(s) resolved through an anchor "
            "(identity churn, not a failure)"
        )


def annotate(result: Result) -> None:
    """GitHub Actions annotations, so skips are visible in the run summary."""
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    for warning in result.warnings:
        print(f"::warning::{warning}")
    for item in result.missing:
        print(f"::warning::golden fixture no longer resolvable: {item}")
    for failure in result.failures:
        print(f"::error::{failure}")


def write_step_summary(result: Result) -> None:
    """A job-summary table, so a permanently yellow gate is not just log noise."""
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    churned = len(result.churned)
    own_id = max(0, result.resolved - churned)
    verdict = {
        EXIT_OK: "pass",
        EXIT_CHURN: "pass (identity churn)",
        EXIT_FAIL: "FAIL",
    }.get(result.exit_code, "FAIL")
    lines = [
        "### Golden spec fixtures",
        "",
        f"**{verdict}** — {result.checked} assertions over {result.resolved} "
        f"product(s), {result.total} case(s).",
        "",
        "| | count |",
        "| :--- | ---: |",
        f"| resolved by own product id | {own_id} |",
        f"| resolved through an anchor (re-keyed) | {churned} |",
        f"| no product at all (budget {result.budget}) | {len(result.missing)} |",
        f"| products re-keyed since the baseline | {len(result.moved)} |",
    ]
    if result.missing:
        lines += ["", "**Missing cases**", ""]
        lines += [f"- {item}" for item in result.missing]
        lines += [
            "",
            "Repair: `python -m scraper.specs.golden.check_golden "
            "--update-anchors --apply` after a normalize run, or retire the case "
            "with a `_pins` note.",
        ]
    if result.failures:
        lines += ["", "**Failures**", ""]
        lines += [f"- {failure}" for failure in result.failures[:20]]
    try:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
    except OSError:
        pass


# --------------------------------------------------------------------------
# Anchor maintenance
# --------------------------------------------------------------------------


def _anchor_payload(case: dict, product: dict, previous_id: str = "") -> dict:
    """Anchors are append-only evidence: never drop a stale key or id."""
    specs = product.get("specs") or {}
    current = str(product.get("product_id") or "")
    old = case.get("anchors") or {}

    ids = [current]
    seen_ids = {current}
    if previous_id and previous_id not in seen_ids:
        seen_ids.add(previous_id)
        ids.append(previous_id)
    for value in old.get("ids") or []:
        text = str(value)
        if text not in seen_ids:
            seen_ids.add(text)
            ids.append(text)

    listing_keys = {
        str(value) for value in old.get("listing_keys") or [] if value
    }
    listing_keys.update(
        str(offer.get("listing_key"))
        for offer in product.get("offers") or []
        if offer.get("listing_key")
    )

    part_numbers: list[str] = []
    seen_parts: set[str] = set()
    for value in list(old.get("part_numbers") or []) + list(
        specs.get("part_numbers") or []
    ):
        key = part_key(value)
        if key and key not in seen_parts:
            seen_parts.add(key)
            part_numbers.append(str(value))

    payload: dict = {
        "ids": ids,
        "listing_keys": sorted(listing_keys),
        "part_numbers": part_numbers,
    }

    manufacturer = specs.get("manufacturer")
    model = specs.get("model") or product.get("model")
    if manufacturer and model:
        payload["manufacturer"] = str(manufacturer)
        models = [str(model)]
        models.extend(
            str(value)
            for value in old.get("models") or []
            if part_key(value) != part_key(model)
        )
        payload["models"] = models
    return payload


def catalog_age(catalog: dict) -> timedelta | None:
    """How long ago the catalog was built; None when it cannot be read."""
    generated = catalog.get("generated_at")
    if not isinstance(generated, str):
        return None
    try:
        stamp = datetime.fromisoformat(generated.replace("Z", "+00:00"))
    except ValueError:
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - stamp


def update_anchors(
    catalog: dict,
    fixtures: dict,
    fixtures_path: Path,
    have_reference: bool,
    apply: bool,
    force: bool = False,
) -> int:
    age = catalog_age(catalog)
    if not force and (age is None or age > timedelta(days=CATALOG_MAX_AGE_DAYS)):
        if age is None:
            reason = "its generated_at is missing or unreadable"
        else:
            reason = (
                f"the catalog is {age.total_seconds() / 86400:.1f} days old "
                f"(generated_at {catalog.get('generated_at')})"
            )
        print(
            f"[golden] refuse: anchors written from an old catalog are stale too "
            f"— {reason}. Normalize first, or pass --force."
        )
        return EXIT_FAIL

    indexes = build_indexes(catalog)
    changed = 0
    untouched = 0

    for case in fixtures.get("cases") or []:
        label = _case_label(case)
        candidates, mode = resolve_case(case, indexes)
        if mode == "reviewed_successor":
            # Its stable fixture already accepts this exact identity. Rewriting
            # the primary whenever an offer returns would just flip it back.
            untouched += 1
            continue
        if len(candidates) != 1:
            print(
                f"[golden] {label}: left untouched "
                f"({len(candidates)} candidate(s) in this catalog)"
            )
            untouched += 1
            continue

        product = candidates[0]
        problems = evaluate(case, product, have_reference)
        if problems:
            print(
                f"[golden] {label}: left untouched — the case fails its own "
                f"expectations ({problems[0]})"
            )
            untouched += 1
            continue

        before = json.dumps(
            {"product_id": case.get("product_id"), "anchors": case.get("anchors")},
            sort_keys=True,
        )
        previous_id = str(case.get("product_id") or "")
        case["product_id"] = str(product.get("product_id") or "")
        case["anchors"] = _anchor_payload(case, product, previous_id)
        after = json.dumps(
            {"product_id": case.get("product_id"), "anchors": case.get("anchors")},
            sort_keys=True,
        )
        if before == after:
            print(f"[golden] {label}: unchanged")
            continue

        changed += 1
        anchors = case["anchors"]
        print(
            f"[golden] {label}: -> {case['product_id']} "
            f"({len(anchors['ids'])} id(s), "
            f"{len(anchors['listing_keys'])} listing key(s), "
            f"{len(anchors['part_numbers'])} part number(s))"
        )
        vendor_count = product.get("vendor_count")
        if isinstance(vendor_count, int) and vendor_count < 2:
            print(
                f"[golden]   note: {case['product_id']} has {vendor_count} "
                "vendor(s) — single-vendor pins are the fragile kind"
            )

    if not changed:
        print(f"[golden] anchors already current ({untouched} case(s) left untouched)")
        return EXIT_OK
    if not apply:
        print(
            f"[golden] {changed} case(s) would change — re-run with --apply to "
            f"write {fixtures_path}"
        )
        return EXIT_OK

    fixtures_path.write_text(
        json.dumps(fixtures, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"[golden] wrote {fixtures_path}")
    return EXIT_OK


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


class _Parser(argparse.ArgumentParser):
    """Usage errors exit 1, never 2 — 2 means "identity churn" to the workflow."""

    def error(self, message: str) -> None:  # type: ignore[override]
        self.print_usage(sys.stderr)
        print(f"{self.prog}: error: {message}", file=sys.stderr)
        raise SystemExit(EXIT_FAIL)


def main(argv: list[str] | None = None) -> int:
    parser = _Parser(
        description="Assert the pipeline's spec output against hand-verified fixtures."
    )
    parser.add_argument("--catalog", type=Path, default=DEFAULT_CATALOG)
    parser.add_argument("--fixtures", type=Path, default=FIXTURES_PATH)
    parser.add_argument(
        "--baseline",
        type=Path,
        default=None,
        help="previously committed catalog; enables the population guard",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="any missing case is a failure (local audits)",
    )
    parser.add_argument(
        "--update-anchors",
        action="store_true",
        help="refresh fixture anchors from --catalog (dry run unless --apply)",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="with --update-anchors: write the fixtures file",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="with --update-anchors: allow a catalog older than "
        f"{CATALOG_MAX_AGE_DAYS} days",
    )
    args = parser.parse_args(argv)

    if args.apply and not args.update_anchors:
        parser.error("--apply only makes sense with --update-anchors")
    if args.force and not args.update_anchors:
        parser.error("--force only makes sense with --update-anchors")

    if not args.catalog.exists():
        print(f"[golden] catalog not found: {args.catalog} (run normalize first)")
        return EXIT_FAIL
    fixtures = load_json(args.fixtures)
    if int(fixtures.get("schema_version", 0)) != schema.SCHEMA_VERSION:
        print(
            f"[golden] FAIL: fixtures target schema v{fixtures.get('schema_version')} "
            f"but the schema is v{schema.SCHEMA_VERSION} — regenerate fixtures"
        )
        return EXIT_FAIL

    catalog = load_json(args.catalog)
    have_reference = INDEX_PATH.exists()

    if args.update_anchors:
        return update_anchors(
            catalog,
            fixtures,
            args.fixtures,
            have_reference,
            args.apply,
            force=args.force,
        )

    if not have_reference:
        print(
            "[golden] no pcpartdb index — Tier-0 assertions are skipped "
            "(run: python -m scraper.pcpartdb refresh)"
        )

    baseline = None
    if args.baseline is not None:
        if args.baseline.exists():
            baseline = load_json(args.baseline)
        else:
            print(f"[golden] baseline not found: {args.baseline} — guard skipped")

    result = check(
        catalog,
        fixtures,
        have_reference,
        strict=args.strict,
        baseline=baseline,
    )
    report(result, have_reference)
    annotate(result)
    write_step_summary(result)
    return result.exit_code


if __name__ == "__main__":
    sys.exit(main())
