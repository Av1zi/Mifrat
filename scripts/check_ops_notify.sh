#!/usr/bin/env bash
# Offline test of nano/ops_notify.sh: stubs systemctl/journalctl/curl on PATH
# and checks the event it would send for each kind of run log.
#   bash scripts/check_ops_notify.sh
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$TMP/bin" "$TMP/home/.config/pc-parts-il" "$TMP/state/pc-parts-il"
cat > "$TMP/home/.config/pc-parts-il/notify.env" <<'EOF'
OPS_EVENT_URL=https://worker.example/api/ops/event
OPS_INGEST_TOKEN=test-token
NTFY_TOPIC_URL=https://ntfy.sh/test-topic
NTFY_TOKEN=test-legacy-token
EOF

cat > "$TMP/bin/systemctl" <<'EOF'
#!/usr/bin/env bash
case "$*" in
  *Result*) echo "${FAKE_RESULT:-exit-code}" ;;
  *InvocationID*) echo "abc123" ;;
esac
EOF
cat > "$TMP/bin/journalctl" <<'EOF'
#!/usr/bin/env bash
printf '%s\n' "$FAKE_LOG"
EOF
cat > "$TMP/bin/curl" <<'EOF'
#!/usr/bin/env bash
# Record the call; fail the Worker URL when FAKE_WORKER_DOWN=1.
url="${@: -1}"
printf '%s\n' "$*" >> "$CURL_LOG"
if [ "${FAKE_WORKER_DOWN:-0}" = "1" ] && [[ "$url" == *worker.example* || "$*" == *worker.example* ]]; then exit 22; fi
exit 0
EOF
chmod +x "$TMP/bin/"*

fail=0
run() {
  local name="$1" unit="$2" mode="$3" log="$4" result="$5" want="$6"
  : > "$TMP/curl.log"
  HOME="$TMP/home" XDG_CONFIG_HOME="$TMP/home/.config" XDG_STATE_HOME="$TMP/state" \
    MSYS2_ENV_CONV_EXCL=XDG_STATE_HOME MIFRAT_NIGHT=2026-11-18 PATH="$TMP/bin:$PATH" \
    CURL_LOG="$TMP/curl.log" FAKE_LOG="$log" FAKE_RESULT="$result" \
    FAKE_WORKER_DOWN="${WORKER_DOWN:-0}" \
    bash "$ROOT/nano/ops_notify.sh" "$unit" $mode > /dev/null 2>&1 || true
  if { [ "$want" = no-event ] && [ ! -s "$TMP/curl.log" ]; } || \
     { [ "$want" != no-event ] && grep -q -- "$want" "$TMP/curl.log"; }; then
    echo "[ops-notify] ok   $name"
  else
    echo "[ops-notify] FAIL $name: wanted '$want' in:"; sed 's/^/    /' "$TMP/curl.log"
    fail=1
  fi
  if grep -q 'ntfy.sh\|test-legacy-token' "$TMP/curl.log"; then
    echo "[ops-notify] FAIL $name: direct phone push attempted"
    fail=1
  fi
  if [ "${WORKER_DOWN:-0}" = 1 ] && [ "$(wc -l < "$TMP/curl.log")" -ne 1 ]; then
    echo "[ops-notify] FAIL $name: expected one event attempt, no fallback"
    fail=1
  fi
}

run "success" pc-parts-il-onepc.service success \
  "[run_onepc] 2291 items written to /x" success '"vendor":"onepc","outcome":"ok","items":2291'
run "fallback unit maps to vendor" pc-parts-il-tms-fallback.service success \
  "spider done — 2216 items written" success '"vendor":"tms","outcome":"ok"'
run "tms block" pc-parts-il-tms.service "" \
  "[tms] HTTP 403 on page 3
CloseSpider: blocked_2x" exit-code '"outcome":"blocked"'
run "ksp block" pc-parts-il-ksp.service "" \
  "[ksp] HTTP 403 cf-mitigated: challenge
ksp blocked - no snapshot written" exit-code '"outcome":"blocked"'
run "detail unit maps to phase" pc-parts-il-ksp-detail.service "" \
  "ksp_detail blocked 403" exit-code '"vendor":"ksp_detail"'
printf '{"outcome":"blocked","items":7}\n' > "$TMP/state/pc-parts-il/ksp-2026-11-18.detail.json"
run "structured detail block beats exit zero" pc-parts-il-ksp-detail.service success \
  "spider closed finished" success '"outcome":"blocked","items":7'
