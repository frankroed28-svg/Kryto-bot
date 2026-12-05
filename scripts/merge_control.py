#!/usr/bin/env python3
"""Adopt origin/main's paper state when its start/stop control is newer.

Exit 0 — keep the local state.
Exit 10 — checked out data/ (and docs/data.json) from origin; caller must not
overlay an older local snapshot on top of a stop/start that just landed.
"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "data" / "state.json"


def _since(st):
    try:
        return float((st.get("control") or {}).get("since") or 0)
    except (TypeError, ValueError):
        return 0.0


def _gen(st):
    try:
        return float(st.get("resetGen") or 0)
    except (TypeError, ValueError):
        return 0.0


def _run(args):
    return subprocess.run(args, cwd=ROOT, capture_output=True, text=True)


FAST_STAMP = Path("/tmp/krypto_fast_commit")


def fast_commit():
    """Gem og push data hvert minut (ejerens ønske), også i en kørende session.

    tick_loop.sh kalder dette script før hver tick. Scriptet læses forfra hver gang,
    så ændringen virker uden genstart. commit_state.sh kalder også scriptet; den
    vej springes over via KRYPTO_FAST_COMMIT, så der ikke opstår en løkke.
    """
    import os
    import time
    if os.environ.get("KRYPTO_FAST_COMMIT") or not os.environ.get("GITHUB_ACTIONS"):
        return
    every = float(os.environ.get("FAST_COMMIT_SEC", "60"))
    try:
        last = float(FAST_STAMP.read_text())
    except (OSError, ValueError):
        last = 0.0
    if time.time() - last < every - 5:
        return
    if _run(["git", "diff", "--quiet", "--", "data"]).returncode == 0:
        return
    FAST_STAMP.write_text(str(time.time()))
    env = dict(os.environ, KRYPTO_FAST_COMMIT="1")
    r = subprocess.run(["bash", "scripts/commit_state.sh"], cwd=ROOT, env=env, capture_output=True, text=True)
    print(f"fast-commit: exit {r.returncode}")
    if r.returncode != 0:
        print((r.stdout + r.stderr)[-600:])


def main():
    fetched = _run(["git", "fetch", "--depth=1", "origin", "+refs/heads/main:refs/remotes/origin/main"])
    if fetched.returncode != 0:
        print("merge-control: fetch failed, keeping local state")
        print(fetched.stderr.strip()[:400])
        return 0
    shown = _run(["git", "show", "origin/main:data/state.json"])
    if shown.returncode != 0 or not STATE.exists():
        print("merge-control: no remote state, keeping local")
        return 0
    try:
        remote = json.loads(shown.stdout)
        local = json.loads(STATE.read_text())
    except json.JSONDecodeError as exc:
        print(f"merge-control: unreadable state ({exc}), keeping local")
        return 0
    rs, ls = _since(remote), _since(local)
    rg, lg = _gen(remote), _gen(local)
    rc = remote.get("control") or {}
    # A newer start/stop OR a newer full reset (round clock, fresh books) wins.
    # The session must not push its older in-memory books over that commit.
    if rs <= ls and rg <= lg:
        print(f"merge-control: keep local paused={bool((local.get('control') or {}).get('paused'))} since={ls:.0f}")
        return 0
    checked = _run(["git", "checkout", "origin/main", "--", "data", "docs/data.json"])
    if checked.returncode != 0:
        print("merge-control: checkout of remote state failed, keeping local")
        print(checked.stderr.strip()[:400])
        return 0
    print(
        "merge-control: adopted remote control "
        f"paused={bool(rc.get('paused'))} reason={rc.get('reason')!r} since={rs:.0f}"
    )
    return 10


if __name__ == "__main__":
    try:
        fast_commit()
    except Exception as exc:  # noqa - gemning må aldrig stoppe en tick
        print(f"fast-commit: fejl {exc}")
    sys.exit(main())
