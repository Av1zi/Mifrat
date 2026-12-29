#!/usr/bin/env python3
"""Flag sensitive changes that the owner did not make.

Always runs from `main` (.github/workflows/owner-review.yml), so a pull request
cannot edit the check that judges it. It reads metadata and file names only and
never runs code from a pull request.

* Open pull requests: one by anyone but the owner that touches a sensitive path
  gets a red `Owner review` status until the owner approves its latest commit.
* Pushes to main: automation may only write generated data. Anything else opens
  an issue and fails the run until the owner closes that issue.

Limit: GitHub reports a push made with the home runner's deploy key as the
owner. Those are recognized by the runner's committer name, which someone
holding the key could change. Pushes made with the owner's account always pass.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone

OWNER = "Av1zi"
ACTIONS_BOT = "github-actions[bot]"
AUTOMATION_COMMITTERS = {"nano-sync-bot", "pc-parts-il-bot"}
CONTEXT = "Owner review"
WINDOW = timedelta(days=3)

# What automation writes. Matching and spec decisions under data/ are the owner's.
OWNER_DATA = ("data/matching/", "data/specs/")
# Text and styling only. Every other path, including a new one, is sensitive.
HARMLESS = ("docs/", "site/src/styles/", "LICENSE", "README.md", "GLOSSARY.md", "PROJECT_OVERVIEW.md")
NANO = ("nano/", "scraper/", "scripts/", "requirements.txt", "scrapy.cfg")


def is_sensitive(path: str) -> bool:
    return not path.startswith(HARMLESS)


def is_generated_data(path: str) -> bool:
    return path.startswith("data/") and not path.startswith(OWNER_DATA)


def review_status(author: str, files: list[str], approved: bool) -> tuple[str, str]:
    """(state, description) for one pull request."""
    if author == OWNER:
        return "success", "Opened by the owner"
    hits = [path for path in files if is_sensitive(path)]
    if not hits:
        return "success", "No sensitive files"
    if approved:
        return "success", "Approved by the owner"
    where = "code the Nano runs" if any(path.startswith(NANO) for path in hits) else "sensitive files"
    return "failure", f"STOP: changes {where} ({len(hits)} files). Owner must review"


def owner_approved(reviews: list[dict], head: str) -> bool:
    """The owner's last verdict is an approval of exactly this commit."""
    verdicts = [
        review for review in reviews
        if (review.get("user") or {}).get("login") == OWNER
        and review["state"] in {"APPROVED", "CHANGES_REQUESTED", "DISMISSED"}
    ]
    return bool(verdicts) and verdicts[-1]["state"] == "APPROVED" and verdicts[-1]["commit_id"] == head


def push_problems(actor: str, kind: str, commits: list[tuple[str, list[str]]]) -> list[str]:
    """Why a push to main is unexpected. commits = [(committer, files), ...]"""
    if kind in {"force_push", "branch_deletion"}:
        return [f"{kind} by {actor}"]
    if actor not in {OWNER, ACTIONS_BOT}:
        return [f"pushed by {actor}"]
    return sorted({
        path
        for committer, files in commits
        if actor == ACTIONS_BOT or committer in AUTOMATION_COMMITTERS
        for path in files
        if not is_generated_data(path)
    })


def _run(*args: str) -> str:
    return subprocess.run(args, check=True, capture_output=True, encoding="utf-8").stdout


def _api(path: str, *, pages: bool = True) -> list[dict]:
    if not pages:
        return json.loads(_run("gh", "api", path))
    return [row for page in json.loads(_run("gh", "api", "--paginate", "--slurp", path)) for row in page]


def _commits(before: str, after: str) -> list[tuple[str, list[str]]]:
    span = after if set(before) == {"0"} else f"{before}..{after}"
    out = []
    for sha in _run("git", "rev-list", span).split():
        committer = _run("git", "show", "-s", "--format=%cn", sha).strip()
        # -m lists a merge against each parent, so nothing hides in a merge commit.
        names = _run("git", "-c", "core.quotepath=off", "diff-tree", "--root", "-m", "-r",
                     "--no-renames", "--no-commit-id", "--name-only", sha)
        out.append((committer, sorted(set(names.splitlines()))))
    return out


def check_pulls(repo: str, dry: bool) -> None:
    for pull in _api(f"repos/{repo}/pulls?state=open&per_page=100"):
        number, head, author = pull["number"], pull["head"]["sha"], pull["user"]["login"]
        files: list[str] = []
        approved = False
        if author != OWNER:
            rows = _api(f"repos/{repo}/pulls/{number}/files?per_page=100")
            files = [name for row in rows for name in (row["filename"], row.get("previous_filename")) if name]
            if len(rows) >= 3000:  # API limit: the rest is unseen
                files.append("(file list truncated)")
            approved = owner_approved(_api(f"repos/{repo}/pulls/{number}/reviews?per_page=100"), head)
        state, text = review_status(author, files, approved)
        print(f"PR {number} by {author}: {state} - {text}")
        if not dry:
            _run("gh", "api", "--silent", f"repos/{repo}/statuses/{head}",
                 "-f", f"state={state}", "-f", f"context={CONTEXT}", "-f", f"description={text}")


def check_main(repo: str, dry: bool, now: datetime) -> int:
    alerts = {
        issue["title"]: issue["state"]
        for issue in _api(f"repos/{repo}/issues?state=all&creator=app/github-actions&per_page=100")
    }
    waiting = checked = 0
    for push in _api(f"repos/{repo}/activity?ref=refs/heads/main&per_page=100", pages=False):
        if datetime.fromisoformat(push["timestamp"].replace("Z", "+00:00")) < now - WINDOW:
            continue
        checked += 1
        actor, kind, after = (push.get("actor") or {}).get("login", "unknown"), push["activity_type"], push["after"]
        plain = kind not in {"force_push", "branch_deletion"} and actor in {OWNER, ACTIONS_BOT}
        problems = push_problems(actor, kind, _commits(push["before"], after) if plain else [])
        if not problems:
            continue
        title = f"SECURITY: unexpected change on main ({after[:9]})"
        if alerts.get(title) == "closed":
            continue
        waiting += 1
        print(f"::error::{title}: {', '.join(problems[:10])}")
        if title not in alerts and not dry:
            listed = "\n".join(f"- `{path}`" for path in problems[:50])
            _run("gh", "issue", "create", "--repo", repo, "--title", title, "--body",
                 f"@{OWNER} a push recorded as `{actor}` changed something automation should not touch:\n\n{listed}\n\n"
                 f"https://github.com/{repo}/commit/{after}\n\n"
                 "If you do not recognize it, stop the Nano before its next run and revoke its deploy key. "
                 "Close this issue once you have reviewed the change.")
    print(f"main: {checked} recent pushes checked, {waiting} waiting for the owner")
    return waiting


def main() -> int:
    repo, dry = os.environ["GITHUB_REPOSITORY"], "--dry-run" in sys.argv
    check_pulls(repo, dry)
    return 1 if check_main(repo, dry, datetime.now(timezone.utc)) else 0


if __name__ == "__main__":
    sys.exit(main())
