"""LOGGER agent: append-only logs. No trade is written without a reason."""
import json

from .config import DATA_DIR
from .state import fmt_ts, now


def _append(name, line):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with open(DATA_DIR / name, "a") as f:
        f.write(line + "\n")


def event(agent, msg, **data):
    """Generic event (scanner flag, rug-check verdict, errors ...)."""
    ts = now()
    _append("events.jsonl", json.dumps({"ts": ts, "time": fmt_ts(ts), "agent": agent, "msg": msg, **data}, default=str))
    _append("log.txt", f"[{fmt_ts(ts)}] [{agent:<8}] {msg}")


def trade(kind, reason, **data):
    """Trade record (open/close). reason is mandatory."""
    if not reason or not str(reason).strip():
        raise ValueError("LOGGER: no trade without a reason")
    ts = now()
    rec = {"ts": ts, "time": fmt_ts(ts), "type": kind, "reason": reason, **data}
    _append("trades.jsonl", json.dumps(rec, default=str))
    sym = data.get("symbol", "?")
    if kind == "open":
        line = (f"OPEN  {sym} ${data['size_usd']:.2f} @ {data['entry_price']:.8g} "
                f"slip {data['slippage_pct']:.2f}% | {reason}")
    else:
        line = (f"CLOSE {sym} pnl ${data['pnl_usd']:+.2f} ({data['pnl_r']:+.2f}R, {data['pnl_pct']:+.1f}%) "
                f"slip {data['slippage_pct']:.2f}% | {reason}")
    _append("log.txt", f"[{fmt_ts(ts)}] [LOGGER  ] {line}")
