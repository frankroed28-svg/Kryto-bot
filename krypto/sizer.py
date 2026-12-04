"""SIZER agent: position size from paper equity, with configured caps."""


def slippage_model(size_usd, liq_usd, cfg, jitter=0.0):
    """Constant-product price impact: trade / (liquidity/2 quote-side reserve) + base + jitter (in %)."""
    if liq_usd <= 0:
        return 100.0
    impact = size_usd / (liq_usd / 2.0) * 100.0
    return cfg.base_slippage_pct + impact + jitter


def size(equity, cash, positions, m, cfg):
    """Returns (size_usd, explanation). size 0 => rejected, explanation says why."""
    open_exposure = sum(p["size_usd"] for p in positions)
    sl = cfg.stop_loss_pct / 100.0
    risk_usd = equity * cfg.risk_per_trade_pct / 100.0
    s_risk = risk_usd / sl if sl else 0.0
    target_pct = getattr(cfg, "target_position_pct", 0) or 0
    caps = {
        "max_pos": equity * cfg.max_position_pct / 100.0,
        "exposure_room": equity * cfg.max_total_exposure_pct / 100.0 - open_exposure,
        "pool_liq": m["liq"] * cfg.max_pos_liq_pct / 100.0,
        "cash": cash,
    }
    if target_pct > 0:
        caps["target"] = equity * target_pct / 100.0
    else:
        caps["risk"] = s_risk
    binding = min(caps, key=caps.get)
    s = caps[binding]
    if len(positions) >= cfg.max_open_positions:
        return 0.0, f"max open positions ({cfg.max_open_positions})"
    if s < cfg.min_position_usd:
        return 0.0, f"size ${s:.2f} < min ${cfg.min_position_usd:.0f} (binding cap: {binding})"
    est = slippage_model(s, m["liq"], cfg)
    if est > cfg.max_slippage_pct:
        room = (cfg.max_slippage_pct - cfg.base_slippage_pct - cfg.slippage_jitter_pct) / 100.0 * (m["liq"] / 2.0)
        if room < cfg.min_position_usd:
            return 0.0, f"modelled slippage {est:.2f}% > cap {cfg.max_slippage_pct}%"
        s, binding = room, "slippage_cap"
    pct = s / equity * 100
    return round(s, 2), (
        f"{pct:.1f}% eq (cap: {binding}, "
        + (f"target {target_pct:g}% eq, " if target_pct else f"risk {cfg.risk_per_trade_pct}%/trade, ")
        + f"SL {cfg.stop_loss_pct:.0f}%)"
    )
