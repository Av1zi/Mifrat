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

    def test_rollback_refuses_unrecognized_release(self):
        state = ReleaseState({"old", "new"}, pinned="new", active="new")
        with self.assertRaises(TrustError):
            state.rollback("missing")
        self.assertEqual(state.active, "new")
        self.assertEqual(state.source_stops, {"forum"})

    def test_owner_approval_refuses_pinned_release_absent_from_releases(self):
        state = ReleaseState({"old"}, pinned="missing", active="old")
        with self.assertRaises(TrustError):
            state.owner_update("missing", owner_approved=True)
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

    def test_max_file_count_and_size_are_inclusive(self):
        files = {
            "snapshots/2026-12-20.jsonl": b"a" * DataRefresh.MAX_BYTES,
            "snapshots/2026-12-21.jsonl": b"b" * DataRefresh.MAX_BYTES,
        }
        self.assertEqual(len(files), DataRefresh.MAX_FILES)
        self.refresh.apply(files, manifest_for(files))
        for path, content in files.items():
            self.assertEqual(len(content), DataRefresh.MAX_BYTES)
            self.assertEqual((self.exchange / path).read_bytes(), content)
        self.assertEqual(
            {path.relative_to(self.exchange).as_posix() for path in self.exchange.rglob("*") if path.is_file()},
            set(files),
        )

    def test_mismatched_manifest_keys_are_rejected(self):
        files = {"snapshots/2026-12-20.jsonl": b'{"id": 1}\n'}
        manifest = manifest_for({"snapshots/2026-12-21.jsonl": b'{"id": 2}\n'})
        self.assert_rejected_without_write(files, manifest)

    def test_valid_digest_with_incorrect_size_is_rejected(self):
        path = "snapshots/2026-12-20.jsonl"
        content = b'{"id": 1}\n'
        manifest = {path: {"sha256": sha256(content), "size": len(content) + 1}}
        self.assert_rejected_without_write({path: content}, manifest)

    def test_exceeding_max_files_is_rejected(self):
        files = {
            "snapshots/2026-12-20.jsonl": b'{"id": 1}\n',
            "snapshots/2026-12-21.jsonl": b'{"id": 2}\n',
            "snapshots/2026-12-22.jsonl": b'{"id": 3}\n',
        }
        self.assertGreater(len(files), DataRefresh.MAX_FILES)
        self.assert_rejected_without_write(files, manifest_for(files))

    def test_invalid_second_entry_is_rejected_before_first_write(self):
        files = {
            "snapshots/2026-12-20.jsonl": b'{"id": 1}\n',
            "snapshots/2026-12-21.jsonl": b"new data",
        }
        manifest = manifest_for(files)
        manifest["snapshots/2026-12-21.jsonl"] = {
            "sha256": sha256(b"old data"),
            "size": len(b"new data"),
        }
        self.assert_rejected_without_write(files, manifest)

    def test_rejected_update_preserves_existing_snapshot(self):
        path = "snapshots/2026-12-20.jsonl"
        original = b'{"id": 1}\n'
        self.refresh.apply({path: original}, manifest_for({path: original}))
        target = self.exchange / path
        files = {
            path: b'{"id": 2}\n',
            "snapshots/2026-12-21.jsonl": b"new data",
        }
        manifest = manifest_for(files)
        manifest["snapshots/2026-12-21.jsonl"] = {
            "sha256": sha256(b"old data"),
            "size": len(b"new data"),
        }
        with self.assertRaises(TrustError):
            self.refresh.apply(files, manifest)
        self.assertEqual(target.read_bytes(), original)
        self.assertFalse(target.is_symlink())
        self.assertEqual(list((self.exchange / "snapshots").iterdir()), [target])
        self.assertFalse(any(entry.is_symlink() for entry in self.exchange.rglob("*")))
