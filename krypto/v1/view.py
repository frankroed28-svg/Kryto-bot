"""Dashboard-data for Kryptobot v1."""
import time

from . import core, rules as R


def _iso(t):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


def _cph(t):
    return time.strftime("%d/%m %H:%M", time.gmtime(t + 3600))


def plan(p, last):
    """Planen for en åben position, trin for trin."""
    out = []
    add = lambda t, px=None, s="wait": out.append({"t": t, "px": px, "state": s})  # noqa: E731
    if p["strat"] == "carry":
        add(f"Long spot + short perp {p['coin']} til {p['entry']:g} (prisneutral)", p["entry"], "done")
        add(f"Funding tjent indtil nu {p.get('funding', 0):+.2f} $ (gebyrer {p['fees'] * 2:.2f} $ ind og ud)", None, "next")
        add(f"Luk når funding over 24 t falder under {R.CARRY_OUT_APR:g} % om året", None, "next")
        add(f"Luk senest efter {R.CARRY_DAYS} dage")
        return out
    long = p["side"] == "long"
    add(f"{'Long' if long else 'Short'} {p['coin']} til {p['entry']:g}", p["entry"], "done")
    add(f"Trailing-stop {R.STOP_ATR:g} x ATR fra bedste lukkekurs (flyttes kun med kursen)", p["stop"], "next")
    add("Luk når flertallet af de tre trendmål vender (tjekkes ved hvert 4t-lys)", None, "next")
    add(f"Funding indtil nu {p.get('funding', 0):+.2f} $ ({'longs betaler' if long else 'shorts modtager'} når den er positiv)")
    return out


def snapshot(cfg, st):
    b = st["v1"]
    t = time.time()
    marks = {p["coin"]: p["last"] for p in b["positions"]}
    eq = core.equity(st, marks)
    gross, net = core.exposure(st, marks)
    pos = []
    for p in b["positions"]:
        pnl = core.pos_pnl(p, p["last"]) + p.get("funding", 0) - p["fees"]
        pos.append({"id": p["id"], "coin": p["coin"], "strat": p["strat"], "side": p["side"],
                    "notional": round(p["notional"], 2), "entry": p["entry"], "last": p["last"], "stop": p["stop"],
                    "pnlUsd": round(pnl, 2), "pnlPct": round(pnl / p["notional"] * 100, 2),
                    "r": round(pnl / max(p["risk_usd"], 0.01), 2), "funding": round(p.get("funding", 0), 3),
                    "heldH": round((t - p["opened"]) / 3600, 1), "why": p["why"], "plan": plan(p, p["last"]),
                    "url": f"https://app.hyperliquid.xyz/trade/{p['coin']}"})
    gate = core.gate()
    res = b.get("results") or {}
    strats = []
    for sid in ("trend", "carry"):
        rs = res.get(sid) or []
        g = gate.get(sid) or {}
        strats.append({"id": sid, "label": core.LABEL[sid], "gate": {k: g.get(k) for k in ("n", "pf", "maxDD", "h1R", "h2R", "returnPct", "days", "pass")},
                       "base": core.base_size(sid, st), "size": b["size"].get(sid, 1.0), "n": len(rs),
                       "pf": round(R.pf(rs), 2) if rs else None, "sumR": round(sum(rs), 2),
                       "open": sum(1 for p in b["positions"] if p["strat"] == sid)})
    fund = []
    for coin, h in b.get("fund", {}).items():
        a = core.avg24(st, coin)
        if a is not None:
            fund.append({"coin": coin, "apr": round(R.apr(a), 1)})
    fund.sort(key=lambda x: -x["apr"])
    day_pnl = eq - b["day"]["eq"]
    status = "stop" if b["halted"] else "pause" if t < b["paused_until"] else "aktiv"
    if (st.get("control") or {}).get("paused"):
        status = "pause"
    research = {}
    try:
        from .. import hive, strateg
        research = {"hive": hive.view(st), "lab": strateg.view(st)}
    except Exception:  # noqa
        pass
    curve = b.get("curve") or []
    return {
        "mode": "v1", "generated": _iso(t), "lastTick": _iso(st.get("last_tick") or t),
        "lastTickShort": _cph(st.get("last_tick") or t),
        "round": {"n": b.get("round"), "start": b["start"], "startCph": _cph(b["start"])},
        "start": core.START, "equity": round(eq, 2), "pnlUsd": round(eq - core.START, 2),
        "pnlPct": round((eq / core.START - 1) * 100, 2), "dayPnl": round(day_pnl, 2),
        "ddPct": round((b["peak"] - eq) / b["peak"] * 100, 2), "status": status,
        "pausedUntil": _cph(b["paused_until"]) if t < b["paused_until"] else None,
        "grossPct": round(gross / eq * 100, 1) if eq else 0, "netPct": round(net / eq * 100, 1) if eq else 0,
        "limits": {"risk": R.RISK_PCT, "gross": R.MAX_GROSS_PCT, "net": R.MAX_NET_PCT, "day": R.DAY_LOSS_PCT, "dd": R.DD_STOP_PCT},
        "positions": pos, "closed": list(reversed(b["closed"][-120:])), "strategies": strats,
        "log": list(reversed(b["log"][-80:])), "skeptic": b.get("skeptic") or {},
        "trends": [{"coin": k, **v} for k, v in sorted((b.get("last") or {}).items())],
        "funding": fund[:10], "errors": b.get("errors") or [],
        "curve": {"t": [_cph(x[0]) for x in curve], "values": [x[1] for x in curve]},
        "research": research,
        "history": st.get("v1_history") or [],
    }
