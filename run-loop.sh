#!/bin/bash
# Local loop: one paper tick every 60s. GitHub Actions uses scripts/tick_loop.sh instead.
# Page JSON is rebuilt by `python bot.py canvas-data` (also run at the end of each Actions session).
cd "$(dirname "$0")"
export TZ="${TZ:-Europe/Copenhagen}"
if [[ -x .venv/bin/python ]]; then
  PY=".venv/bin/python"
else
  PY="${PYTHON:-python3}"
fi
while true; do
  "$PY" bot.py tick >> loop.log 2>&1 || true
  sleep 60
done
