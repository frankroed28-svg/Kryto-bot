"""HALE-MODELLEN til Polymarkets korte Up/Down-markeder (papirpenge).

Bygget efter opskriften i et opslag, som ejeren delte (7/12). Tallene i opslaget kan ikke efterprøves, så modellen
starter i skyggen og skal selv bevise sig.

1. Ekstremværdi-tankegang: i stedet for at antage en normalfordeling (lærebogen) måles hvert tidligere vindue:
   r = ln(S_t / S_0) over samme horisont som der er tilbage nu, på Coinbase 5-min lys (ca. 4 døgn).
   Kun vinduer med "samme energi" bruges: samme volatilitet (0,67-1,5x nu) og samme tid på døgnet (+-2 t).
2. Halen prissættes med en generaliseret Pareto-fordeling (GPD) over 90 %-tærsklen u:
   P(M > x) = p_u * (1 + xi * (x - u) / beta) ^ (-1/xi).   xi = halens tyngde, beta = spredningen.
   Midten af fordelingen tælles direkte (empirisk).
3. P(Up) = P(bevægelsen resten af vinduet > -bevægelsen indtil nu).

Handelsreglerne ligger i polymarket.py: køb kun hvis fair værdi >= købspris + 2,5 cent efter gebyr, 1/4 Kelly
højst 2 % af kassen, afvis ved spread >= 3 cent eller tynd ordrebog, sælg når bogen har indhentet fair værdi,
eller i det øjeblik modellen skifter side.
"""
import json
import math
import os
import time
from pathlib import Path

from . import pmodel

GRAN = 300
CACHE = Path(os.environ.get("KRYPTO_CACHE", "/tmp/krypto_pm"))
REFRESH_S = 300
TAIL_Q = 0.90
MIN_SAMPLE = 150
_mem = {}


def _load(product):
    """5-min lys [ts, low, high, open, close, vol] for ca. 4 døgn, cachet på disken mellem ticks."""
    t = time.time()
    if product in _mem and t - _mem[product][0] < REFRESH_S:
        return _mem[product][1]
    CACHE.mkdir(parents=True, exist_ok=True)
    f = CACHE / f"{product}.json"
    rows, ts = [], 0
    try:
        d = json.loads(f.read_text())
        rows, ts = d["rows"], d["ts"]
    except Exception:  # noqa
        pass
    if t - ts >= REFRESH_S or len(rows) < 600:
        have = {r[0] for r in rows}
        end = t
        calls = 1 if len(rows) >= 900 else 4
        for _ in range(calls):
            start = end - 300 * GRAN
            r = pmodel._s.get(pmodel.CB.format(product), params={"granularity": GRAN, "start": pmodel._iso(start),
                                                                    "end": pmodel._iso(end)}, timeout=8)
            r.raise_for_status()
            for x in r.json():
                if x[0] not in have:
                    rows.append(x)
                    have.add(x[0])
            end = start
        rows = sorted(rows, key=lambda x: x[0])[-1300:]
        try:
            f.write_text(json.dumps({"ts": t, "rows": rows}))
        except OSError:
            pass
    _mem[product] = (t, rows)
    return rows


def _vol(closes):
    rets = [math.log(b / a) for a, b in zip(closes, closes[1:]) if a > 0 and b > 0]
    if len(rets) < 5:
        return None
    mu = sum(rets) / len(rets)
    return math.sqrt(sum((x - mu) ** 2 for x in rets) / (len(rets) - 1))


def gpd_fit(exc):
    """Momentmetode for generaliseret Pareto: -> (xi, beta)."""
    n = len(exc)
    m = sum(exc) / n
    v = sum((e - m) ** 2 for e in exc) / max(n - 1, 1)
    if v <= 0 or m <= 0:
        return 0.0, max(m, 1e-9)
    xi = 0.5 * (1 - m * m / v)
    xi = max(-0.4, min(0.8, xi))
    beta = max(1e-9, m * (1 - xi))
    return xi, beta


