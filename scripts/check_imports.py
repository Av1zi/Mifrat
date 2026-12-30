"""Every scraper module can be the first one imported, with no vendor traffic.

A circular import only fails for whoever enters the circle at the wrong place.
One such circle (specs -> icecat/mfr stores -> specs) used to be caught by a
fallback that switched the manufacturer, Icecat, retailer and AI tiers off
without a word, so the crawl tools and the catalog build could disagree.

Some workflow jobs install no packages (the one that publishes the catalog holds
the write token, so it stays bare). What they run must load on Python alone.
"""
import importlib
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# Run by jobs without a `pip install` step in .github/workflows.
BARE_SCRIPTS = ("scripts/check_publish_set.py", "scripts/owner_review.py", "scripts/scrape_window.py",
                "scripts/check_workflows.py", "scraper/night.py", "scraper/downsample.py")


def bare_failures() -> list[str]:
    """`-S` hides installed packages; the script is loaded but not run."""
    load = "import runpy, sys; sys.path.insert(0, '.'); runpy.run_path(sys.argv[1], run_name='loaded')"
    failures = []
    for script in BARE_SCRIPTS:
        result = subprocess.run([sys.executable, "-S", "-c", load, script], cwd=ROOT,
                                capture_output=True, text=True, encoding="utf-8")
        if result.returncode:
            failures.append(f"{script} without packages: {(result.stderr.strip().splitlines() or ['?'])[-1]}")
    return failures


def modules() -> list[str]:
    names = []
    for path in sorted((ROOT / "scraper").rglob("*.py")):
        parts = path.relative_to(ROOT).with_suffix("").parts
        if parts[-1] == "__main__" or "golden" in parts:
            continue  # command entry points
        names.append(".".join(parts[:-1] if parts[-1] == "__init__" else parts))
    return names


def main() -> int:
    failures = []
    names = modules()
    for name in names:
        for loaded in [m for m in sys.modules if m == "scraper" or m.startswith("scraper.")]:
            del sys.modules[loaded]
        try:
            importlib.import_module(name)
        except Exception as exc:  # any failure to load is the finding
            failures.append(f"{name}: {type(exc).__name__}: {exc}")
    failures += bare_failures()
    for failure in failures:
        print(f"[imports] FAIL {failure}")
    if not failures:
        print(f"[imports] pass - {len(names)} modules each load first in a fresh start, "
              f"{len(BARE_SCRIPTS)} workflow scripts load without packages")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
