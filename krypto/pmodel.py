"""Sandsynlighedsmodel til Polymarkets korte Up/Down-markeder (papirpenge).

Spørgsmålet i et "BTC 15m Up/Down"-marked er: ender kursen over vinduets startkurs?
Med t minutter tilbage og en bevægelse x = ln(kurs nu / startkurs) siden vinduet åbnede er
sandsynligheden for Up ca. Phi(x / (sigma * sqrt(t))), hvor sigma er 1-minuts volatiliteten
målt på den seneste time. Kurser hentes fra Coinbase (offentlig, ingen nøgle).

Botten køber kun en side, når modellens vinderchance er mindst EDGE over prisen (ask).
"""
import math
import time

import requests

CB = "https://api.exchange.coinbase.com/products/{}/candles"
PRODUCT = {"btc": "BTC-USD", "eth": "ETH-USD", "sol": "SOL-USD", "xrp": "XRP-USD",
           "bitcoin": "BTC-USD", "ethereum": "ETH-USD", "solana": "SOL-USD"}
EDGE = 0.10
SIGMA_FLOOR = 0.0004
_s = requests.Session()
_s.headers["User-Agent"] = "krypto-paper-bot/1.0 (paper trading, read-only)"
_cache = {}


def phi(z):
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def candles(product, start, end, timeout=8):
    """1-minuts lys [ts, low, high, open, close, vol], stigende tid. Højst 300 pr. kald."""
    r = _s.get(CB.format(product), params={"granularity": 60, "start": _iso(start), "end": _iso(end)}, timeout=timeout)
    r.raise_for_status()
    rows = sorted(r.json(), key=lambda x: x[0])
    return rows


def _iso(ts):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def sigma(closes):
    rets = [math.log(b / a) for a, b in zip(closes, closes[1:]) if a > 0 and b > 0]
    if len(rets) < 10:
        return SIGMA_FLOOR
    mu = sum(rets) / len(rets)
    var = sum((r - mu) ** 2 for r in rets) / (len(rets) - 1)
    return max(SIGMA_FLOOR, math.sqrt(var))


def prob_up(p_open, p_now, sig, mins_left):
    if p_open <= 0 or p_now <= 0:
        return None
    if mins_left <= 0:
        return 1.0 if p_now >= p_open else 0.0
    z = math.log(p_now / p_open) / (sig * math.sqrt(mins_left))
    return phi(z)


def calibrate(p, buckets):
    """Ret modellens sandsynlighed efter backtestens faktiske træfprocent (pr. 10 %-spand).

    Backtesten viste, at modellen er for forsigtig (siger den 60-70 %, rammer den 80-94 %).
    Uden kalibrering ser den 'kant' på den billige side, hvor markedet faktisk har ret.
    """
    if p is None:
        return None
    conf = max(p, 1 - p)
    pts = sorted((float(k) + 0.05, v["hitRate"] / 100) for k, v in (buckets or {}).items() if v.get("n", 0) >= 20)
    if len(pts) < 2:
        return p
    if conf <= pts[0][0]:
        cal = pts[0][1] if conf >= 0.5 else conf
        cal = 0.5 + (conf - 0.5) / max(pts[0][0] - 0.5, 1e-9) * (pts[0][1] - 0.5) if conf < pts[0][0] else cal
    elif conf >= pts[-1][0]:
        cal = pts[-1][1]
    else:
        for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
            if x0 <= conf <= x1:
                cal = y0 + (conf - x0) / (x1 - x0) * (y1 - y0)
                break
    cal = min(0.99, max(0.5, cal))
    return cal if p >= 0.5 else 1 - cal


def live_prob(asset, start_ts, end_ts, now_ts=None):
    """Modellens P(Up) for et vindue lige nu, eller None hvis kurserne ikke kan hentes."""
    now_ts = now_ts or time.time()
    product = PRODUCT.get(str(asset).lower())
    if not product or now_ts <= start_ts:
        return None
    key = (product, int(start_ts), int(now_ts // 30))
    if key in _cache:
        return _cache[key]
    try:
        rows = candles(product, min(start_ts, now_ts - 3600) - 60, now_ts + 60)
    except Exception:  # noqa - en fejl betyder bare: intet køb
        return None
    if len(rows) < 20:
        return None
    opens = [r for r in rows if r[0] <= start_ts]
    if not opens:
        return None
    p_open = opens[-1][3] if opens[-1][0] == int(start_ts // 60 * 60) else opens[-1][4]
    p_now = rows[-1][4]
    sig = sigma([r[4] for r in rows if r[0] >= now_ts - 3600])
    p = prob_up(p_open, p_now, sig, max(0.0, (end_ts - now_ts) / 60))
    _cache[key] = p
    return p
