"""SIGNAL + SIZER + EXECUTOR v2 for many parallel PAPER accounts.
Simulated fills only - nothing here talks to any exchange, wallet or signing key."""
import json
import random

from . import logger, learner
from .config import DATA_DIR
from .state import now, fmt_ts


def new_account(name, cfg):
    return {"name": name, "cash": cfg.start_balance, "positions": [], "wins": 0, "losses": 0,
            "realized_pnl": 0.0, "fees_paid": 0.0, "slip_cost": 0.0, "trades_closed": 0,
            "peak_equity": cfg.start_balance, "cooldowns": {}, "next_id": 1, "results": [],
            "equity_last": cfg.start_balance, "entries_skipped": 0}


def is_short(pos):
    return pos.get("side") == "short"


def pos_value(p, px=None):
    """Mark-to-market value. A short is collateral plus the move in our favour (never below 0)."""
    px = p["last_price"] if px is None else px
    if is_short(p):
        return max(0.0, p["qty"] * (2 * p["entry_price"] - px))
    return p["qty"] * px


def pos_pnl_pct(p, px=None):
    px = p["last_price"] if px is None else px
    e = p["entry_price"]
    if not e:
        return 0.0
    return (1 - px / e) * 100 if is_short(p) else (px / e - 1) * 100


def equity(acct):
    return acct["cash"] + sum(pos_value(p) for p in acct["positions"])


def mirror(m):
    """The market seen upside down: a short signal is a long signal on the mirrored market."""
    d = dict(m)
    for k in ("ch_m5", "ch_h1", "ch_h24", "ch_h6"):
        if d.get(k) is not None:
            d[k] = -d[k]
    d["buys_m5"], d["sells_m5"] = m.get("sells_m5", 0), m.get("buys_m5", 0)
    d["buys_h1"], d["sells_h1"] = m.get("sells_h1", 0), m.get("buys_h1", 0)
    d["mirrored"] = True
    return d


def slippage(size_usd, liq, cfg, jitter=0.0):
    if liq <= 0:
        return 100.0
    return cfg.base_slippage_pct + size_usd / (liq / 2.0) * 100.0 + jitter


# ---------------- SIGNAL ----------------
def signal(m, a):
    if getattr(a, "majors_only", False) and not m.get("major"):
        return False, []
    flags = []
    r = m.get("vol_ratio")
    spike = r is not None and r >= a.vol_x_min and m["vol_m5"] >= a.vol_m5_min
    if spike:
        flags.append(f"volumen {r:.1f}x")
    n5 = m["buys_m5"] + m["sells_m5"]
    bs5 = m["buys_m5"] / max(m["sells_m5"], 1)
    mom = a.m5_min <= m["ch_m5"] <= a.m5_max and n5 >= a.m5_txns_min and bs5 >= a.m5_bs_min
    if mom:
        flags.append(f"5m {m['ch_m5']:+.1f}% køb/salg {bs5:.1f}")
    if a.signal == "both":
        ok = spike and mom
    elif a.signal == "momentum":
        ok = mom
    elif a.signal == "trend":
        ok = (m["ch_h1"] > 2 and m["ch_h24"] > 5 and m["ch_h1"] < 60 and a.m5_min <= m["ch_m5"] <= a.m5_max
              and m["buys_h1"] > m["sells_h1"])
        if ok:
            flags.append(f"trend 1t {m['ch_h1']:+.0f}% 24t {m['ch_h24']:+.0f}%")
    elif a.signal == "reversion":
        # A 0.3% pop does not pay the round trip. Only a real dip.
        dip = -4.0 <= m["ch_m5"] <= -1.0 and m["ch_h1"] > -6
        ok = bool(m.get("major")) and dip
        if ok:
            flags.append(f"major dip 5m {m['ch_m5']:+.1f}%")
    elif a.signal == "breakout":
        ok = spike and mom and m["ch_m5"] >= 2
        if ok:
            flags.append(f"breakout vol {r:.1f}x" if r else "breakout")
    elif a.signal == "pullback":
        uptrend = 1.5 <= m["ch_h1"] <= 25 and 4 <= m["ch_h24"] <= 90
        dip = -7.0 <= m["ch_m5"] <= -0.8
        vol_ok = (r is not None and r >= 1.5 and m["vol_m5"] >= 1500) or m["vol_m5"] >= 3000
        buyers = m["buys_h1"] >= m["sells_h1"] * 0.85
        ok = uptrend and dip and vol_ok and buyers and not m.get("major")
        if ok:
            flags.append(f"tilbageslag 5m {m['ch_m5']:+.1f}% i optrend 1t {m['ch_h1']:+.0f}% 24t {m['ch_h24']:+.0f}%")
    else:
        ok = spike or mom
    if ok and m.get("is_new"):
        flags.append("nyt par")
    return ok, flags


