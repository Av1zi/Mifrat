"""Summarize the local catalog and its last published checks without running a job."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _object(value, name):
    if not isinstance(value, dict):
        raise TypeError(f"expected an object for {name}")
    return value


def _count(row, key):
    value = row[key]
    if type(value) is not int or value < 0:
        raise ValueError(f"expected a nonnegative integer for {key}")
    return value


def _clock(doc):
    stamp = doc["generated_at"]
    at = datetime.fromisoformat(stamp)
    if at.tzinfo is None:
        raise ValueError("generated_at needs a time zone")
    return at


def build_snapshot(meta: dict, status: dict, report: dict) -> dict:
    catalog = _object(status["catalog"], "catalog")
    revision = meta.get("source_revision")
    if revision is not None and (not isinstance(revision, str) or not revision.strip()):
        raise ValueError("expected a source revision string or null")
    if _clock(meta) != _clock(catalog):
        raise ValueError("site metadata and status refer to different catalogs")
    if report["suite"] != "publish" or _clock(report) < _clock(catalog):
        raise ValueError("need a publish report at least as recent as the catalog")

    # Only qa_summary records the full queue. Legacy status.qa may be a sample.
    qa = _object(catalog["qa_summary"], "qa_summary")
    kinds = _object(qa["open_by_kind"], "open_by_kind")
    sample = _object(qa["sampled_open_by_kind"], "sampled_open_by_kind")
    if sum(_count(kinds, k) for k in kinds) != _count(qa, "open_total"):
        raise ValueError("open QA breakdown does not match its total")
    if any(_count(sample, k) > kinds.get(k, 0) for k in sample):
        raise ValueError("sample exceeds full QA counts")

    stale = {}
    vendors = _object(catalog["vendors"], "vendors")
    for name, vendor in vendors.items():
        stale[name] = _count(_object(vendor, "vendor"), "stale")
        if stale[name] > _count(vendor, "listings"):
            raise ValueError("stale count exceeds vendor listings")
    if sum(v["listings"] for v in vendors.values()) != _count(catalog, "listings"):
        raise ValueError("vendor counts do not match the catalog")

    # scripts/run_checks.py owns verdicts. Never copy check details or replay data.
    rows = report["checks"]
    if not isinstance(rows, list) or not rows:
        raise ValueError("expected a nonempty publish check list")
    names = set()
    results = {"pass": [], "warn": [], "fail": []}
    for row in rows:
        name, verdict = row["name"], row["status"]
        if not isinstance(name, str) or not name.strip() or name in names or verdict not in results:
            raise ValueError("invalid or duplicate publish check")
        names.add(name)
        results[verdict].append(name)
    if report["blocked"] is not bool(results["fail"]):
        raise ValueError("publish verdict disagrees with individual checks")

    return {
        "catalog_generated_at": catalog["generated_at"],
        "source_revision": revision,
        "products": _count(catalog, "products"),
        "listings": catalog["listings"],
        "stale_by_vendor": stale,
        "qa": {"open": qa["open_total"], "by_kind": kinds, "sampled": sum(sample.values())},
        "review_candidates": _count(catalog, "review_queue"),
        "publish": {"generated_at": report["generated_at"], "passed": len(results["pass"]),
                    "warnings": results["warn"], "failures": results["fail"]},
    }


def read_snapshot(root: Path) -> dict:
    def load(relative: str) -> dict:
        try:
            return _object(json.loads((root / relative).read_text(encoding="utf-8")), relative)
        except (OSError, TypeError, ValueError) as exc:
            raise ValueError(f"could not read {relative} as a JSON object") from exc

    return build_snapshot(load("data/site/meta.json"), load("data/ops/status.json"),
                          load("data/ops/checks.json"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="emit machine-readable counts")
    args = parser.parse_args()
    try:
        snapshot = read_snapshot(ROOT)
    except (KeyError, TypeError, ValueError) as exc:
        print(f"Cannot summarize launch data ({exc})", file=sys.stderr)
        return 2

    checks = snapshot["publish"]
    if args.json:
        print(json.dumps(snapshot, indent=2, sort_keys=True))
    else:
        qa = snapshot["qa"]
        print(f"Catalog {snapshot['catalog_generated_at']}  source {snapshot['source_revision'] or 'unknown'}")
        print(f"{snapshot['products']} products, {snapshot['listings']} listings")
        print("Stale listings", ", ".join(f"{k}={v}" for k, v in snapshot["stale_by_vendor"].items()))
        print(f"QA {qa['open']} open, {qa['sampled']} sampled, {snapshot['review_candidates']} raw review queue rows (overlap with QA)")
        print("Open by kind", ", ".join(f"{k}={v}" for k, v in qa["by_kind"].items()))
        print(f"Publish report {checks['generated_at']}  {checks['passed']} passed")
        print("Warnings", ", ".join(checks["warnings"]) or "none")
        print("Failures", ", ".join(checks["failures"]) or "none")
    return int(bool(checks["failures"]))


if __name__ == "__main__":
    raise SystemExit(main())
