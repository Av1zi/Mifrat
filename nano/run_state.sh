#!/usr/bin/env bash
# Shared checkout lock, entrypoint updates, and KSP's credential-free per-night state.
# Source after REPO_DIR/PYTHON are set; child Eilat runs inherit the lock.
nano_lock() {
    STATE_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/pc-parts-il"
    mkdir -p "$STATE_DIR"
    # Recovery wrapper and its child share one open lock descriptor.
    if [ "${MIFRAT_CHECKOUT_LOCK:-0}" = 1 ] && flock -n 9 2>/dev/null; then return 0; fi
    exec 9>"$STATE_DIR/checkout.lock"
    if ! flock -w 300 9; then
        echo "[error] another Nano job holds the checkout lock; no crawl started" >&2
        return 1
    fi
    export MIFRAT_CHECKOUT_LOCK=1
}

nano_update_entrypoint() {
    local entrypoint="$1"
    local before
    before="$(git rev-parse HEAD)"
    git pull --ff-only
    if ! git diff --quiet "$before" HEAD -- "$entrypoint" nano/run_state.sh; then
        # A running Bash script keeps its old file open after Git replaces it.
        # Use the new wrapper with the inherited checkout lock before crawling.
        echo "[nano] restarting updated entrypoint: $entrypoint"
        exec bash "$entrypoint"
    fi
}

ksp_blocked() {
    [ -f "$STATE_DIR/ksp-$TODAY.blocked" ] || [ -f "$STATE_DIR/ksp.paused" ]
}

ksp_mark_blocked() {
    touch "$STATE_DIR/ksp-$TODAY.blocked"
    touch "$STATE_DIR/ksp.paused"
    echo "[error] ksp blocked; paused until the owner reviews/resumes it" >&2
}

ksp_pause_paths() {
    export MIFRAT_VENDOR_PAUSE="$STATE_DIR/ksp.paused"
    export MIFRAT_NIGHT_BLOCK="$STATE_DIR/ksp-$TODAY.blocked"
}
