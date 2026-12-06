"""RUG CHECK v2 agent: market rules + on-chain holder/insider/LP facts. Fail-closed.

facts(m)  -> cached dict of on-chain security facts (RugCheck full report on Solana, GoPlus on EVM)
evaluate(m, facts, arm, liqhist) -> (fails, notes)
"""
from . import data as D
from .state import now

POOLISH = {"AMM", "LOCKER", "BURN", "DEX", "PROGRAM", "BRIDGE", "CEX", "PLATFORM"}
DEAD = {"0x000000000000000000000000000000000000dead", "0x0000000000000000000000000000000000000000"}


def _f(x, d=None):
    try:
        return float(x)
    except (TypeError, ValueError):
        return d


def _sol_facts(r):
    known = r.get("knownAccounts") or {}
    pool_owners = set()
    for a, k in known.items():
        if (k.get("type") or "").upper() in POOLISH:
            pool_owners.add(a)
    for mk in r.get("markets") or []:
        for side in ("liquidityAAccount", "liquidityBAccount"):
            acc = mk.get(side) or {}
            if acc.get("owner"):
                pool_owners.add(acc["owner"])
            if mk.get(side.replace("Account", "")):
                pool_owners.add(mk.get(side.replace("Account", "")))
        if mk.get("pubkey"):
            pool_owners.add(mk["pubkey"])
    holders = r.get("topHolders") or []
    real = [h for h in holders if h.get("owner") not in pool_owners and h.get("address") not in pool_owners]
    top10 = sum(_f(h.get("pct"), 0) for h in real[:10])
    insiders_top = sum(1 for h in real[:20] if h.get("insider"))
    supply = _f((r.get("token") or {}).get("supply"), 0) or 0
    cb = _f(r.get("creatorBalance"), 0) or 0
    creator_pct = (cb / supply * 100) if supply > 0 else 0.0
    lp = [(_f((mk.get("lp") or {}).get("lpLockedPct")), _f((mk.get("lp") or {}).get("lpLockedUSD"), 0))
          for mk in r.get("markets") or []]
    lp_locked = max((x[0] for x in lp if x[0] is not None), default=None)
    danger = [x.get("name") for x in r.get("risks") or [] if x.get("level") == "danger"]
    tf = r.get("transferFee") or {}
    return {
        "src": "rugcheck", "top10": round(top10, 2), "top1": round(_f(real[0].get("pct"), 0), 2) if real else 0.0,
        "insiders": int(r.get("graphInsidersDetected") or 0) + insiders_top,
        "creator_pct": round(creator_pct, 2), "holders": int(r.get("totalHolders") or 0),
        "lp_locked": lp_locked, "mint_auth": bool(r.get("mintAuthority")), "freeze_auth": bool(r.get("freezeAuthority")),
        "rugged": bool(r.get("rugged")), "danger": danger, "score": r.get("score_normalised"),
        "tax": _f(tf.get("pct"), 0) or 0.0, "lp_providers": int(r.get("totalLPProviders") or 0),
        "launchpad": (r.get("launchpad") or {}).get("name"),
    }


def _evm_facts(g):
    holders = g.get("holders") or []
    real = [h for h in holders if str(h.get("is_contract")) != "1" and str(h.get("is_locked")) != "1"
            and (h.get("address") or "").lower() not in DEAD]
    top10 = sum((_f(h.get("percent"), 0) or 0) * 100 for h in real[:10])
    lph = g.get("lp_holders") or []
    lp_locked = sum((_f(h.get("percent"), 0) or 0) * 100 for h in lph
                    if str(h.get("is_locked")) == "1" or (h.get("address") or "").lower() in DEAD)
    danger = []
    for k, label in (("is_honeypot", "honeypot"), ("cannot_sell_all", "kan ikke sælge alt"),
                     ("hidden_owner", "skjult owner"), ("can_take_back_ownership", "kan tage ownership tilbage"),
                     ("owner_change_balance", "owner kan ændre saldi"), ("selfdestruct", "selfdestruct"),
                     ("transfer_pausable", "transfer kan pauses"), ("is_blacklisted", "blacklist"),
                     ("honeypot_with_same_creator", "creator har lavet honeypot før")):
        if str(g.get(k)) == "1":
            danger.append(label)
    if str(g.get("is_open_source")) != "1":
        danger.append("kontrakt ikke verificeret")
    return {
        "src": "goplus", "top10": round(top10, 2), "top1": round((_f(real[0].get("percent"), 0) or 0) * 100, 2) if real else 0.0,
        "insiders": 0, "creator_pct": round((_f(g.get("creator_percent"), 0) or 0) * 100, 2),
        "holders": int(_f(g.get("holder_count"), 0) or 0), "lp_locked": round(lp_locked, 1),
        "mint_auth": str(g.get("is_mintable")) == "1", "freeze_auth": False, "rugged": False,
        "danger": danger, "score": None,
        "tax": max(_f(g.get("buy_tax"), 0) or 0, _f(g.get("sell_tax"), 0) or 0) * 100, "lp_providers": len(lph),
        "launchpad": None,
    }


