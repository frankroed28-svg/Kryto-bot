#!/usr/bin/env bash
# One GitHub Actions session: a paper tick about once a minute for ~5 minutes.
# A failed tick (dead API, timeout, parse error) is logged and the loop continues.
cd "$(dirname "$0")/.."
export TZ="${TZ:-Europe/Copenhagen}"
export KRYPTO_NO_PNG="${KRYPTO_NO_PNG:-1}"
export PYTHONUNBUFFERED=1

WINDOW="${TICK_WINDOW_SEC:-300}"
INTERVAL="${TICK_INTERVAL_SEC:-60}"
deadline=$((SECONDS + WINDOW))
n=0
ok=0
fail=0

echo "tick loop start window=${WINDOW}s interval=${INTERVAL}s tz=${TZ}"
while (( SECONDS < deadline )); do
  n=$((n + 1))
  start=$SECONDS
  echo "=== tick ${n} t=${SECONDS}s $(date '+%Y-%m-%d %H:%M:%S %Z') ==="
  if python bot.py tick; then
    ok=$((ok + 1))
    echo "tick ${n} ok in $((SECONDS - start))s"
  else
    fail=$((fail + 1))
    echo "tick ${n} FAILED (exit $?) after $((SECONDS - start))s — continuing"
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

echo "tick loop done: ${n} attempt(s), ${ok} ok, ${fail} failed, ${SECONDS}s elapsed"

if python bot.py canvas-data; then
  echo "canvas-data ok"
else
  echo "canvas-data FAILED — dashboard JSON not refreshed this session"
fi
if [[ -f data/canvas-data.json ]]; then
  mkdir -p docs
  cp -f data/canvas-data.json docs/data.json
fi

if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then
  {
    echo "### Paper tick"
    echo "- forsøg: ${n}"
    echo "- ok: ${ok}"
    echo "- fejlede: ${fail}"
    echo "- varighed: ${SECONDS}s"
    echo "- tidszone: ${TZ}"
  } >> "$GITHUB_STEP_SUMMARY"
fi
exit 0
