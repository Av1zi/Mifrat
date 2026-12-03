#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="/home/avizi/pc-parts-il"
SCRAPY="/home/avizi/miniforge3/envs/pc-parts-il/bin/scrapy"
PYTHON="/home/avizi/miniforge3/envs/pc-parts-il/bin/python"
source "$REPO_DIR/nano/run_state.sh"
nano_lock
# The scrape night (scraper/night.py), the same date run_spider.py names the
# folder by: 21:15 UTC and 02:50 UTC (the fallback) are one night, one file.
TODAY="$("$PYTHON" "$REPO_DIR/scraper/night.py")"
export MIFRAT_NIGHT="$TODAY"
OUT_DIR="$REPO_DIR/data/raw/$TODAY"
OUT_FILE="$OUT_DIR/tms.jsonl"
STATE_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/pc-parts-il"
SUCCESS_MARKER="$STATE_DIR/tms-$TODAY.success"
# Set once the day's snapshot is upstream: a failed detail push must not
# make the next timer crawl TMS a second time the same day.
SNAPSHOT_MARKER="$STATE_DIR/tms-$TODAY.snapshot"

if ! timedatectl status | grep -q "synchronized: yes"; then
    echo "[warn] system clock not NTP-synchronized" >&2
fi

cd "$REPO_DIR"

# The night run starts before and finishes after midnight, so "today's marker"
# can be dated the day before the fallback fires. Any marker younger than 18h
# counts as the overnight scrape having completed.
if [ "${RUN_TMS_FALLBACK:-0}" = "1" ] && \
   [ -n "$(find "$STATE_DIR" -maxdepth 1 -name 'tms-*.success' -type f -mmin -1080 2>/dev/null)" ]; then
    echo "[run_tms] overnight scrape already completed; fallback is not needed"
    exit 0
fi

# One crawl per day (audit 2026-11-10 E): a second run on 2026-11-09 appended
# to the day's file, 18h after the first, and normalize then showed 25
# superseded prices. Any run honours today's marker; RUN_TMS_FORCE=1 overrides.
if [ "${RUN_TMS_FORCE:-0}" != "1" ] && { [ -f "$SUCCESS_MARKER" ] || [ -f "$SNAPSHOT_MARKER" ]; }; then
    echo "[run_tms] today's snapshot already pushed ($SNAPSHOT_MARKER / $SUCCESS_MARKER); set RUN_TMS_FORCE=1 to re-run"
    exit 0
fi

update_repo() {
    # Recover from interrupted rebases before every scrape phase.
    if [ -d .git/rebase-merge ] || [ -d .git/rebase-apply ]; then
        echo "[warn] stale rebase state found — aborting it to recover" >&2
        git rebase --abort || true
    fi
    echo "[run_tms] updating checkout before $1..."
    git pull --rebase --autostash
    echo "[run_tms] code revision: $(git rev-parse --short HEAD)"
}

update_repo "listing scrape"
mkdir -p "$OUT_DIR"

echo "[run_tms] starting spider at $(date -Iseconds)"
# Scrapy's file feed APPENDS to an existing file, so the crawl goes to a
# fresh `.part` and replaces the day's file only once it holds items.
PART_FILE="$OUT_FILE.part"
rm -f "$PART_FILE"
"$SCRAPY" crawl tms \
    -s "FEEDS={\"$PART_FILE\":{\"format\":\"jsonl\",\"encoding\":\"utf-8\",\"overwrite\":true}}"

ITEM_COUNT="$( [ -f "$PART_FILE" ] && wc -l < "$PART_FILE" || echo 0 )"
echo "[run_tms] spider done — $ITEM_COUNT items written to $PART_FILE"

if [ "$ITEM_COUNT" -eq 0 ]; then
    echo "[error] zero items scraped — not committing empty file" >&2
    rm -f "$PART_FILE"
    exit 1
fi
# Replaces tonight's file only when this crawl is at least as complete.
"$PYTHON" scraper/night.py install "$PART_FILE" "$OUT_FILE"
ITEM_COUNT="$(wc -l < "$OUT_FILE")"

git add "data/raw/$TODAY/tms.jsonl"
git diff --cached --quiet || git commit -m "tms snapshot $TODAY ($ITEM_COUNT items)"

# Push the snapshot FIRST, before the detail steps below. Rationale (Sep
# 2026): the detail chain needs Pillow/requests, which the Nano venv may
# not have — with `set -e`, a detail crash used to skip the push and orphan
# the snapshot commit, making the Nano look dead for days. The snapshot is
# the critical artifact; detail is a best-effort bonus.
PUSHED_SNAPSHOT=0
for attempt in 1 2 3; do
    if git push; then
        echo "[run_tms] snapshot pushed successfully"
        PUSHED_SNAPSHOT=1
        mkdir -p "$STATE_DIR"
        touch "$SNAPSHOT_MARKER"
        break
    fi
    echo "[warn] snapshot push failed (attempt $attempt), retrying..." >&2
    sleep $((RANDOM % 15 + 5))
    git pull --rebase || true
done
if [ "$PUSHED_SNAPSHOT" -eq 0 ]; then
    echo "[warn] snapshot push failed after 3 attempts — continuing to detail steps anyway; final push below will retry" >&2
fi

