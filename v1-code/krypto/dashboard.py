"""PNG dashboard snapshot (matplotlib)."""
import json
import time

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa

from . import equity as EQ, state as S
from .config import ROOT, DATA_DIR

BG, FG, GRN, RED, DIM = "#0d1117", "#e6edf3", "#3fb950", "#f85149", "#8b949e"


def render(cfg, out=None):
    out = out or ((ROOT if DATA_DIR == ROOT / "data" else DATA_DIR) / "dashboard.png")
    st = S.load(cfg)
    eq, open_val = EQ.compute(st)
    sb = st["start_balance"]
    curve = EQ.read_curve()
    n = st["wins"] + st["losses"]
    fig = plt.figure(figsize=(12, 8), facecolor=BG)
    gs = fig.add_gridspec(3, 2, height_ratios=[0.8, 2.2, 2.2], hspace=0.35, wspace=0.12,
                          left=0.05, right=0.97, top=0.95, bottom=0.04)
    # header
    ax = fig.add_subplot(gs[0, :]); ax.axis("off"); ax.set_facecolor(BG)
    ax.text(0, 0.95, "KRYPTO PAPER BOT", color=FG, fontsize=18, fontweight="bold", va="top")
    ax.text(0.30, 0.95, "PAPIRPENGE - ingen rigtige penge", color="#d29922", fontsize=10, va="top")
    ax.text(1, 0.95, time.strftime("%Y-%m-%d %H:%M (Europe/Copenhagen)"), color=DIM, fontsize=9, va="top", ha="right")
    pct = (eq / sb - 1) * 100
    kp = [("Equity", f"${eq:,.2f}", GRN if eq >= sb else RED), ("P/L", f"{pct:+.2f}%", GRN if eq >= sb else RED),
          ("Cash", f"${st['cash']:,.2f}", FG), ("Åbent", f"${open_val:,.2f}", FG),
          ("Win/Loss", f"{st['wins']}/{st['losses']}", FG),
          ("Win-rate", f"{st['wins']/n*100:.0f}%" if n else "-", FG),
          ("Realiseret", f"${st['realized_pnl']:+,.2f}", GRN if st['realized_pnl'] >= 0 else RED)]
    for i, (k, v, c) in enumerate(kp):
        x = i / len(kp)
        ax.text(x, 0.45, k, color=DIM, fontsize=9, va="top")
        ax.text(x, 0.25, v, color=c, fontsize=15, fontweight="bold", va="top")
    # curve
    ax = fig.add_subplot(gs[1, :]); ax.set_facecolor(BG)
    if len(curve) >= 2:
        xs = [c["ts"] for c in curve]; ys = [c["equity"] for c in curve]
        xs = [(x - xs[0]) / 3600 for x in xs]
        ax.plot(xs, ys, color=GRN if ys[-1] >= sb else RED, lw=2)
        ax.fill_between(xs, sb, ys, color=GRN if ys[-1] >= sb else RED, alpha=0.12)
        for x, c in zip(xs, curve):
            if c["event"].startswith("close"):
                ax.scatter([x], [c["equity"]], color="#d29922", s=22, zorder=3)
        ax.set_xlabel("timer siden første tick", color=DIM, fontsize=8)
    else:
        ax.text(0.5, 0.5, "venter på data...", color=DIM, ha="center", transform=ax.transAxes)
    ax.axhline(sb, color=DIM, lw=0.8, ls="--")
    ax.set_title("Equity-kurve (gule prikker = lukkede handler)", color=FG, fontsize=10, loc="left")
    ax.tick_params(colors=DIM, labelsize=8)
    for s in ax.spines.values():
        s.set_color("#30363d")
    ax.grid(color="#21262d", lw=0.5)
    # positions table
    ax = fig.add_subplot(gs[2, 0]); ax.axis("off")
    ax.set_title("Åbne positioner", color=FG, fontsize=10, loc="left")
    rows = []
    for p in st["positions"]:
        pnl = (p["last_price"] / p["entry_price"] - 1) * 100
        rows.append((p["symbol"][:9], p["chain"][:4], f"${p['size_usd']:.0f}", f"{pnl:+.1f}%", f"{(S.now()-p['opened'])/60:.0f}m"))
    _table(ax, ["Token", "Chain", "Str.", "P/L", "Alder"], rows, "(ingen åbne positioner)", pnl_col=3)
    # trades table
    ax = fig.add_subplot(gs[2, 1]); ax.axis("off")
    ax.set_title("Seneste lukkede handler", color=FG, fontsize=10, loc="left")
    p = DATA_DIR / "trades.jsonl"
    tr = [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []
    tr = [t for t in tr if t["type"] == "close"][-8:][::-1]
    rows = [(t["symbol"][:9], f"{t['pnl_usd']:+.2f}", f"{t['pnl_r']:+.2f}R", t["reason"][:30]) for t in tr]
    _table(ax, ["Token", "P/L $", "R", "Årsag"], rows, "(ingen lukkede handler endnu)", pnl_col=1)
    fig.savefig(out, dpi=110, facecolor=BG)
    plt.close(fig)
    return str(out)


def _table(ax, head, rows, empty, pnl_col):
    if not rows:
        ax.text(0.02, 0.8, empty, color=DIM, fontsize=9, transform=ax.transAxes)
        return
    t = ax.table(cellText=rows, colLabels=head, loc="upper left", cellLoc="left", colLoc="left")
    t.auto_set_font_size(False); t.set_fontsize(8.5); t.scale(1, 1.35)
    for (r, c), cell in t.get_celld().items():
        cell.set_facecolor("#161b22" if r else "#21262d"); cell.set_edgecolor("#30363d")
        txt = cell.get_text(); txt.set_color(FG)
        if r and c == pnl_col:
            txt.set_color(RED if txt.get_text().startswith("-") else GRN)
