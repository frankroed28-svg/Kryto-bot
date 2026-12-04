#!/usr/bin/env bash
# Start the next Paper tick session.
# BOT_PAT (a user token) makes a real workflow_dispatch event, so the new run
# can itself dispatch again. GITHUB_TOKEN can start one run, but GitHub does
# not emit follow-up workflow_run/dispatch events from that run, so the chain stops.
cd "$(dirname "$0")/.."
set -u
export GIT_TERMINAL_PROMPT=0

if [[ -n "${BOT_PAT:-}" ]]; then
  export GH_TOKEN="$BOT_PAT"
  echo "Dispatching with BOT_PAT (user token)."
else
  export GH_TOKEN="${GH_TOKEN:-${GITHUB_TOKEN:-}}"
  echo "BOT_PAT is not set. Dispatching with GITHUB_TOKEN."
  echo "Add repository secret BOT_PAT or this chain stops after the next session."
fi

if [[ -z "${GH_TOKEN:-}" ]]; then
  echo "No token available for dispatch." >&2
  exit 1
fi

SELF="${GITHUB_RUN_ID:-0}"
active=$(gh run list --repo "${GITHUB_REPOSITORY}" --workflow "Paper tick" --limit 30 \
  --json databaseId,status,conclusion \
  --jq "[.[] | select(.databaseId != ${SELF} and (.status==\"queued\" or .status==\"in_progress\" or .status==\"pending\" or .status==\"waiting\" or .status==\"requested\" or .status==\"action_required\"))] | length")
if [[ "${active:-0}" != "0" ]]; then
  echo "A Paper tick session is already active or waiting (${active}). Not dispatching another."
  exit 0
fi

attempt=1
while (( attempt <= 5 )); do
  if gh api --method POST \
      -H "Accept: application/vnd.github+json" \
      "/repos/${GITHUB_REPOSITORY}/actions/workflows/tick.yml/dispatches" \
      -f ref=main; then
    echo "dispatch accepted"
    exit 0
  fi
  echo "dispatch failed, retry ${attempt}"
  sleep $((attempt * 3))
  attempt=$((attempt + 1))
done
echo "could not dispatch the next session" >&2
exit 1
