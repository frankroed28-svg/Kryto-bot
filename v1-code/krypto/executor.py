"""EXECUTOR agent: SIMULATED fills only. Uses live quote prices, models slippage + fees.
Nothing here talks to any exchange, wallet or signing key."""
import random

from . import logger
from .sizer import slippage_model
from .state import now


def open_position(st, m, size_usd, reason, cfg):
    jitter = random.uniform(0, cfg.slippage_jitter_pct)
    slip = slippage_model(size_usd, m["liq"], cfg, jitter)
    if slip > cfg.max_slippage_pct + 1e-9:
        logger.event("EXECUTOR", f"{m['symbol']}: skip, slippage {slip:.2f}% > cap {cfg.max_slippage_pct}%")
        return None
    fill = m["price"] * (1 + slip / 100.0)
    fee = size_usd * cfg.fee_pct / 100.0
    qty = (size_usd - fee) / fill
    pid = st["next_id"]
    st["next_id"] += 1
    st["cash"] -= size_usd
    st["fees_paid"] += fee
    pos = {
        "id": pid, "key": f"{m['chain']}:{m['token']}", "chain": m["chain"], "token": m["token"],
        "symbol": m["symbol"], "pair": m["pair"], "dex": m["dex"], "url": m["url"],
        "opened": now(), "signal_price": m["price"], "entry_price": fill, "qty": qty,
        "size_usd": size_usd, "entry_fee": fee, "entry_slip_pct": slip, "entry_liq": m["liq"],
        "sl": fill * (1 - cfg.stop_loss_pct / 100.0),
        "initial_sl": fill * (1 - cfg.stop_loss_pct / 100.0),
        "tp": fill * (1 + (getattr(cfg, "take_profit_pct", 0) or cfg.stop_loss_pct * cfg.take_profit_r) / 100.0),
        "risk_usd": size_usd * cfg.stop_loss_pct / 100.0,
        "last_price": m["price"], "max_price": m["price"], "min_price": m["price"], "missing": 0,
        "trailing": False, "entry_reason": reason,
    }
    st["positions"].append(pos)
    logger.trade("open", reason, id=pid, symbol=pos["symbol"], chain=pos["chain"], token=pos["token"],
                 pair=pos["pair"], size_usd=size_usd, entry_price=fill, signal_price=m["price"],
                 slippage_pct=slip, fee_usd=fee, sl=pos["sl"], tp=pos["tp"], liq=m["liq"], url=pos["url"])
    return pos


def check_exit(pos, m, cfg):
    """Returns exit reason or None given current market summary m (or None if quote missing)."""
    if m is None:
        pos["missing"] += 1
        if pos["missing"] >= cfg.missing_exit_ticks:
            return "quote missing %d ticks - assume rug, exit at 0" % pos["missing"]
        return None
    pos["missing"] = 0
    px = m["price"]
    pos["last_price"] = px
    pos["max_price"] = max(pos["max_price"], px)
    pos["min_price"] = min(pos["min_price"], px)
    act = getattr(cfg, "trail_activate_pct", 0) or 0
    trail = getattr(cfg, "trail_pct", 0) or 0
    if act > 0 and trail > 0 and pos["entry_price"] > 0:
        gain = (pos["max_price"] / pos["entry_price"] - 1) * 100
        if gain >= act:
            trailed = pos["max_price"] * (1 - trail / 100.0)
            if trailed > pos["sl"]:
                pos["sl"] = trailed
                pos["trailing"] = True
    if px <= pos["sl"]:
        if pos.get("trailing"):
            return f"trailing stop -{trail:g}% from peak"
        return f"stop-loss -{cfg.stop_loss_pct:.0f}%"
    tp_pct = getattr(cfg, "take_profit_pct", 0) or 0
    if px >= pos["tp"]:
        return f"take-profit +{tp_pct:g}%" if tp_pct else f"take-profit {cfg.take_profit_r:g}R"
    if pos["entry_liq"] > 0 and m["liq"] < pos["entry_liq"] * (1 - cfg.liq_drop_exit_pct / 100.0):
        return f"liquidity drop {m['liq']/pos['entry_liq']*100-100:.0f}% - rug exit"
    if (now() - pos["opened"]) / 60 >= cfg.time_stop_min:
        return f"time-stop {cfg.time_stop_min}m"
    return None


def close_position(st, pos, m, reason, cfg):
    if m is None:
        exit_price, slip, liq = 0.0, 100.0, 0.0
        gross = 0.0
    else:
        liq = m["liq"]
        gross_mid = pos["qty"] * m["price"]
        jitter = random.uniform(0, cfg.slippage_jitter_pct)
        slip = slippage_model(gross_mid, liq, cfg, jitter)
        slip = min(slip, 99.0)
        exit_price = m["price"] * (1 - slip / 100.0)
        gross = pos["qty"] * exit_price
    fee = gross * cfg.fee_pct / 100.0
    proceeds = gross - fee
    pnl = proceeds - pos["size_usd"]
    st["cash"] += proceeds
    st["fees_paid"] += fee
    st["realized_pnl"] += pnl
    st["trades_closed"] += 1
    if pnl > 0:
        st["wins"] += 1
    else:
        st["losses"] += 1
    st["positions"] = [p for p in st["positions"] if p["id"] != pos["id"]]
    st["cooldowns"][pos["key"]] = now() + cfg.reentry_cooldown_h * 3600
    logger.trade("close", reason, id=pos["id"], symbol=pos["symbol"], chain=pos["chain"], token=pos["token"],
                 size_usd=pos["size_usd"], entry_price=pos["entry_price"], exit_price=exit_price,
                 proceeds=proceeds, pnl_usd=pnl, pnl_pct=pnl / pos["size_usd"] * 100,
                 pnl_r=pnl / pos["risk_usd"], slippage_pct=slip, fee_usd=fee,
                 held_min=(now() - pos["opened"]) / 60, max_price=pos["max_price"], min_price=pos["min_price"])
    return pnl
