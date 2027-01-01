#!/usr/bin/env python
"""Screenshot + smoke matrix for the built site.

Serves ``site/dist`` (run ``npm run build`` first), then visits every route in
he/en x light/dark x 375/768/1280 and records, per shot:

* console errors / uncaught page errors,
* horizontal overflow (document wider than the viewport),
* a PNG under ``--out`` (default ``site/screenshots/<label>``).

Exit code is non-zero when any console error, horizontal scroll or empty/404
route is found, so the same script doubles as the smoke test.

    python site/scripts/screenshots.py --label before
    python site/scripts/screenshots.py --label after --routes home,category-cpu --langs he

Smoke check (no PNGs; every route in he+en, light theme, 375px and 1280px):

    npm --prefix site run build
    python site/scripts/screenshots.py --smoke     # or: npm --prefix site run smoke

Needs ``pip install playwright`` and ``python -m playwright install chromium``.
Not run in CI (browser install cost); run it before a release or a UI change.
"""

from __future__ import annotations

import argparse
import functools
import http.server
import json
import socketserver
import sys
import threading
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path
from typing import Literal, cast
from urllib.parse import quote, urlsplit

SITE = Path(__file__).resolve().parent.parent
DIST = SITE / "dist"

WIDTHS = {"375": (375, 812), "768": (768, 1024), "1280": (1280, 800)}

# A draft that fills every builder slot (ids from data/site/*.json).
BUILD = {
    "cpu": ["model:cpu:ryzen79800x3d-tray"],
    "motherboard": ["mpn:motherboard:90mb1gc0m0eay0"],
    "memory": ["mpn:memory:f43200c16d32gvk"],
    "storage": ["mpn:storage:snv3s1000g"],
    "gpu": ["mpn:gpu:n506taerooc8gd"],
    "case": ["mpn:case:cc9011296ww"],
    "psu": ["mpn:psu:srpcgx851a5a32sfw"],
}

def seed_parts(category: str, count: int) -> list[dict]:
    """Use current catalog IDs and thumbnails in compare and saved fixtures."""
    products = json.loads((DIST / f"data/site/{category}.json").read_bytes())
    if len(products) < count:
        raise ValueError(f"Need {count} products in {category} for the smoke fixtures")
    return [
        {"id": p["id"], "category": category, "name": p["name"],
         "brand": p.get("brand"), "thumb": p.get("thumb") or p.get("image")}
        for p in products[:count]
    ]

ROUTES = {
    "home": ("", None),
    "categories": ("categories", None),
    "category-cpu": ("c/cpu", None),
    "category-gpu": ("c/gpu?q=rtx", None),
    "category-filtered": ("c/motherboard?f.socket=AM5&sort=price_desc", None),
    "category-pick": ("c/cpu?pick=cpu", BUILD),
    "product-gpu": ("p/gpu/mpn~gpu~n506taerooc8gd", None),
    "product-cpu": ("p/cpu/model~cpu~ryzen79800x3d-tray", None),
    "category-cpu-tray": ("c/cpu", None),
    "compare-cpu": ("compare", None),
    "compare-empty": ("compare", None),
    "saved": ("saved", None),
    "saved-empty": ("saved", None),
    "builder-empty": ("build", None),
    "builder-full": ("build", BUILD),
    "privacy": ("privacy", None),
    "terms": ("terms", None),
    "cookies": ("cookies", None),
    "accessibility": ("accessibility", None),
    "notfound": ("nope/nothing", None),
}


class Quiet(http.server.SimpleHTTPRequestHandler):
    """Like Cloudflare: /c/cpu serves c/cpu.html, and an address with no file the app."""

    def translate_path(self, path: str) -> str:
        file = Path(super().translate_path(path))
        if file.is_file() or file == DIST or file.suffix:
            return str(file)
        page = file.with_name(file.name + ".html")
        return str(page if page.is_file() else DIST / "app.html")

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002 - silence request log
        pass


def serve() -> tuple[socketserver.TCPServer, int]:
    handler = functools.partial(Quiet, directory=str(DIST))
    server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, server.server_address[1]


_BLOCKED_ROUTE_PARTS = {"admin", "qa", "quality"}
_DIAGNOSTIC_KEY_PARTS = {"qa", "spec", "quality"}