# ---------------- SIZER ----------------
def size(acct, m, a, cfg, mult=1.0):
    eq = equity(acct)
    if len(acct["positions"]) >= a.max_open:
        return 0.0, f"max {a.max_open} åbne"
    open_exp = sum(p["cost_open"] for p in acct["positions"])
    s_risk = eq * a.risk_pct / a.assumed_stop_loss_pct * mult
    caps = {"risiko": s_risk, "max/rug-loft": eq * a.max_pos_pct / 100.0,
            "eksponering": eq * a.max_total_pct / 100.0 - open_exp,
            "pool-likviditet": m["liq"] * a.max_pos_liq_pct / 100.0, "kontant": acct["cash"]}
    bind = min(caps, key=caps.get)
    s = caps[bind]
    if s < a.min_pos_usd:
        return 0.0, f"størrelse ${s:.0f} < ${a.min_pos_usd} ({bind})"
    est = slippage(s, m["liq"], cfg) + cfg.slippage_jitter_pct
    if est > a.slip_cap:
        room = (a.slip_cap - cfg.base_slippage_pct - cfg.slippage_jitter_pct) / 100.0 * (m["liq"] / 2.0)
        if room < a.min_pos_usd:
            return 0.0, f"slippage {est:.1f}% > {a.slip_cap}%"
        s, bind = room, "slippage-loft"
    return round(s, 2), (f"{s/eq*100:.1f}% af egenkapital (loft: {bind}; rug -100% koster {s/eq*100:.1f}%, "
                         f"multiplikator {mult:.2f}x)")


# ---------------- EXECUTOR ----------------
def _trade_log(acct, rec):
    if acct["name"] == "live":
        logger.trade(rec.pop("type"), rec.pop("reason"), **rec)
    else:
        ts = now()
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        with open(DATA_DIR / "shadow_trades.jsonl", "a") as fh:
            fh.write(json.dumps({"ts": ts, "time": fmt_ts(ts), "acct": acct["name"], **rec}, default=str) + "\n")


def open_pos(acct, m, s, a, cfg, reason, feats, side="long"):
    slip = slippage(s, m["liq"], cfg, random.uniform(0, cfg.slippage_jitter_pct))
    if slip > a.slip_cap + 1e-9:
        return None
    short = side == "short"
    # A short sells first, so slippage pushes the fill DOWN.
    fill = m["price"] * (1 - slip / 100) if short else m["price"] * (1 + slip / 100)
    fee = s * cfg.fee_pct / 100
    qty = (s - fee) / fill
    pid = acct["next_id"]
    acct["next_id"] += 1
    acct["cash"] -= s
    acct["fees_paid"] += fee
    acct["slip_cost"] += s * slip / 100
    acct["last_entry_ts"] = now()
    vol = abs(m.get("ch_m5") or 0.0)
    if getattr(a, "rug_mode", "") == "major":
        # 5m noise is too small. Use half the last hour so the stop sits outside the usual swing.
        vol = max(vol, abs(m.get("ch_h1") or 0.0) * 0.5, 1.5)
    k = float(getattr(cfg, "team_sl_mult", 1.0))  # holdets vedtagne stop-afstand
    floor = float(a.sl_pct) * k
    cap = float(getattr(a, "sl_cap", max(a.sl_pct + 4.0, a.sl_pct * 1.8))) * k
    sl_used = min(cap, max(floor, vol * float(getattr(a, "sl_vol_k", 1.15))))
    sl_px = fill * (1 + sl_used / 100) if short else fill * (1 - sl_used / 100)
    pos = {"id": pid, "key": f"{m['chain']}:{m['token']}", "chain": m["chain"], "token": m["token"],
           "symbol": m["symbol"], "url": m["url"], "dex": m["dex"], "opened": now(), "arm": a.name,
           "entry_price": fill, "signal_price": m["price"], "qty": qty, "cost": s, "cost_open": s, "proceeds": 0.0,
           "entry_liq": m["liq"], "prev_liq": m["liq"], "sl": sl_px, "sl_used": round(sl_used, 2), "side": side,
           "tp1_done": False,
           "trailing": False, "last_price": m["price"], "max_price": m["price"], "min_price": m["price"],
           "missing": 0, "entry_reason": reason, "features": feats, "partials": [], "entry_slip": slip}
    acct["positions"].append(pos)
    _trade_log(acct, {"type": "open", "reason": reason, "id": pid, "symbol": m["symbol"], "chain": m["chain"],
                      "token": m["token"], "arm": a.name, "size_usd": s, "entry_price": fill,
                      "slippage_pct": slip, "fee_usd": fee, "liq": m["liq"], "url": m["url"], "features": feats,
                      "side": side})
    return pos


