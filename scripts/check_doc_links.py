"""Current guides must not point at files or headings that no longer exist.

Agents and contributors navigate by these files, so a renamed module or
heading has to fail here instead of misleading the next reader. Checks:

  * relative Markdown links, including #headings in Markdown targets;
  * backticked repository paths such as `scraper/matching.py`;
  * backticked names beside a path in AGENTS.md's change table.

Dated evidence (docs/archive, audits, qa-resolution, plans) is not checked:
it describes the repository as it was.

    python scripts/check_doc_links.py
    python scripts/check_doc_links.py --self-test
"""
from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parent.parent
GUIDES = (
    "AGENTS.md", "README.md", "PROJECT_OVERVIEW.md", "CONTRIBUTING.md", "GLOSSARY.md",
    "SECURITY.md", "docs/README.md", "docs/scraping.md", "docs/ops-alerts.md", "docs/qa-lessons.md",
    "docs/prompts/add-vendor-scraper.md", "site/README.md", "nano/NANO_README.md",
    "scraper/specs/README.md", "scraper/mfr/README.md", "scraper/icecat/README.md",
    "scraper/extract/README.md",
)
FENCE = re.compile(r"^(```|~~~).*?^\1[^\n]*$", re.M | re.S)
LINK = re.compile(r"\]\(([^)\s]+)\)")
CODE = re.compile(r"`([^`\n]+)`")
REPO_PATH = re.compile(r"(?:scraper|scripts|site|nano|docs|data|\.github)/[\w./-]*")
NAME = re.compile(r"_?[A-Za-z]+(?:_[A-Za-z]+)+")


def anchors(text: str) -> set[str]:
    """GitHub's heading ids: lowercase, punctuation dropped, spaces to dashes."""
    found: set[str] = set()
    for title in re.findall(r"^#{1,6} +(.+?) *#*$", FENCE.sub("", text), re.M):
        title = re.sub(r"\[([^]]*)\]\([^)]*\)", r"\1", title).lower()
        base = re.sub(r"[^\w\- ]", "", title).replace(" ", "-")
        slug, n = base, 0
        while slug in found:
            n += 1
            slug = f"{base}-{n}"
        found.add(slug)
    return found


def ignored(root: Path, path: str) -> bool:
    """Gitignored paths are local or built on demand, so absence is normal."""
    return subprocess.run(["git", "check-ignore", "-q", "--no-index", path], cwd=root,
                          stderr=subprocess.DEVNULL).returncode == 0


def problems(root: Path, guides: tuple[str, ...]) -> list[str]:
    found: list[str] = []
    for guide in guides:
        source = root / guide
        if not source.is_file():
            found.append(f"{guide}: guide is missing")
            continue
        text = FENCE.sub("", source.read_text(encoding="utf-8"))
        for target in LINK.findall(text):
            if re.match(r"[a-z][a-z0-9+.-]*:", target):
                continue
            path, _, anchor = unquote(target).partition("#")
            dest = (source.parent / path) if path else source
            if not dest.exists():
                found.append(f"{guide}: link to missing {target}")
            elif anchor and dest.suffix == ".md" and anchor not in anchors(dest.read_text(encoding="utf-8")):
                found.append(f"{guide}: no heading for {target}")
        for code in CODE.findall(text):
            if (REPO_PATH.fullmatch(code) and not (root / code).exists()
                    and not (source.parent / code).exists() and not ignored(root, code)):
                found.append(f"{guide}: `{code}` does not exist")
        if guide == "AGENTS.md":
            for row in (line for line in text.splitlines() if line.startswith("|")):
                codes = CODE.findall(row)
                files = [root / c for c in codes if (root / c).is_file()]
                body = "\n".join(f.read_text(encoding="utf-8") for f in files)
                found += [f"{guide}: `{c}` is in none of the files named in its row"
                          for c in codes if NAME.fullmatch(c) and files and c not in body]
    return found


def self_test() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "docs").mkdir()
        (root / "scraper").mkdir()
        (root / "scraper/a.py").write_text("def _real_name(): ...\n", encoding="utf-8")
        (root / "docs/b.md").write_text("# B\n## 1. Two words\n", encoding="utf-8")
        good = ("[b](docs/b.md#1-two-words) [web](https://example.com/x) `scraper/a.py`\n"
                "| `_real_name` in `scraper/a.py` |\n```\n[skip](gone.md)\n```\n")
        (root / "AGENTS.md").write_text(good, encoding="utf-8")
        clean = problems(root, ("AGENTS.md",))
        (root / "AGENTS.md").write_text(
            "[x](gone.md) [y](docs/b.md#nope) `scraper/gone.py`\n"
            "| `_old_name` in `scraper/a.py` |\n", encoding="utf-8")
        broken = problems(root, ("AGENTS.md", "README.md"))
    if clean or len(broken) != 5:
        print(f"[doc-links] self-test FAIL: clean={clean} broken={broken}")
        return 1
    print("[doc-links] self-test pass")
    return 0


def main(argv: list[str]) -> int:
    if "--self-test" in argv:
        return self_test()
    found = problems(ROOT, GUIDES)
    for problem in found:
        print(f"[doc-links] FAIL {problem}")
    if not found:
        print(f"[doc-links] pass - {len(GUIDES)} guides")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
