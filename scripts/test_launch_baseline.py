"""Offline contract tests for the read-only launch summary."""

import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from scripts import launch_baseline as baseline


class LaunchBaselineTests(unittest.TestCase):
    def setUp(self):
        self.meta = {"generated_at": "2026-12-20T21:00:00Z", "source_revision": "fixture"}
        self.qa = {"open_total": 8, "open_by_kind": {"spec": 8},
                   "sampled_open_by_kind": {"spec": 2}}
        self.catalog = {"generated_at": "2026-12-20T23:00:00+02:00", "products": 5, "listings": 7,
                        "vendors": {"vendor": {"listings": 7, "stale": 3}},
                        "qa_summary": self.qa, "review_queue": 10}
        self.report = {"suite": "publish", "generated_at": "2026-12-20T21:03:00Z", "blocked": False,
                       "checks": [{"name": "ledgers", "status": "warn", "detail": "private diagnostic"},
                                  {"name": "publish_set", "status": "pass"}]}

    def snapshot(self):
        return baseline.build_snapshot(self.meta, {"catalog": self.catalog}, self.report)

    def test_uncapped_counts_and_check_names_only(self):
        result = self.snapshot()
        self.assertEqual((result["qa"]["open"], result["qa"]["sampled"], result["review_candidates"]),
                         (8, 2, 10))
        self.assertEqual(result["stale_by_vendor"], {"vendor": 3})
        self.assertEqual(result["publish"]["warnings"], ["ledgers"])
        self.assertNotIn("private diagnostic", json.dumps(result))

    def test_cli_human_and_json_review_queue(self):
        cases = (([], "raw review queue rows (overlap with QA)"), (["--json"], '"review_candidates": 10'))
        for flags, expected in cases:
            output = StringIO()
            argv = ["launch_baseline.py", *flags]
            with self.subTest(flags=flags), patch.object(baseline, "read_snapshot", return_value=self.snapshot()), \
                    patch("sys.argv", argv), redirect_stdout(output):
                self.assertEqual(baseline.main(), 0)
            self.assertIn(expected, output.getvalue())
            if flags:
                self.assertEqual(json.loads(output.getvalue())["review_candidates"], 10)

    def test_inconsistent_reports(self):
        for target, updates in (
            (self.meta, {"generated_at": "2026-12-20T20:59:00Z"}),
            (self.meta, {"source_revision": {"invalid": "not a revision"}}),
            (self.report, {"generated_at": "2026-12-20T20:59:00Z"}),
            (self.report, {"suite": "code"}),
            (self.report, {"blocked": True}),
            (self.report, {"checks": self.report["checks"] * 2}),
            (self.catalog, {"qa_summary": None}),
            (self.catalog, {"listings": 2}),
            (self.qa, {"open_total": 2}),
            (self.qa, {"sampled_open_by_kind": {"spec": 9}}),
            (self.qa, {"sampled_open_by_kind": {"unknown": 1}}),
            (self.qa, {"sampled_open_by_kind": {"spec": False}}),
        ):
            with self.subTest(updates=updates), patch.dict(target, updates), self.assertRaises((TypeError, ValueError)):
                self.snapshot()

    def test_cli_exit_codes_and_no_writes(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(baseline, "ROOT", Path(tmp)), \
                patch("sys.argv", ["launch_baseline.py", "--json"]):
            def run(expected):
                output = StringIO()
                with redirect_stdout(output), redirect_stderr(StringIO()):
                    self.assertEqual(baseline.main(), expected)
                if expected != 2:
                    self.assertIn("publish", json.loads(output.getvalue()))

            run(2)
            for name, obj in (("site/meta", self.meta), ("ops/status", {"catalog": self.catalog}),
                              ("ops/checks", self.report)):
                path = Path(tmp) / "data" / (name + ".json")
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(obj), encoding="utf-8")

            def contents():
                return {p: p.read_bytes() for p in Path(tmp).rglob("*") if p.is_file()}

            before = contents()
            run(0)
            self.assertEqual(contents(), before)
            self.report["checks"][1]["status"] = "fail"
            self.report["blocked"] = True
            checks = Path(tmp) / "data/ops/checks.json"
            checks.write_text(json.dumps(self.report), encoding="utf-8")
            run(1)
            checks.write_text("{", encoding="utf-8")
            run(2)
