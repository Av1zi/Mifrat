"""Archive stale QA dismissals after owner approval; dry-run unless --apply.

Run only after normalizing. Current cases (including dismissed ones), aliases,
inactive entries and fuzzy decisions are preserved. No current case is dismissed.
"""
from __future__ import annotations

import argparse
import json
import os
from collections import Counter
from contextlib import nullcontext
from pathlib import Path

if __package__:
    from .check_ledgers import ROOT, replay_cases, stale_dismissals
else:
    from check_ledgers import ROOT, replay_cases, stale_dismissals
from scraper import qa_reporting
from scraper.qa_tool import _write_lock
from scraper.site_data import _write_json_atomic


def _live_product_ids(catalog: dict) -> set[str]:
    products = catalog.get("products")
    live: set[str] = set()
    if isinstance(products, dict):
        for key, value in products.items():
            pid = key
            if isinstance(value, dict):
                pid = value.get("product_id") or value.get("id") or key
            if isinstance(pid, str) and pid:
                live.add(pid)
    elif isinstance(products, list):
        for value in products:
            if isinstance(value, str) and value:
                live.add(value)
            elif isinstance(value, dict):
                pid = value.get("product_id") or value.get("id")
                if isinstance(pid, str) and pid:
                    live.add(pid)
    return live


def preview_summary(stale: list[str], catalog: dict) -> dict:
    live = _live_product_ids(catalog)
    aliases = catalog.get("pid_aliases")
    if not isinstance(aliases, dict):
        aliases = None
    by_kind: Counter[str] = Counter()
    counts = {"live_product": 0, "aliased_product": 0,
              "absent_product": 0, "unclassified": 0}
    for key in stale:
        parts = key.split("|", 2) if isinstance(key, str) else []
        if (len(parts) != 3 or not parts[0] or not parts[1]
                or (not parts[2] and parts[0] not in {
                    "identity_merge", "variant_conflict", "packaging_conflict"})):
            counts["unclassified"] += 1
            continue
        kind, pid, suffix = parts
        by_kind[kind] += 1
        followed_pids: set[str] = {pid}
        seen_pids = {pid}
        current_pid = pid
        malformed = False
        while aliases is not None and current_pid in aliases:
            target = aliases[current_pid]
            if (not isinstance(target, str) or not target or "|" in target
                    or target in seen_pids):
                malformed = True
                break
            seen_pids.add(target)
            followed_pids.add(target)
            current_pid = target
        if malformed or not followed_pids:
            counts["unclassified"] += 1
            continue
        mapped_live = (followed_pids - {pid}) & live
        if mapped_live:
            if len(mapped_live) == 1:
                counts["aliased_product"] += 1
            else:
                counts["unclassified"] += 1
        elif pid in live:
            counts["live_product"] += 1
        else:
            counts["absent_product"] += 1
    return {
        "total": len(stale),
        "by_kind": dict(sorted(by_kind.items())),
        "live_product": counts["live_product"],
        "aliased_product": counts["aliased_product"],
        "absent_product": counts["absent_product"],
        "unclassified": counts["unclassified"],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="requires owner approval")
    parser.add_argument("--archive", type=Path, help="new archive file; required with --apply")
    parser.add_argument("--key", action="append", help="review only this candidate (repeatable)")
    parser.add_argument("--summary", action="store_true",
                        help="print aggregate JSON counts for the selected preview")
    args = parser.parse_args()
    if args.summary and (args.apply or args.archive is not None):
        parser.error("--summary cannot be combined with --apply or --archive")
    if args.apply and (not args.archive or args.archive.exists()):
        parser.error("--apply needs a new --archive path (never overwrites an archive)")
    path = ROOT / "data/matching/qa_dismissed.json"
    catalog_path = ROOT / "data/catalog.json"
    with _write_lock() if args.apply else nullcontext():
        ledger = json.loads(path.read_text(encoding="utf-8"))
        catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
        replay = qa_reporting.read_json(qa_reporting.ARTIFACT, {})
        cases, problem = replay_cases(replay, catalog, catalog_path)
        if cases is None:
            parser.error(f"{problem}. Normalize before reviewing dismissals.")
        if args.apply:
            _, problem = qa_reporting.override_evidence(replay, catalog, catalog_path)
            if problem:
                parser.error(f"{problem}. Normalize again before archiving.")
        stale = stale_dismissals(ledger, cases, catalog.get("pid_aliases"))
        if args.key:
            invalid = set(args.key) - set(stale)
            if invalid:
                parser.error("keys outside current candidates: " + ", ".join(sorted(invalid)))
            stale = sorted(set(args.key))
        if args.summary:
            print(json.dumps(preview_summary(stale, catalog), ensure_ascii=False, sort_keys=True))
            return 0
        print(f"[qa-dismissals] {len(stale)} stale active entries selected; "
              f"{len(ledger) - len(stale)} entries preserved")
        for key in stale:
            print(f"  {key}")
        if not args.apply or not stale:
            return 0
        archive = {"catalog_generated_at": catalog["generated_at"],
                   "reason": "Owner-approved removal: no current case after following pid aliases",
                   "entries": {key: ledger[key] for key in stale}}
        args.archive.parent.mkdir(parents=True, exist_ok=True)
        # Archive first; if that fails the human decisions remain unchanged.
        with args.archive.open("x", encoding="utf-8") as handle:
            json.dump(archive, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        for key in stale:
            del ledger[key]
        _write_json_atomic(path, ledger, indent=2)
        print(f"[qa-dismissals] archived to {args.archive}; removed {len(stale)} stale entries")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