# --- Eilat prices (scraper/eilat.py): the same category pages in TMS's Eilat
# mode. That view adds Eilat-only listings and prices; the regional spider
# reuses any explicit Eilat branch-stock observations from tonight's regular
# snapshot before sending its own requests. Best-effort: the regular snapshot
# is already committed, and a missed Eilat night only stale-forwards Eilat
# prices. A block (exit 3) ends all TMS traffic tonight, skipping detail too.
EILAT_STATUS=0
if [ "$PUSHED_SNAPSHOT" -eq 1 ]; then
    bash nano/run_eilat.sh tms || EILAT_STATUS=$?
fi
if [ "$EILAT_STATUS" -eq 3 ]; then
    echo "[error] TMS blocked the Eilat crawl (blocked_1x) — skipping detail tonight" >&2
    exit 1
elif [ "$EILAT_STATUS" -ne 0 ]; then
    echo "[warn] TMS Eilat crawl failed — regular snapshot already pushed" >&2
fi

# --- Detail page scraping (specs + cover images) ---
# At ~5 new items/day, limit the initial backfill chunk to avoid
# hammering TMS from the home IP (README.md "Scraping rules"). Once the ledger catches up
# with the existing catalog, this limit can be removed.
PYTHON="/home/avizi/miniforge3/envs/pc-parts-il/bin/python"
DETAIL_DIR="$REPO_DIR/data/raw/detail"
DETAIL_FILE="$DETAIL_DIR/tms.jsonl"

echo "[run_tms] building detail pending list..."
cd "$REPO_DIR"
update_repo "detail scrape"
TMS_DETAIL_LIMIT="${TMS_DETAIL_LIMIT:-50}"
if [ "${TMS_DETAIL_FULL_BACKFILL:-0}" = "1" ]; then
    # Explicit one-time backfill only. Keep the normal daily run small because
    # TMS is tied to the home IP and blocks bursty/high-volume traffic.
    TMS_DETAIL_LIMIT=0
    echo "[run_tms] FULL TMS detail backfill explicitly enabled"
fi
"$PYTHON" -m scraper.make_detail_pending make tms --limit "$TMS_DETAIL_LIMIT"

# The detail chain needs Pillow + requests, which this lean ARM64 venv may
# not have (they were added for the cloud detail job later). A missing dep
# must SKIP detail — never fail the run (the snapshot is already pushed).
if ! "$PYTHON" -c "import PIL, requests" 2>/dev/null; then
    echo "[warn] Pillow/requests missing in Nano venv — skipping detail steps (snapshot already pushed). Run: $PYTHON -m pip install -r $REPO_DIR/requirements.txt" >&2
    PENDING_COUNT=0
else
    PENDING_COUNT=$("$PYTHON" -c "import json; print(len(json.load(open('data/detail_pending/tms.json'))))" 2>/dev/null || echo 0)
fi
DETAIL_OK=1
if [ "$PENDING_COUNT" -gt 0 ]; then
    # Detail is best-effort: any failure here must still fall through to
    # the final push below (the snapshot is already safe upstream).
    {
    echo "[run_tms] running tms_detail spider ($PENDING_COUNT pending items)..."
    mkdir -p "$DETAIL_DIR"
    # `-o` APPENDS — never `-O` overwrite: the committed detail file
    # holds the full history, and a 50-item chunk must not wipe it.
    "$SCRAPY" crawl tms_detail -o "$DETAIL_FILE:jsonlines"

    echo "[run_tms] downloading cover images..."
    "$PYTHON" -m scraper.download_images "$DETAIL_FILE" tms

    echo "[run_tms] marking detail-scraped items..."
    "$PYTHON" -m scraper.make_detail_pending mark tms

    # TMS-only paths: never `git add` a shared directory here — same
    # stale-checkout deletion hazard as the cloud matrix jobs (Sep 2026).
    # Only stage paths that exist (first-ever run has no ledger/images yet).
    TMS_PATHS=()
    for p in data/detail_pending/tms.json data/raw/detail/tms.jsonl \
             data/detail_scraped/tms.json data/images/tms/; do
        if [ -e "$p" ]; then
            TMS_PATHS+=("$p")
        fi
    done
    if [ "${#TMS_PATHS[@]}" -gt 0 ]; then
        git add "${TMS_PATHS[@]}"
        git diff --cached --quiet || git commit -m "tms detail $TODAY"
    fi
    } || {
        echo "[warn] detail steps failed — snapshot already pushed, continuing to final push" >&2
        DETAIL_OK=0
    }
else
    echo "[run_tms] no pending detail items"
fi

PUSHED=0
for attempt in 1 2 3; do
    if git push; then
        echo "[run_tms] pushed successfully"
        PUSHED=1
        break
    fi
    echo "[warn] push failed (attempt $attempt), retrying..." >&2
    sleep $((RANDOM % 15 + 5))
    git pull --rebase || true
done

if [ "$PUSHED" -eq 0 ]; then
    # A silent push failure looks exactly like "the Nano stopped working"
    # (late Aug 2026). Fail loudly so the timer unit reports failed and the
    # journal shows it — and leave the commits in place for the next run.
    echo "[error] push failed after 3 attempts — commits retained locally, will retry tomorrow" >&2
    git log --oneline -3 >&2
    git status --short >&2 || true
    exit 1
fi

if [ "$DETAIL_OK" -eq 0 ]; then
    # Everything is pushed — but detail needs attention, so stay red.
    echo "[error] run finished with detail-step failures (snapshot is safe upstream)" >&2
    exit 1
fi

mkdir -p "$STATE_DIR"
touch "$SUCCESS_MARKER"
find "$STATE_DIR" \( -name 'tms-*.success' -o -name 'tms-*.snapshot' \) -type f -mtime +14 -delete
