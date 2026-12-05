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
    accts["leder"] = new_account("leder", cfg)
    return {"version": 2, "created": now(), "start_balance": cfg.start_balance, "accounts": accts,
            "watchlist": {}, "seccache": {}, "liqhist": {}, "ticks": 0, "last_tick": None,
            "stats": {}, "agents": {}}


def ensure_accounts(st, cfg):
    """Add arms that appeared after this state file was written. Never resets an existing account."""
    from .engine import new_account
    accts = st.setdefault("accounts", {})
    if st.get("mode") == "samlet":
        # Den samlede bot har kun sine egne to konti. Gamle konti må ikke komme tilbage.
        from .samlet import new_accounts
        for name, acct in new_accounts(cfg).items():
            accts.setdefault(name, acct)
        return st
    if "live" not in accts:
        accts["live"] = new_account("live", cfg)
    for name in cfg.arms:
        if name not in accts:
            accts[name] = new_account(name, cfg)
    # Bot nr. 9: følger den bot, der står bedst.
    if "leder" not in accts:
        accts["leder"] = new_account("leder", cfg)
    # Separate paper book. Not an arm, so the learner cannot hand LIVE over to it.
    if "polymarket" not in accts:
        accts["polymarket"] = new_account("polymarket", cfg)
    return st


def load(cfg):
    p = DATA_DIR / "state.json"
    if p.exists():
        return ensure_accounts(json.loads(p.read_text()), cfg)
    return ensure_accounts(new_state(cfg), cfg)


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
