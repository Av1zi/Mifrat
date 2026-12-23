from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "site" / "scripts"))

import screenshots  # noqa: E402

ORIGIN = "https://mifrat.test"
SITEMAP_NS = "http://www.sitemaps.org/schemas/sitemap/0.9"


def _write_sitemap(root: Path, locs: list[str]) -> None:
    entries = "".join(f"<url><loc>{loc}</loc></url>" for loc in locs)
    (root / "sitemap.xml").write_text(
        f'<?xml version="1.0" encoding="UTF-8"?>'
        f'<urlset xmlns="{SITEMAP_NS}">{entries}</urlset>',
        encoding="utf-8",
    )


def _write_clean_dist(
    root: Path,
    *,
    canonical: str = f"{ORIGIN}/",
    og_url: str = f"{ORIGIN}/",
    robots_sitemap: str = f"{ORIGIN}/sitemap.xml",
    locs: list[str] | None = None,
) -> None:
    data_dir = root / "data" / "site"
    data_dir.mkdir(parents=True)
    (data_dir / "products.json").write_text("{}", encoding="utf-8")
    (root / "index.html").write_text(
        '<html><head>'
        f'<link rel="canonical" href="{canonical}">'
        f'<meta property="og:url" content="{og_url}">'
        '</head><body></body></html>',
        encoding="utf-8",
    )
    (root / "robots.txt").write_text(
        f"User-agent: *\nSitemap: {robots_sitemap}\n",
        encoding="utf-8",
    )
    _write_sitemap(root, [f"{ORIGIN}/"] if locs is None else locs)


class StaticSmokeTest(unittest.TestCase):
    def test_clean_minimal_dist_has_no_issues(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_clean_dist(root)
            self.assertEqual(screenshots.static_smoke(root), [])

    def test_quality_fragment_with_query_in_sitemap_is_flagged(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_clean_dist(root)
            bad_loc = f"{ORIGIN}/#/quality?draft=1"
            _write_sitemap(root, [f"{ORIGIN}/", bad_loc])
            issues = screenshots.static_smoke(root)
            self.assertIn(
                {"shot": "smoke", "sitemap": bad_loc},
                issues,
            )

    def test_canonical_and_og_url_origin_mismatch_is_flagged(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_clean_dist(
                root,
                canonical=f"{ORIGIN}/",
                og_url="https://other.mifrat.test/",
            )
            issues = screenshots.static_smoke(root)
            self.assertTrue(any("urls" in issue for issue in issues), issues)

    def test_diagnostic_payload_under_data_is_flagged(self) -> None:
        cases = [
            ("data/site/spec_report.json", "{}"),
            ("data/site/products.json", '{"meta": {"diagnostic": true}}'),
            ("data/qa/export.json", "{}"),
        ]
        for relative, payload in cases:
            with self.subTest(relative=relative):
                with tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    _write_clean_dist(root)
                    target = root / relative
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(payload, encoding="utf-8")
                    issues = screenshots.static_smoke(root)
                    self.assertTrue(
                        any(
                            issue.get("customer data") == relative
                            for issue in issues
                        ),
                        issues,
                    )

    def test_missing_index_or_sitemap_is_flagged_not_raised(self) -> None:
        for missing, expected_key in [
            ("index.html", "index"),
            ("sitemap.xml", "sitemap"),
        ]:
            with self.subTest(missing=missing):
                with tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    _write_clean_dist(root)
                    (root / missing).unlink()
                    try:
                        issues = screenshots.static_smoke(root)
                    except Exception as exc:  # pragma: no cover - failure path
                        self.fail(f"static_smoke raised for missing {missing}: {exc}")
                    self.assertTrue(
                        any(expected_key in issue for issue in issues),
                        issues,
                    )


if __name__ == "__main__":
    unittest.main()
