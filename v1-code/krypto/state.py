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
    return {
        "version": 1, "created": now(), "start_balance": cfg.start_balance,
        "cash": cfg.start_balance, "positions": [],
        "wins": 0, "losses": 0, "realized_pnl": 0.0, "fees_paid": 0.0, "trades_closed": 0,
        "peak_equity": cfg.start_balance, "day": {"date": None, "equity": cfg.start_balance},
        "watchlist": {}, "rugcache": {}, "cooldowns": {}, "ticks": 0, "last_tick": None,
        "agents": {}, "next_id": 1,
    }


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
def lock():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    f = open(DATA_DIR / ".lock", "w")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        f.close()
        raise SystemExit("En anden tick kører allerede (lock) - springer over.")
    try:
        yield
    finally:
        fcntl.flock(f, fcntl.LOCK_UN)
        f.close()
