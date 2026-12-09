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

# Persist the attempt before vendor requests. Fallbacks may publish already
# validated files, including after a Git failure, without a second crawl.
ATTEMPT_MARKER="$STATE_DIR/tms-$TODAY.attempted"
LISTING_RESULT="$STATE_DIR/tms-$TODAY.listing.json"
EILAT_RESULT="$STATE_DIR/tms-$TODAY.eilat.json"
EILAT_FILE="$OUT_DIR/tms_eilat.jsonl"
REGULAR_PARTIAL="${OUT_FILE%.jsonl}_partial.jsonl"
PARTIAL_MARKER="$STATE_DIR/tms-$TODAY.partial-published"

# The night run starts before and finishes after midnight, so "today's marker"
# can be dated the day before the fallback fires. Any marker younger than 18h
# counts as the overnight scrape having completed.
if [ "${RUN_TMS_FALLBACK:-0}" = "1" ] && [ ! -f "$ATTEMPT_MARKER" ] && \
   [ -n "$(find "$STATE_DIR" -maxdepth 1 -name 'tms-*.success' -type f -mmin -1080 2>/dev/null)" ]; then
    echo "[run_tms] overnight scrape already completed; fallback is not needed"
    exit 0
fi

if [ -f "$SUCCESS_MARKER" ] || [ -f "$SNAPSHOT_MARKER" ]; then
    echo "[run_tms] today's listing snapshot already pushed"
    exit 0
fi
if [ -f "$PARTIAL_MARKER" ]; then
    echo "[warn] today's partial TMS observations already pushed" >&2
    exit 1
fi

update_repo() {
    git pull --ff-only
    echo "[run_tms] code revision: $(git rev-parse --short HEAD)"
}

validated_snapshot() {
    "$PYTHON" -c '
import hashlib, json, sys
from pathlib import Path

result, snapshot, attempt = map(Path, sys.argv[1:4])
if not result.is_file() or not snapshot.is_file() or not attempt.is_file():
    sys.exit(1)
data = json.loads(result.read_text(encoding="utf-8"))
kind = sys.argv[4]
outcomes = {"complete": ("ok",), "incomplete": ("partial",),
            "partial": ("partial", "blocked", "failed")}[kind]
sys.exit(not (data["outcome"] in outcomes and data.get("run_id") == attempt.read_text().strip() and
              data.get("snapshot_sha256" if kind == "complete" else "partial_sha256") ==
              hashlib.sha256(snapshot.read_bytes()).hexdigest()))
' "$1" "$2" "$ATTEMPT_MARKER" "${3:-complete}"
}

if [ ! -e "$ATTEMPT_MARKER" ]; then
    if [ -n "$(git status --porcelain)" ]; then
        echo "[error] TMS checkout contains unpublished work" >&2
        exit 1
    fi
    nano_update_entrypoint nano/run_tms.sh
    echo "[run_tms] code revision: $(git rev-parse --short HEAD)"
    mkdir -p "$OUT_DIR"
    MIFRAT_TMS_RUN_ID="$("$PYTHON" -c 'from uuid import uuid4; print(uuid4().hex)')"
    printf '%s\n' "$MIFRAT_TMS_RUN_ID" > "$ATTEMPT_MARKER"
    export MIFRAT_TMS_RUN_ID

    echo "[run_tms] starting regular crawl at $(date -Iseconds)"
    MIFRAT_CRAWL_RESULT="$LISTING_RESULT" "$PYTHON" scraper/run_spider.py tms || true
    if validated_snapshot "$LISTING_RESULT" "$OUT_FILE" ||
       validated_snapshot "$LISTING_RESULT" "$REGULAR_PARTIAL" incomplete; then
        echo "[run_tms] starting Eilat crawl at $(date -Iseconds)"
        MIFRAT_CRAWL_RESULT="$EILAT_RESULT" "$PYTHON" scraper/run_spider.py tms_eilat \
            | sed -E 's/([0-9]+) items/\1 Eilat rows/g' || true
    fi
fi

REGULAR_PATH="data/raw/$TODAY/tms.jsonl"
REGULAR_COMPLETE=1
if ! validated_snapshot "$LISTING_RESULT" "$OUT_FILE"; then
    if ! validated_snapshot "$LISTING_RESULT" "$REGULAR_PARTIAL" partial; then
        echo "[error] TMS already attempted and has no verified observations to publish" >&2
        exit 1
    fi
    REGULAR_PATH="data/raw/$TODAY/tms_partial.jsonl"
    REGULAR_COMPLETE=0
