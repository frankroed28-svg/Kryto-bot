#!/bin/bash
# live test harness: N rounds, every INTERVAL s. Runs default bot (data/) and relaxed-signal test bot (data-test/)
cd "$(dirname "$0")"
PY="${PYTHON:-python3}"
if [[ -x .venv/bin/python ]]; then PY=".venv/bin/python"; fi
N=${1:-7}; INTERVAL=${2:-140}
for i in $(seq 1 $N); do
  echo "=== round $i $(date +%T)"
  "$PY" bot.py tick 2>&1
  sleep 45
  KRYPTO_DATA_DIR="$(pwd)/data-test" "$PY" bot.py tick 2>&1
  [ $i -lt $N ] && sleep $((INTERVAL-45))
done
echo DONE
