"""Local PNG dashboard (matplotlib): equity curves for LIVE + shadow strategies."""
import time

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa

from .config import DATA_DIR
from .equity import read_curves


def render(cfg):
    head, rows = read_curves()
    fig, ax = plt.subplots(figsize=(10, 5))
    if rows:
        xs = [time.strftime("%H:%M", time.localtime(r[0])) for r in rows]
        for i, n in enumerate(head[1:], start=1):
            if n == "live":
                label = cfg.live_strategy.label
            elif n == "polymarket":
                label = "Polymarket"
            elif n == "leder":
                label = "Følg lederen"
            else:
                label = cfg.arms[n].label
            ax.plot(range(len(rows)), [r[i] for r in rows], label=label,
                    linewidth=2.5 if n == "live" else 1.2)
        step = max(1, len(xs) // 8)
        ax.set_xticks(range(0, len(xs), step))
        ax.set_xticklabels(xs[::step])
    ax.axhline(cfg.start_balance, color="gray", linestyle=":")
    ax.set_title("Krypto paper-bot v2 — PAPIRPENGE (egenkapital pr. strategi)")
    ax.legend(loc="upper left", fontsize=8)
    out = DATA_DIR / "dashboard.png"
    fig.tight_layout()
    fig.savefig(out, dpi=110)
    plt.close(fig)
    return str(out)
