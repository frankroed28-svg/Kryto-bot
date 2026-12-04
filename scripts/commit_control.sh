#!/usr/bin/env bash
# Apply start/stop onto the latest main and push.
# Each retry checks out origin again and re-runs the command, so a tick that
# landed in between is not rolled back; the stop/start is applied on top of it.
cd "$(dirname "$0")/.."
export TZ="${TZ:-Europe/Copenhagen}"
export GIT_TERMINAL_PROMPT=0
export KRYPTO_NO_PNG=1
export PYTHONUNBUFFERED=1

ACTION="${ACTION:?start or stop}"
case "$ACTION" in
  start|stop) ;;
  *) echo "ukendt action: $ACTION" >&2; exit 1 ;;
esac

git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"

attempt=1
while (( attempt <= 6 )); do
  if git fetch --depth=1 origin "+refs/heads/main:refs/remotes/origin/main" \
      && git checkout -f -B main origin/main \
      && python bot.py "$ACTION" \
      && python bot.py status; then
    python bot.py canvas-data || echo "canvas-data failed; committing control anyway"
    if [[ -f data/canvas-data.json ]]; then
      mkdir -p docs
      cp -f data/canvas-data.json docs/data.json
    fi
    git add data docs/data.json
    git reset -q -- data/*.png data/.lock 2>/dev/null || true
    if git diff --cached --quiet; then
      echo "no control changes to commit"
      exit 0
    fi
    if git commit -m "bot: ${ACTION} papir-handel $(date '+%Y-%m-%d %H:%M %Z')" \
        && git push origin HEAD:main; then
      echo "pushed ${ACTION} to main"
      exit 0
    fi
  fi
  echo "control push conflict or prep failure, retry ${attempt}"
  sleep $((attempt * 2))
  attempt=$((attempt + 1))
done
echo "could not push ${ACTION} after retries" >&2
exit 1
