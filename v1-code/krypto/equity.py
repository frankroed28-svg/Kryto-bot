"""EQUITY agent: balance, open value, P/L, win/loss, equity curve (updates on every close + every tick)."""
import csv

from .config import DATA_DIR
from .state import now, fmt_ts


def compute(st):
    open_val = sum(p["qty"] * p["last_price"] for p in st["positions"])
    eq = st["cash"] + open_val
    return eq, open_val


def update(st, label):
    eq, open_val = compute(st)
    st["peak_equity"] = max(st["peak_equity"], eq)
    new = not (DATA_DIR / "equity.csv").exists()
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with open(DATA_DIR / "equity.csv", "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["ts", "time", "equity", "cash", "open_value", "open_positions", "realized_pnl", "event"])
        w.writerow([f"{now():.0f}", fmt_ts(), f"{eq:.2f}", f"{st['cash']:.2f}", f"{open_val:.2f}",
                    len(st["positions"]), f"{st['realized_pnl']:.2f}", label])
    st["equity_last"] = eq
    return eq


def read_curve():
    p = DATA_DIR / "equity.csv"
    if not p.exists():
        return []
    with open(p) as f:
        return [{"ts": float(r["ts"]), "equity": float(r["equity"]), "event": r["event"]} for r in csv.DictReader(f)]
