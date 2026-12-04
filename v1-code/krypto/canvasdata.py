"""Export a snapshot for the Canvas dashboard Page (PAPIRPENGE only).

  python bot.py canvas-data        # writes data/canvas-data.json and prints TS snippet
"""
from __future__ import annotations

import json
from datetime import datetime
from zoneinfo import ZoneInfo

from . import equity as EQ
from .config import DATA_DIR
from .state import load

ZONE = ZoneInfo("Europe/Copenhagen")
ZONE_LABEL = "Europe/Copenhagen"
MONTHS = ["jan.", "feb.", "mar.", "apr.", "maj", "jun.", "jul.", "aug.", "sep.", "okt.", "nov.", "dec."]


def _fmt_money(x, signed=False):
    if signed:
        return f"${x:+,.2f}"
    return f"${x:,.2f}"


def _pct(x):
    return f"{x:g} %".replace(".", ",")


def _fmt_ts(ts, with_date=True):
    if ts is None:
        return "—"
    dt = datetime.fromtimestamp(float(ts), ZONE)
    if with_date:
        return _fmt_dt(dt)
    return dt.strftime("%H:%M")


def _fmt_dt(dt):
    return f"{dt.day}. {MONTHS[dt.month - 1]} {dt.year} kl. {dt.strftime('%H:%M')} ({ZONE_LABEL})"


def _fmt_ts_short(ts):
    dt = datetime.fromtimestamp(float(ts), ZONE)
    return f"{dt.day}. {MONTHS[dt.month - 1]} {dt.strftime('%H:%M')}"


def _sparse_labels(labels, n=6):
    m = len(labels)
    if m == 0:
        return []
    if m <= n:
        return labels
    keep = {0, m - 1}
    for i in range(1, n - 1):
        keep.add(round(i * (m - 1) / (n - 1)))
    return [lab if i in keep else "" for i, lab in enumerate(labels)]


def _count_lines(path):
    if not path.exists():
        return 0
    return sum(1 for line in path.read_text().splitlines() if line.strip())


def _read_jsonl(path, n=None):
    if not path.exists():
        return []
    rows = [json.loads(x) for x in path.read_text().splitlines() if x.strip()]
    return rows[-n:] if n else rows


