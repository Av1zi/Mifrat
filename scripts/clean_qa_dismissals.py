"""Archive stale QA dismissals after owner approval; dry-run unless --apply.

Run only after normalizing. Current cases (including dismissed ones), aliases,
inactive entries and fuzzy decisions are preserved. No current case is dismissed.
"""
from __future__ import annotations

import argparse
import json
import os
from contextlib import nullcontext
from pathlib import Path

from check_ledgers import ROOT, replay_cases, stale_dismissals
from scraper import qa_reporting
from scraper.qa_tool import _write_lock
from scraper.site_data import _write_json_atomic


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="requires owner approval")
    parser.add_argument("--archive", type=Path, help="new archive file; required with --apply")
    parser.add_argument("--key", action="append", help="review only this candidate (repeatable)")
    args = parser.parse_args()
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
