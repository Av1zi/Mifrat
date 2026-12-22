"""Offline regression for the local review-queue tool (2026-12-10 audit).

Pins the review tool safety rules. Scraped titles, URLs and pair ids are
escaped in the served page, non-pair QA rows are excluded and counted for
qa_tool, decisions resolve only through their stored listing pair, POSTs
require exact pair ids on /decision with bounded form bodies, reject stale
requests before writing, and updates preserve unrelated legacy slots while
writing atomically. Temp-dir fixtures only.

Run with python scripts/check_review_queue.py
"""
from __future__ import annotations

import io
import json
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlencode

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
        pair_a = ("tms:X", "yahav:Y")
        pair_b = ('tms:Z"Q', "yahav:W&R")
        queue = [
            {"category": "cpu", "score": 90, "listing_a": pair_a[0],
             "listing_b": pair_a[1], "title_a": "A", "title_b": "B"},
            {"kind": "qa", "product_id": "p1", "offers": [{"price": 10}]},
            {"category": "gpu", "score": 80, "listing_a": pair_b[0],
             "listing_b": pair_b[1], "title_a": "C", "title_b": "D"},
            {"kind": "qa_offer", "product_id": "p2", "offers": [{"price": 20}]},
        ]
        (td / "review_queue.json").write_text(json.dumps(queue), encoding="utf-8")
        (td / "decisions.json").write_text(json.dumps({
            "0": {"decision": "match", "listing_a": pair_a[0], "listing_b": pair_a[1]},
            "1": {"decision": "not_match", "listing_a": "tms:OLD", "listing_b": "yahav:OLD"},
            "qa-legacy": {"decision": "match", "product_id": "p1", "offers": []},
        }), encoding="utf-8")
        catalog = {"listings": [
            {"listing_key": pair_a[0], "title_raw": "A </p><script>alert(1)</script>",
             "url": 'https://example.com/b" onclick="alert(2)'},
            {"listing_key": pair_a[1], "title_raw": "B", "url": "https://example.com/y"},
            {"listing_key": pair_b[0], "title_raw": "C", "url": "javascript:alert(3)"},
            {"listing_key": pair_b[1], "title_raw": "D", "url": "https://example.com/w"},
        ]}
        (td / "data" / "catalog.json").write_text(json.dumps(catalog), encoding="utf-8")

        saved = (review_queue.ROOT, review_queue.QUEUE_PATH, review_queue.DECISIONS_PATH)
        review_queue.ROOT = td
        review_queue.QUEUE_PATH = td / "review_queue.json"
        review_queue.DECISIONS_PATH = td / "decisions.json"

        def post(
            fields: dict[str, str] | list[tuple[str, str]] | None = None,
            *,
            path: str = "/decision",
            content_type: str | None = "application/x-www-form-urlencoded",
        ) -> dict[str, object]:
            body = urlencode(fields or []).encode("utf-8")
            handler = object.__new__(review_queue.Handler)
            handler.path = path
            headers = {"Content-Length": str(len(body))}
            if content_type is not None:
                headers["Content-Type"] = content_type
            handler.headers = headers
            handler.rfile = io.BytesIO(body)
            result: dict[str, object] = {}

            def send_error(code: int, message: str | None = None,
                           explain: str | None = None) -> None:
                result["error"] = (code, message)

            handler.send_error = send_error
            handler.send_response = lambda code, message=None: result.setdefault("status", code)
            handler.end_headers = lambda *a, **k: None
            handler.do_POST()
            return result

        try:
            page = review_queue.render_page().decode("utf-8")
            expect("<script>alert(1)" not in page, "raw <script> from a scraped title injected")
            expect("&lt;script&gt;" in page, "scraped title not escaped")
            expect('href="https://example.com/b" onclick=' not in page,
                   "href attribute breakout via quote in URL")
            expect('href="https://example.com/b&quot; onclick=&quot;alert(2)' in page,
                   "URL quote not attribute-escaped")
            expect('href="javascript:' not in page, "javascript: href not neutralized")
            expect("p1" not in page and "p2" not in page,
                   "non-pair QA rows rendered as review cards")
            expect("2 other queue rows are handled by qa_tool" in page,
                   "non-pair row count not reported to qa_tool")
            expect('data-listing-a="tms:X" data-listing-b="yahav:Y"' in page,
                   "pair ids missing from dataset")
            expect('data-listing-a="tms:Z&quot;Q" data-listing-b="yahav:W&amp;R"' in page,
                   "dataset pair ids not attribute-escaped")
            expect("URLSearchParams" in page and "card.dataset.listingA" in page,
                   "browser POST does not send exact pair ids via URLSearchParams")
            expect(page.count('class="decision">match') == 1,
                   "legacy numeric decision does not resolve through its stored pair")
            expect('class="decision">not_match' not in page,
                   "stale numeric decision leaked onto an unrelated pair")

            before = (td / "decisions.json").read_text(encoding="utf-8")
            stale = post({"listing_a": "tms:GONE", "listing_b": "yahav:GONE",
                          "decision": "match"})
            expect(stale.get("error", (None,))[0] == 400,
                   "stale pair was not rejected")
            expect((td / "decisions.json").read_text(encoding="utf-8") == before,
                   "stale pair request wrote decisions")

            wrong_route = post(
                {"listing_a": pair_b[0], "listing_b": pair_b[1], "decision": "match"},
                path="/wrong",
            )
            expect(wrong_route.get("error", (None,))[0] == 404,
                   "wrong route was not rejected")
            expect((td / "decisions.json").read_text(encoding="utf-8") == before,
                   "wrong route request wrote decisions")

            empty = post({})
            expect(empty.get("error", (None,))[0] == 400,
                   "empty body was not rejected")
            expect((td / "decisions.json").read_text(encoding="utf-8") == before,
                   "empty body request wrote decisions")

            query_only = post(
                {},
                path="/decision?" + urlencode({
                    "listing_a": pair_b[0],
                    "listing_b": pair_b[1],
                    "decision": "match",
                }),
            )
            expect(query_only.get("error", (None,))[0] == 400,
                   "query-only decision request was not rejected")
            expect((td / "decisions.json").read_text(encoding="utf-8") == before,
                   "query-only request wrote decisions")

            invalid_requests: list[dict[str, str] | list[tuple[str, str]]] = [
                {"listing_a": pair_b[0], "listing_b": pair_b[1]},
                {"listing_a": pair_b[0], "decision": "match"},
                {"listing_a": pair_b[0], "listing_b": pair_b[1], "decision": "maybe"},
                [("listing_a", pair_b[0]), ("listing_a", pair_b[0]),
                 ("listing_b", pair_b[1]), ("decision", "match")],
                {"listing_a": pair_b[0], "listing_b": pair_b[1], "decision": "match",
                 "pad": "x" * (16 * 1024)},
            ]
            for fields in invalid_requests:
                bad = post(fields)
                expect(bad.get("error", (None,))[0] == 400,
                       f"invalid decision request was not rejected {fields}")
                expect((td / "decisions.json").read_text(encoding="utf-8") == before,
                       f"invalid decision request wrote decisions {fields}")

            wrong_type = post(
                {"listing_a": pair_b[0], "listing_b": pair_b[1], "decision": "match"},
                content_type="text/plain",
            )
            expect(wrong_type.get("error", (None,))[0] == 400,
                   "non-form decision request was not rejected")
            expect((td / "decisions.json").read_text(encoding="utf-8") == before,
                   "non-form decision request wrote decisions")

            # Rebase the queue after the page was rendered. Exact pair ids,
            # not the old positions, must select the intended row.
            (td / "review_queue.json").write_text(
                json.dumps(list(reversed(queue))), encoding="utf-8"
            )
            ok = post({"listing_a": pair_b[0], "listing_b": pair_b[1],
                       "decision": "not_match"})
            expect(ok.get("status") == 204, "valid pair POST did not return 204")
            stored = json.loads((td / "decisions.json").read_text(encoding="utf-8"))
            expect(any(v.get("listing_a") == pair_b[0] and v.get("listing_b") == pair_b[1]
                       and v.get("decision") == "not_match"
                       for v in stored.values() if isinstance(v, dict)),
                   "POST did not store a pair-keyed decision")
            expect("1" in stored and stored["1"].get("listing_a") == "tms:OLD",
                   "unrelated legacy numeric slot was removed")
            expect("qa-legacy" in stored, "unrelated QA decision slot was removed")

            page2 = review_queue.render_page().decode("utf-8")
            expect(page2.count('class="decision">not_match') == 1,
                   "pair decision did not follow its pair after queue rebase")
            expect(page2.count('class="decision">match') == 1,
                   "legacy pair decision lost after queue rebase")

            # A decision for the same pair under a legacy slot is superseded
            # only for that exact pair.
            stored["pair-old"] = {"decision": "match", "listing_a": pair_a[0],
                                  "listing_b": pair_a[1]}
            (td / "decisions.json").write_text(json.dumps(stored), encoding="utf-8")
            ok2 = post({"listing_a": pair_a[0], "listing_b": pair_a[1],
                        "decision": "not_match"})
            expect(ok2.get("status") == 204, "same-pair update failed")
            stored2 = json.loads((td / "decisions.json").read_text(encoding="utf-8"))
            expect("pair-old" not in stored2 and "0" not in stored2,
                   "superseded slots for the same pair were left behind")
            expect("1" in stored2 and "qa-legacy" in stored2,
                   "same-pair update removed unrelated decisions")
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
