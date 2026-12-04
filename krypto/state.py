"""Persistent state (atomic JSON) + run lock."""
import fcntl
import json
import os
import time
from contextlib import contextmanager

from .config import DATA_DIR


def now():
    return time.time()


def fmt_ts(ts=None):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts or time.time()))


def new_state(cfg):
    from .engine import new_account
    accts = {"live": new_account("live", cfg)}
    for name in cfg.arms:
        accts[name] = new_account(name, cfg)
    return {"version": 2, "created": now(), "start_balance": cfg.start_balance, "accounts": accts,
            "watchlist": {}, "seccache": {}, "liqhist": {}, "ticks": 0, "last_tick": None,
            "stats": {}, "agents": {}}


def load(cfg):
    p = DATA_DIR / "state.json"
    if p.exists():
        return json.loads(p.read_text())
    return new_state(cfg)


def save(st):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    p = DATA_DIR / "state.json"
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, indent=1))
    os.replace(tmp, p)


@contextmanager
def lock(wait=False):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    f = open(DATA_DIR / ".lock", "w")
    try:
        fcntl.flock(f, fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        f.close()
        raise SystemExit("En anden tick kører allerede (lock) - springer over.")
    try:
        yield
    finally:
        fcntl.flock(f, fcntl.LOCK_UN)
        f.close()
