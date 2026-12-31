#!/usr/bin/env python3
"""Email the owner only about problems that did not clear on their own.

GitHub emails every failed run, including test runs on other branches and
failures that the next run or a fix clears within the hour. This reports a
problem once, on one GitHub issue that mentions the owner, when:

* a workflow on main has been failing for GRACE_HOURS and no newer run passed;
* the Cloudflare build of the site has been failing that long;
* a shop that should be scraped nightly has no snapshot for STALE_HOURS (two
  missed nights). One bad night heals itself, so scrape-cloud runs are not judged.

The issue body lists what is open now. Only a new problem adds a comment, and
only comments and new issues send email; body and title edits are silent, so a
recovery sends nothing. owner_review.py opens its own issues.

    python3 -m scripts.problem_alert [--dry-run | --self-test]
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

OWNER = "Av1zi"
BOT = "github-actions[bot]"
GRACE_HOURS = 3
# A newer run in progress may be the fix; stop waiting for it after this long.
MAX_WAIT_HOURS = 8
STALE_HOURS = 60
SKIP = {"scrape-cloud.yml", "owner-review.yml", "problem-alert.yml"}
BAD = {"failure", "timed_out", "startup_failure"}
CLOUDFLARE = "cloudflare-workers-and-pages"
STATUS = Path(__file__).resolve().parent.parent / "data" / "ops" / "status.json"
MARKER = re.compile(r"<!-- problem-alert: (.*?) -->")
TITLE_OPEN = "Mifrat needs you: something is broken"
TITLE_CLEAR = "Mifrat alerts: all clear"


def _time(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def failing_since(runs: list[dict], now: datetime) -> dict | None:
    """The first run of a failure that needs the owner, else None.

    runs: newest first, each {status, conclusion, at, url}.
    """
    done = [r for r in runs if r["status"] == "completed" and r["conclusion"] in BAD | {"success"}]
    if not done or done[0]["conclusion"] == "success":
        return None
    streak = []
    for run in done:
        if run["conclusion"] == "success":
            break
        streak.append(run)
    age = now - _time(streak[-1]["at"])
    if age < timedelta(hours=GRACE_HOURS):
        return None
    running = any(r["status"] != "completed" for r in runs[:runs.index(done[0])])
    if running and age < timedelta(hours=MAX_WAIT_HOURS):
        return None
    return {**streak[-1], "url": streak[0]["url"]}


def stale_shops(status: dict, now: datetime) -> list[tuple[str, str, str]]:
    """[(id, label, last crawl)] for shops with no snapshot for two nights."""
    out = []
    for vendor in status["vendors"]:
        if not vendor["active"] or vendor.get("paused"):
            continue
        crawls = status["crawls"].get(vendor["id"]) or []
        last = crawls[-1]["start"] if crawls else None
        if last is None or now - _time(last) > timedelta(hours=STALE_HOURS):
            out.append((vendor["id"], vendor["label"], last or "never"))
    return out


def known_keys(issue: dict | None) -> set[str]:
    match = MARKER.search((issue or {}).get("body") or "")
    return set(match.group(1).split()) if match else set()


def body(problems: dict[str, str]) -> str:
    lines = "\n".join(f"- {text}" for text in problems.values())
    text = f"Broken now:\n\n{lines}" if problems else "Nothing is broken now."
    return (f"{text}\n\nThis list updates itself every hour. You get an email only when a new "
            f"problem is added.\n\n<!-- problem-alert: {' '.join(sorted(problems))} -->")


def message(new: dict[str, str]) -> str:
    lines = "\n".join(f"- {text}" for text in new.values())
    return f"@{OWNER} this did not fix itself and needs you:\n\n{lines}\n\nAsk Claude to fix it, or open the link to see the error."


def plan(problems: dict[str, str], issue: dict | None) -> list[tuple[str, dict]]:
    """API writes: [("create" | "comment" | "edit", fields)]."""
    new = {key: text for key, text in problems.items() if key not in known_keys(issue)}
    if new and (issue is None or issue["state"] == "closed"):
        return [("create", {"title": TITLE_OPEN, "body": f"{message(new)}\n\n---\n\n{body(problems)}"})]
    writes: list[tuple[str, dict]] = []
    if new:
        writes.append(("comment", {"body": message(new)}))
    # Edit after the comment, so a failed comment is retried next hour.
    if issue and set(problems) != known_keys(issue):
        writes.append(("edit", {"title": TITLE_OPEN if problems else TITLE_CLEAR, "body": body(problems)}))
    return writes


def _api(path: str, *args: str) -> dict | list:
    out = subprocess.run(["gh", "api", path, *args], check=True, stdout=subprocess.PIPE, encoding="utf-8").stdout
    return json.loads(out)


def _workflow_runs(repo: str, name: str) -> list[dict]:
    rows = _api(f"repos/{repo}/actions/workflows/{name}/runs?branch=main&per_page=50")["workflow_runs"]
    return [
        {"status": r["status"], "conclusion": r["conclusion"], "at": r["updated_at"], "url": r["html_url"]}
        for r in rows
        # A fork's own `main` also matches branch=main.
        if r["event"] != "pull_request" and (r["head_repository"] or {}).get("full_name") == repo
    ]


def _site_builds(repo: str) -> list[dict]:
    out = []
    for commit in _api(f"repos/{repo}/commits?sha=main&per_page=15"):
        for run in _api(f"repos/{repo}/commits/{commit['sha']}/check-runs?per_page=100")["check_runs"]:
            if run["app"]["slug"] == CLOUDFLARE:
                out.append({"status": run["status"], "conclusion": run["conclusion"],
                            "at": run["completed_at"] or run["started_at"],
                            "url": f"https://github.com/{repo}/commit/{commit['sha']}"})
    return out


def find_problems(repo: str, now: datetime) -> dict[str, str]:
    problems: dict[str, str] = {}
    for flow in _api(f"repos/{repo}/actions/workflows?per_page=100")["workflows"]:
        name = flow["path"].removeprefix(".github/workflows/")
        if flow["state"] != "active" or "/" in name or name in SKIP:
            continue
        bad = failing_since(_workflow_runs(repo, name), now)
        if bad:
            effect = " New prices are not reaching the site." if name == "normalize-and-deploy.yml" else ""
            problems[f"workflow:{name}"] = f"**{flow['name']}** keeps failing since {bad['at']}.{effect} {bad['url']}"
    bad = failing_since(_site_builds(repo), now)
    if bad:
        problems["site-build"] = f"**The site build** on Cloudflare keeps failing since {bad['at']}, so changes are not going live. {bad['url']}"
    for vendor, label, last in stale_shops(json.loads(STATUS.read_text(encoding="utf-8")), now):
        problems[f"shop:{vendor}"] = f"**{label}** prices have not updated for two nights (last: {last}). https://mifrat.me/admin/"
    return problems


def main() -> int:
    repo, dry = os.environ["GITHUB_REPOSITORY"], "--dry-run" in sys.argv
    problems = find_problems(repo, datetime.now(timezone.utc))
    # Newest first. Anyone can open an issue, so trust only the bot's own.
    issue = next((i for i in _api(f"repos/{repo}/issues?state=all&creator=app/github-actions&per_page=100")
                  if i["user"]["login"] == BOT and MARKER.search(i["body"] or "")), None)
    print(f"{len(problems)} problems open: {', '.join(problems) or 'none'}")
    for action, fields in plan(problems, issue):
        print(f"{action}: {fields.get('title', '')}\n{fields['body']}")
        if dry:
            continue
        args = [part for key, value in fields.items() for part in ("-f", f"{key}={value}")]
        if action == "create":
            _api(f"repos/{repo}/issues", *args, "-f", f"assignees[]={OWNER}")
        elif action == "comment":
            _api(f"repos/{repo}/issues/{issue['number']}/comments", *args)
        else:
            _api(f"repos/{repo}/issues/{issue['number']}", "-X", "PATCH", *args)
    return 0


def self_test() -> int:
    now = datetime(2026, 12, 31, 12, tzinfo=timezone.utc)

    def run(hours: float, conclusion: str | None) -> dict:
        return {"status": "completed" if conclusion else "in_progress", "conclusion": conclusion,
                "at": (now - timedelta(hours=hours)).isoformat(), "url": f"run-{hours}"}

    def since(*runs: dict) -> str | None:
        return (failing_since(list(runs), now) or {}).get("url")

    assert since() is None
    assert since(run(1, "success"), run(9, "failure")) is None, "a later pass clears it"
    assert since(run(0.2, "failure"), run(1.3, "failure"), run(5, "success")) is None, "still in grace"
    assert since(run(1, "failure"), run(4, "failure"), run(9, "success")) == "run-1", "streak age counts, newest run is linked"
    assert since(run(1, "cancelled"), run(4, "failure")) == "run-4", "a cancelled run is no pass"
    assert since(run(0, None), run(4, "failure")) is None, "wait for the run in progress"
    assert since(run(0, None), run(9, "failure")) == "run-9", "but not forever"

    def shop(hours: float | None, **extra: object) -> list:
        crawls = [] if hours is None else [{"start": (now - timedelta(hours=hours)).isoformat()}]
        vendor = {"id": "x", "label": "X", "active": True, "paused": None, **extra}
        return stale_shops({"vendors": [vendor], "crawls": {"x": crawls}}, now)

    assert not shop(34) and shop(61) and shop(None)
    assert not shop(500, paused="why") and not shop(500, active=False)

    one, two = {"a": "A broke"}, {"a": "A broke", "b": "B broke"}

    def kinds(problems: dict, issue: dict | None) -> list[str]:
        return [action for action, _ in plan(problems, issue)]

    def stored(problems: dict, state: str = "open") -> dict:
        return {"state": state, "body": body(problems)}

    assert kinds({}, None) == [] and kinds(one, None) == ["create"]
    created = {"state": "open", "body": plan(one, None)[0][1]["body"]}
    assert kinds(one, created) == [], "an open problem is reported once"
    assert kinds(two, created) == ["comment", "edit"] and "A broke" not in plan(two, created)[0][1]["body"]
    assert kinds({}, created) == ["edit"], "recovery is silent"
    assert kinds(one, stored({})) == ["comment", "edit"], "a problem that returns is reported again"
    assert kinds(one, stored(one, "closed")) == [], "closing the issue silences what it lists"
    assert kinds(two, stored(one, "closed")) == ["create"]
    print("[problem-alert] self-test pass")
    return 0


if __name__ == "__main__":
    sys.exit(self_test() if "--self-test" in sys.argv else main())