fi
LISTING_PATHS=("$REGULAR_PATH")
EILAT_COMPLETE=0
if validated_snapshot "$EILAT_RESULT" "$EILAT_FILE"; then
    LISTING_PATHS+=("data/raw/$TODAY/tms_eilat.jsonl")
    EILAT_COMPLETE=1
elif validated_snapshot "$EILAT_RESULT" "${EILAT_FILE%.jsonl}_partial.jsonl" partial; then
    LISTING_PATHS+=("data/raw/$TODAY/tms_eilat_partial.jsonl")
fi
ITEM_COUNT="$(wc -l < "$REGULAR_PATH")"
if [ "$REGULAR_COMPLETE" = 1 ]; then
    REQUIRE_CLEAN_TREE=1 bash scripts/git_commit_push.sh "tms snapshots $TODAY ($ITEM_COUNT items)" "${LISTING_PATHS[@]}"
    touch "$SNAPSHOT_MARKER"
else
    REQUIRE_CLEAN_TREE=1 bash scripts/git_commit_push.sh "tms partial observations $TODAY ($ITEM_COUNT items)" "${LISTING_PATHS[@]}"
    touch "$PARTIAL_MARKER"
fi

if [ "$EILAT_COMPLETE" = 1 ]; then
    bash nano/ops_notify.sh pc-parts-il-tms.service success eilat || true
elif [ -f "$EILAT_RESULT" ]; then
    bash nano/ops_notify.sh pc-parts-il-tms.service "" eilat failed || true
fi
if [ "$REGULAR_COMPLETE" = 0 ]; then
    echo "[warn] TMS regular observations published as partial" >&2
    exit 1
fi
if [ "$EILAT_COMPLETE" = 0 ]; then
    echo "[warn] no validated Eilat snapshot; regular snapshot published" >&2
    # Continue with optional detail only after a known non-block failure.
    if ! "$PYTHON" -c \
        'import json, sys; sys.exit(json.load(open(sys.argv[1]))["outcome"] not in ("failed", "partial"))' "$EILAT_RESULT"; then
        echo "[error] Eilat crawl blocked or interrupted; skipping TMS detail" >&2
        exit 1
    fi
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
# must SKIP detail â€” never fail the run (the snapshot is already pushed).
if ! "$PYTHON" -c "import PIL, requests" 2>/dev/null; then
    echo "[warn] Pillow/requests missing in Nano venv â€” skipping detail steps (snapshot already pushed). Run: $PYTHON -m pip install -r $REPO_DIR/requirements.txt" >&2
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
    # `-o` APPENDS â€” never `-O` overwrite: the committed detail file
    # holds the full history, and a 50-item chunk must not wipe it.
    "$SCRAPY" crawl tms_detail -o "$DETAIL_FILE:jsonlines"

    echo "[run_tms] downloading cover images..."
    "$PYTHON" -m scraper.download_images "$DETAIL_FILE" tms

    echo "[run_tms] marking detail-scraped items..."
    "$PYTHON" -m scraper.make_detail_pending mark tms

    # TMS-only paths: never `git add` a shared directory here â€” same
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
        echo "[warn] detail steps failed â€” snapshot already pushed, continuing to final push" >&2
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
    # journal shows it â€” and leave the commits in place for the next run.
    echo "[error] push failed after 3 attempts â€” commits retained locally, will retry tomorrow" >&2
    git log --oneline -3 >&2
    git status --short >&2 || true
    exit 1
fi

if [ "$DETAIL_OK" -eq 0 ]; then
    # Everything is pushed â€” but detail needs attention, so stay red.
    echo "[error] run finished with detail-step failures (snapshot is safe upstream)" >&2
    exit 1
fi

mkdir -p "$STATE_DIR"
touch "$SUCCESS_MARKER"
find "$STATE_DIR" \( -name 'tms-*.success' -o -name 'tms-*.snapshot' -o -name 'tms-*.partial-published' -o -name 'tms-*.attempted' -o -name 'tms-*.listing.json' -o -name 'tms-*.eilat.json' \) -type f -mtime +14 -delete