def snapshot(cfg):
    st = load(cfg)
    eq, open_val = EQ.compute(st)
    sb = float(st["start_balance"])
    n = st["wins"] + st["losses"]
    wr = f"{st['wins'] / n * 100:.0f}%" if n else "—"
    dd = (st["peak_equity"] - eq) / st["peak_equity"] * 100 if st["peak_equity"] else 0.0
    pnl_pct = (eq / sb - 1) * 100 if sb else 0.0
    ag = st.get("agents") or {}
    sc, rc, sz, ex = ag.get("scanner") or {}, ag.get("rugcheck") or {}, ag.get("sizer") or {}, ag.get("executor") or {}

    scanner_detail = (
        f"{sc.get('watching', 0)} markeder, {sc.get('flagged', 0)} signaler, "
        f"{sc.get('new', 0)} nye, {sc.get('spreads', 0)} spread-flag (kun flag)"
    )
    if sc.get("errors"):
        scanner_detail += f" · {sc['errors']} datafejl"
    rug_detail = f"seneste tick: {rc.get('passed', 0)} bestået / {rc.get('failed', 0)} afvist"
    prof = getattr(cfg, "profile", "conservative")
    tgt = getattr(cfg, "target_position_pct", 0) or 0
    sizer_detail = (
        f"profil {prof} · maks {_pct(cfg.max_position_pct)} egenkapital pr. position"
        + (f", mål {_pct(tgt)}" if tgt else "")
        + f", {_pct(cfg.max_total_exposure_pct)} samlet, maks {cfg.max_open_positions} åbne"
    )
    if sz.get("halted"):
        sizer_detail += f" · STOPPET: {sz['halted']}"
    tp_pct = getattr(cfg, "take_profit_pct", 0) or 0
    tp_txt = f"TP +{_pct(tp_pct)}" if tp_pct else f"TP {str(cfg.take_profit_r).replace('.', ',')}R"
    trail_act = getattr(cfg, "trail_activate_pct", 0) or 0
    if trail_act:
        tp_txt += f", trailing efter +{_pct(trail_act)}"
    exec_detail = (
        f"{len(st['positions'])} åbne · slippage-loft {_pct(cfg.max_slippage_pct)} · "
        f"gebyr {_pct(cfg.fee_pct)} pr. side · SL {_pct(cfg.stop_loss_pct)} / {tp_txt} · "
        f"tidsstop {cfg.time_stop_min} min"
    )
    log_count = _count_lines(DATA_DIR / "events.jsonl")
    logger_detail = f"{log_count} hændelser i loggen · ingen handel uden begrundelse"
    equity_detail = (
        f"{_fmt_money(eq)} · peak {_fmt_money(st['peak_equity'])} · "
        f"realiseret {_fmt_money(st['realized_pnl'], signed=True)}"
    )

    agents = [
        {
            "id": "scanner",
            "name": "SCANNER",
            "role": "Finder nye par og spreads. Sætter kun flag, handler aldrig.",
            "detail": scanner_detail,
            "status": "Datafejl" if sc.get("errors") else "Aktiv",
            "tone": "warning" if sc.get("errors") else None,
        },
        {
            "id": "rugcheck",
            "name": "RUGCHECK",
            "role": "Filtrerer mistænkelige tokens. Intet åbnes uden et bestået tjek.",
            "detail": rug_detail,
            "status": "Aktiv",
            "tone": None,
        },
        {
            "id": "sizer",
            "name": "SIZER",
            "role": "Beregner positionsstørrelse ud fra papir-egenkapitalen, med konservative lofter.",
            "detail": sizer_detail,
            "status": "Stoppet" if sz.get("halted") else "Aktiv",
            "tone": "warning" if sz.get("halted") else None,
        },
        {
            "id": "executor",
            "name": "EXECUTOR",
            "role": "Simulerer køb og salg til aktuel kurs, med slippage og gebyr. Ingen rigtige ordrer.",
            "detail": exec_detail,
            "status": f"{len(st['positions'])} åbne",
            "tone": None,
        },
        {
            "id": "logger",
            "name": "LOGGER",
            "role": "Skriver begrundelsen for hver handel. Ingen handel uden en årsag.",
            "detail": logger_detail,
            "status": "Aktiv",
            "tone": None,
        },
        {
            "id": "equity",
            "name": "EQUITY",
            "role": "Opdaterer saldo og equity-kurve ved hvert tick og hver lukning.",
            "detail": equity_detail,
            "status": _fmt_money(eq),
            "tone": "success" if eq > sb else ("danger" if eq < sb else None),
        },
    ]

    raw_curve = EQ.read_curve()[-200:]
    curve = [[int(c["ts"]), round(c["equity"], 2), 1 if (c.get("event") or "").startswith("close") else 0]
             for c in raw_curve]

    positions = []
    now_ts = datetime.now(ZONE).timestamp()
    for p in st["positions"]:
        pnl_pct_p = (p["last_price"] / p["entry_price"] - 1) * 100 if p.get("entry_price") else 0
        age_min = (now_ts - p["opened"]) / 60
        positions.append({
            "id": f"#{p['id']}",
            "symbol": p["symbol"],
            "chain": p["chain"],
            "size": _fmt_money(p["size_usd"]),
            "entry": f"{p['entry_price']:.6g}",
            "last": f"{p['last_price']:.6g}",
            "pnl": f"{pnl_pct_p:+.1f}%",
            "pnlTone": "success" if pnl_pct_p > 0 else ("danger" if pnl_pct_p < 0 else None),
            "age": f"{age_min:.0f} min",
            "sl": f"{p['sl']:.6g}",
            "tp": f"{p['tp']:.6g}",
            "reason": p.get("entry_reason") or "",
        })

    trades = []
    for r in _read_jsonl(DATA_DIR / "trades.jsonl", 12):
        if r.get("type") == "open":
            trades.append({
                "time": r.get("time", "")[5:16] if r.get("time") else "",
                "type": "ÅBNET",
                "symbol": r.get("symbol", "?"),
                "detail": _fmt_money(r.get("size_usd") or 0),
                "reason": r.get("reason") or "",
                "tone": None,
            })
        else:
            pnl = float(r.get("pnl_usd") or 0)
            r_mult = float(r.get("pnl_r") or 0)
            trades.append({
                "time": r.get("time", "")[5:16] if r.get("time") else "",
                "type": "LUKKET",
                "symbol": r.get("symbol", "?"),
                "detail": f"{_fmt_money(pnl, signed=True)} ({r_mult:+.2f}R)",
                "reason": r.get("reason") or "",
                "tone": "success" if pnl > 0 else ("danger" if pnl < 0 else None),
            })

    logs = []
    for line in (DATA_DIR / "log.txt").read_text().splitlines()[-20:] if (DATA_DIR / "log.txt").exists() else []:
        # [2026-12-02 17:34:08] [EQUITY  ] message
        time_s, rest = "", line
        agent, msg = "", line
        if line.startswith("[") and "]" in line:
            time_s = line[1:line.index("]")]
            rest = line[line.index("]") + 1:].strip()
            if rest.startswith("[") and "]" in rest:
                agent = rest[1:rest.index("]")].strip()
                msg = rest[rest.index("]") + 1:].strip()
            else:
                msg = rest
        logs.append({"time": time_s[5:16] if len(time_s) >= 16 else time_s, "agent": agent, "msg": msg})

    now_dt = datetime.now(ZONE)
    return {
        "updated": _fmt_dt(now_dt),
        "lastTick": _fmt_ts(st.get("last_tick")),
        "updatedTs": int(now_dt.timestamp()),
        "lastTickTs": int(st["last_tick"]) if st.get("last_tick") else None,
        "lastTickShort": _fmt_ts(st.get("last_tick"), with_date=False) if st.get("last_tick") else "—",
        "startBalance": sb,
        "equity": round(eq, 2),
        "cash": round(st["cash"], 2),
        "openValue": round(open_val, 2),
        "realizedPnl": round(st["realized_pnl"], 2),
        "feesPaid": round(st["fees_paid"], 2),
        "wins": st["wins"],
        "losses": st["losses"],
        "tradesClosed": st["trades_closed"],
        "peakEquity": round(st["peak_equity"], 2),
        "drawdownPct": round(dd, 1),
        "pnlPct": round(pnl_pct, 2),
        "winRate": wr,
        "ticks": st["ticks"],
        "watchlist": len(st.get("watchlist") or {}),
        "agents": agents,
        "curve": curve,
        "positions": positions,
        "trades": trades,
        "log": logs,
    }


def line(data):
    """The one-line snapshot statement embedded in the Page source."""
    return "const SNAPSHOT: Snapshot = " + json.dumps(data, ensure_ascii=False, separators=(",", ":")) + ";"


def write(cfg):
    """Export snapshot. Writes data/canvas-data.json (pretty) and data/canvas-new.txt (the one line).
    Returns (data, status) where status is NOOP if no new tick since the last published snapshot."""
    data = snapshot(cfg)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    (DATA_DIR / "canvas-data.json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    (DATA_DIR / "canvas-new.txt").write_text(line(data))
    old = DATA_DIR / "canvas-old.txt"
    status = "UPDATE"
    if old.exists():
        try:
            prev = json.loads(old.read_text()[len("const SNAPSHOT: Snapshot = "):-1])
            if (prev.get("lastTickTs") == data.get("lastTickTs") and prev.get("positions") == data.get("positions")
                    and prev.get("log") == data.get("log")):
                status = "NOOP"
        except Exception:  # noqa
            status = "UPDATE"
    else:
        status = "NO_OLD"
    return data, status


def mark_published():
    new, old = DATA_DIR / "canvas-new.txt", DATA_DIR / "canvas-old.txt"
    old.write_text(new.read_text())
