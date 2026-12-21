import hashlib
import re
import tempfile
import unittest
from pathlib import Path


class TrustError(Exception):
    pass


def sha256(data): return hashlib.sha256(data).hexdigest()


def manifest_for(files):
    return {path: {"sha256": sha256(content), "size": len(content)} for path, content in files.items()}


class ReleaseState:
    def __init__(self, releases, pinned, active):
        self.releases = set(releases)
        self.pinned = pinned
        self.active = active
        self.source_stops = {"forum"}

    def owner_update(self, digest, owner_approved):
        if not owner_approved or digest != self.pinned or digest not in self.releases:
            raise TrustError("reviewed pin and owner approval required")
        self.active = digest

    def rollback(self, digest):
        if digest not in self.releases:
            raise TrustError("unknown rollback release")
        self.active = digest


class DataRefresh:
    MAX_FILES, MAX_BYTES = 2, 64
    SNAPSHOT = re.compile(r"snapshots/(\d{4}-\d{2}-\d{2})\.jsonl")

    def __init__(self, exchange):
        self.exchange = exchange

    def apply(self, files, manifest):
        if len(files) > self.MAX_FILES or set(manifest) != set(files):
            raise TrustError("manifest must match a bounded file set")
        checked = {}
        for path, content in files.items():
            if not self.SNAPSHOT.fullmatch(path) or not isinstance(content, bytes):
                raise TrustError("only dated snapshot data is accepted")
            if len(content) > self.MAX_BYTES:
                raise TrustError("snapshot exceeds the size limit")
            if manifest[path] != {"sha256": sha256(content), "size": len(content)}:
                raise TrustError("manifest digest or size is stale")
            checked[path] = content
        for path, content in checked.items():
            target = self.exchange / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)


class ReleaseStateTests(unittest.TestCase):
    def test_reviewed_pin_and_owner_approved_update(self):
        state = ReleaseState({"old", "new"}, pinned="new", active="old")
        state.owner_update("new", owner_approved=True)
        self.assertEqual(state.active, "new")

    def test_unapproved_or_unpinned_update_is_rejected(self):
        state = ReleaseState({"old", "new"}, pinned="new", active="old")
        with self.assertRaises(TrustError):
            state.owner_update("new", owner_approved=False)
        with self.assertRaises(TrustError):
            state.owner_update("old", owner_approved=True)
        self.assertEqual(state.active, "old")

    def test_rollback_preserves_source_stops(self):
        state = ReleaseState({"old", "new"}, pinned="new", active="old")
        state.owner_update("new", owner_approved=True)
        state.rollback("old")
        self.assertEqual(state.active, "old")
        self.assertEqual(state.source_stops, {"forum"})


class DataRefreshTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.exchange = Path(temporary.name) / "exchange"
        self.refresh = DataRefresh(self.exchange)

    def assert_rejected_without_write(self, files, manifest):
        with self.assertRaises(TrustError):
            self.refresh.apply(files, manifest)
        self.assertFalse(self.exchange.exists())

    def test_valid_dated_snapshot_is_accepted(self):
        files = {"snapshots/2026-12-20.jsonl": b'{"id": 1}\n'}
        self.refresh.apply(files, manifest_for(files))
        target = self.exchange / "snapshots/2026-12-20.jsonl"
        self.assertEqual(target.read_bytes(), files["snapshots/2026-12-20.jsonl"])

    def test_unrelated_and_executable_paths_are_rejected(self):
        for path in ("notes.txt", "bin/runner.py", "launcher", "snapshots/2026-12-20.txt"):
            with self.subTest(path=path):
                files = {path: b"content"}
                self.assert_rejected_without_write(files, manifest_for(files))

    def test_stale_hash_and_oversize_are_rejected(self):
        path = "snapshots/2026-12-20.jsonl"
        files = {path: b"new data"}
        stale = {path: {"sha256": sha256(b"old data"), "size": len(b"new data")}}
        self.assert_rejected_without_write(files, stale)
        oversized = {path: b"x" * (DataRefresh.MAX_BYTES + 1)}
        self.assert_rejected_without_write(oversized, manifest_for(oversized))
