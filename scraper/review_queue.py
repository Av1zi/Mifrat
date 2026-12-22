"""Local browser review tool for fuzzy product-match candidates.

Run from the repository root:
    python -m scraper.review_queue

Then open http://127.0.0.1:8765. Decisions are saved to
data/matching/review_decisions.json and are deliberately separate from the
automatic matcher until they are promoted to manual_products.json.
"""
from __future__ import annotations

import html
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from scraper.site_data import _write_json_atomic

ROOT = Path(__file__).resolve().parent.parent
QUEUE_PATH = ROOT / "data" / "review_queue.json"
DECISIONS_PATH = ROOT / "data" / "matching" / "review_decisions.json"
PORT = 8765
MAX_BODY_BYTES = 16 * 1024
_DECISIONS_LOCK = threading.Lock()


def load_data() -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    queue = json.loads(QUEUE_PATH.read_text(encoding="utf-8"))
    decisions = (
        json.loads(DECISIONS_PATH.read_text(encoding="utf-8"))
        if DECISIONS_PATH.exists()
        else {}
    )
    return queue, decisions


def listing_index() -> dict[str, dict[str, Any]]:
    catalog = json.loads((ROOT / "data" / "catalog.json").read_text(encoding="utf-8"))
    return {
        item["listing_key"]: item
        for item in catalog.get("listings", [])
        if item.get("listing_key")
    }


def _safe_href(url) -> str:
    """Escaped http(s) href, or "#" for anything else (titles/URLs are
    scraped, untrusted text — never interpolated raw into the page)."""
    text = str(url or "")
    if urlparse(text).scheme not in ("http", "https"):
        return "#"
    return html.escape(text, quote=True)


def _pair_key(listing_a: str, listing_b: str) -> str:
    return f"{listing_a}\n{listing_b}"


def _is_pair(item: Any) -> bool:
    return (
        isinstance(item, dict)
        and isinstance(item.get("listing_a"), str)
        and isinstance(item.get("listing_b"), str)
        and bool(item["listing_a"])
        and bool(item["listing_b"])
    )


def _stored_pair(value: Any) -> tuple[str, str] | None:
    if not _is_pair(value):
        return None
    return value["listing_a"], value["listing_b"]


def render_page() -> bytes:
    queue, decisions = load_data()
    listings = listing_index()
    pairs = [item for item in queue if _is_pair(item)]
    other_count = len(queue) - len(pairs)
    # Decisions follow the listing PAIR, not the queue index. A regenerated
    # queue inserts or shifts rows, so an index-keyed decision would label the
    # wrong pair. Numeric legacy keys still resolve only through the pair
    # stored on the decision value.
    by_pair: dict[tuple[str, str], Any] = {}
    for value in decisions.values():
        stored = _stored_pair(value)
        if stored is not None:
            by_pair[stored] = value.get("decision")
    rows = []
    for index, item in enumerate(pairs):
        pair = (item["listing_a"], item["listing_b"])
        decision = by_pair.get(pair)
        a = listings.get(pair[0], {})
        b = listings.get(pair[1], {})
        a_title = html.escape(str(a.get("title_raw", item.get("title_a", ""))))
        b_title = html.escape(str(b.get("title_raw", item.get("title_b", ""))))
        data_a = html.escape(pair[0], quote=True)
        data_b = html.escape(pair[1], quote=True)
        rows.append(
            f"""<article class="card" data-listing-a="{data_a}" data-listing-b="{data_b}">
<div><b>#{index}</b> {html.escape(str(item.get("category","")))} · score {html.escape(str(item.get("score","")))}</div>
<p><a target="_blank" href="{_safe_href(a.get("url",""))}">{a_title}</a></p>
<p><a target="_blank" href="{_safe_href(b.get("url",""))}">{b_title}</a></p>
<button type="button" onclick="decide(this,'match')">Match</button>
<button type="button" onclick="decide(this,'not_match')">Not a match</button>
<span class="decision">{html.escape(str(decision or ""))}</span>
</article>"""
        )
    qa_note = (
        f'<p class="qa-note">{other_count} other queue rows are handled by qa_tool.</p>'
    )
    page_html = """<!doctype html><meta charset="utf-8"><title>Mifrat review queue</title>
<style>body{font:16px system-ui;max-width:1000px;margin:2rem auto;background:#111;color:#eee}
.card{border:1px solid #555;padding:1rem;margin:1rem 0}.card a{color:#8cf}
button{margin-right:.5rem;padding:.4rem .8rem}.decision{margin-left:1rem;color:#8f8}</style>
<h1>Review queue</h1><p>Open both product links, then record the decision.</p>
""" + qa_note + "".join(rows) + """<script>
async function decide(button,decision){const card=button.closest('.card')
const body=new URLSearchParams({listing_a:card.dataset.listingA,listing_b:card.dataset.listingB,decision:decision})
let r=await fetch('/decision',{method:'POST',body:body})
if(r.ok){location.reload()}else{alert(await r.text())}}
</script>"""
    return page_html.encode("utf-8")


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/":
            self.send_error(404)
            return
        body = render_page()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _post_params(self) -> dict[str, list[str]] | None:
        headers = getattr(self, "headers", None)
        if headers is None:
            return None
        content_type = headers.get("Content-Type") or ""
        media_type = content_type.split(";", 1)[0].strip().lower()
        if media_type != "application/x-www-form-urlencoded":
            return None
        try:
            length = int(headers.get("Content-Length", ""))
        except (TypeError, ValueError):
            return None
        if length <= 0 or length > MAX_BODY_BYTES:
            return None
        raw = self.rfile.read(length)
        if len(raw) != length:
            return None
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            return None
        return parse_qs(text, keep_blank_values=True)

    @staticmethod
    def _single_param(params: dict[str, list[str]], name: str) -> str | None:
        values = params.get(name)
        if values is None or len(values) != 1:
            return None
        return values[0]

    def do_POST(self):
        if urlparse(self.path).path != "/decision":
            self.send_error(404)
            return
        params = self._post_params()
        if params is None:
            self.send_error(400, "invalid decision request")
            return
        listing_a = self._single_param(params, "listing_a")
        listing_b = self._single_param(params, "listing_b")
        decision = self._single_param(params, "decision")
        if not listing_a or not listing_b or decision not in {"match", "not_match"}:
            self.send_error(400, "invalid decision request")
            return
        with _DECISIONS_LOCK:
            queue, decisions = load_data()
            current_pairs = {
                (item["listing_a"], item["listing_b"])
                for item in queue
                if _is_pair(item)
            }
            if (listing_a, listing_b) not in current_pairs:
                self.send_error(400, "stale or missing pair")
                return
            pair_key = _pair_key(listing_a, listing_b)
            decisions[pair_key] = {
                "decision": decision,
                "listing_a": listing_a,
                "listing_b": listing_b,
            }
            for key in list(decisions):
                if key == pair_key:
                    continue
                if _stored_pair(decisions[key]) == (listing_a, listing_b):
                    del decisions[key]
            _write_json_atomic(DECISIONS_PATH, decisions, indent=2)
        self.send_response(204)
        self.end_headers()

    def log_message(self, format: str, *args: Any) -> None:
        return


if __name__ == "__main__":
    print(f"Review queue: http://127.0.0.1:{PORT}")
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
