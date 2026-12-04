#!/usr/bin/env bash
# Trim rolling files, rebuild the dashboard JSON, and push data/ to main.
# On a rejected push, rebuild the same state commit on the latest main and retry.
cd "$(dirname "$0")/.."
export TZ="${TZ:-Europe/Copenhagen}"
export GIT_TERMINAL_PROMPT=0
export KRYPTO_NO_PNG=1
export PYTHONUNBUFFERED=1

trim_file() {
  local f="$1" n="$2" lines
  [[ -f "$f" ]] || return 0
  lines=$(wc -l < "$f")
  if (( lines > n )); then
    tail -n "$n" "$f" > "$f.trim"
    mv "$f.trim" "$f"
  fi
}

trim_csv() {
  local f="$1" n="$2" lines
  [[ -f "$f" ]] || return 0
  lines=$(wc -l < "$f")
  if (( lines > n + 1 )); then
    { head -n 1 "$f"; tail -n "$n" "$f"; } > "$f.trim"
    mv "$f.trim" "$f"
  fi
}

python3 scripts/merge_control.py
mrc=$?
if [[ "$mrc" -eq 10 ]]; then
  echo "remote start/stop is newer — not overlaying this session's state"
  exit 0
fi

trim_file data/log.txt 1500
trim_file data/events.jsonl 4000
trim_csv data/curves.csv 20000
trim_csv data/equity.csv 20000

python bot.py canvas-data || echo "canvas-data failed; committing state anyway"
if [[ -f data/canvas-data.json ]]; then
  mkdir -p docs
  cp -f data/canvas-data.json docs/data.json
fi

STAGE=$(mktemp -d)
mkdir -p "$STAGE/data" "$STAGE/docs"
cp -a data/. "$STAGE/data/"
rm -f "$STAGE/data/"*.png "$STAGE/data/.lock" "$STAGE/data/"*.tmp "$STAGE/data/"*.trim
[[ -f docs/data.json ]] && cp -f docs/data.json "$STAGE/docs/data.json"

git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"

publish() {
  python3 scripts/merge_control.py
  mrc=$?
  if [[ "$mrc" -eq 10 ]]; then
    return 10
  fi
  git fetch --depth=1 origin "+refs/heads/main:refs/remotes/origin/main" || return 1
  git checkout -f -B main origin/main || return 1
  mkdir -p data docs
  # Replace tracked state with the session we just ran. --delete drops files
  # removed from this session; png/lock/tmp are not part of the stage.
  find data -mindepth 1 -maxdepth 1 ! -name '*.png' ! -name '.lock' -exec rm -rf {} +
  cp -a "$STAGE/data/." data/
  [[ -f "$STAGE/docs/data.json" ]] && cp -f "$STAGE/docs/data.json" docs/data.json
  git add data docs/data.json || return 1
  git reset -q -- data/*.png data/.lock 2>/dev/null || true
  if git diff --cached --quiet; then
    echo "no state changes to commit"
    return 2
  fi
  git commit -m "bot: opdater papir-state $(date '+%Y-%m-%d %H:%M %Z')" || return 1
  return 0
}

attempt=1
while (( attempt <= 6 )); do
  publish
  rc=$?
  if [[ "$rc" -eq 2 || "$rc" -eq 10 ]]; then
    echo "nothing to push (rc=${rc})"
    exit 0
  fi
  if [[ "$rc" -eq 0 ]] && git push origin HEAD:main; then
    echo "pushed state to main"
    exit 0
  fi
  echo "push conflict or prep failure (rc=${rc}), retry ${attempt} — rebuilding commit on latest main"
  sleep $((attempt * 2))
  attempt=$((attempt + 1))
done

echo "could not push state after retries" >&2
exit 1
