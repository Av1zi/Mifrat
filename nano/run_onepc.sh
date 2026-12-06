#!/usr/bin/env bash
# 1PC listing scrape on the Nano (home IP). Moved here from the cloud matrix
# 2026-10-24 after 1PC started answering datacenter runs with a CAPTCHA page.
# Same rules as TMS: 1 run/day, sequential, throttled, hard stop on blocks
# (spiders/onepc.py), never retry against a block. Detail pages stay in the
# cloud detail-scrape job.
set -euo pipefail

REPO_DIR="/home/avizi/pc-parts-il"
PYTHON="/home/avizi/miniforge3/envs/pc-parts-il/bin/python"
source "$REPO_DIR/nano/run_state.sh"
nano_lock
# The scrape night (scraper/night.py), not the UTC date: the 23:20 UTC (+1 h)
# timer used to name the folder by whichever UTC day the run started on, so
# 23:51 on 11-14 and 00:17 on 11-14 were two nights in one folder and the
# second overwrote the first (1PC lost 11-11, 11-13, 11-15).
TODAY="$("$PYTHON" "$REPO_DIR/scraper/night.py")"
export MIFRAT_NIGHT="$TODAY"
OUT_DIR="$REPO_DIR/data/raw/$TODAY"
OUT_FILE="$OUT_DIR/onepc.jsonl"
STATE_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/pc-parts-il"
SUCCESS_MARKER="$STATE_DIR/onepc-$TODAY.success"
ATTEMPT_MARKER="$STATE_DIR/onepc-$TODAY.attempted"
RESULT="$STATE_DIR/onepc-$TODAY.listing.json"

cd "$REPO_DIR"

# The night run straddles the UTC date change, so "today's marker" can be dated
# the day before the fallback fires. Any marker younger than 18h counts.
if [ "${RUN_ONEPC_FALLBACK:-0}" = "1" ] && [ ! -e "$ATTEMPT_MARKER" ] && \
   [ -n "$(find "$STATE_DIR" -maxdepth 1 -name 'onepc-*.success' -type f -mmin -1080 2>/dev/null)" ]; then
    echo "[run_onepc] overnight scrape already completed; fallback is not needed"
    exit 0
fi

if [ -f "$SUCCESS_MARKER" ]; then
    echo "[run_onepc] today's snapshot already pushed"
    exit 0
fi

if [ ! -e "$ATTEMPT_MARKER" ]; then
    if [ -n "$(git status --porcelain)" ]; then
        echo "[error] 1PC checkout contains unpublished work" >&2
        exit 1
    fi
    nano_update_entrypoint nano/run_onepc.sh
    echo "[run_onepc] code revision: $(git rev-parse --short HEAD)"
    MIFRAT_ONEPC_RUN_ID="$("$PYTHON" -c 'from uuid import uuid4; print(uuid4().hex)')"
    printf '%s\n' "$MIFRAT_ONEPC_RUN_ID" > "$ATTEMPT_MARKER"
    export MIFRAT_ONEPC_RUN_ID
    MIFRAT_CRAWL_RESULT="$RESULT" "$PYTHON" scraper/run_spider.py onepc
fi

# The fallback may retry the push, using the exact output of the validated
# attempt. Missing, blocked or incomplete attempts cannot install a file.
if ! "$PYTHON" -c '
import hashlib
import json
import sys
from pathlib import Path

result, snapshot, attempt = map(Path, sys.argv[1:])
try:
    data = json.loads(result.read_text(encoding="utf-8"))
    valid = (data.get("spider") == "onepc" and data.get("outcome") == "ok"
             and data.get("run_id") == attempt.read_text().strip()
             and data.get("snapshot_sha256") == hashlib.sha256(snapshot.read_bytes()).hexdigest())
except (OSError, ValueError, AttributeError):
    valid = False
sys.exit(not valid)
' "$RESULT" "$OUT_FILE" "$ATTEMPT_MARKER"; then
    echo "[error] 1PC attempt produced no validated snapshot to publish" >&2
    exit 1
fi

ITEM_COUNT="$(wc -l < "$OUT_FILE")"
echo "[run_onepc] validated $ITEM_COUNT items"
REQUIRE_CLEAN_TREE=1 bash scripts/git_commit_push.sh "scrape(onepc): $TODAY ($ITEM_COUNT items)" "data/raw/$TODAY/onepc.jsonl"
touch "$SUCCESS_MARKER"
find "$STATE_DIR" \( -name 'onepc-*.success' -o -name 'onepc-*.attempted' -o -name 'onepc-*.listing.json' \) -type f -mtime +14 -delete
