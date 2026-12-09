#!/usr/bin/env bash
# Offline test of 1PC's snapshot rules and TMS/1PC entrypoint updates.
# Stubs the crawl runner and Git publication.
#   bash scripts/check_nano_night.sh
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
PYTHON_BIN="$(command -v python3 || command -v python)"

REPO="$TMP/repo"
mkdir -p "$REPO/scraper" "$REPO/scripts" "$REPO/nano" "$TMP/bin" "$TMP/state"
cp "$ROOT/nano/run_state.sh" "$REPO/nano/run_state.sh"
cp "$ROOT/scraper/night.py" "$REPO/scraper/night.py"
cat > "$REPO/scripts/git_commit_push.sh" <<'EOF'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "$PUSH_LOG"
exit "${FAKE_PUSH_EXIT:-0}"
EOF
# The actual runner's completeness and install behavior are checked through
# Scrapy elsewhere. Here, simulate its validated file and outcome contract.
cat > "$REPO/scraper/run_spider.py" <<'EOF'
import hashlib
import json
import os
import sys
from pathlib import Path

spider = sys.argv[1]
with open(os.environ["CRAWL_LOG"], "a", encoding="utf-8") as log:
    log.write(spider + "\n")
count = int(os.environ["FAKE_ROWS"])
outcome = os.environ.get("FAKE_EILAT_OUTCOME", os.environ["FAKE_OUTCOME"]) if spider == "tms_eilat" else os.environ["FAKE_OUTCOME"]
run_id = os.environ["MIFRAT_ONEPC_RUN_ID" if spider == "onepc" else "MIFRAT_TMS_RUN_ID"]
result = {"spider": spider, "outcome": outcome, "run_id": run_id}
if outcome == "ok" or (spider.startswith("tms") and count):
    name = spider if outcome == "ok" else spider + "_partial"
    path = Path("data/raw") / os.environ["MIFRAT_NIGHT"] / f"{name}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'{"x": 1}\n' * count)
    result["snapshot_sha256" if outcome == "ok" else "partial_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
Path(os.environ["MIFRAT_CRAWL_RESULT"]).write_text(json.dumps(result), encoding="utf-8")
raise SystemExit({"ok": 0, "partial": 1, "blocked": 3}[outcome])
EOF
cat > "$TMP/bin/git" <<'EOF'
#!/usr/bin/env bash
case "$1" in
    rev-parse) echo deadbeef ;;
    pull)
        if [ -n "${FAKE_UPDATE_ENTRYPOINT:-}" ]; then
            cat > "nano/run_${FAKE_UPDATE_ENTRYPOINT}.sh" <<'ENTRYPOINT'
test "$MIFRAT_CHECKOUT_LOCK" = 1
test -e /dev/fd/9
echo "[fixture] updated entrypoint kept the checkout lock"
ENTRYPOINT
            touch entrypoint-updated
        fi
        ;;
    diff)
        if [ -e entrypoint-updated ]; then exit 1; fi
        ;;
esac
exit 0
EOF
chmod +x "$TMP/bin/"* "$REPO/scripts/git_commit_push.sh"
if ! command -v flock >/dev/null; then
    # Git Bash has no flock; the KSP state check exercises contention with a
    # stub there. On Linux this fixture uses the actual shared checkout lock.
    printf '#!/usr/bin/env bash\nexit 0\n' > "$TMP/bin/flock"
    chmod +x "$TMP/bin/flock"
fi

# The scripts hard-code the Nano's paths; point them at the sandbox.
for vendor in onepc tms; do
    sed -e "s#/home/avizi/pc-parts-il#$REPO#" \
        -e "s#/home/avizi/miniforge3/envs/pc-parts-il/bin/python#$PYTHON_BIN#" \
        "$ROOT/nano/run_${vendor}.sh" > "$TMP/run_${vendor}.sh"
done

fail=0
run() {  # name, MIFRAT_NOW, rows, crawl outcome, push exit, fallback, vendor
  : > "$TMP/push.log"
  : > "$TMP/crawl.log"
  PATH="$TMP/bin:$PATH" XDG_STATE_HOME="$TMP/state" PUSH_LOG="$TMP/push.log" \
    CRAWL_LOG="$TMP/crawl.log" MIFRAT_NOW="$2" FAKE_ROWS="$3" FAKE_OUTCOME="${4:-ok}" \
    FAKE_PUSH_EXIT="${5:-0}" RUN_ONEPC_FALLBACK="${6:-0}" RUN_TMS_FALLBACK="${6:-0}" \
    bash "$TMP/run_${7:-onepc}.sh" > "$TMP/out.log" 2>&1 || true
}
want() {  # name, condition
  if eval "$2"; then echo "[nano-night] ok   $1"; else
    echo "[nano-night] FAIL $1"; sed 's/^/    /' "$TMP/out.log"; fail=1; fi
}
rows() { [ -f "$1" ] && wc -l < "$1" | tr -d ' ' || echo 0; }

# 2026-11-14: the 00:17 UTC run and the 23:51 UTC run are two nights.
run "early" "2026-11-14T00:17:00Z" 2000
want "00:17 UTC 11-14 -> 2026-11-14 folder" '[ "$(rows "$REPO/data/raw/2026-11-14/onepc.jsonl")" = 2000 ]'
want "pushes that night's file" 'grep -q "data/raw/2026-11-14/onepc.jsonl" "$TMP/push.log"'
run "late" "2026-11-14T23:51:00Z" 2100
want "23:51 UTC 11-14 -> 2026-11-15 folder" '[ "$(rows "$REPO/data/raw/2026-11-15/onepc.jsonl")" = 2100 ]'
want "the 11-14 night is not overwritten" '[ "$(rows "$REPO/data/raw/2026-11-14/onepc.jsonl")" = 2000 ]'