class _Head(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.canonical = ""
        self.og_url = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {name.lower(): value or "" for name, value in attrs}
        if tag.lower() == "link" and "canonical" in values.get("rel", "").lower().split():
            self.canonical = values.get("href", "").strip()
        elif tag.lower() == "meta" and values.get("property", "").lower() == "og:url":
            self.og_url = values.get("content", "").strip()


def _diag(obj: object, name: str = "") -> bool:
    normalized = name.lower().replace("-", "_")
    if "diagnostic" in normalized or _DIAGNOSTIC_KEY_PARTS & set(normalized.split("_")):
        return True
    if isinstance(obj, dict):
        return any(_diag(value, str(key)) for key, value in obj.items())
    if isinstance(obj, list):
        return any(_diag(value, name) for value in obj)
    return False


def _sitemap_locs(path: Path) -> list[str]:
    root = ET.parse(path).getroot()
    namespace = root.tag[1:].split("}", 1)[0] if root.tag.startswith("{") else ""
    loc_tag = f"{{{namespace}}}loc" if namespace else "loc"
    return [
        element.text.strip()
        for element in root.iter(loc_tag)
        if element.text and element.text.strip()
    ]


def _blocked_route(url: str) -> bool:
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    path = parsed.path.split("?", 1)[0]
    fragment = parsed.fragment.split("?", 1)[0]
    segments = {segment.lower() for segment in f"{path}/{fragment}".split("/")}
    return bool(segments & _BLOCKED_ROUTE_PARTS)


def static_smoke(dist: Path | str | None = None) -> list[dict]:
    root = Path(DIST if dist is None else dist)
    issues: list[dict] = []

    data_dir = root / "data"
    if data_dir.is_dir():
        for path in sorted(data_dir.rglob("*.json")):
            relative = path.relative_to(data_dir).with_suffix("")
            try:
                payload = json.loads(path.read_bytes())
            except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                issues.append({"shot": "smoke", "customer data": f"{path.relative_to(root)}: {exc}"})
                continue
            if any(_diag(None, part) for part in relative.parts) or _diag(payload):
                issues.append({"shot": "smoke", "customer data": path.relative_to(root).as_posix()})

    head = _Head()
    try:
        head.feed((root / "index.html").read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError) as exc:
        issues.append({"shot": "smoke", "index": str(exc)})

    try:
        robots = (root / "robots.txt").read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        robots = ""
        issues.append({"shot": "smoke", "robots": str(exc)})

    sitemaps = [
        line.split(":", 1)[1].strip()
        for line in robots.splitlines()
        if line.strip().lower().startswith("sitemap:")
    ]

    try:
        locs = _sitemap_locs(root / "sitemap.xml")
    except (OSError, ET.ParseError) as exc:
        locs = []
        issues.append({"shot": "smoke", "sitemap": str(exc)})

    for loc in locs:
        if _blocked_route(loc):
            issues.append({"shot": "smoke", "sitemap": loc})

    urls = [("canonical", head.canonical), ("og:url", head.og_url)]
    urls += [("robots", value) for value in sitemaps]
    urls += [("sitemap", value) for value in locs]
    origins: set[tuple[str, str]] = set()
    for _, value in urls:
        try:
            parsed = urlsplit(value)
        except ValueError:
            origins.add(("", ""))
            continue
        origins.add((parsed.scheme.lower(), parsed.netloc.lower()))
    if (
        len(origins) != 1
        or any(not scheme or not netloc for scheme, netloc in origins)
        or not locs
        or not sitemaps
    ):
        issues.append({"shot": "smoke", "urls": urls})
    return issues


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", default="shots")
    ap.add_argument("--out", default=None)
    ap.add_argument("--routes", default=",".join(ROUTES))
    ap.add_argument("--langs", default=None, help="default he,en")
    ap.add_argument("--themes", default=None, help="default light,dark (smoke: light)")
    ap.add_argument("--widths", default=None, help="default 375,768,1280 (smoke: 375,1280)")
    ap.add_argument(
        "--smoke",
        action="store_true",
        help="fast pass/fail check: no PNGs, light theme, 375+1280 widths (flags still override)",
    )
    ap.add_argument("--no-images", action="store_true", help="check only, skip PNGs")
    ap.add_argument("--viewport", action="store_true", help="capture the first screen only, not the full page")
    args = ap.parse_args()
    args.langs = args.langs or "he,en"
    args.themes = args.themes or ("light" if args.smoke else "light,dark")
    args.widths = args.widths or ("375,1280" if args.smoke else "375,768,1280")
    if args.smoke:
        args.no_images = True

    unknown = [r for r in args.routes.split(",") if r not in ROUTES]
    if unknown:
        print(f"unknown routes: {', '.join(unknown)} (known: {', '.join(ROUTES)})", file=sys.stderr)
        return 2

    if not (DIST / "index.html").exists():
        print("site/dist missing: run `npm --prefix site run build` first", file=sys.stderr)
        return 2

    cpus = seed_parts("cpu", 4)
    gpus = seed_parts("gpu", 1)
    routes = {**ROUTES, "compare-cpu": ("compare?ids=" + ",".join(quote(p["id"], safe="") for p in cpus), None)}
    seeds = {
        "category-cpu-tray": {"mifrat:compare": {"category": "cpu", "items": cpus[:3]}},
        "saved": {"mifrat:saved": [{**p, "savedAt": 1_000 + i} for i, p in enumerate(cpus[:3] + gpus)]},
        "compare-cpu": {"mifrat:compare": {"category": "cpu", "items": cpus}},
    }

    out = Path(args.out) if args.out else SITE / "screenshots" / args.label
    if not args.no_images:
        out.mkdir(parents=True, exist_ok=True)

    server, port = serve()
    base = f"http://127.0.0.1:{port}/"
    problems: list[dict] = []
    if args.smoke:
        problems.extend(static_smoke())
    total = 0

    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        for lang in args.langs.split(","):
            for theme in args.themes.split(","):
                for width in args.widths.split(","):
                    w, h = WIDTHS[width]
                    ctx = browser.new_context(
                        viewport={"width": w, "height": h},
                        locale="he-IL" if lang == "he" else "en-US",
                        color_scheme=cast(
                            Literal["dark", "light", "no-preference"], theme),
                    )
                    for name in args.routes.split(","):
                        route, seed = routes[name]
                        errors: list[str] = []
                        page = ctx.new_page()
                        # The Worker answers this one; the static server has no API.
                        page.route("**/api/lists", lambda r: r.fulfill(json={"id": "aB3xQ9"}))
                        page.on(
                            "console",
                            lambda m, errors=errors: errors.append(m.text)
                            if m.type == "error"
                            else None,
                        )
                        page.on("pageerror", lambda e, errors=errors: errors.append(str(e)))
                        init = (
                            f"localStorage.setItem('mifrat:lang','{lang}');"
                            f"localStorage.setItem('mifrat:theme','{theme}');"
                        )
                        if seed:
                            init += f"localStorage.setItem('mifrat:build',{json.dumps(json.dumps(seed))});"
                        else:
                            init += "localStorage.removeItem('mifrat:build');"
                        for key in ("mifrat:compare", "mifrat:saved"):
                            if key in seeds.get(name, {}):
                                init += f"localStorage.setItem('{key}',{json.dumps(json.dumps(seeds[name][key]))});"
                            else:
                                init += f"localStorage.removeItem('{key}');"
                        page.add_init_script(init)
                        page.goto(base + route, wait_until="networkidle")
                        page.evaluate("document.fonts.ready")
                        page.wait_for_timeout(500)
                        overflow = page.evaluate(
                            "document.documentElement.scrollWidth - document.documentElement.clientWidth"
                        )
                        total += 1
                        tag = f"{name} {lang}/{theme}/{width}"
                        if overflow > 1:
                            problems.append({"shot": tag, "overflow_px": overflow})
                        # "Loads" = the shell mounted real content, and only the
                        # notfound route may render the 404 view.
                        rendered = page.evaluate(
                            "({text: (document.getElementById('main-content') || document.body).innerText.trim().length,"
                            " notfound: !!document.querySelector('#main-content > .nf')})"
                        )
                        if rendered["text"] == 0:
                            problems.append({"shot": tag, "render": "empty page"})
                        if rendered["notfound"] != (name == "notfound"):
                            problems.append({"shot": tag, "render": "unexpected 404 view" if rendered["notfound"] else "expected 404 view"})
                        for e in errors:
                            # Short links need the Worker; the static server answers POST /api with 501
                            # (expected, the build link falls back to the long URL).
                            if "Failed to load resource" in e and "501" in e:
                                continue
                            problems.append({"shot": tag, "console": e})
                        if not args.no_images:
                            page.screenshot(
                                path=str(out / f"{name}.{lang}.{theme}.{width}.png"),
                                full_page=not args.viewport,
                            )
                        page.close()
                    ctx.close()
        browser.close()
    server.shutdown()

    print(f"{total} shots, {len(problems)} problems")
    for p in problems:
        print("  ", p)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
