"""Offline regression for the local review-queue tool (2026-12-10 audit).

Pins two rules: scraped titles/URLs are escaped in the served page (never
interpolated raw), and decisions follow the listing PAIR across queue
regeneration (legacy index-keyed entries resolve by their stored pair;
a new decision retires the legacy index slot). Temp-dir fixtures only.

Run: python scripts/check_review_queue.py
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scraper import review_queue  # noqa: E402


def main() -> int:
    failures: list[str] = []

    def expect(cond: bool, label: str) -> None:
        if not cond:
            failures.append(label)

    with tempfile.TemporaryDirectory() as tmp:
        td = Path(tmp)
        (td / "data").mkdir()
        queue = [
            {"category": "cpu", "score": 90, "listing_a": "tms:X", "listing_b": "yahav:Y",
             "title_a": "A", "title_b": "B"},
            {"category": "cpu", "score": 80, "listing_a": "tms:Z", "listing_b": "yahav:W",
             "title_a": "C", "title_b": "D"},
        ]
        (td / "review_queue.json").write_text(json.dumps(queue), encoding="utf-8")
        (td / "decisions.json").write_text(json.dumps({
            "0": {"decision": "match", "listing_a": "tms:X", "listing_b": "yahav:Y"},
        }), encoding="utf-8")
        catalog = {"listings": [
            {"listing_key": "tms:X", "title_raw": "A </p><script>alert(1)</script>",
             "url": 'https://example.com/b" onclick="alert(2)'},
            {"listing_key": "yahav:Y", "title_raw": "B", "url": "https://example.com/y"},
            {"listing_key": "tms:Z", "title_raw": "C", "url": "javascript:alert(3)"},
            {"listing_key": "yahav:W", "title_raw": "D", "url": "https://example.com/w"},
        ]}
        (td / "data" / "catalog.json").write_text(json.dumps(catalog), encoding="utf-8")

        saved = (review_queue.ROOT, review_queue.QUEUE_PATH, review_queue.DECISIONS_PATH)
        review_queue.ROOT = td
        review_queue.QUEUE_PATH = td / "review_queue.json"
        review_queue.DECISIONS_PATH = td / "decisions.json"
        try:
            page = review_queue.render_page().decode("utf-8")
            expect("<script>alert(1)" not in page, "raw <script> from a scraped title injected")
            expect("&lt;script&gt;" in page, "scraped title not escaped")
            expect('href="https://example.com/b" onclick=' not in page.replace("&quot;", '"x"'),
                   "href attribute breakout via quote in URL")
            expect("&quot;" in page, "URL quote not attribute-escaped")
            expect('href="javascript:' not in page, "javascript: href not neutralized")
            expect(page.count('class="decision">match') == 1,
                   "legacy index decision does not follow its pair")

            # POST a decision for the second pair (index 1), then regenerate
            # the queue in reverse order: the decision must follow its pair.
            handler = object.__new__(review_queue.Handler)
            handler.path = "/decision?index=1&decision=not_match"
            handler.send_error = lambda *a, **k: (_ for _ in ()).throw(AssertionError(a))
            handler.send_response = lambda *a, **k: None
            handler.end_headers = lambda *a, **k: None
            handler.do_POST()
            stored = json.loads((td / "decisions.json").read_text(encoding="utf-8"))
            expect(any(v.get("listing_a") == "tms:Z" and v.get("decision") == "not_match"
                       for v in stored.values()),
                   "POST did not store a pair-keyed decision")
            expect("1" not in stored, "POST left a legacy index slot behind")

            (td / "review_queue.json").write_text(json.dumps(list(reversed(queue))), encoding="utf-8")
            page2 = review_queue.render_page().decode("utf-8")
            expect('class="decision">not_match' in page2,
                   "pair decision did not follow its pair after queue reorder")
            expect(page2.count('class="decision">match') == 1,
                   "legacy pair decision lost after reorder")
        finally:
            review_queue.ROOT, review_queue.QUEUE_PATH, review_queue.DECISIONS_PATH = saved

    if failures:
        print(f"[review-queue] FAIL - {len(failures)} problem(s)")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    print("[review-queue] pass")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
