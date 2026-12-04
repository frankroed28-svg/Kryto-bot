#!/bin/bash
# Kører en tick hvert 60. sekund og forbereder derefter Page-opdateringen (ikke-fatalt).
cd /workspace/krypto-bot
while true; do
  .venv/bin/python bot.py tick >> /workspace/krypto-bot/loop.log 2>&1
  # publish step: export snapshot for the Canvas Page; never fails the loop
  .venv/bin/python bot.py canvas-data >> /workspace/krypto-bot/loop.log 2>&1 || echo "canvas-data failed (ignored)" >> /workspace/krypto-bot/loop.log
  sleep 60
done
