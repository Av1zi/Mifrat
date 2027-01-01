"""Ledgers point at live data (audit 2026-11-10 L).

Human decisions should affect current data or have evidence explaining why
they are retained. A listing absent for 14 days can come back, so nothing here
prunes. Verified absences, reviewed retentions and expired snapshots of
paused vendors have their own diagnostics:

    hard    a spec override that no product reaches (exact pid, a pid alias,
            or the `mpn:`/`sku:` part-number fallback of
            `specs.resolvers.reference.overrides_for`), or an override field with no value effect in the same-run comparison
    info    a decision at rest: its product left the shops (every remembered
            listing is absent from this build's input), its dispute ended, or
            the sources now agree with it. It re-attaches by itself when the
            listing returns (scraper/decision_memory.py)
    warn    an override reached only through an alias or that fallback (it
            applies; rekey it to the live pid when convenient)
    budget  curated manual products none of whose listings is in the
            catalog, blocked pairs with unreviewed gone endpoints,
            `qa_dismissed` keys whose case is gone (after following
            pid aliases), image blocklist entries
            that match no listing image, cover files no listing uses

    python scripts/check_ledgers.py [--catalog data/catalog.json] [--qa data/site/qa.json] [--verbose]

Exit 0 = no hard failure and every budget holds; exit 1 otherwise.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import Counter
from datetime import datetime, timedelta
from functools import lru_cache
from itertools import chain
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scraper import qa_reporting  # noqa: E402
from scraper.night import STALE_LOOKBACK_DAYS, scrape_night  # noqa: E402
from scraper.make_detail_pending import (  # noqa: E402
    _detail_key, _ivory_spec_keys_with_legacy, _usable_spec_keys, accepts_detail_specs, detail_sku,
)
from scraper.ops.lifecycle import replay  # noqa: E402
from scraper.ops.registry import VENDORS, spider_of  # noqa: E402
from scraper.ops.report import WINDOW_DAYS  # noqa: E402
from scraper.ops.snapshots import DAY_RE, Crawl, load_crawls, read_rows, split_crawls  # noqa: E402
from scraper.site_data import _safe_image_stem, follow_aliases  # noqa: E402
from scraper.specs.resolvers import reference  # noqa: E402
from scripts.ledger_budgets import BUDGETS  # noqa: E402

MATCHING = ROOT / "data" / "matching"
IMAGES = ROOT / "data" / "images"
RAW = ROOT / "data" / "raw"
PUBLISHED = ROOT / "data" / "ops" / "memory.json"
RESTING_DISMISSALS = "Dismissals at rest"
RESTING_MANUAL = "Manual products at rest"
RETAINED_PAIRS = "Blocked pairs retained for gone listings"
RETAINED_OVERRIDE = "retained for a confirmed-gone listing"
DORMANT_OVERRIDE = "at rest, its product is not on sale"
CONFIRMED_OVERRIDE = "confirmed by its sources"
RESTING_NOTES = {RETAINED_PAIRS: "reviewed retention",
                 RESTING_DISMISSALS: "product off sale or dispute ended",
                 RESTING_MANUAL: "every listing was published once and is off sale"}


def _read(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def replay_cases(report: dict, catalog: dict, catalog_path: Path) -> tuple[list[dict] | None, str | None]:
    """Return uncapped cases bound to the exact catalog bytes used to build them."""
    if not qa_reporting.artifact_matches(report, catalog):
        return None, "same-run replay missing or build revision/clock does not match"
    audit = report.get("override_audit")
    cases = report["qa"].get("cases")
    if not isinstance(audit, dict) or not isinstance(cases, list):
        return None, "uncapped same-run cases or catalog fingerprint unavailable"
    try:
        if audit.get("catalog_sha256") != qa_reporting._file_hash(catalog_path):
            return None, "catalog bytes differ from the replay output"
    except OSError:
        return None, "catalog fingerprint could not be checked"
    return cases, None


def dormant_pids(catalog: dict) -> set[str]:
    """Remembered ids with no listing in this build's input or its catalog.

    A single listing still on sale means the decision lost a live product.
    """
    present = set(catalog.get("source_listing_keys") or []) | {
        row.get("listing_key") for row in catalog.get("listings") or []}
    memory = (catalog.get("decision_memory") or {}).get("products") or {}
    return {pid for pid, anchor in memory.items()
            if anchor.get("listing_keys") and present.isdisjoint(anchor["listing_keys"])}


def published_keys() -> set[str]:
    """Every listing key a past catalog shipped: a mistyped key is never one."""
    return set(_read(PUBLISHED, {}).get("pids") or {})


def check_overrides(catalog: dict, paused: PausedListings | None = None, *,
                    effects: dict | None = None) -> tuple[list[str], list[str]]:
    overrides = reference.load_overrides()
    reached: dict[str, list[str]] = {}
    shadowed: dict[str, set[str]] = {}
    if effects is None:
        # Offline reachability fixtures; the publish check requires captured routes.
        effects = {}
        for product in catalog.get("products") or []:
            routes = list(reference.override_routes(product, overrides=overrides,
                                                     aliases=catalog.get("pid_aliases") or {}))
            if routes:
                effects[product["product_id"]] = {
                    "winner": routes[0]._asdict(), "shadowed": [route._asdict() for route in routes[1:]],
                }
    for pid, evidence in effects.items():
        winner = evidence["winner"]
        reached.setdefault(winner["key"], []).append(f"{winner['method']} -> {pid}")
        for route in evidence["shadowed"]:
            shadowed.setdefault(route["key"], set()).add(f"{winner['key']} on {pid}")
    hard = []
    warn = [f"override {key} applies via {how}" for key, routes in sorted(reached.items())
            for how in routes if not how.startswith("exact ->") or len(routes) > 1]
    warn.extend(f"override {key} shadowed by {', '.join(sorted(shadowed[key]))}"
                for key in sorted(shadowed.keys() - reached.keys()))
    anchors = _read(reference.OVERRIDES_PATH, {}).get("listing_keys", {})
    unreached = sorted(overrides.keys() - reached.keys() - shadowed.keys())
    retained = _retained_overrides(catalog, anchors, set(unreached))
    paused_keys = paused.keys if paused else set()
    held = {key for key in unreached if anchors.get(key) and paused_keys.issuperset(anchors[key])}
    missing = _temporarily_missing_entries(catalog,
                                           {key: anchors[key] for key in unreached
                                            if key not in held and anchors.get(key)}, RAW)
    dormant = dormant_pids(catalog)
    published = published_keys()
    for key in unreached:
        if key in held:
            warn.append(f"override {key} retained for a paused source ({', '.join(anchors[key])})")
        elif key in missing:
            warn.append(f"override {key} retained for a temporarily missing listing ({', '.join(missing[key])})")
        elif key in retained:
            warn.append(f"override {key} {RETAINED_OVERRIDE} ({retained[key]})")
        elif key in dormant and published.issuperset(anchors.get(key) or []):
            warn.append(f"override {key} {DORMANT_OVERRIDE}")
        else:
            hard.append(f"override {key} reaches no product")
    return hard, warn


def _settles_dispute(details: dict) -> bool:
    """The sources now pick the pinned value, but one still disputes it."""
    qa = details.get("qa") or {}
    return (details.get("effect") == "review_only" and not details.get("disposition")
            and bool(qa.get("gained")) and not qa.get("lost"))


def check_override_effect(effects: dict) -> list[str]:
    """Report each field, including ineffective siblings of real corrections."""
    findings = []
    for pid, evidence in sorted(effects.items()):
        for field, details in sorted(evidence["fields"].items()):
            effect = details.get("disposition") or details["effect"]
            # A locally changed typed answer is already enough to protect this
            # field. Its catalog-wide replay requirement remains a diagnostic.
            if effect == "correction":
                continue
            # Sources that caught up with a pin prove it right. Removing it
            # then is what let 5 corrected values drift back (2026-12-29).
            if effect == "provenance_only" or _settles_dispute(details):
                continue
            if details.get("requires_full_replay"):
                effect = f"unverified globally (local result: {effect})"
            findings.append(f"override {evidence['winner']['key']} on {pid}: {field}: {effect}")
    return findings


def check_override_diff(before: dict, candidate: dict, effects: dict) -> list[str]:
    """Require cited corrections on every route affected by an added or edited field."""
    findings = []
    old = before.get("products", {})
    routes: dict[str, list[dict]] = {}
    for detail in effects.values():
        routes.setdefault(detail["winner"]["key"], []).append(detail["fields"])
    for key, fields in candidate.get("products", {}).items():
        for field, value in fields.items():
            if field in old.get(key, {}) and old[key][field] == value:
                continue
            evidence = candidate.get("field_evidence", {}).get(key, {}).get(field) or {}
            label = f"new override {key}: {field}"
            if not candidate.get("listing_keys", {}).get(key) or not all(
                    isinstance(evidence.get(name), str) and evidence[name].strip()
                    for name in ("source", "variant", "label", "unit", "conditions", "reason")):
                findings.append(f"{label} needs listing anchors and per-field evidence")
            applied = [fields.get(field, {}) for fields in routes.get(key, [])]
            if not applied or any(row.get("effect") != "correction" or row.get("disposition") or
                                  field not in row.get("values", {}) for row in applied):
                findings.append(f"{label} has no verified changed answer on every reached product")
            elif any(row.get("requires_full_replay") for row in applied):
                findings.append(f"{label} needs a full input-matched replay for catalog-wide effects")
    return findings


def self_test() -> int:
    from scraper.specs.build import resolve_product_specs
    from scraper.specs.merge import Fact, TIER_VENDOR

    facts = {"memory_type": [Fact("GDDR6", TIER_VENDOR, "fixture")]}
    base = resolve_product_specs("gpu", facts, [], [], {}, {})[0]
    fails = 0
    for label, value, changes in (("same value", "GDDR6", False), ("new value", "GDDR7", True)):
        selected = reference.override_facts("gpu", {"memory_type": value})
        got = resolve_product_specs("gpu", facts, [], [], {}, selected)[0]
        ok = (got.specs["memory_type"] != base.specs["memory_type"]) is changes
        fails += not ok
        print(f"  [{'ok' if ok else 'FAIL'}] override effect, {label}")
    product = {"product_id": "model:gpu:live", "category": "gpu",
               "offers": [{"mpn": "MP-777"}]}
    pid, other = product["product_id"], "GDDR7"
    aliases = {"model:gpu:retired-pid": "model:gpu:intermediate",
               "model:gpu:intermediate": pid, "model:gpu:zz": pid,
               "model:gpu:split": "model:gpu:other"}
    entries = {key: {"memory_type": other} for key in [pid, *aliases, "mpn:gpu:mp777"]}
    route_keys = [route.key for route in reference.override_routes(product, overrides=entries, aliases=aliases)]
    expected = [pid, "model:gpu:intermediate", "model:gpu:retired-pid", "model:gpu:zz", "mpn:gpu:mp777"]
    ok = route_keys == expected
    fails += not ok
    print(f"  [{'ok' if ok else 'FAIL'}] exact, chained aliases, split and part-number precedence: {route_keys}")
    fallback = {"mpn:gpu:mp777": {"memory_type": other}}
    reached = [reference.override_entry_for(dict(product, product_id=key), overrides=fallback, aliases={})[0]
               for key in (pid, "model:gpu:sibling")]
    ok = reached == ["mpn:gpu:mp777"] * 2
    fails += not ok
    print(f"  [{'ok' if ok else 'FAIL'}] one part-number entry can reach multiple products")
    # overrides_for follows pid aliases (the gate's "reached via alias" must
    # be how the code applies it, review 2 2026-11-12).
    from scraper.extract import store
    saved = reference._OVERRIDES_CACHE
    store.set_run_aliases({"model:gpu:retired-pid": pid})
    reference._OVERRIDES_CACHE = {"model:gpu:retired-pid": {"memory_type": other}}
    try:
        got = reference.overrides_for(dict(product, offers=[]))
    finally:
        reference._OVERRIDES_CACHE = saved
        store.set_run_aliases({})
    ok = [f.value for f in got.get("memory_type") or []] == [other]
    fails += not ok
    print(f"  [{'ok' if ok else 'FAIL'}] overrides_for reaches an alias-keyed entry: {got}")
    fails += _self_test_churn()
    fails += _self_test_paused()
    fails += _self_test_missing_override()
    fails += _self_test_field_effects()
    fails += _self_test_replay_cases()
    fails += _self_test_retention()
    print("[check-ledgers] self-test %s" % ("passed" if not fails else "FAILED"))
    return 1 if fails else 0


def _self_test_replay_cases() -> int:
    import hashlib
    import tempfile

    catalog = {"generated_at": "2026-12-15T00:00:00+00:00", "source_revision": "fixture"}
    cases = [{"kind": "variant_conflict", "product_id": "model:fan:fixture"}]
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "catalog.json"
        original = json.dumps(catalog).encode()
        path.write_bytes(original)
        report = {**catalog, "schema": qa_reporting.VERSION, "qa": {"cases": cases},
                  "override_audit": {"catalog_sha256": hashlib.sha256(original).hexdigest()}}
        complete = replay_cases(report, catalog, path)
        public_sample = replay_cases(report["qa"], catalog, path)
        path.write_bytes(original + b"\n")
        altered = replay_cases(report, catalog, path)
    ok = complete == (cases, None) and public_sample[0] is None and altered[0] is None
    print(f"  [{'ok' if ok else 'FAIL'}] archival uses uncapped cases from the exact catalog")
    return int(not ok)


def _self_test_retention() -> int:
    import tempfile
    from dataclasses import replace
    from unittest.mock import patch

    before = "2026-11-18T02:00:00+00:00"
    reviewed = "2026-11-20T04:00:00+00:00"
    after = "2026-11-21T03:00:00+00:00"
    listing, partner = "ivory:100", "ivory:101"
    pair = [listing, partner]
    key = "model:storage:previous"
    review = {"category": "storage", "listing_key": listing,
              "part_number": "FIXTURE-123", "reviewed_at": reviewed}
    pair_review = {"pair": pair, "gone_keys": [listing], "reviewed_at": reviewed}
    retention = {"overrides": {key: review}, "blocked_pairs": [pair_review]}
    product = {"category": "storage", "product_id": "model:storage:current",
               "offers": [{"listing_key": listing, "mpn": "FIXTURE-123"}]}
    overrides = {key: {"form_factor": "3.5\""}}
    at = datetime.fromisoformat(reviewed)
    with (tempfile.TemporaryDirectory() as tmp,
          patch.dict(VENDORS, ivory=replace(VENDORS["ivory"], min_rows=1)),
          patch.object(reference, "load_ledger_retention", return_value=retention)):
        raw = Path(tmp)
        for day in ("2026-11-16", "2026-11-18", "2026-11-20", "2026-11-21"):
            folder = raw / day
            folder.mkdir()
            keys = [*range(102, 120), *({"2026-11-16": [100, 101], "2026-11-21": [100]}.get(day, []))]
            rows = [{"vendor_id": "ivory", "vendor_sku": "FIXTURE-123" if item == 100 else str(item),
                     "url": f"https://example.test/catalog.php?id={item}",
                     "scraped_at": f"{day}T01:00:00+00:00"} for item in keys]
            (folder / "ivory.jsonl").write_text(
                "\n".join(json.dumps(row) for row in rows), encoding="utf-8")
        with patch(f"{__name__}.RAW", raw):
            retained = _retained_overrides({"generated_at": reviewed, "source_listing_keys": []},
                                           {key: [listing]}, {key})
            returned = _retained_overrides({"generated_at": after, "source_listing_keys": []},
                                           {key: [listing]}, {key})
        pending, kept = _blocked_pair_findings([pair], [pair_review], {listing}, raw, at)
        missing_proof, _ = _blocked_pair_findings(
            [pair], [dict(pair_review, reviewed_at=before)], {listing}, raw, at)
        changed_endpoints, _ = _blocked_pair_findings(
            [pair], [pair_review], {listing, partner}, raw, at)
        later_review = dict(pair_review, gone_keys=[partner], reviewed_at=after)
        combined = _blocked_pair_findings(
            [pair], [pair_review, later_review], {listing, partner}, raw, datetime.fromisoformat(after))
        future_proof = _blocked_pair_findings([pair], [pair_review, later_review], {listing, partner}, raw, at)
        routes = list(reference.override_routes(product, overrides=overrides, aliases={}))
        reused = list(reference.override_routes(
            dict(product, product_id=key, offers=[{"listing_key": listing, "mpn": "OTHER"}]),
            overrides=overrides, aliases={}))
        sibling = list(reference.override_routes(
            dict(product, offers=[{"listing_key": partner, "mpn": "FIXTURE-123"}]),
            overrides=overrides, aliases={key: product["product_id"]}))
    ok = (retained == {key: listing} and not returned and not pending and len(kept) == 1
          and missing_proof == changed_endpoints == kept
          and combined == ([], kept) and future_proof == (kept, [])
          and routes == [reference.OverrideRoute(key, "listing_anchor", overrides[key])]
          and not reused and not sibling)
    print(f"  [{'ok' if ok else 'FAIL'}] reviewed absence, expired scope and exact returning override anchor")
    return int(not ok)


def _self_test_field_effects() -> int:
    from scraper.site_data import collect_qa
    from scraper.specs.build import build_product_specs
    from scraper.specs.override_audit import OverrideAudit

    product = {"product_id": "fixture:fan", "category": "case_fan", "offers": []}
    # Two old field names may coerce to one field. Dropping either equal
    # claim leaves the shipped answer, provenance and QA identical.
    entry = {"rpm_max": 1400, "rpm": 1400, "size_mm": 120}
    audit = OverrideAudit()
    spec = build_product_specs([product], [], overrides={"fixture:fan": entry},
                               capture=audit.capture, verbose=False)
    catalog = {"products": [product], "listings": [], "pid_aliases": {},
               "generated_at": "2026-12-12T01:00:00+00:00"}
    qa = collect_qa(catalog, spec, frozenset())
    effects = audit.compare(catalog, qa, spec, frozenset(), [], lambda *_: None)
    fields = effects["fixture:fan"]["fields"]
    candidate = {"products": {"fixture:fan": entry}}
    findings = check_override_diff({}, candidate, effects)
    ok = (fields["rpm"]["effect"] == fields["rpm_max"]["effect"] == "no_effect"
          and fields["size_mm"]["effect"] == "correction"
          and any("rpm_max has no verified changed answer" in line for line in findings)
          and any("size_mm needs listing anchors" in line for line in findings))
    print(f"  [{'ok' if ok else 'FAIL'}] effect and hand-edit checks isolate each sibling field")
    pid = "fixture:board"
    offer = {"product_id": pid, "listing_key": "fixture:board", "model_code": "X870 GAMING WIFI6",
             "vendor_id": "fixture", "title_raw": "X870 GAMING WIFI6"}
    board = {"product_id": pid, "category": "motherboard", "offers": [offer]}
    numbers = ["GX870GAMINGWIFI6", "X870GAMINGXWIFI6"]
    audit = OverrideAudit()
    spec = build_product_specs([board], [offer], overrides={pid: {"part_numbers": numbers}},
                               capture=audit.capture, verbose=False)
    catalog.update(products=[board], listings=[offer])
    qa = collect_qa(catalog, spec, frozenset())

    def result():
        return audit.compare(catalog, qa, spec, frozenset(), [], lambda *_: None)[pid]["fields"]["part_numbers"]

    field = result()
    preserved = (field["entered"] == numbers and field["shipped"] == numbers + [offer["model_code"]]
                 and field["effect"] == "correction" and not field.get("disposition"))
    board["specs"]["part_numbers"] = numbers + ["UNRELATED"]
    preserved = preserved and result().get("disposition") == "overwritten"
    print(f"  [{'ok' if preserved else 'FAIL'}] only the verified model code may extend corrected part numbers")
    return int(not ok) + int(not preserved)


def _self_test_churn() -> int:
    """Recent sightings and unconfirmed absences preserve pairs; dismissals follow aliases."""
    import tempfile

    from scraper.ops.registry import VENDORS

    fails = 0
    with tempfile.TemporaryDirectory() as tmp:
        raw = Path(tmp)
        # Newest folder 11-15: 11-01 is exactly 14 days back (in), 10-31 is 15 (out).
        for day, rows in (("2026-10-31", ["ksp:old"]), ("2026-11-01", ["ksp:edge"]),
                          ("2026-11-14", ["ksp:recent"]), ("2026-11-15", [])):
            (raw / day).mkdir()
            (raw / day / "ksp.jsonl").write_text(
                "".join(json.dumps({"vendor_id": "ksp", "vendor_sku": k.split(":")[1]}) + "\n"
                        for k in rows), encoding="utf-8")
        at = datetime.fromisoformat("2026-11-15T01:00:00+00:00")
        got = _seen_recently({"ksp:old", "ksp:edge", "ksp:recent", "ksp:never"},
                             load_crawls(raw, at, ABSENT_DAYS), at)
        ok = got == {"ksp:edge", "ksp:recent"}
        fails += not ok
        print(f"  [{'ok' if ok else 'FAIL'}] seen in the last {ABSENT_DAYS} days only: {sorted(got)}")
        ivory = [{"vendor_sku": "\u200eABC", "url": f"https://example.test/catalog.php?id={key}"}
                 for key in (100, 101)]
        same_listing = [{"vendor_sku": sku, "url": "https://example.test/web/item/202"}
                        for sku in ("old", "new")]
        for vendor, observations in (("ivory", ivory), ("onepc", same_listing)):
            (raw / "2026-11-14" / f"{vendor}.jsonl").write_text(
                "\n".join(json.dumps(row) for row in observations), encoding="utf-8")
        keys = {"ivory:100", "ivory:101", "ivory:ABC", "1pc:202", "1pc:old", "1pc:new"}
        got = _seen_recently(keys, load_crawls(raw, at, ABSENT_DAYS), at)
        ok = got == {"ivory:100", "ivory:101", "1pc:202"}
        fails += not ok
        print(f"  [{'ok' if ok else 'FAIL'}] recent sightings use cleaned stable URL ids: {sorted(got)}")
    with tempfile.TemporaryDirectory() as tmp:
        raw = Path(tmp)
        floor = VENDORS["ksp"].min_rows
        for day, skus in (
            ("2026-11-14", [*range(floor), "missing", "gone"]),
            ("2026-11-15", [*range(floor), "missing"]),
            ("2026-11-16", range(floor)),
            ("2026-11-17", range(floor)),
            ("2026-11-18", [0]),
        ):
            (raw / day).mkdir()
            (raw / day / "ksp.jsonl").write_text(
                "".join(json.dumps({"vendor_id": "ksp", "vendor_sku": str(sku)}) + "\n"
                        for sku in skus), encoding="utf-8")
        # A newer folder from another vendor advances the catalog's freshness window.
        (raw / "2026-12-03").mkdir()
        at = datetime.fromisoformat("2026-12-03T01:00:00+00:00")
        got = _gone_blocked_keys({"ksp:missing", "ksp:gone", "ksp:unseen"}, raw, at)
        ok = got == {"ksp:gone"}
        fails += not ok
        print(f"  [{'ok' if ok else 'FAIL'}] only confirmed absences count past the freshness window: {sorted(got)}")
    keys = follow_aliases(frozenset({"variant_conflict|model:a|", "spec_conflict|model:b|color"}),
                          {"model:a": "model:a2"})
    ok = keys == {"variant_conflict|model:a|", "variant_conflict|model:a2|",
                  "spec_conflict|model:b|color"}
    fails += not ok
    print(f"  [{'ok' if ok else 'FAIL'}] dismissal follows its pid alias: {sorted(keys)}")
    cases = [{"kind": "spec_conflict", "product_id": "model:live", "field": "color"}]
    ledger = {"spec_conflict|model:old|color": True,
              "spec_conflict|model:live|color": True,
              "spec_conflict|model:live|height_mm": True,
              "fuzzy|0|": True, "spec_conflict|model:gone|color": False}
    got = stale_dismissals(ledger, cases, {"model:old": "model:live"})
    ok = got == ["spec_conflict|model:live|height_mm"]
    fails += not ok
    print(f"  [{'ok' if ok else 'FAIL'}] stale dismissals preserve live/aliased/fuzzy/inactive decisions: {got}")
    return fails


def _self_test_paused() -> int:
    import tempfile
    from dataclasses import replace
    from unittest.mock import patch

    catalog = {"generated_at": "2026-12-01T01:00:00+00:00",
               "skipped_vendors": ["ksp"], "source_listing_keys": []}
    with tempfile.TemporaryDirectory() as tmp:
        raw = Path(tmp)
        day = raw / "2026-11-16"
        day.mkdir()
        snapshot = day / "ksp.jsonl"
        snapshot.write_text('{"vendor_sku":"saved"}\n', encoding="utf-8")
        with patch.dict(VENDORS, ksp=replace(VENDORS["ksp"], min_rows=1, paused="test")):
            got = _expired_paused_listings(catalog, raw)
            ok = got == PausedListings({"ksp:saved"}, {"ksp/saved.webp"}, {"SAVED"})
            # A fresh file at the inclusive lookback boundary is not expiry.
            current = dict(catalog, generated_at="2026-11-30T01:00:00+00:00")
            ok &= not _expired_paused_listings(current, raw).keys
            # Contradictory loader evidence must not classify anything as paused.
            with_input = dict(catalog, source_listing_keys=["ksp:other"])
            ok &= not _expired_paused_listings(with_input, raw).keys
        with patch.dict(VENDORS, ksp=replace(VENDORS["ksp"], min_rows=1, paused=None)):
            ok &= not _expired_paused_listings(catalog, raw).keys
    print(f"  [{'ok' if ok else 'FAIL'}] only expired, skipped, reviewed pauses retain exact snapshots")
    return not ok


def _self_test_missing_override() -> int:
    import tempfile
    from dataclasses import replace
    from unittest.mock import patch

    pid = "model:cpu:example-tray"
    entry = {"generation": "Ultra Series 2"}
    with tempfile.TemporaryDirectory() as tmp:
        raw = Path(tmp)
        overrides = raw / "overrides.json"
        overrides.write_text(json.dumps({"products": {pid: entry},
                                         "listing_keys": {pid: ["tms:tray"]}}), encoding="utf-8")
        # Losing both listings must leave the next complete crawl above the 85% floor.
        others = [f"other-{i}" for i in range(14)]
        for day, skus in (("2026-11-28", ["tray", "tray2", *others]), ("2026-11-29", others),
                          ("2026-11-30", others[:1]), ("2026-12-01", others)):
            (raw / day).mkdir()
            (raw / day / "tms.jsonl").write_text(
                "".join(json.dumps({"vendor_sku": sku}) + "\n" for sku in skus), encoding="utf-8")
        before = {"generated_at": "2026-11-30T01:00:00+00:00", "source_listing_keys": ["tms:other"]}
        after = dict(before, generated_at="2026-12-01T01:00:00+00:00")
        lost_in_pipeline = dict(before, source_listing_keys=["tms:tray", "tms:other"])
        with (patch.dict(VENDORS, tms=replace(VENDORS["tms"], min_rows=1)),
              patch.object(reference, "_OVERRIDES_CACHE", {pid: entry}),
              patch.object(reference, "OVERRIDES_PATH", overrides),
              patch(f"{__name__}.RAW", raw)):
            first = check_overrides(before)[0]
            confirmed = check_overrides(after)[0]
            unmatched = check_overrides(lost_in_pipeline)[0]
            manual = [{"product_id": pid, "listing_keys": ["tms:tray"]}]
            first_manual = _unmatched_manual_products(before, manual, set())
            confirmed_manual = _unmatched_manual_products(after, manual, set())
            unmatched_manual = _unmatched_manual_products(lost_in_pipeline, manual, set())
            still_listed = dict(before, listings=[{"listing_key": "tms:tray"}])
            listed = check_overrides(still_listed, effects={})[0]

            def findings(*keys: str):
                data = {"products": {pid: entry}, "listing_keys": {pid: list(keys)}}
                overrides.write_text(json.dumps(data), encoding="utf-8")
                return check_overrides(before, effects={})

            unanchored = findings()[0]
            present = findings("tms:tray", "tms:other")[0]
            unknown = findings("tms:tray", "tms:never-seen")[0]
            missing, diagnostics = findings("tms:tray", "tms:tray2")
    expected = [f"override {pid} reaches no product"]
    ok = (first == [] and confirmed == expected and unmatched == expected
          and first_manual == [] and confirmed_manual == unmatched_manual == [pid])
    print(f"  [{'ok' if ok else 'FAIL'}] a missing listing defers its override and manual group until gone; "
          "a listing still present in the raw input never defers it")
    anchors_ok = (listed == unanchored == present == unknown == expected and not missing
                  and any("temporarily missing" in line and "tms:tray2" in line for line in diagnostics))
    print(f"  [{'ok' if anchors_ok else 'FAIL'}] override deferral requires proof for every listing")
    return int(not ok) + int(not anchors_ok)


ABSENT_DAYS = STALE_LOOKBACK_DAYS


class PausedListings(NamedTuple):
    keys: set[str]
    covers: set[str]
    codes: set[str]  # part numbers and SKUs, letters and digits only


def _catalog_clock(catalog: dict) -> datetime | None:
    try:
        at = datetime.fromisoformat(catalog["generated_at"])
    except (KeyError, TypeError, ValueError):
        return None
    return at if at.tzinfo is not None else None


def _expired_paused_listings(catalog: dict, raw: Path) -> PausedListings:
    """Positive sightings in the last snapshot of a skipped, paused vendor."""
    result = PausedListings(set(), set(), set())
    candidates = {name for name in catalog.get("skipped_vendors") or []
                  if name in VENDORS and VENDORS[name].paused}
    source_keys = catalog.get("source_listing_keys")
    if not candidates or not isinstance(source_keys, list) or not raw.is_dir():
        return result
    at = _catalog_clock(catalog)
    if at is None:
        return result
    night = scrape_night(at)
    live_keys = (row.get("listing_key") or "" for row in catalog.get("listings") or [])
    for key in chain(source_keys, live_keys):
        vendor = key.split(":", 1)[0]
        candidates.discard(spider_of(vendor))
    days = sorted((p for p in raw.iterdir() if p.is_dir() and DAY_RE.fullmatch(p.name)
                   and p.name <= night.isoformat()), reverse=True)
    cutoff = night - timedelta(days=ABSENT_DAYS)
    for vendor in candidates:
        for day in days:
            path = day / f"{vendor}.jsonl"
            if not path.is_file():
                continue
            crawls = [crawl for crawl in split_crawls(vendor, day.name, read_rows(path)) if crawl.end <= at]
            if not crawls:
                continue
            latest = crawls[-1]
            if (day.name < cutoff.isoformat() and latest.keys >= VENDORS[vendor].min_rows
                    and scrape_night(latest.start) < cutoff):
                # The build renames a listing to the maker code its product
                # page prints, and saves the cover under that name (Yahav:
                # row 10264, cover 100-100001350WOF.webp).
                pages: dict[str, set[str]] = {}
                detail = raw / "detail" / f"{vendor}.jsonl"
                for page in read_rows(detail) if detail.is_file() else []:
                    extra = page.get("extra") or {}
                    pages.setdefault(str(page.get("vendor_sku") or ""), set()).update(
                        str(extra[name]) for name in ("real_sku", "mpn") if extra.get(name))
                for key, row in latest.items.items():
                    result.keys.add(key)
                    for sku in {str(row.sku)} | pages.get(str(row.sku), set()) if row.sku else ():
                        result.covers.add(f"{spider_of(vendor)}/{_safe_image_stem(sku)}.webp")
                        result.codes.add(re.sub(r"[^A-Z0-9]", "", sku.upper()))
            break
    return result


def _temporarily_missing_entries(catalog: dict, anchors: dict[str, list[str]], raw: Path) -> dict[str, list[str]]:
    """Find entries whose exact listings are missing but not yet gone."""
    source_keys = catalog.get("source_listing_keys")
    if not anchors or not isinstance(source_keys, list):
        return {}
    at = _catalog_clock(catalog)
    if at is None:
        return {}
    seen = set(source_keys) | {row.get("listing_key") for row in catalog.get("listings") or []}
    candidates = {key: keys for key, keys in anchors.items() if seen.isdisjoint(keys)}
    if not candidates:
        return {}
    states, _ = _listing_evidence(raw, at)
    cutoff = scrape_night(at) - timedelta(days=ABSENT_DAYS)
    missing = {}
    for key, keys in candidates.items():
        if not all(k in states and states[k].state in {"missing", "gone"} for k in keys):
            continue
        recent = [k for k in keys if states[k].state == "missing" and scrape_night(states[k].last) >= cutoff]
        if recent:
            missing[key] = recent
    return missing


def _seen_recently(keys: set[str], crawls: dict[str, list[Crawl]], at: datetime) -> set[str]:
    """Positive sightings inside the inclusive catalog freshness window."""
    cutoff = scrape_night(at) - timedelta(days=ABSENT_DAYS)
    return {key for vendor_crawls in crawls.values() for crawl in vendor_crawls
            if scrape_night(crawl.start) >= cutoff for key in keys.intersection(crawl.items)}


def _gone_blocked_keys(absent: set[str], raw: Path, at: datetime | None) -> set[str]:
    """Find expired keys the vendor lifecycle also confirms are gone."""
    if not absent or at is None:
        return set()
    states, crawls = _listing_evidence(raw, at)
    candidates = absent - _seen_recently(absent, crawls, at)
    return {key for key in candidates if key in states and states[key].state == "gone"}


@lru_cache(maxsize=4)
def _listing_evidence(raw: Path, at: datetime):
    crawls = load_crawls(raw, at, WINDOW_DAYS)
    return replay(crawls, {}, None, set()).listings, crawls


def _review_clock(value: str | None, at: datetime | None) -> datetime | None:
    reviewed_at = _catalog_clock({"generated_at": value})
    return reviewed_at if at and reviewed_at and reviewed_at <= at else None


def _retained_overrides(catalog: dict, anchors: dict, unreached: set[str]) -> dict[str, str]:
    reviews = reference.load_ledger_retention(reference.RETENTION_PATH).get("overrides", {})
    source_keys = catalog.get("source_listing_keys")
    at = _catalog_clock(catalog)
    if not at or not (unreached & reviews.keys()) or not isinstance(source_keys, list):
        return {}
    seen = set(source_keys) | {row.get("listing_key") for row in catalog.get("listings") or []}
    current, _ = _listing_evidence(RAW, at)
    retained = {}
    for key in unreached & reviews.keys():
        review = reviews[key]
        listing_key = review["listing_key"]
        reviewed_at = _review_clock(review["reviewed_at"], at)
        if not reviewed_at or listing_key in seen or set(anchors.get(key, [])) != {listing_key}:
            continue
        if listing_key in current and current[listing_key].state == "active":
            continue
        historical, crawls = _listing_evidence(RAW, reviewed_at)
        state = historical.get(listing_key)
        if not state or state.state != "gone":
            continue
        last_row = next((crawl.items[listing_key] for crawl in reversed(crawls[state.vendor])
                         if listing_key in crawl.items), None)
        expected = reference.part_number_key(review["part_number"])
        if last_row and expected and reference.part_number_key(last_row.sku) == expected:
            retained[key] = listing_key
    return retained


def _blocked_pair_findings(pairs: list, reviews: list, dead: set[str], raw: Path,
                           at: datetime | None) -> tuple[list[str], list[str]]:
    """Keep the budget for gone endpoints without a verified retention review."""
    verified = {}
    for review in reviews:
        pair = frozenset(review["pair"])
        endpoints = dead.intersection(pair, review.get("gone_keys", []))
        reviewed_at = _review_clock(review.get("reviewed_at"), at)
        if not endpoints or not reviewed_at:
            continue
        states, _ = _listing_evidence(raw, reviewed_at)
        verified.setdefault(pair, set()).update(
            key for key in endpoints if key in states and states[key].state == "gone"
        )

    unreviewed, retained = [], []
    for pair in pairs:
        gone = dead.intersection(pair)
        if not gone:
            continue
        findings = retained if gone <= verified.get(frozenset(pair), set()) else unreviewed
        findings.append(" / ".join(pair))
    return unreviewed, retained


def stale_dismissals(ledger: dict, cases: list[dict], aliases: dict | None) -> list[str]:
    """Historical active decisions no current case reaches, without pruning."""
    from scraper.specs.report import case_id

    case_ids = {case_id(case) for case in cases}
    return [key for key, value in sorted(ledger.items())
            if value and not key.startswith("fuzzy|")
            and not (follow_aliases(frozenset({key}), aliases) & case_ids)]


def split_resting(stale: list[str], catalog: dict) -> tuple[list[str], list[str]]:
    """Separate decisions that lost their product from decisions at rest."""
    dormant = dormant_pids(catalog)
    settled = (catalog.get("decision_memory") or {}).get("settled") or {}
    lost, resting = [], []
    for key in stale:
        (resting if key in settled or key.split("|", 2)[1] in dormant else lost).append(key)
    return lost, resting


def _unmatched_manual_products(catalog: dict, products: list[dict], retained: set[str]) -> list[str]:
    unmatched = {str(p.get("product_id")): p.get("listing_keys") or [] for p in products
                 if retained.isdisjoint(p.get("listing_keys") or [])}
    missing = _temporarily_missing_entries(catalog, {pid: keys for pid, keys in unmatched.items() if keys}, RAW)
    return [pid for pid in unmatched if pid not in missing]


def split_resting_manual(catalog: dict, unmatched: list[str], products: list[dict],
                         published: set[str]) -> tuple[list[str], list[str]]:
    """Separate groupings that lost their listings from groupings of sold-out products.

    A grouping names its listings, so it applies again by itself when one returns.
    """
    present = set(catalog.get("source_listing_keys") or []) | {
        row.get("listing_key") for row in catalog.get("listings") or []}
    keys = {str(p.get("product_id")): set(p.get("listing_keys") or []) for p in products}
    lost, resting = [], []
    for pid in unmatched:
        sold_out = bool(keys[pid]) and keys[pid] <= published and present.isdisjoint(keys[pid])
        (resting if sold_out else lost).append(pid)
    return lost, resting


def check_budgets(catalog: dict, paused: PausedListings | None = None, *,
                  qa: dict | None = None, detail_diagnostics: dict | None = None) -> dict[str, list[str]]:
    listing_keys = {str(e.get("listing_key")) for e in catalog.get("listings") or []}
    paused = paused if paused is not None else _expired_paused_listings(catalog, RAW)
    manual = _read(MATCHING / "manual_products.json", {})
    out: dict[str, list[str]] = {}

    products = manual.get("products") or []
    out["manual products with no live listing"], out[RESTING_MANUAL] = split_resting_manual(
        catalog, _unmatched_manual_products(catalog, products, listing_keys | paused.keys),
        products, published_keys())
    observed = listing_keys | paused.keys | set(catalog.get("source_listing_keys") or [])
    pairs = manual.get("blocked_pairs") or []
    absent = {k for pair in pairs for k in pair
              if k not in observed}
    at = _catalog_clock(catalog)
    dead = _gone_blocked_keys(absent, RAW, at)
    reviews = reference.load_ledger_retention(reference.RETENTION_PATH).get("blocked_pairs", [])
    out["blocked pairs naming a gone key"], out[RETAINED_PAIRS] = _blocked_pair_findings(
        pairs, reviews, dead, RAW, at)

    if qa is None:
        qa = _read(ROOT / "data" / "site" / "qa.json", {})
    # Same rule as the site build: a dismissal follows its product's pid alias.
    stale = stale_dismissals(_read(MATCHING / "qa_dismissed.json", {}) or {},
                             (qa or {}).get("cases") or [], catalog.get("pid_aliases"))
    out["qa_dismissed keys with no case"], out[RESTING_DISMISSALS] = split_resting(stale, catalog)

    images = [(spider_of(e.get("vendor_id")), str(e.get("image_url") or ""))
              for e in catalog.get("listings") or []]
    out["image blocklist entries matching nothing"] = [
        item for item in (_read(MATCHING / "image_blocklist.json", {}).get("blocked") or [])
        if isinstance(item, str) and "/" in item
        and not any(vendor == item.split("/", 1)[0] and item.split("/", 1)[1] in url
                    for vendor, url in images)
    ]

    # Audit F10: enrichment entries (manufacturer pages, Icecat sheets) whose
    # keys no listing's part number, SKU or EAN carries.
    codes: set[str] = {form for code in paused.codes for form in (code, code.lstrip("0")) if form}
    for e in catalog.get("listings") or []:
        for value in (e.get("mpn"), e.get("vendor_sku"), (e.get("attributes") or {}).get("ean")):
            key = re.sub(r"[^A-Z0-9]", "", str(value or "").upper())
            if key:
                codes.add(key)
                codes.add(key.lstrip("0"))
    orphans = []
    for folder in ("mfr", "icecat"):
        for path in sorted((ROOT / "data" / folder).glob("*.json")):
            for url, entry in ((_read(path, {}).get("entries")) or {}).items():
                keys = {re.sub(r"[^A-Z0-9]", "", str(k).upper()) for k in entry.get("keys") or []}
                if keys and not any(k in codes or k.lstrip("0") in codes for k in keys):
                    orphans.append(f"{folder}/{path.stem}: {url}")
    out["enrichment entries no listing reaches"] = orphans

    # Audit F12: detail ledgers out of step - a SKU both pending and scraped,
    # or a raw detail row its vendor's scraped ledger does not list.
    drift = []
    for vendor in ("tms", "onepc", "ivory", "yahav", "ksp"):
        pending = _read(ROOT / "data" / "detail_pending" / f"{vendor}.json", [])
        scraped = {detail_sku(s) for s in _read(ROOT / "data" / "detail_scraped" / f"{vendor}.json", [])}
        raw = ROOT / "data" / "raw" / "detail" / f"{vendor}.jsonl"
        observed = read_rows(raw) if raw.exists() else []
        have_specs = _usable_spec_keys(vendor, observed)
        if detail_diagnostics is not None:
            counts = Counter("price_refresh" if row.get("price_refresh") else "usable"
                             if accepts_detail_specs(row) else "unusable" for row in observed)
            accepted_skus = {detail_sku(row.get("vendor_sku")) for row in observed if accepts_detail_specs(row)}
            counts["marked_without_usable_specs"] = len(scraped - accepted_skus)
            detail_diagnostics[vendor] = dict(counts)
        if vendor == "ivory":
            have_specs = _ivory_spec_keys_with_legacy(
                [row for row in catalog.get("listings", []) if row.get("vendor_id") == "ivory"],
                have_specs,
            )
        for row in pending if isinstance(pending, list) else []:
            sku = detail_sku((row or {}).get("vendor_sku"))
            if sku and sku in scraped and _detail_key(vendor, row) in have_specs:
                drift.append(f"{vendor}: pending and scraped {sku}")
        seen = set()
        for row in observed:
            sku = detail_sku(row.get("vendor_sku"))
            if sku and sku not in scraped and sku not in seen and accepts_detail_specs(row):
                seen.add(sku)
                drift.append(f"{vendor}: raw detail row not in scraped ledger {sku}")
    out["detail ledger drift"] = drift

    used = paused.covers | {
        f"{spider_of(e.get('vendor_id'))}/{_safe_image_stem(str(e['vendor_sku']))}.webp"
        for e in catalog.get("listings") or [] if e.get("vendor_sku")
    }
    out["cover files no listing uses"] = sorted(
        f"{path.parent.name}/{path.name}"
        for path in IMAGES.glob("*/*.webp")
        if f"{path.parent.name}/{path.name}" not in used
    )
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", default=str(ROOT / "data" / "catalog.json"))
    parser.add_argument("--qa", type=Path, default=ROOT / "data" / "site" / "qa.json",
                        help="QA output from the same normalize run as the catalog")
    parser.add_argument("--replay", type=Path, default=qa_reporting.ARTIFACT)
    parser.add_argument("--override-base", default="HEAD",
                        help="compare override additions/edits to this git revision (default: HEAD)")
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        return self_test()
    path = Path(args.catalog)
    if not path.exists():
        print("[check-ledgers] %s not found, run the normalizer first" % path,
              file=sys.stderr)
        return 1
    catalog = json.loads(path.read_text(encoding="utf-8"))
    qa = _read(args.qa, {})
    if (not isinstance(qa, dict) or not catalog.get("generated_at")
            or qa.get("generated_at") != catalog["generated_at"]):
        print("[check-ledgers] catalog and QA must come from the same normalize run", file=sys.stderr)
        return 1

    paused = _expired_paused_listings(catalog, RAW)
    hard, warn = [], []
    reasons: dict[str, int | None] = {}
    replay = qa_reporting.read_json(args.replay, {})
    effects, reason = qa_reporting.override_evidence(replay, catalog, path)
    if effects is None:
        hard.append(f"override reach and effect unverified: {reason}")
        reasons["Override reach and effect unverified"] = None
    else:
        hard, warn = check_overrides(catalog, paused, effects=effects)
        reasons["Unreachable overrides"] = len(hard)
        reasons["Overrides deferred for a paused source"] = sum("retained for a paused source" in w for w in warn)
        reasons["Overrides deferred for a temporarily missing listing"] = sum("temporarily missing listing" in w for w in warn)
        reasons["Overrides at rest"] = sum(DORMANT_OVERRIDE in w for w in warn)
        reasons["Overrides retained for confirmed-gone listings"] = sum(RETAINED_OVERRIDE in w for w in warn)
        for evidence in effects.values():
            if evidence["shadowed"]:
                reasons["Shadowed override routes"] = (reasons.get("Shadowed override routes") or 0) + len(evidence["shadowed"])
            for result in evidence["fields"].values():
                category = result.get("disposition") or result["effect"]
                if result.get("requires_full_replay"):
                    category = "unverified catalog-wide effect"
                elif category == "correction":
                    continue
                elif category == "provenance_only" or _settles_dispute(result):
                    category = CONFIRMED_OVERRIDE
                key = f"Override fields · {category.replace('_', ' ')}"
                reasons[key] = (reasons.get(key) or 0) + 1
        hard.extend(check_override_effect(effects))
        try:
            base = subprocess.check_output(
                ["git", "show", f"{args.override_base}:data/specs/overrides.json"],
                cwd=ROOT, stderr=subprocess.DEVNULL)
            hard.extend(check_override_diff(json.loads(base), _read(reference.OVERRIDES_PATH, {}), effects))
        except (OSError, ValueError, subprocess.CalledProcessError):
            hard.append("override diff unverified: baseline revision or its ledger could not be read")
    full_cases, case_error = replay_cases(replay, catalog, path)
    if case_error:
        hard.append(f"QA dismissal reach unverified: {case_error}")
    for line in warn:
        level = "info" if RETAINED_OVERRIDE in line or DORMANT_OVERRIDE in line else "warn"
        print(f"  [{level}] {line}")
    if paused.keys:
        print(f"  [info] last expired snapshot of paused sources: {len(paused.keys)} listings; "
              "matching manual groups and covers retained")
    failed = list(hard)
    detail_diagnostics = {}
    for label, items in check_budgets(catalog, paused, qa={"cases": full_cases or []},
                                      detail_diagnostics=detail_diagnostics).items():
        if label == "qa_dismissed keys with no case" and full_cases is None:
            reasons[label] = None
            print(f"  {label:42} unverified (budget {BUDGETS[label]})")
            continue
        reasons[label] = len(items)
        if label in RESTING_NOTES:
            print("  %-42s %4d (%s)" % (label, len(items), RESTING_NOTES[label]))
            if args.verbose:
                for item in items:
                    print("      " + item)
            continue
        budget = BUDGETS[label]
        print("  %-42s %4d (budget %d)" % (label, len(items), budget))
        if args.verbose or len(items) > budget:
            for item in items[:40]:
                print("      " + item)
        if len(items) > budget:
            failed.append(f"{label}: {len(items)} > budget {budget}")
    if args.verbose:
        for vendor, detail in detail_diagnostics.items():
            print(f"  [info] {vendor} detail evidence: {json.dumps(detail, sort_keys=True)}")
    print("[ledger-reasons] " + json.dumps(reasons, sort_keys=True))
    if failed:
        for line in failed:
            print("  [fail] " + line)
        print("[check-ledgers] %d failure(s)" % len(failed))
        return 1
    print("[check-ledgers] every ledger points at live data (or is within budget)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
