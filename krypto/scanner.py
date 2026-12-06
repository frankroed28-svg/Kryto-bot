"""SCANNER agent: discovers markets, refreshes quotes, flags candidates. FLAGS ONLY - never trades."""
from . import data as D
from .state import now, fmt_ts


def _f(x, d=0.0):
    try:
        return float(x)
    except (TypeError, ValueError):
        return d


def pick_pair(pairs, token_addr, quote_syms):
    """Best pair (max liquidity) for token where token is the base and quote is a major asset."""
    best = None
    for p in pairs:
        if (p.get("baseToken") or {}).get("address", "").lower() != token_addr.lower():
            continue
        if (p.get("quoteToken") or {}).get("symbol", "").upper() not in quote_syms:
            continue
        liq = _f((p.get("liquidity") or {}).get("usd"))
        if best is None or liq > _f((best.get("liquidity") or {}).get("usd")):
            best = p
    return best


def summarize(p, pairs_all):
    """Flatten a DexScreener pair into the fields the bot uses, incl. cross-pool spread."""
    tx = p.get("txns") or {}
    m5 = tx.get("m5") or {}
    h1 = tx.get("h1") or {}
    h24 = tx.get("h24") or {}
    vol = p.get("volume") or {}
    pc = p.get("priceChange") or {}
    created = p.get("pairCreatedAt")
    m = {
        "chain": p.get("chainId"), "dex": p.get("dexId"), "pair": p.get("pairAddress"), "url": p.get("url"),
        "token": p["baseToken"]["address"], "symbol": p["baseToken"].get("symbol", "?"),
        "quote": p["quoteToken"].get("symbol"),
        "price": _f(p.get("priceUsd")), "liq": _f((p.get("liquidity") or {}).get("usd")),
        "fdv": _f(p.get("fdv")), "mcap": _f(p.get("marketCap")),
        "vol_m5": _f(vol.get("m5")), "vol_h1": _f(vol.get("h1")), "vol_h24": _f(vol.get("h24")),
        "buys_m5": int(_f(m5.get("buys"))), "sells_m5": int(_f(m5.get("sells"))),
        "buys_h1": int(_f(h1.get("buys"))), "sells_h1": int(_f(h1.get("sells"))),
        "buys_h24": int(_f(h24.get("buys"))), "sells_h24": int(_f(h24.get("sells"))),
        "ch_m5": _f(pc.get("m5")), "ch_h1": _f(pc.get("h1")), "ch_h24": _f(pc.get("h24")),
        "age_min": (now() - created / 1000) / 60 if created else None,
        "has_social": bool((p.get("info") or {}).get("socials") or (p.get("info") or {}).get("websites")),
    }
    rest = max(m["vol_h1"] - m["vol_m5"], 0.0)
    avg5 = rest / 11.0
    m["vol_ratio"] = (m["vol_m5"] / avg5) if avg5 >= 50 else None
    # cross-pool spread (same token, other pools with real liquidity)
    pr = [(_f(x.get("priceUsd")), x.get("dexId")) for x in pairs_all
          if (x.get("baseToken") or {}).get("address", "").lower() == m["token"].lower()
          and _f((x.get("liquidity") or {}).get("usd")) >= 10000 and _f(x.get("priceUsd")) > 0]
    m["spread_pct"], m["spread_note"] = 0.0, None
    if len(pr) >= 2:
        lo, hi = min(pr), max(pr)
        m["spread_pct"] = (hi[0] / lo[0] - 1) * 100
        m["spread_note"] = f"{lo[1]} -> {hi[1]}"
    return m


