"""EQUITY agent: equity per account every tick -> equity.csv (LIVE) + curves.csv (all accounts)."""
import csv

from .config import DATA_DIR
from .engine import equity
from .state import now, fmt_ts


def update(st, label):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    names = list(st["accounts"])
    vals = {}
    for n, a in st["accounts"].items():
        eq = equity(a)
        a["peak_equity"] = max(a["peak_equity"], eq)
        a["equity_last"] = eq
        vals[n] = eq
    live = st["accounts"]["live"]
    p = DATA_DIR / "equity.csv"
    new = not p.exists()
    with open(p, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["ts", "time", "equity", "cash", "open_value", "open_positions", "realized_pnl", "event"])
        w.writerow([f"{now():.0f}", fmt_ts(), f"{vals['live']:.2f}", f"{live['cash']:.2f}",
                    f"{vals['live']-live['cash']:.2f}", len(live["positions"]), f"{live['realized_pnl']:.2f}", label])
    p = DATA_DIR / "curves.csv"
    new = not p.exists()
    with open(p, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["ts"] + names)
        w.writerow([f"{now():.0f}"] + [f"{vals[n]:.2f}" for n in names])
    return vals


def read_curves():
    p = DATA_DIR / "curves.csv"
    if not p.exists():
        return [], []
    with open(p) as f:
        r = csv.reader(f)
        head = next(r)
        rows = [[float(x) for x in row] for row in r if row]
    return head, rows