def facts(m, st, cfg):
    """Cached on-chain facts. Returns (facts|None, error|None, fetched_now: bool)."""
    key = f"{m['chain']}:{m['token']}"
    c = st.setdefault("seccache", {}).get(key)
    if c and now() - c["ts"] < cfg.sec_cache_min * 60:
        return c.get("facts"), c.get("err"), False
    try:
        if m["chain"] == "solana":
            f = _sol_facts(D.rugcheck_report(m["token"], cfg.http_timeout))
        else:
            g = D.goplus(m["chain"], m["token"], cfg.http_timeout)
            if not g:
                raise RuntimeError("GoPlus har ingen data")
            f = _evm_facts(g)
        st["seccache"][key] = {"ts": now(), "facts": f}
        return f, None, True
    except Exception as e:  # noqa
        err = f"sikkerhedsdata fejlede ({str(e)[:60]})"
        st["seccache"][key] = {"ts": now() - cfg.sec_cache_min * 60 + 300, "err": err}  # retry in 5 min
        return None, err, True


def market_rules(m, a, liqhist):
    fails = []
    liq = m["liq"]
    hard_floor = 0 if getattr(a, "skip_liq_floor", False) else 8000
    if liq < hard_floor:
        fails.append(f"likviditet ${liq/1000:.0f}k under hårdt gulv")
    elif liq < a.min_liq:
        fails.append(f"likviditet ${liq/1000:.0f}k < ${a.min_liq/1000:.0f}k")
    elif liq > a.max_liq:
        fails.append(f"likviditet ${liq/1000:.0f}k > ${a.max_liq/1000:.0f}k")
    age = m["age_min"]
    if age is None:
        if a.min_age_min > 0:
            fails.append("alder ukendt")
    elif age < a.min_age_min:
        fails.append(f"for ny ({age:.0f}m)")
    elif age > a.max_age_h * 60:
        fails.append(f"for gammel ({age/60:.0f}t)")
    if liq > 0:
        vl = m["vol_h24"] / liq
        if not (a.vol24_liq_min <= vl <= a.vol24_liq_max):
            fails.append(f"vol24/liq {vl:.1f}")
        if not getattr(a, "skip_fdv", False) and m["fdv"] > 0 and m["fdv"] / liq > a.max_fdv_liq:
            fails.append(f"FDV/liq {m['fdv']/liq:.0f}")
    if not getattr(a, "skip_fdv", False) and not (a.min_fdv <= m["fdv"] <= a.max_fdv):
        fails.append(f"FDV ${m['fdv']/1000:.0f}k")
    n1 = m["buys_h1"] + m["sells_h1"]
    if n1 < a.h1_txns_min:
        fails.append(f"h1 handler {n1}")
    if m["sells_h1"] < a.h1_sells_min:
        fails.append(f"h1 salg {m['sells_h1']}")
    else:
        bs = m["buys_h1"] / max(m["sells_h1"], 1)
        if not (a.h1_bs_min <= bs <= a.h1_bs_max):
            fails.append(f"h1 køb/salg {bs:.1f}")
    if m["ch_h24"] > a.h24_max:
        fails.append(f"h24 {m['ch_h24']:+.0f}% (parabolsk)")
    if m["ch_h1"] < a.h1_min:
        fails.append(f"h1 {m['ch_h1']:+.0f}% (dumper)")
    # liquidity leads price in real rugs: refuse a draining pool
    if liqhist:
        mx = max(x[1] for x in liqhist[-10:])
        if mx > 0 and liq / mx < a.liq_trend_min:
            fails.append(f"likviditet drænes ({liq/mx*100-100:.0f}% fra top)")
    return fails


def security_rules(f, a, chain):
    fails, notes = [], []
    if f is None:
        return ["ingen sikkerhedsdata (fail-closed)"], notes
    if getattr(a, "rug_mode", "full") == "major":
        # Large-cap pairs are not meme launches. Still refuse honeypots and rugged flags.
        if f["rugged"]:
            fails.append("markeret RUGGED")
        if f["danger"]:
            fails.append("fare: " + "; ".join(f["danger"][:3]))
        notes.append(f"major {chain}")
        return fails, notes
    if f["rugged"]:
        fails.append("markeret RUGGED")
    if f["danger"]:
        fails.append("fare: " + "; ".join(f["danger"][:3]))
    if f["top10"] > a.top10_max:
        fails.append(f"top10 ejer {f['top10']:.0f}% > {a.top10_max:.0f}%")
    if f["insiders"] > a.insiders_max:
        # 6/12: mange holdere og spredt ejerskab = insiderne (typisk launch-snipere) kan ikke tømme mønten alene.
        if f["holders"] >= 1000 and f["top10"] <= 30:
            notes.append(f"insidere {f['insiders']} ok (spredt: {f['holders']} holdere)")
        else:
            fails.append(f"insider-netværk {f['insiders']}")
    if f["creator_pct"] > a.creator_pct_max:
        fails.append(f"dev/creator ejer {f['creator_pct']:.1f}%")
    if f["holders"] and f["holders"] < a.holders_min:
        fails.append(f"kun {f['holders']} holdere")
    if a.require_no_authority and (f["mint_auth"] or f["freeze_auth"]):
        fails.append("mint/freeze-authority aktiv")
    if f["tax"] > a.evm_tax_max:
        fails.append(f"skat {f['tax']:.0f}%")
    if f["score"] is not None and f["score"] > a.sol_score_max:
        fails.append(f"rugcheck score {f['score']}")
    lp = f["lp_locked"]
    if a.lp_locked_min > 0 and (lp is None or lp < a.lp_locked_min):
        fails.append(f"LP låst {lp if lp is not None else '?'}%")
    notes.append(f"top10 {f['top10']:.0f}%")
    notes.append(f"{f['holders']} holdere")
    if lp is not None:
        notes.append(f"LP låst {lp:.0f}%")
    return fails, notes
