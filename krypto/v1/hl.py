"""Hyperliquid offentlige data (ingen nøgle): lys, funding, priser."""
import time

import requests

INFO = "https://api.hyperliquid.xyz/info"
_s = requests.Session()
_s.headers.update({"User-Agent": "krypto-papirbot/1.0", "Content-Type": "application/json"})
IV_MS = {"15m": 900_000, "1h": 3_600_000, "4h": 14_400_000, "1d": 86_400_000}


def post(body, timeout=10, tries=4):
    """POST til Hyperliquid; ved 429 (for mange kald) ventes 2, 4, 8 sekunder og prøves igen."""
    for i in range(tries):
        r = _s.post(INFO, json=body, timeout=timeout)
        if r.status_code == 429 and i < tries - 1:
            time.sleep(2 ** (i + 1))
            continue
        r.raise_for_status()
        return r.json()


def candles(coin, interval="4h", n=300, end_ms=None, start_ms=None):
    """-> [[t_sek, low, high, open, close, vol], ...] stigende, inkl. det løbende lys sidst."""
    end_ms = end_ms or int(time.time() * 1000)
    start_ms = start_ms or end_ms - n * IV_MS[interval]
    d = post({"type": "candleSnapshot", "req": {"coin": coin, "interval": interval,
                                                "startTime": int(start_ms), "endTime": int(end_ms)}})
    out = [[x["t"] // 1000, float(x["l"]), float(x["h"]), float(x["o"]), float(x["c"]), float(x["v"])] for x in d]
    out.sort(key=lambda r: r[0])
    return out


def contexts():
    """-> {coin: {"funding": timerente, "mark": pris, "vol": døgnvolumen $, "oi": open interest $}}."""
    meta, ctxs = post({"type": "metaAndAssetCtxs"})
    out = {}
    for u, c in zip(meta.get("universe") or [], ctxs):
        if u.get("isDelisted"):
            continue
        try:
            mark = float(c.get("markPx") or 0)
            out[u["name"]] = {"funding": float(c.get("funding") or 0), "mark": mark,
                              "vol": float(c.get("dayNtlVlm") or 0), "oi": float(c.get("openInterest") or 0) * mark}
        except (TypeError, ValueError):
            continue
    return out


def funding_history(coin, start_ms, end_ms=None):
    """-> [(t_sek, timerente)] stigende; pagineret (500 pr. kald)."""
    end_ms = end_ms or int(time.time() * 1000)
    out, cur = [], int(start_ms)
    while cur < end_ms:
        d = post({"type": "fundingHistory", "coin": coin, "startTime": cur, "endTime": int(end_ms)})
        if not d:
            break
        out += [(x["time"] // 1000, float(x["fundingRate"])) for x in d]
        nxt = d[-1]["time"] + 1
        time.sleep(0.4)
        if nxt <= cur or len(d) < 500:
            break
        cur = nxt
    return out
