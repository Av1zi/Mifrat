"""Offline regression for Nano unit errors and fallback failure diagnostics."""
from contextlib import redirect_stdout
import io
from pathlib import Path
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import diagnose_nano_scrapes as diagnostic


def main():
    output = io.StringIO()

    def read_bytes(path):
        if path == Path("/etc/systemd/system/pc-parts-il-onepc.service"):
            raise PermissionError("fixture: unit not readable")
        return b"fixture unit"

    def command(*args):
        if "-c" in args:
            return "{}"
        if args[:1] == ("journalctl",) and "pc-parts-il-tms-fallback.service" in args:
            return ("[error] TMS checkout contains unpublished work\n"
                    "[crawl-result] spider=tms_eilat outcome=partial rows=100\n"
                    "fixture private value\n")
        return ""

    try:
        with patch.object(Path, "is_file", return_value=True), \
             patch.object(Path, "read_bytes", read_bytes), \
             patch.object(Path, "read_text", return_value=""), \
             patch.object(Path, "iterdir", return_value=[
                 Path("tms-2026-12-06.eilat.json"), Path("onepc-2026-12-06.attempted"),
                 Path("onepc-2026-11-01.success"), Path("private.env"),
             ]), \
             patch.object(diagnostic, "read_command", side_effect=command), \
             patch.object(sys, "argv", ["diagnose", "--since", "2026-12-05"]), \
             redirect_stdout(output):
            code = diagnostic.main()
    except Exception as exc:
        print("[nano-diagnostics] FAIL", type(exc).__name__, "aborted collector")
        return 1
    text = output.getvalue()
    if code != 0 or '"unit_read_error": "PermissionError"' not in text or "ksp_runtime" not in text:
        print("[nano-diagnostics] FAIL: unit error not reported or runtime diagnostics not reached")
        return 1
    fallback = text.partition("pc-parts-il-tms-fallback.service ")[2].partition("\npc-parts-il-")[0]
    if ('"checkout_dirty": 1' not in fallback or '"partial": 1' not in fallback
            or "pc-parts-il-onepc-fallback.timer " not in text or "fixture private value" in text):
        print("[nano-diagnostics] FAIL: missing fallback signals or leaked raw journal output")
        return 1
    if ("home_markers ['onepc-2026-12-06.attempted', 'tms-2026-12-06.eilat.json']" not in text
            or "private.env" in text):
        print("[nano-diagnostics] FAIL: wrong home-vendor marker set")
        return 1
    print("[nano-diagnostics] pass - unit errors and fallback signals reported without raw logs")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