def _sell(acct, pos, frac, m, cfg):
    qty = pos["qty"] * frac
    if m is None:
        return qty, 0.0, 100.0, 0.0
    if is_short(pos):
        # Buy back: slippage pushes the price UP. Borrow costs accrue per hour held.
        notional = qty * m["price"]
        slip = min(slippage(notional, m["liq"], cfg, random.uniform(0, cfg.slippage_jitter_pct)), 99.0)
        px_fill = m["price"] * (1 + slip / 100)
        fee = notional * cfg.fee_pct / 100
        hours = max(0.0, (now() - pos["opened"]) / 3600)
        borrow = qty * pos["entry_price"] * float(getattr(cfg, "short_borrow_pct_h", 0.05)) / 100 * hours
        gross = max(0.0, qty * (2 * pos["entry_price"] - px_fill))
        acct["fees_paid"] += fee + borrow
        acct["slip_cost"] += qty * (px_fill - m["price"])
        return qty, max(0.0, gross - fee - borrow), slip, fee + borrow
    gross_mid = qty * m["price"]
    slip = min(slippage(gross_mid, m["liq"], cfg, random.uniform(0, cfg.slippage_jitter_pct)), 99.0)
    gross = gross_mid * (1 - slip / 100)
    fee = gross * cfg.fee_pct / 100
    acct["fees_paid"] += fee
    acct["slip_cost"] += gross_mid - gross
    return qty, gross - fee, slip, fee


def partial(acct, pos, frac, m, cfg, reason):
    cost_part = pos["cost_open"] * frac
    qty, net, slip, fee = _sell(acct, pos, frac, m, cfg)
    pos["qty"] -= qty
    pos["cost_open"] -= cost_part
    pos["proceeds"] += net
    acct["cash"] += net
    pos["partials"].append({"ts": now(), "frac": frac, "net": round(net, 2), "reason": reason})
    if acct["name"] == "live":
        logger.event("EXECUTOR", f"{pos['symbol']}: delvis salg {frac*100:.0f}% ${net:.2f} (slip {slip:.1f}%) | {reason}")
    _trade_log(acct, {"type": "partial", "reason": reason, "id": pos["id"], "symbol": pos["symbol"],
                      "frac": frac, "net": net, "slippage_pct": slip, "fee_usd": fee})


def close(acct, pos, m, cfg, reason, cooldown_min):
    qty, net, slip, fee = _sell(acct, pos, 1.0, m, cfg)
    acct["cash"] += net
    pos["proceeds"] += net
    pnl = pos["proceeds"] - pos["cost"]
    pct = pnl / pos["cost"] * 100
    acct["realized_pnl"] += pnl
    acct["trades_closed"] += 1
    acct["wins" if pnl > 0 else "losses"] += 1
    acct["results"].append(round(pct, 2))
    del acct["results"][:-200]
    acct["positions"] = [p for p in acct["positions"] if p["id"] != pos["id"]]
    acct["cooldowns"][pos["key"]] = now() + cooldown_min * 60
    exit_px = (m["price"] * (1 + slip / 100) if is_short(pos) else m["price"] * (1 - slip / 100)) if m else 0.0
    _trade_log(acct, {"type": "close", "reason": reason, "id": pos["id"], "symbol": pos["symbol"],
                      "chain": pos["chain"], "token": pos["token"], "arm": pos["arm"], "size_usd": pos["cost"],
                      "entry_price": pos["entry_price"], "exit_price": exit_px, "proceeds": pos["proceeds"],
                      "pnl_usd": pnl, "pnl_pct": pct, "pnl_r": pct / 15.0, "slippage_pct": slip, "fee_usd": fee,
                      "held_min": (now() - pos["opened"]) / 60, "max_price": pos["max_price"],
                      "min_price": pos["min_price"], "partials": len(pos["partials"]),
                      "entry_reason": pos["entry_reason"], "url": pos.get("url"), "side": pos.get("side", "long")})
    learner.record(acct["name"], pos, pct, reason)
    return pnl, pct