def gpd_sf(x, u, pu, xi, beta):
    """P(R > x) for x > u."""
    z = (x - u) / beta
    if abs(xi) < 1e-6:
        return pu * math.exp(-z)
    base = 1 + xi * z
    if base <= 0:
        return 0.0
    return pu * base ** (-1 / xi)


def tail_prob(sample, thr):
    """P(R > thr) med empirisk midte og GPD-haler i begge ender."""
    s = sorted(sample)
    n = len(s)
    up_u = s[int(TAIL_Q * (n - 1))]
    dn_u = s[int((1 - TAIL_Q) * (n - 1))]
    if dn_u <= thr <= up_u:
        return sum(1 for r in s if r > thr) / n, "midte"
    if thr > up_u:
        exc = [r - up_u for r in s if r > up_u]
        if len(exc) < 10:
            return max(0.5 / n, sum(1 for r in s if r > thr) / n), "hale (få punkter)"
        xi, beta = gpd_fit(exc)
        return gpd_sf(thr, up_u, len(exc) / n, xi, beta), f"øvre hale xi {xi:.2f}"
    exc = [dn_u - r for r in s if r < dn_u]
    if len(exc) < 10:
        return min(1 - 0.5 / n, sum(1 for r in s if r > thr) / n), "hale (få punkter)"
    xi, beta = gpd_fit(exc)
    return 1 - gpd_sf(dn_u - thr, 0.0, len(exc) / n, xi, beta), f"nedre hale xi {xi:.2f}"


def prob_up(asset, start_ts, end_ts, now_ts=None):
    """-> (P(Up), info) eller (None, grund)."""
    now_ts = now_ts or time.time()
    product = pmodel.PRODUCT.get(str(asset).lower())
    if not product or now_ts <= start_ts:
        return None, "intet produkt"
    try:
        hist = _load(product)
        mins = pmodel.candles(product, min(start_ts, now_ts - 3600) - 60, now_ts + 60)
    except Exception as exc:  # noqa
        return None, f"Coinbase: {str(exc)[:60]}"
    if len(hist) < 400 or len(mins) < 20:
        return None, "for få kurser"
    opens = [r for r in mins if r[0] <= start_ts]
    if not opens:
        return None, "ingen startkurs"
    p_open = opens[-1][3] if opens[-1][0] == int(start_ts // 60 * 60) else opens[-1][4]
    p_now = mins[-1][4]
    left_min = max(0.0, (end_ts - now_ts) / 60)
    x = math.log(p_now / p_open)
    if left_min <= 0.5:
        return (1.0 if x > 0 else 0.0), {"x": x, "n": 0, "how": "afgjort"}
    k = max(1, round(left_min / 5))
    scale = math.sqrt(left_min / (5 * k))
    c = [r[4] for r in hist]
    ts = [r[0] for r in hist]
    v_now = _vol(c[-13:]) or 0
    hour_now = time.gmtime(now_ts).tm_hour
    pool_all, pool_vol, pool_both = [], [], []
    for i in range(13, len(c) - k):
        r = math.log(c[i + k] / c[i]) * scale
        pool_all.append(r)
        vi = _vol(c[i - 12:i + 1])
        if not vi or not v_now or not (0.67 <= vi / v_now <= 1.5):
            continue
        pool_vol.append(r)
        dh = abs(time.gmtime(ts[i]).tm_hour - hour_now)
        if min(dh, 24 - dh) <= 2:
            pool_both.append(r)
    sample, how = ((pool_both, "samme volatilitet og tid") if len(pool_both) >= MIN_SAMPLE else
                   (pool_vol, "samme volatilitet") if len(pool_vol) >= MIN_SAMPLE else (pool_all, "alle vinduer"))
    if len(sample) < 60:
        return None, "for få vinduer"
    p, tail = tail_prob(sample, -x)
    p = min(0.99, max(0.01, p))
    return p, {"x": round(x * 100, 3), "left": round(left_min, 1), "n": len(sample), "how": how, "tail": tail}


def kelly(p, ask):
    """Kelly-andel for at købe til ask med vinderchance p (udbetaling $1)."""
    if not (0 < ask < 1):
        return 0.0
    return max(0.0, (p - ask) / (1 - ask))