def refresh(st, cfg, extra_tokens=()):
    """Discover new tokens, update watchlist, fetch quotes for watchlist + open positions.
    Returns (markets {key: summary}, stats)."""
    stats = {"discovered": 0, "new": 0, "errors": []}
    wl = st["watchlist"]
    t = now()
    disc = D.dex_discovery(cfg.http_timeout)
    stats["errors"] += disc.pop("_errors", [])
    # Flere memecoins: DexScreener-søgning hver tick.
    # pump.fun-mønter kommer via DexScreener-søgningen (PumpSwap-puljer). pump.funs egen API svarede 404
    # fra GitHub Actions (6/12 00:17) og gjorde hver tick dobbelt så langsom, så den kaldes ikke direkte.
    extra = [D.dex_search(cfg.chains, 20000, min(cfg.http_timeout, 10))]
    for src in extra:
        errs = src.pop("_errors", [])
        stats["errors"] += errs[:1]
        for k, d in src.items():
            if k in disc:
                disc[k]["src"] |= d["src"]
            else:
                disc[k] = d
    combos = D.gecko_combos(cfg.chains)
    # Chefen læser GeckoTerminal i dette tick (hvert 15. min): scanneren holder pause, så de ikke giver 429 sammen.
    from . import forum as _forum
    if _forum.chef_due(st):
        combos = []
    # Nye Solana-pools først hver tick (der kommer flest nye memes), resten på skift.
    first = ("solana", "new_pools")
    rest = [c for c in combos if c != first]
    cur = st.get("gecko_cursor", 0) % max(len(rest), 1)
    n = max(0, min(cfg.gecko_calls_per_tick, len(combos)) - (1 if first in combos else 0))
    sel = ([first] if first in combos else []) + ([rest[(cur + i) % len(rest)] for i in range(n)] if combos else [])
    st["gecko_cursor"] = cur + n
    gd = D.gecko_discovery(sel, cfg.http_timeout)
    stats["errors"] += gd.pop("_errors", [])
    for k, d in gd.items():
        if k in disc:
            disc[k]["src"] |= d["src"]
        else:
            disc[k] = d
    for k, d in disc.items():
        if d["chain"] not in cfg.chains:
            continue
        stats["discovered"] += 1
        e = wl.get(k)
        if e is None:
            wl[k] = {"chain": d["chain"], "address": d["address"], "first_seen": t, "last_seen": t,
                     "src": sorted(d["src"]), "new": True}
            stats["new"] += 1
        else:
            e["last_seen"] = t
            e["src"] = sorted(set(e.get("src", [])) | d["src"])
    # expire
    for k in list(wl):
        if t - wl[k]["last_seen"] > cfg.watchlist_ttl_h * 3600:
            del wl[k]
    # trim to max (keep most recently seen)
    if len(wl) > cfg.watchlist_max:
        for k in sorted(wl, key=lambda k: wl[k]["last_seen"])[: len(wl) - cfg.watchlist_max]:
            del wl[k]
    # quotes
    want = {k: (v["chain"], v["address"]) for k, v in wl.items()}
    for key, chain, addr in extra_tokens:
        want[key] = (chain, addr)
    majors = set()
    for chain, addr in getattr(cfg, "major_tokens", ()) or ():
        key = f"{chain}:{addr}"
        majors.add(key.lower())
        want[key] = (chain, addr)
    by_chain = {}
    for k, (c, a) in want.items():
        by_chain.setdefault(c, []).append(a)
    qs = {s.upper() for s in cfg.quote_symbols}
    markets = {}
    for chain, addrs in by_chain.items():
        try:
            pairs = D.dex_tokens(chain, addrs, cfg.http_timeout)
        except Exception as e:  # noqa
            stats["errors"].append(f"dex_tokens {chain}: {e}")
            continue
        for a in addrs:
            p = pick_pair(pairs, a, qs)
            if p is None:
                continue
            m = summarize(p, pairs)
            key = f"{chain}:{a}"
            m["src"] = wl.get(key, {}).get("src", [])
            m["is_new"] = wl.get(key, {}).get("new", False)
            m["major"] = key.lower() in majors
            markets[key] = m
    # house-keeping on the watchlist
    for k, m in markets.items():
        if k in wl:
            wl[k]["symbol"] = m["symbol"]
            wl[k]["new"] = False
            if m["liq"] < cfg.watchlist_min_liq and k not in st.get("_pos_keys", set()):
                del wl[k]
    stats["markets"] = len(markets)
    return markets, stats


def scan(markets, cfg):
    """Flag candidates. Returns (candidates sorted best-first, spread_flags)."""
    cands, spreads = [], []
    for k, m in markets.items():
        flags = []
        if m["spread_pct"] >= cfg.spread_flag_pct:
            spreads.append((k, m))
        if m["is_new"] and m["age_min"] is not None and m["age_min"] < 24 * 60:
            flags.append("new pair")
        if "boost" in m["src"] or "topboost" in m["src"]:
            flags.append("boosted")
        if "trending" in m["src"]:
            flags.append("trending")
        r = m["vol_ratio"]
        spike = r is not None and r >= cfg.vol_spike_min_ratio and m["vol_m5"] >= cfg.vol_spike_min_m5_usd
        if spike:
            flags.append(f"volume {r:.1f}x")
        n5 = m["buys_m5"] + m["sells_m5"]
        bs5 = m["buys_m5"] / max(m["sells_m5"], 1)
        momentum = (cfg.entry_m5_change_min <= m["ch_m5"] <= cfg.entry_m5_change_max
                    and n5 >= cfg.entry_min_m5_txns and bs5 >= cfg.entry_min_m5_buy_sell)
        if momentum:
            flags.append(f"m5 {m['ch_m5']:+.1f}% buys/sells {bs5:.1f}")
        # conservative: spike AND momentum. aggressive: either is enough.
        both = getattr(cfg, "signal_require_both", True)
        if (spike and momentum) or (not both and (spike or momentum)):
            m["signal"] = True
            m["flags"] = flags
            cands.append((k, m))
    def _rank(km):
        m = km[1]
        age = m["age_min"]
        in_win = 1 if age is not None and cfg.rc_min_age_min <= age <= cfg.rc_max_age_h * 60 else 0
        return (in_win, m["vol_ratio"] or 0, m["vol_m5"])
    cands.sort(key=_rank, reverse=True)
    return cands, spreads
