"""RUG CHECK agent: filters suspicious tokens. Fail-closed: nothing executes without a pass.

Returns (passed: bool, reasons: list[str] fail reasons, notes: list[str] pass facts)
"""
from . import data as D
from .state import now


def _fl(x, d=0.0):
    try:
        return float(x)
    except (TypeError, ValueError):
        return d


def market_rules(m, cfg):
    """Rules from DexScreener data only."""
    fails, notes = [], []
    liq = m["liq"]
    if liq < cfg.rc_min_liq_usd:
        fails.append(f"liquidity ${liq:,.0f} < ${cfg.rc_min_liq_usd:,.0f}")
    else:
        notes.append(f"liq ${liq/1000:.0f}k")
    age = m["age_min"]
    if age is None:
        fails.append("pair age unknown")
    elif age < cfg.rc_min_age_min:
        fails.append(f"pair too new ({age:.0f}m < {cfg.rc_min_age_min}m)")
    elif age > cfg.rc_max_age_h * 60:
        fails.append(f"pair too old for this strategy ({age/60/24:.0f}d)")
    else:
        notes.append(f"age {age/60:.1f}h")
    if liq > 0:
        vl = m["vol_h24"] / liq
        if not (cfg.rc_min_vol_liq_24h <= vl <= cfg.rc_max_vol_liq_24h):
            fails.append(f"vol24/liq {vl:.1f} outside [{cfg.rc_min_vol_liq_24h}, {cfg.rc_max_vol_liq_24h}]")
        if m["fdv"] > 0 and m["fdv"] / liq > cfg.rc_max_fdv_liq:
            fails.append(f"FDV/liq {m['fdv']/liq:.0f} > {cfg.rc_max_fdv_liq:.0f}")
    fdv = m["fdv"]
    if not (cfg.rc_min_fdv <= fdv <= cfg.rc_max_fdv):
        fails.append(f"FDV ${fdv:,.0f} outside [{cfg.rc_min_fdv:,.0f}, {cfg.rc_max_fdv:,.0f}]")
    else:
        notes.append(f"FDV ${fdv/1000:.0f}k")
    n1 = m["buys_h1"] + m["sells_h1"]
    if n1 < cfg.rc_min_h1_txns:
        fails.append(f"h1 txns {n1} < {cfg.rc_min_h1_txns}")
    if m["sells_h1"] < cfg.rc_min_h1_sells:
        fails.append(f"h1 sells {m['sells_h1']} < {cfg.rc_min_h1_sells} (can anyone sell?)")
    else:
        bs = m["buys_h1"] / max(m["sells_h1"], 1)
        if not (cfg.rc_h1_buy_sell_min <= bs <= cfg.rc_h1_buy_sell_max):
            fails.append(f"h1 buy/sell {bs:.2f} outside [{cfg.rc_h1_buy_sell_min}, {cfg.rc_h1_buy_sell_max}]")
    if m["ch_h24"] > cfg.rc_max_h24_change:
        fails.append(f"h24 change {m['ch_h24']:+.0f}% > {cfg.rc_max_h24_change:.0f}% (parabolic)")
    if m["ch_h1"] < cfg.rc_min_h1_change:
        fails.append(f"h1 change {m['ch_h1']:+.0f}% < {cfg.rc_min_h1_change:.0f}% (dumping)")
    return fails, notes


def onchain_rules(m, cfg):
    """External security data: rugcheck.xyz (Solana) or GoPlus (EVM). Fail-closed on API error."""
    fails, notes = [], []
    try:
        if m["chain"] == "solana":
            r = D.rugcheck_summary(m["token"], cfg.http_timeout)
            danger = [x["name"] for x in r.get("risks", []) if x.get("level") == "danger"]
            if danger:
                fails.append("rugcheck danger: " + "; ".join(danger))
            sc = r.get("score_normalised")
            if sc is not None and sc > cfg.rc_sol_max_score_norm:
                fails.append(f"rugcheck score {sc} > {cfg.rc_sol_max_score_norm}")
            lp = r.get("lpLockedPct")
            min_lp = getattr(cfg, "rc_sol_min_lp_locked", 0) or 0
            if min_lp > 0 and (lp is None or lp < min_lp):
                fails.append(f"LP locked {lp}% < {min_lp:.0f}%")
            elif lp is not None:
                notes.append(f"LP locked {lp:.0f}%")
            notes.append(f"rugcheck {sc}")
        else:
            g = D.goplus(m["chain"], m["token"], cfg.http_timeout)
            if g is None:
                fails.append("no GoPlus data")
                return fails, notes
            if g.get("is_honeypot") == "1":
                fails.append("honeypot")
            if g.get("cannot_buy") == "1" or g.get("cannot_sell_all") == "1":
                fails.append("cannot buy / sell all")
            for k, lbl in (("hidden_owner", "hidden owner"), ("can_take_back_ownership", "owner can reclaim"),
                           ("owner_change_balance", "owner can change balances"),
                           ("transfer_pausable", "transfers pausable"), ("is_blacklisted", "blacklist function")):
                if g.get(k) == "1":
                    fails.append(lbl)
            if getattr(cfg, "rc_evm_require_verified", True) and g.get("is_open_source") == "0":
                fails.append("contract not verified")
            bt, st_ = _fl(g.get("buy_tax")) * 100, _fl(g.get("sell_tax")) * 100
            if bt > cfg.rc_evm_max_tax or st_ > cfg.rc_evm_max_tax:
                fails.append(f"tax buy {bt:.1f}% / sell {st_:.1f}%")
            lock = sum(_fl(h.get("percent")) for h in (g.get("lp_holders") or [])
                       if h.get("is_locked") == 1 or str(h.get("address", "")).lower().endswith("dead")) * 100
            min_lp = getattr(cfg, "rc_evm_min_lp_locked", 50) or 0
            if min_lp > 0 and lock < min_lp:
                fails.append(f"LP locked/burned only {lock:.0f}% (<{min_lp:.0f}%)")
            elif lock > 0:
                notes.append(f"LP locked/burned {lock:.0f}%")
    except Exception as e:  # noqa
        fails.append(f"security check unavailable ({type(e).__name__}) - fail closed")
    return fails, notes


def check(key, m, st, cfg):
    """Full check with cache. Market rules always re-run (fresh data); security call cached."""
    f1, n1 = market_rules(m, cfg)
    if f1:
        return False, f1, n1
    c = st["rugcache"].get(key)
    if c and now() < c["until"]:
        f2, n2 = c["fails"], c["notes"]
    else:
        f2, n2 = onchain_rules(m, cfg)
        ttl = cfg.rc_cache_fail_min if f2 else cfg.rc_cache_pass_min
        if any("unavailable" in x for x in f2):
            ttl = 5
        st["rugcache"][key] = {"until": now() + ttl * 60, "fails": f2, "notes": n2}
    fails = f1 + f2
    return (not fails), fails, n1 + n2
