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
    main = "live" if "live" in st["accounts"] else next(iter(st["accounts"]))
    live = st["accounts"][main]
    p = DATA_DIR / "equity.csv"
    new = not p.exists()
    with open(p, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["ts", "time", "equity", "cash", "open_value", "open_positions", "realized_pnl", "event"])
        w.writerow([f"{now():.0f}", fmt_ts(), f"{vals[main]:.2f}", f"{live['cash']:.2f}",
                    f"{vals[main]-live['cash']:.2f}", len(live["positions"]), f"{live['realized_pnl']:.2f}", label])
    start = st.get("start_balance") or 1000.0
    _append_curves(names, vals, start)
    return vals


def _append_curves(names, vals, start):
    """Append one equity row. If new arms appeared, rewrite the header and pad history at the start balance."""
    p = DATA_DIR / "curves.csv"
    header = ["ts"] + names
    row = [f"{now():.0f}"] + [f"{vals[n]:.2f}" for n in names]
    if not p.exists():
        with open(p, "w", newline="") as f:
            csv.writer(f).writerows([header, row])
        return
    with open(p, newline="") as f:
        rows = list(csv.reader(f))
    if not rows:
        with open(p, "w", newline="") as f:
            csv.writer(f).writerows([header, row])
        return
    if rows[0] == header:
        with open(p, "a", newline="") as f:
            csv.writer(f).writerow(row)
        return
    old = {n: i for i, n in enumerate(rows[0])}
    out = [header]
    for prev in rows[1:]:
        if not prev:
            continue
        built = [prev[0]]
        for n in names:
            i = old.get(n)
            built.append(prev[i] if i is not None and i < len(prev) else f"{start:.2f}")
        out.append(built)
    out.append(row)
    with open(p, "w", newline="") as f:
        csv.writer(f).writerows(out)


def read_curves():
    p = DATA_DIR / "curves.csv"
    if not p.exists() or p.stat().st_size == 0:
        return [], []
    with open(p) as f:
        r = csv.reader(f)
        try:
            head = next(r)
        except StopIteration:
            return [], []
        rows = []
        width = len(head)
        for row in r:
            if not row:
                continue
            vals = [float(x) for x in row]
            if len(vals) < width:
                pad = vals[-1] if len(vals) > 1 else 0.0
                vals.extend([pad] * (width - len(vals)))
            rows.append(vals[:width])
    return head, rows