want "items line still parses for ops_notify" 'grep -qE "[0-9]+ items" "$TMP/out.log"'
run "already pushed" "2026-11-15T03:20:00Z" 900
want "already published snapshot causes no new crawl" '[ ! -s "$TMP/crawl.log" ]'
want "a retry retains the 2100 saved rows" '[ "$(rows "$REPO/data/raw/2026-11-15/onepc.jsonl")" = 2100 ]'

run "push failure" "2026-11-16T01:00:00Z" 2050 ok 1
want "push failure leaves a validated file on disk" '[ "$(rows "$REPO/data/raw/2026-11-16/onepc.jsonl")" = 2050 ]'
want "push failure does not mark success" '[ ! -f "$TMP/state/pc-parts-il/onepc-2026-11-16.success" ]'
run "fallback retries publication" "2026-11-16T03:20:00Z" 0 partial 0 1
want "validated fallback pushes the same file" 'grep -q "data/raw/2026-11-16/onepc.jsonl" "$TMP/push.log"'
want "validated fallback makes no vendor call" '[ ! -s "$TMP/crawl.log" ]'

run "different output" "2026-11-17T01:00:00Z" 2040 ok 1
echo '{"x": 2}' >> "$REPO/data/raw/2026-11-17/onepc.jsonl"
run "tampered snapshot" "2026-11-17T03:00:00Z" 0 partial
want "changed on-disk snapshot is rejected" '[ ! -s "$TMP/push.log" ] && [ ! -s "$TMP/crawl.log" ]'

run "partial crawl" "2026-11-18T01:00:00Z" 0 partial
want "partial crawl does not push" '[ ! -s "$TMP/push.log" ]'
run "partial retry" "2026-11-18T03:00:00Z" 100 ok
want "partial attempt is not mistaken for validated output" '[ ! -s "$TMP/push.log" ] && [ ! -s "$TMP/crawl.log" ]'
run "blocked crawl" "2026-11-19T01:00:00Z" 0 blocked
run "blocked retry" "2026-11-19T03:00:00Z" 100 ok
want "block suppresses another attempt" '[ ! -s "$TMP/push.log" ] && [ ! -s "$TMP/crawl.log" ]'

run "TMS partial push failure" "2026-11-21T01:00:00Z" 1800 partial 1 0 tms
want "TMS saves incomplete regular observations separately" \
  '[ "$(rows "$REPO/data/raw/2026-11-21/tms_partial.jsonl")" = 1800 ] && [ ! -e "$REPO/data/raw/2026-11-21/tms.jsonl" ]'
run "TMS fallback publishes saved partial" "2026-11-21T03:00:00Z" 0 ok 0 1 tms
want "TMS partial push retries without crawling" \
  'grep -q "data/raw/2026-11-21/tms_partial.jsonl" "$TMP/push.log" && [ ! -s "$TMP/crawl.log" ]'
want "TMS partial stays distinct from complete" \
  '[ -e "$TMP/state/pc-parts-il/tms-2026-11-21.partial-published" ] && [ ! -e "$TMP/state/pc-parts-il/tms-2026-11-21.snapshot" ]'
run "TMS blocked with observations" "2026-11-22T01:00:00Z" 1150 blocked 0 0 tms
want "TMS can publish observed rows after a block without another request" \
  'grep -q "data/raw/2026-11-22/tms_partial.jsonl" "$TMP/push.log" && [ "$(cat "$TMP/crawl.log")" = tms ]'
FAKE_EILAT_OUTCOME=blocked run "TMS Eilat blocks" "2026-11-23T01:00:00Z" 2050 ok 0 0 tms
want "TMS publishes complete regular and partial Eilat together" \
  'grep -q "data/raw/2026-11-23/tms.jsonl data/raw/2026-11-23/tms_eilat_partial.jsonl" "$TMP/push.log"'
FAKE_EILAT_OUTCOME=ok run "TMS partial regular with complete Eilat" "2026-11-24T01:00:00Z" 2100 partial 0 0 tms
want "TMS runs Eilat after a verified non-block regular partial" 'grep -q "^tms_eilat$" "$TMP/crawl.log"'
want "TMS publishes partial regular with complete Eilat" \
  'grep -q "data/raw/2026-11-24/tms_partial.jsonl data/raw/2026-11-24/tms_eilat.jsonl" "$TMP/push.log"'
want "TMS regular still reports partial after a successful Eilat pass" \
  '[ -e "$TMP/state/pc-parts-il/tms-2026-11-24.partial-published" ] && [ ! -e "$TMP/state/pc-parts-il/tms-2026-11-24.snapshot" ]'

for vendor in onepc tms; do
    FAKE_UPDATE_ENTRYPOINT="$vendor" run "update" "2026-11-20T01:00:00Z" 2000 ok 0 0 "$vendor"
    want "$vendor starts the changed wrapper under the same lock before crawling" \
      'grep -q "updated entrypoint kept the checkout lock" "$TMP/out.log" && [ ! -s "$TMP/crawl.log" ]'
    want "$vendor consumed no attempt marker or snapshot in the outgoing wrapper" \
      '[ ! -e "$TMP/state/pc-parts-il/$vendor-2026-11-20.attempted" ] && [ ! -s "$TMP/push.log" ]'
done
exit "$fail"
