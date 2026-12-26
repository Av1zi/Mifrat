"""Replay the automated cloud listing workflow's shell steps without network I/O."""
from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
from fnmatch import fnmatchcase
from pathlib import Path
from textwrap import dedent

from check_workflows import ROOT, _jobs, _steps
from scrape_window import self_test
sys.path.insert(0, str(ROOT))


def _run_step(steps: list[list[tuple[int, str]]], step_id: str) -> str:
    lines = next(lines for lines in steps if any(
        line.strip() in {f"id: {step_id}", f"- id: {step_id}"} for _, line in lines
    ))
    _, shell = "\n".join(line for _, line in lines).split("\n        run: |\n", 1)
    return dedent(shell)


def main() -> int:
    if self_test():
        return 1
    workflow = (ROOT / ".github/workflows/scrape-cloud.yml").read_text(encoding="utf-8")
    crons = re.findall(r"^    - cron: '([^']+)'", workflow, re.M)
    primary, fallback = crons[0], crons[1]
    assert crons == ["7 19 * * *"] + [f"47 {h} * * *" for h in (21, 22, 23, 0, 1, 2, 3, 4, 5)], \
        "give GitHub hourly chances to start inside the night window"
    fallbacks = crons[1:]
    jobs = {name: _steps(body) for name, _, body in _jobs(workflow.splitlines())}
    gate = _run_step(jobs["schedule-gate"], "spiders")
    mode = _run_step(jobs["schedule-gate"], "mode")
    attempt = _run_step(jobs["scrape"], "attempt")
    crawl = _run_step(jobs["scrape"], "crawl")
    assert "scrape-cloud-fallback-" in workflow, "fallback must not wait for detail jobs"
    assert "group: cloud-listing-" in workflow, "both schedules must share the same vendor lock"
    assert "needs.schedule-gate.outputs.fallback != 'true'" not in workflow, "fallback must recover detail too"
    assert "group: cloud-detail-" in workflow, "detail check and marker must share a vendor lock"
    assert "cloud-detail-attempt-$night-$VENDOR" in workflow
    detail_attempt = _run_step(jobs["detail-scrape"], "attempt")
    detail_crawl = _run_step(jobs["detail-scrape"], "crawl")
    detail_images = _run_step(jobs["detail-scrape"], "images")

    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        output = folder / "output"

        def run(script: str, now: str, cron: str = primary, *,
                prior: str = "0", spider: str = "ivory", expected_exit: int = 0,
                snapshot: str = "yes", block: str = "0", event: str = "schedule",
                push_path: str = "", push_night: str = "") -> tuple[str, str]:
            output.write_text("", encoding="utf-8")
            env = dict(os.environ, MIFRAT_NOW=now, SCHEDULE=cron if event == "schedule" else "",
                       SPIDER=spider, EVENT=event, FALLBACK="false", VENDOR=spider,
                       PUSH_BEFORE="fixture-before", GITHUB_SHA="fixture-after", PUSH_NIGHT=push_night,
                       FIXTURE_PUSH_PATH=push_path, GITHUB_REPOSITORY="fixture/fixture",
                       GITHUB_OUTPUT=output.as_posix(), GITHUB_ENV=(folder / "env").as_posix(),
                       RUNNER_TEMP=folder.as_posix(), FIXTURE_PYTHON=Path(sys.executable).as_posix(),
                       FIXTURE_PRIOR=prior, FIXTURE_SNAPSHOT=snapshot, FIXTURE_BLOCK=block)
            if script in (crawl, detail_crawl, detail_images):
                env["MIFRAT_NIGHT"] = "2026-12-02"
            if cron != primary or event == "push":
                env["FALLBACK"] = "true"
            stub = """
            sleep() {
              case "$1" in
                0) ;;
                3852) export MIFRAT_NOW=2026-12-01T21:00:00Z ;;
                14400) echo "fixture waited four hours" ;;
                10800) echo "fixture waited three hours" ;;
                7200) echo "fixture waited two hours" ;;
                3600) echo "fixture waited one hour" ;;
                *) return 44 ;;
              esac
            }
            python() {
              case "$1" in
                scripts/scrape_window.py|scraper/night.py) "$FIXTURE_PYTHON" "$@" ;;
                -m)
                  case "$2" in
                    scraper.run_cloud_detail|scraper.download_images) echo "fixture ran $2" ;;
                    scraper.cloud_detail_gate) test "$FIXTURE_SNAPSHOT" = yes ;;
                    *) return 45 ;;
                  esac
                  ;;
                *) return 45 ;;
              esac
            }
            python3() { python "$@"; }
            git() {
              case "$1" in
                cat-file) test "$*" = "cat-file -e fixture-before^{commit}" ;;
                diff)
                  test "$2 $3 $4 $5 $6 $7" = "--name-only --no-renames --diff-filter=AM fixture-before fixture-after --" || return 46
                  shift 7
                  for path; do
                    if [ "$path" = "$FIXTURE_PUSH_PATH" ]; then echo "$path"; return 0; fi
                  done
                  ;;
                *) return 46 ;;
              esac
            }
            gh() {
              case "$6" in
                name=cloud-vendor-block-2026-12-02-$SPIDER) echo "$FIXTURE_BLOCK"; return ;;
                name=cloud-listing-attempt-2026-12-02-$SPIDER|name=cloud-detail-attempt-2026-12-02-$SPIDER) ;;
                *) return 43 ;;
              esac
              test "$FIXTURE_PRIOR" != error || return 42
              echo "$FIXTURE_PRIOR"
            }
            """
            result = subprocess.run(["bash", "-e", "-s"], input=dedent(stub) + script,
                                    cwd=ROOT, env=env, text=True, capture_output=True,
                                    encoding="utf-8", check=False)
            assert result.returncode == expected_exit, result.stderr or result.stdout
            return output.read_text(encoding="utf-8"), result.stdout

        # Replay the missed Dec 14 primary next to the actual TMS and 1PC push times.
        assert "run=false" in run(gate, "2026-12-14T08:34:44Z")[0]
        for vendor, now in (("tms", "2026-12-13T22:11:43Z"), ("onepc", "2026-12-13T23:39:38Z")):
            result, _ = run(gate, now, event="push", push_path=f"data/raw/2026-12-14/{vendor}.jsonl")
            assert set(result.splitlines()) >= {"run=true", "night=2026-12-14"}
            from scraper.ops.registry import VENDORS
            assert ('list=["ivory"]' if VENDORS["yahav"].paused else 'list=["ivory","yahav"]') in result
            result, log = run(mode, now, event="push")
            assert "fallback=true" in result and "fixture waited" not in log
        for path in ("data/raw/2026-12-13/tms.jsonl", "data/raw/detail/onepc.jsonl",
                     "data/raw/2026-12-14/ivory.jsonl"):
            assert "run=false" in run(gate, "2026-12-13T22:11:43Z", event="push", push_path=path)[0]
        assert "run=false" in run(gate, "2026-12-14T07:00:00Z", event="push",
                                  push_path="data/raw/2026-12-14/tms.jsonl")[0]
        trigger = workflow.split("\n  push:\n", 1)[1].split("\n  schedule:\n", 1)[0]
        paths = re.findall(r"^      - '([^']+)'$", trigger, re.M)
        assert "branches: [main]" in trigger and len(paths) == 2
        for vendor in ("tms", "onepc", "ivory", "yahav"):
            assert any(fnmatchcase(f"data/raw/2026-12-14/{vendor}.jsonl", path) for path in paths) == (
                vendor in ("tms", "onepc")
            )
            assert not any(fnmatchcase(f"data/raw/detail/{vendor}.jsonl", path) for path in paths)
        assert "scrape-cloud-snapshot-" in workflow, "a snapshot push needs its own workflow queue"
        assert "run=true" in run(gate, "2026-12-14T08:34:44Z", event="workflow_dispatch")[0]

        evening = "2026-12-01T19:55:48Z"
        assert "run=true" in run(gate, evening)[0]
        assert "run=false" in run(gate, evening, fallback)[0]
        result, log = run(mode, "2026-12-04T21:47:00Z", fallback)
        assert "fallback=true" in result and "fixture waited four hours" in log
        # Replay the Dec 5–6 fallback queue delays with the earlier cron.
        for start in ("2026-12-05T05:46:43Z", "2026-12-06T05:28:46Z"):
            assert "run=true" in run(gate, start, fallback)[0]
            result, log = run(mode, start, fallback)
            assert "fallback=true" in result and "fixture waited" not in log
        # The hourly fallback queues are independent scheduler draws (the
        # 2026-12-10 night was lost when both original triggers arrived
        # after the cutoff): early queues wait for the 01:47 slot, late
        # queues start at once, and the 05:47 last-chance queue is still
        # inside the window in both seasons.
        assert "run=true" in run(gate, "2026-12-04T23:47:00Z", "47 23 * * *")[0]
        result, log = run(mode, "2026-12-04T23:47:00Z", "47 23 * * *")
        assert "fallback=true" in result and "fixture waited two hours" in log
        assert "run=true" in run(gate, "2026-12-05T00:47:00Z", "47 0 * * *")[0]
        result, log = run(mode, "2026-12-05T00:47:00Z", "47 0 * * *")
        assert "fallback=true" in result and "fixture waited one hour" in log
        assert "run=true" in run(gate, "2026-12-05T02:47:00Z", "47 2 * * *")[0]
        result, log = run(mode, "2026-12-05T02:47:00Z", "47 2 * * *")
        assert "fallback=true" in result and "fixture waited" not in log
        assert "run=true" in run(gate, "2026-12-05T05:47:00Z", "47 5 * * *")[0]
        result, log = run(mode, "2026-12-05T05:47:00Z", "47 5 * * *")
        assert "fallback=true" in result and "fixture waited" not in log
        # Every queue still skips when it starts after the hard cutoff.
        for cron in fallbacks:
            assert "run=false" in run(gate, "2026-12-01T09:53:41Z", cron)[0]
        for cron in crons:
            assert "run=false" in run(gate, "2026-12-01T09:53:41Z", cron)[0]
        for vendor in ("ivory", "yahav"):
            result, _ = run(attempt, "2026-12-01T22:00:00Z", spider=vendor)
            assert f"marker=cloud-listing-attempt-2026-12-02-{vendor}" in result and "run=true" in result
            result, log = run(attempt, "2026-12-02T02:00:00Z", fallback, spider=vendor, prior="1")
            assert not result and "already attempted" in log
            result, _ = run(attempt, "2026-12-02T02:00:00Z", event="push", spider=vendor,
                            push_night="2026-12-02")
            assert f"marker=cloud-listing-attempt-2026-12-02-{vendor}" in result and "run=true" in result
            result, log = run(attempt, "2026-12-02T02:00:00Z", event="push", spider=vendor,
                              push_night="2026-12-02", prior="1")
            assert not result and "already attempted" in log
        assert not run(attempt, "2026-12-02T02:00:00Z", prior="error", expected_exit=42)[0]
        for step in (attempt, crawl, detail_crawl, detail_images):
            for event in ("schedule", "push"):
                result, log = run(step, "2026-12-02T07:00:00Z", prior="error", event=event,
                                  push_night="2026-12-02")
                assert not result and "outside the scrape window" in log and "fixture ran" not in log
        for step in (attempt, detail_attempt):
            result, log = run(step, "2026-12-02T22:00:00Z", event="push", push_night="2026-12-02")
            assert not result and "previous scrape night" in log
        pre_cutoff = "2026-12-02T06:59:59Z"
        result, log = run(detail_crawl, pre_cutoff, spider="fixture-missing")
        assert not result and "no published listing snapshot" in log
        assert "completed=true" in run(detail_crawl, pre_cutoff, spider="onepc")[0]
        assert "fixture ran scraper.download_images" in run(detail_images, pre_cutoff)[1]
        for vendor in ("ivory", "yahav"):
            for cron in (primary, fallback):
                result, _ = run(detail_attempt, pre_cutoff, cron, spider=vendor)
                assert f"marker=cloud-detail-attempt-2026-12-02-{vendor}" in result
                assert not run(detail_attempt, pre_cutoff, cron, spider=vendor, prior="1")[0]
                assert not run(detail_attempt, pre_cutoff, cron, spider=vendor, block="1")[0]
                assert not run(detail_attempt, pre_cutoff, cron, spider=vendor, snapshot="no")[0]
            result, _ = run(detail_attempt, pre_cutoff, event="push", spider=vendor, push_night="2026-12-02")
            assert f"marker=cloud-detail-attempt-2026-12-02-{vendor}" in result
            assert not run(detail_attempt, pre_cutoff, event="push", spider=vendor,
                           push_night="2026-12-02", block="1")[0]
        assert not run(detail_attempt, pre_cutoff, prior="error", expected_exit=42)[0]
        assert not run(detail_attempt, pre_cutoff, fallback, spider="onepc")[0]
    print("[cloud-schedule] pass - cron and snapshot pushes, cutoff, and shared attempt guard")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