rm "$TMP/state/pc-parts-il/ksp-2026-11-18.detail.json"
run "skipped detail is not a successful crawl" pc-parts-il-ksp-detail.service success \
  "[run_ksp_detail] no KSP listing success tonight - skipping" success no-event
# No event is the expected result; unlike the generic run helper, assert it
# explicitly rather than searching for a payload.
if [ -s "$TMP/curl.log" ]; then echo '[ops-notify] FAIL skipped detail sent an event'; fail=1; fi
touch "$TMP/state/pc-parts-il/ksp-2026-11-18.success"
run "optional failure does not undo listing publication" pc-parts-il-ksp.service "" \
  "ksp blocked the Eilat crawl" exit-code '"vendor":"ksp","outcome":"ok"'
rm "$TMP/state/pc-parts-il/ksp-2026-11-18.success"
printf '%s\n' '{"outcome":"partial","items":2225,"validation_failure":"/fixture-category page 2 repeated_product_cards"}' > "$TMP/state/pc-parts-il/tms-2026-11-18.listing.json"
run "TMS validation detail reaches the admin panel" pc-parts-il-tms.service "" \
  "[error] TMS partial" exit-code 'listing crawl: partial (/fixture-category page 2 repeated_product_cards)'
printf '%s\n' '{"outcome":"partial","items":2225,"validation_failure":"https://example.test/?unexpected=value"}' > "$TMP/state/pc-parts-il/tms-2026-11-18.listing.json"
run "unsafe TMS validation detail is omitted" pc-parts-il-tms.service "" \
  "[error] TMS partial" exit-code '"detail":"listing crawl: partial"'
rm "$TMP/state/pc-parts-il/tms-2026-11-18.listing.json"
run "partial" pc-parts-il-ksp.service "" \
  "[ksp] category 2: 43 of 53
ksp incomplete - item floor" exit-code '"outcome":"partial"'
run "crash" pc-parts-il-onepc.service "" \
  "[error] push failed after 3 attempts" exit-code '"outcome":"failed"'
run "timeout" pc-parts-il-tms.service "" "" timeout '"outcome":"failed","items":null,"detail":"timeout'
run "bearer token sent" pc-parts-il-onepc.service success "1 items" success 'Authorization: Bearer test-token'
run "credentials scrubbed" pc-parts-il-onepc.service "" \
  "[error] fatal: https://user:ghp_secret@github.com/x" exit-code 'inspect the redacted Nano diagnostics'
WORKER_DOWN=1 run "worker down: block logs locally, no direct push" pc-parts-il-ksp.service "" \
  "ksp blocked - no snapshot written" exit-code '"outcome":"blocked"'
WORKER_DOWN=1 run "worker down: failure has no direct push" pc-parts-il-onepc.service "" \
  "[error] push failed" exit-code '"outcome":"failed"'
WORKER_DOWN=1 run "worker down: partial has no direct push" pc-parts-il-ksp.service "" \
  "ksp incomplete - item floor" exit-code '"outcome":"partial"'
WORKER_DOWN=1 run "worker down: success has no direct push" pc-parts-il-onepc.service success \
  "1 items" success '"outcome":"ok"'

# Never leak the secret detail when scrubbing failed.
if grep -q ghp_secret "$TMP/curl.log"; then echo "[ops-notify] FAIL secret leaked"; fail=1; fi

# notify.env is data, not a script: quoted values (the owner's format since
# 2026-11-15), CRLF, comments, `export` and unknown keys parse; a command
# substitution or a `;` in the file is never executed.
printf '%s\n' \
  '# comment line' \
  "export OPS_EVENT_URL='https://worker.example/api/ops/event'" \
  $'OPS_INGEST_TOKEN="quoted-token"\r' \
  "NTFY_TOPIC_URL='https://ntfy.sh/\$(touch $TMP/pwned)'" \
  "UNRELATED=\$(touch $TMP/pwned2); touch $TMP/pwned3" \
  > "$TMP/home/.config/pc-parts-il/notify.env"
run "quoted values parse" pc-parts-il-onepc.service success "1 items" success 'Authorization: Bearer quoted-token'
for marker in pwned pwned2 pwned3; do
  if [ -e "$TMP/$marker" ]; then echo "[ops-notify] FAIL notify.env was executed ($marker)"; fail=1; fi
done
[ "$fail" = 0 ] && echo "[ops-notify] ok   notify.env is never executed"
exit "$fail"
