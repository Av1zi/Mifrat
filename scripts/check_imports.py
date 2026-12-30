"""Every scraper module can be the first one imported, with no vendor traffic.

A circular import only fails for whoever enters the circle at the wrong place.
One such circle (specs -> icecat/mfr stores -> specs) used to be caught by a
fallback that switched the manufacturer, Icecat, retailer and AI tiers off
without a word, so the crawl tools and the catalog build could disagree.
"""
import importlib
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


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
    for failure in failures:
        print(f"[imports] FAIL {failure}")
    if not failures:
        print(f"[imports] pass - {len(names)} modules each load first in a fresh start")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
