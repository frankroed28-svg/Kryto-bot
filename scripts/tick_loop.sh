#!/usr/bin/env bash
# One paper session: a tick about once a minute for TICK_WINDOW_SEC (default 350 min).
# Dashboard JSON and data/ are pushed about every minute (COMMIT_EVERY_SEC), and again at the end.
# A failed tick is logged and the loop continues. A failed push is retried next minute.
cd "$(dirname "$0")/.."
export TZ="${TZ:-Europe/Copenhagen}"
export KRYPTO_NO_PNG="${KRYPTO_NO_PNG:-1}"
export PYTHONUNBUFFERED=1
export GIT_TERMINAL_PROMPT=0

WINDOW="${TICK_WINDOW_SEC:-21000}"
INTERVAL="${TICK_INTERVAL_SEC:-60}"
COMMIT_EVERY="${COMMIT_EVERY_SEC:-300}"
deadline=$((SECONDS + WINDOW))
last_commit=$SECONDS
n=0
ok=0
fail=0
commits=0
dirty=0

echo "tick loop start window=${WINDOW}s interval=${INTERVAL}s commit_every=${COMMIT_EVERY}s tz=${TZ}"

commit_now() {
  if (( dirty == 0 )); then
    return 0
  fi
  echo "=== commit t=${SECONDS}s $(date '+%Y-%m-%d %H:%M:%S %Z') ==="
  if bash scripts/commit_state.sh; then
    commits=$((commits + 1))
    last_commit=$SECONDS
    dirty=0
    echo "commit ${commits} ok"
  else
    echo "commit FAILED — retry in about ${INTERVAL}s"
    last_commit=$((SECONDS - COMMIT_EVERY + INTERVAL))
  fi
}

while (( SECONDS < deadline )); do
  python3 scripts/merge_control.py || true
  n=$((n + 1))
  start=$SECONDS
  echo "=== tick ${n} t=${SECONDS}s $(date '+%Y-%m-%d %H:%M:%S %Z') ==="
  if python bot.py tick; then
    ok=$((ok + 1))
    echo "tick ${n} ok in $((SECONDS - start))s"
  else
    rc=$?
    fail=$((fail + 1))
    echo "tick ${n} FAILED (exit ${rc}) after $((SECONDS - start))s — continuing"
  fi
  dirty=1
  if (( SECONDS - last_commit >= COMMIT_EVERY )); then
    commit_now
  fi
  elapsed=$((SECONDS - start))
  remain=$((INTERVAL - elapsed))
  if (( SECONDS >= deadline )); then
    break
  fi
  if (( remain > 0 )); then
    if (( SECONDS + remain > deadline )); then
      break
    fi
    echo "sleep ${remain}s"
    sleep "$remain" || true
  fi
done

echo "tick loop done: ${n} attempt(s), ${ok} ok, ${fail} failed, commits so far ${commits}, ${SECONDS}s elapsed"
commit_now

if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then
  {
    echo "### Paper tick"
    echo "- forsøg: ${n}"
    echo "- ok: ${ok}"
    echo "- fejlede: ${fail}"
    echo "- state-commits: ${commits}"
    echo "- varighed: ${SECONDS}s"
    echo "- tidszone: ${TZ}"
  } >> "$GITHUB_STEP_SUMMARY"
fi
exit 0
