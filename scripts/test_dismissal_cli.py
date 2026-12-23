import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from scripts import clean_qa_dismissals as cli


class DismissalCliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.ledger = {
            "gpu|old|legacy": {"reason": "stale"},
            "cpu|keep|current": {"reason": "keep"},
            "ram|keep|current": {"reason": "keep"},
        }
        self.catalog = {
            "generated_at": "2026-01-01T00:00:00Z",
            "products": [{"product_id": "new", "name": "New GPU"}],
            "pid_aliases": {"old": "new"},
        }
        self.replay = {"artifact": "invented"}
        self.cases = {"gpu|old|legacy": {"status": "current"}}
        self.stale = ["gpu|old|legacy"]
        self.qa_path = self.root / "data/matching/qa_dismissed.json"
        self.catalog_path = self.root / "data/catalog.json"
        self.qa_path.parent.mkdir(parents=True, exist_ok=True)
        self.qa_path.write_text(
            json.dumps(self.ledger, indent=2) + "\n", encoding="utf-8")
        self.catalog_path.write_text(
            json.dumps(self.catalog, indent=2) + "\n", encoding="utf-8")

        self.replay_cases = self._start(mock.patch.object(
            cli, "replay_cases", return_value=(self.cases, None)))
        self.stale_dismissals = self._start(mock.patch.object(
            cli, "stale_dismissals", return_value=self.stale))
        self.read_json = self._start(mock.patch.object(
            cli.qa_reporting, "read_json", return_value=self.replay))
        self.write_lock = self._start(mock.patch.object(cli, "_write_lock"))
        self.write_json = self._start(mock.patch.object(
            cli, "_write_json_atomic",
            side_effect=AssertionError("unexpected write")))
        self._start(mock.patch.object(cli, "ROOT", self.root))

    def _start(self, patcher):
        started = patcher.start()
        self.addCleanup(patcher.stop)
        return started

    def _run_main(self, *args):
        stdout, stderr = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "argv", ["clean_qa_dismissals.py", *args]):
            with redirect_stdout(stdout), redirect_stderr(stderr):
                code = cli.main()
        return code, stdout.getvalue(), stderr.getvalue()

    def test_summary_alias_counts(self):
        code, out, err = self._run_main("--summary")
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        self.assertEqual(json.loads(out), {
            "absent_product": 0, "aliased_product": 1, "by_kind": {"gpu": 1},
            "live_product": 0, "total": 1, "unclassified": 0,
        })
        self.replay_cases.assert_called_once_with(
            self.replay, self.catalog, self.catalog_path)
        self.stale_dismissals.assert_called_once_with(
            self.ledger, self.cases, self.catalog["pid_aliases"])
        self.read_json.assert_called_once_with(cli.qa_reporting.ARTIFACT, {})
        self.write_lock.assert_not_called()
        self.write_json.assert_not_called()

    def test_summary_rejects_apply_and_archive(self):
        invocations = [
            ["--summary", "--apply"],
            ["--summary", "--archive", str(self.root / "archive.json")],
        ]
        for args in invocations:
            with self.subTest(args=args):
                stderr = io.StringIO()
                with mock.patch.object(sys, "argv", ["clean_qa_dismissals.py", *args]):
                    with redirect_stderr(stderr), self.assertRaises(SystemExit) as raised:
                        cli.main()
                self.assertEqual(raised.exception.code, 2)
                self.assertIn("--summary cannot be combined", stderr.getvalue())
        self.read_json.assert_not_called()
        self.replay_cases.assert_not_called()
        self.write_lock.assert_not_called()
        self.write_json.assert_not_called()

    def test_summary_preserves_qa_dismissed_bytes(self):
        before = self.qa_path.read_bytes()
        code, out, err = self._run_main("--summary")
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        self.assertEqual(json.loads(out)["aliased_product"], 1)
        self.assertEqual(self.qa_path.read_bytes(), before)
        self.write_lock.assert_not_called()
        self.write_json.assert_not_called()

    def test_default_preview_prints_preserved_count(self):
        before = self.qa_path.read_bytes()
        code, out, err = self._run_main()
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        lines = out.splitlines()
        self.assertIn(
            "[qa-dismissals] 1 stale active entries selected; 2 entries preserved",
            lines,
        )
        self.assertIn("  gpu|old|legacy", lines)
        self.assertEqual(self.qa_path.read_bytes(), before)
        self.write_lock.assert_not_called()
        self.write_json.assert_not_called()


if __name__ == "__main__":
    unittest.main()