def manage(acct, pos, m, a, cfg):
    """Exit logic for one position. Returns final-exit reason or None (partials handled inline)."""
    if m is None:
        pos["missing"] += 1
        if pos["missing"] >= cfg.missing_exit_ticks:
            return f"kurs mangler {pos['missing']} ticks → antaget rug, exit til 0"
        return None
    pos["missing"] = 0
    px = m["price"]
    pos["last_price"] = px
    pos["max_price"] = max(pos["max_price"], px)
    pos["min_price"] = min(pos["min_price"], px)
    e = pos["entry_price"]
    short = is_short(pos)
    gain = pos_pnl_pct(pos, px)
    peak = pos_pnl_pct(pos, pos["min_price"] if short else pos["max_price"])
    held = (now() - pos["opened"]) / 60
    # Ejerens regel: står en position +100 % eller mere, sælges hele positionen med det samme.
    if gain >= 100:
        return f"+100 %-reglen: sælger alt ved {gain:+.0f}%"
    liq, prev = m["liq"], pos.get("prev_liq") or m["liq"]
    pos["prev_liq"] = liq
    # 1) liquidity guard. On majors a one-tick "empty pool" with a stable price is a bad print, not a rug.
    major = getattr(a, "rug_mode", "") == "major"
    price_held = gain > -1.2
    if prev > 0 and liq < prev * (1 - a.liq_tick_drop_pct / 100) and not (major and price_held):
        return f"LIKVIDITETSVAGT: pool faldt {liq/prev*100-100:.0f}% på én tick → nødexit"
    if pos["entry_liq"] > 0 and liq < pos["entry_liq"] * (1 - a.liq_drain_pct / 100) and not (major and price_held):
        return f"LIKVIDITETSVAGT: pool {liq/pos['entry_liq']*100-100:.0f}% siden køb → nødexit"
    # 2) stop (gap-realistic: fills at the tick price, which may be far below the stop)
    if (px >= pos["sl"]) if short else (px <= pos["sl"]):
        if pos["trailing"]:
            return f"trailing-stop fra top (top +{peak:.1f}%, solgt {gain:+.1f}%)"
        if pos["tp1_done"]:
            return "breakeven-stop efter delvis gevinst"
        return f"stop-loss -{a.sl_pct:g}% (fyldt {gain:+.0f}%)" + (" [short: kursen steg]" if short else "")
    # 3) partial take-profit, then breakeven
    if not pos["tp1_done"] and gain >= a.tp1_pct:
        partial(acct, pos, a.tp1_frac, m, cfg, f"delvis TP +{a.tp1_pct:g}%: sælger {a.tp1_frac*100:.0f}%")
        pos["tp1_done"] = True
        if a.be_after_tp1:
            pos["sl"] = min(pos["sl"], e * 0.988) if short else max(pos["sl"], e * 1.012)
    # 4) trailing
    trail = a.trail_pct
    if getattr(a, "trail_dyn", False):
        # profit-lås: jo højere toppen, jo mindre gives tilbage (højst 35 % af toppen, mindst 2 % luft)
        trail = max(2.0, min(a.trail_pct, peak * 0.35))
    if peak >= a.trail_act_pct:
        if short:
            t = pos["min_price"] * (1 + trail / 100)
            if t < pos["sl"]:
                pos["sl"] = t
                pos["trailing"] = True
        else:
            t = pos["max_price"] * (1 - trail / 100)
            if t > pos["sl"]:
                pos["sl"] = t
                pos["trailing"] = True
    # 5) theta / stale. Majors must clear the round trip (fee + slip) before a scratch counts.
    need = float(a.stale_gain_pct)
    if major:
        need = max(need, cfg.fee_pct * 2 + cfg.base_slippage_pct + 0.6)
    if not pos["tp1_done"] and held >= a.stale_min and peak < need:
        return f"theta-exit: ikke +{need:g}% inden {a.stale_min:g} min (top {peak:+.1f}%)"
    if held >= a.time_stop_min:
        return f"tids-stop {a.time_stop_min} min"
    return None
