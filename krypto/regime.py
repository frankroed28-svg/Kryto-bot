"""REGIME agent (markedshumør): SOL/ETH/BNB trend (CoinGecko) + breadth/activity of watched memecoins.
Score 0-100. Arms only enter when score >= their regime_min; LIVE size is scaled by the score."""
import statistics

from . import data as D
from .state import now

LABELS = [(30, "kold"), (45, "kølig"), (60, "neutral"), (75, "varm"), (101, "hed")]


def label(score):
    for lim, name in LABELS:
        if score < lim:
            return name
    return "hed"


def update(st, markets, cfg):
    r = st.setdefault("regime", {})
    if now() - r.get("cg_ts", 0) > cfg.regime_cache_min * 60:
        try:
            p = D.coingecko_prices(timeout=cfg.http_timeout)
            r["sol"] = round(p["solana"]["usd_24h_change"], 2)
            r["eth"] = round(p["ethereum"]["usd_24h_change"], 2)
            r["bnb"] = round(p["binancecoin"]["usd_24h_change"], 2)
            r["sol_usd"] = p["solana"]["usd"]
            r["cg_ts"] = now()
        except Exception as e:  # noqa
            r["cg_err"] = str(e)[:80]
    ms = [m for m in markets.values() if m["liq"] >= 10000]
    if ms:
        r["breadth"] = round(sum(1 for m in ms if m["ch_h1"] > 0) / len(ms), 3)
        r["median_m5"] = round(statistics.median(m["ch_m5"] for m in ms), 2)
        r["median_h1"] = round(statistics.median(m["ch_h1"] for m in ms), 2)
        r["active"] = sum(1 for m in ms if m["vol_m5"] >= 1000)
        r["n"] = len(ms)
    majors = [x for x in (r.get("sol"), r.get("eth")) if x is not None]
    maj = sum(majors) / len(majors) if majors else 0.0
    score = 50 + 2.0 * max(-10, min(10, maj)) + 60 * (r.get("breadth", 0.5) - 0.5) \
        + 1.5 * max(-8, min(8, r.get("median_h1", 0) / 2)) + (5 if r.get("active", 0) >= 25 else 0)
    r["score"] = round(max(0, min(100, score)), 1)
    r["label"] = label(r["score"])
    r["mult"] = round(0.5 + r["score"] / 100 * 0.8, 2)   # 0.5x (kold) .. 1.3x (hed)
    hist = st.setdefault("regime_hist", [])
    hist.append([round(now()), r["score"]])
    del hist[:-300]
    return r


def text(r):
    return (f"{r.get('label','?')} {r.get('score',0):.0f}/100 · SOL {r.get('sol',0):+.1f}% ETH {r.get('eth',0):+.1f}% (24t) · "
            f"bredde {r.get('breadth',0)*100:.0f}% grønne (1t) · {r.get('active',0)} aktive")
