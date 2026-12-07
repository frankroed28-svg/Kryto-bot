#!/usr/bin/env python3
"""Backtest af den samlede bots strategier på historiske kurser (papir, kun læsning).

Krypto: GeckoTerminal OHLCV (gratis, 5-minutters lys, ca. 3,5 døgn pr. pool) for de mest
handlede puljer på Solana og Base. Samme signalregler, stop (-1R), halvt salg ved +2R,
trailing efter +1R, tidsstop og omkostninger (gebyr + slippage) som i live-botten.

Polymarket: Coinbase 1-minuts lys. For hvert 15-minutters vindue beregner modellen P(Up)
5 minutter før slut og sammenlignes med udfaldet (kalibrering og Brier-score).

Begrænsninger (skrives også i resultatet):
- Kun puljer, der findes i dag (overlevelses-skævhed), og likviditeten er dagens tal.
- Køb/salg-flow pr. time kendes ikke historisk, så det filter er sprunget over.
- Rug-tjekket kan ikke backtestes.

Resultat: backtest/results.json
"""
import json
import math
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from krypto import samlet, pmodel, majors as MJ  # noqa: E402

GT = "https://api.geckoterminal.com/api/v2"
NETS = ["solana", "base"]
OUT = ROOT / "backtest" / "results.json"
FEE = 0.5
BASE_SLIP = 0.3
SIZE = 100.0
QUOTES = {"SOL", "WSOL", "USDC", "USDT", "WETH", "ETH", "CBBTC", "WBTC", "USD1", "DAI", "USDS", "EURC"}
S = requests.Session()
S.headers["User-Agent"] = "krypto-paper-bot/1.0 (paper backtest, read-only)"


def get(url, params=None, tries=4):
    for i in range(tries):
        r = S.get(url, params=params, timeout=20)
        if r.status_code == 429:
            time.sleep(15 * (i + 1))
            continue
        r.raise_for_status()
        time.sleep(2.2)
        return r.json()
    raise RuntimeError(f"429 bliver ved: {url}")


def pools(net):
    seen, out = set(), []
    for path, pages in (("pools", 4), ("trending_pools", 2)):
        for page in range(1, pages + 1):
            try:
                data = get(f"{GT}/networks/{net}/{path}", {"page": page})["data"]
            except Exception as exc:  # noqa
                print(f"  {net}/{path} side {page}: {exc}")
                continue
            for p in data:
                a = p["attributes"]
                addr = a["address"]
                if addr in seen:
                    continue
                seen.add(addr)
                name = a.get("name") or ""
                base = name.split("/")[0].strip().upper()
                if base in QUOTES:
                    continue
                liq = float(a.get("reserve_in_usd") or 0)
                if liq < samlet.MIN_LIQ:
                    continue
                created = a.get("pool_created_at")
                ts = time.mktime(time.strptime(created[:19], "%Y-%m-%dT%H:%M:%S")) if created else None
                out.append({"net": net, "addr": addr, "name": name, "liq": liq, "created": ts})
    return out


def ohlcv(net, addr):
    j = get(f"{GT}/networks/{net}/pools/{addr}/ohlcv/minute", {"aggregate": 5, "limit": 1000, "currency": "usd"})
    rows = j["data"]["attributes"]["ohlcv_list"]
    return sorted(rows, key=lambda r: r[0])     # [ts, o, h, l, c, v]


def slip(size, liq):
    return BASE_SLIP + size / (liq / 2.0) * 100.0


def simulate(sid, pool, rows):
    st = samlet.STRATS[sid]
    sl = float(st["sl_pct"])
    tp = 2 * sl
    trail = float(st["trail_pct"])
    liq = pool["liq"]
    if not (st["min_liq"] <= liq <= st["max_liq"]):
        return []
    s_in = slip(SIZE, liq)
    out = []
    i = 288
    n = len(rows)
    cool = int(st["cooldown_min"] / 5)
    while i < n - 2:
        ts, o, h, l, c, v = rows[i]
        if pool["created"]:
            age_min = (ts - pool["created"]) / 60
            if age_min < st["min_age_min"] or age_min > st["max_age_h"] * 60:
                i += 1
                continue
        prev = rows[i - 1][4]
        vols = [r[5] for r in rows[i - 12:i]]
        mv = sum(vols) / len(vols) if vols else 0
        f = {"ch_m5": (c / prev - 1) * 100 if prev else 0,
             "ch_h1": (c / rows[i - 12][4] - 1) * 100 if rows[i - 12][4] else 0,
             "ch_h24": (c / rows[i - 288][4] - 1) * 100 if rows[i - 288][4] else 0,
             "vol_ratio": (v / mv) if mv > 0 else None, "vol_m5": v}
        ok, _ = samlet.signal(f, st["kind"])
        if not ok:
            i += 1
            continue
        # køb på næste lys' åbning
        entry = rows[i + 1][1] * (1 + s_in / 100)
        stop = entry * (1 - sl / 100)
        peak = entry
        half_done = False
        trailing = False
        got = 0.0           # andel af positionen solgt (0..1) og vægtet afkast
        ret = 0.0
        j = i + 1
        exit_j = None
        limit = j + int(st["time_stop_min"] / 5)
        stale = j + int(st["stale_min"] / 5)
        while j < n:
            _, oj, hj, lj, cj, _ = rows[j]
            # stop først (konservativt); et gap under stoppet fyldes på åbningen
            if lj <= stop:
                px = min(stop, oj) if oj < stop else stop
                ret += (1 - got) * (px * (1 - s_in / 100) / entry - 1)
                got = 1.0
                exit_j = j
                break
            if not half_done and hj >= entry * (1 + tp / 100):
                ret += 0.5 * ((entry * (1 + tp / 100)) * (1 - s_in / 100) / entry - 1)
                got = 0.5
                half_done = True
                stop = max(stop, entry * 1.012)
            peak = max(peak, hj)
            if peak >= entry * (1 + sl / 100):
                trailing = True
            if trailing:
                stop = max(stop, peak * (1 - trail / 100))
            gain = (cj / entry - 1) * 100
            if j >= limit or (j >= stale and gain < st["stale_gain_pct"]):
                ret += (1 - got) * (cj * (1 - s_in / 100) / entry - 1)
                got = 1.0
                exit_j = j
                break
            j += 1
        if exit_j is None:
            break       # åben ved datasættets slut: tælles ikke
        pct = ret * 100 - 2 * FEE
        out.append({"r": round(pct / sl, 3), "pct": round(pct, 2), "held": (exit_j - i) * 5, "pool": pool["name"]})
        i = exit_j + max(1, cool)
    return out


def summarize(trades):
    rs = [t["r"] for t in trades]
    if not rs:
        return {"n": 0, "pf": 0.0}
    wins = [r for r in rs if r > 0]
    losses = [r for r in rs if r <= 0]
    gl = -sum(losses)
    return {"n": len(rs), "winRate": round(len(wins) / len(rs) * 100, 1),
            "avgWinR": round(sum(wins) / len(wins), 2) if wins else 0.0,
            "avgLossR": round(sum(losses) / len(losses), 2) if losses else 0.0,
            "pf": round(sum(wins) / gl, 2) if gl > 0 else (9.99 if wins else 0.0),
            "sumR": round(sum(rs), 2), "avgR": round(sum(rs) / len(rs), 3),
            "avgPct": round(sum(t["pct"] for t in trades) / len(trades), 2),
            "pools": len({t["pool"] for t in trades})}


def cb_rows(product, gran, calls):
    end = int(time.time() // gran * gran)
    rows = {}
    for k in range(calls):
        e = end - k * 300 * gran
        try:
            r = S.get(MJ.CB.format(product), params={"granularity": gran,
                      "start": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(e - 300 * gran)),
                      "end": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(e))}, timeout=20)
            r.raise_for_status()
            for x in r.json():
                rows[x[0]] = x
        except Exception as exc:  # noqa
            print(f"  coinbase {product}: {exc}")
        time.sleep(0.4)
    return [rows[t] for t in sorted(rows)]        # [ts, low, high, open, close, vol]


def _t(pct, risk, sym):
    return {"r": round(pct / risk, 3), "pct": round(pct, 3), "pool": sym}


def bt_grid(sym, rows):
    out, lots, plan, last_plan, pause = [], {}, None, -10**9, -1
    for i in range(150, len(rows)):
        lo, hi, cl = rows[i][1], rows[i][2], rows[i][4]
        if plan and cl < plan["lo"] * 0.97:
            for lv in list(lots):
                out.append(_t((cl / lv - 1) * 100 - MJ.COST_RT, 8.0, sym))
            lots, plan, pause = {}, None, i + 24
            continue
        if not lots and i >= pause and i - last_plan >= 96:
            plan, last_plan = MJ.grid_plan(rows[:i + 1]), i
        if not plan:
            continue
        for lv in list(lots):
            tgt = lv + plan["step"]
            if hi >= tgt:
                out.append(_t((tgt / lv - 1) * 100 - MJ.COST_RT, 8.0, sym))
                del lots[lv]
        for lv in plan["levels"][:-1]:
            if lo <= lv and lv not in lots and rows[i][3] > lv:
                lots[lv] = i
    return out


def bt_dca(sym, rows):
    out, pos = [], None
    for i in range(150, len(rows)):
        cl = rows[i][4]
        if pos is None:
            if MJ.dca_start(rows[:i + 1]):
                pos = {"first": cl, "cost": 1.0, "qty": 1.0 / cl, "adds": 0}
            continue
        avg = pos["cost"] / pos["qty"]
        if cl >= avg * (1 + (MJ.DCA_TP + MJ.COST_RT) / 100) or cl <= pos["first"] * (1 - MJ.DCA_STOP / 100):
            out.append(_t((pos["qty"] * cl / pos["cost"] - 1) * 100 - MJ.COST_RT, MJ.DCA_STOP, sym))
            pos = None
            continue
        if pos["adds"] < len(MJ.DCA_STEPS):
            drop, mult = MJ.DCA_STEPS[pos["adds"]]
            if cl <= pos["first"] * (1 - drop / 100):
                pos["cost"] += mult
                pos["qty"] += mult / cl
                pos["adds"] += 1
    return out


def bt_ema(sym, rows):
    out, pos = [], None
    closes = [r[4] for r in rows]
    for i in range(150, len(rows)):
        if pos is None:
            sig, _ = MJ.ema_signal(closes[:i + 1])
            if sig == "køb":
                stop = max(1.0, 2 * MJ.atr_pct(rows[:i + 1]))
                pos = {"entry": closes[i], "stop": stop}
            continue
        if rows[i][1] <= pos["entry"] * (1 - pos["stop"] / 100):
            px = min(rows[i][3], pos["entry"] * (1 - pos["stop"] / 100))
        elif MJ.ema_exit(closes[:i + 1]):
            px = closes[i]
        else:
            continue
        out.append(_t((px / pos["entry"] - 1) * 100 - MJ.COST_RT, pos["stop"], sym))
        pos = None
    return out


def bt_short(sym, rows):
    out, pos = [], None
    for i in range(150, len(rows)):
        if pos is None:
            if MJ.short_signal(rows[:i + 1]):
                stop = max(1.5, 2 * MJ.atr_pct(rows[:i + 1]))
                pos = {"entry": rows[i][4], "stop": stop, "low": rows[i][4], "i": i}
            continue
        hi, lo, cl = rows[i][2], rows[i][1], rows[i][4]
        stop_px = pos["entry"] * (1 + pos["stop"] / 100)
        if hi >= stop_px:
            px = max(rows[i][3], stop_px)
        else:
            pos["low"] = min(pos["low"], lo)
            why = MJ.short_exit(rows[:i + 1], pos["entry"], pos["stop"], pos["low"])
            if not why and i - pos["i"] >= 96:
                why = "24 t"
            if not why:
                continue
            px = cl
        hours = (i - pos["i"]) * 0.25
        pct = (1 - px / pos["entry"]) * 100 - MJ.COST_RT - MJ.SHORT_BORROW_H * hours
        out.append(_t(pct, pos["stop"], sym))
        pos = None
    return out


def bt_sentiment():
    try:
        d = S.get(MJ.FNG, params={"limit": 0}, timeout=20).json()["data"]
        fng = {int(x["timestamp"]) // 86400: int(x["value"]) for x in d}
    except Exception as exc:  # noqa
        print("  fear&greed:", exc)
        return []
    rows = cb_rows("BTC-USD", 86400, 2)
    out, pos = [], None
    for i in range(25, len(rows)):
        day = rows[i][0] // 86400
        now_, prev = fng.get(day), fng.get(day - 1)
        cl = rows[i][4]
        if pos is None:
            if MJ.sentiment_signal(now_, prev, [r[4] for r in rows[:i + 1]]):
                pos = {"entry": cl, "top": cl, "i": i}
            continue
        pos["top"] = max(pos["top"], rows[i][2])
        px = None
        if rows[i][1] <= pos["entry"] * 0.95:
            px = pos["entry"] * 0.95
        elif pos["top"] > pos["entry"] * 1.01 and rows[i][1] <= pos["top"] * 0.97:
            px = pos["top"] * 0.97
        elif i - pos["i"] >= 2:
            px = cl
        if px:
            out.append(_t((px / pos["entry"] - 1) * 100 - MJ.COST_RT, 5.0, "BTC"))
            pos = None
    return out


def bt_funding():
    out = []
    for coin in MJ.COINS:
        hist = []
        start = int((time.time() - 30 * 86400) * 1000)
        for _ in range(3):
            try:
                r = S.post(MJ.HL, json={"type": "fundingHistory", "coin": coin, "startTime": start}, timeout=20)
                r.raise_for_status()
                chunk = r.json()
            except Exception as exc:  # noqa
                print("  hyperliquid:", exc)
                break
            if not chunk:
                break
            hist += chunk
            start = int(chunk[-1]["time"]) + 1
            time.sleep(0.5)
            if len(chunk) < 400:
                break
        pos = None
        for h in hist:
            ann = MJ.funding_ann(float(h["fundingRate"]))
            if pos is None:
                if ann >= MJ.FUND_IN:
                    pos = {"earned": 0.0}
                continue
            pos["earned"] += float(h["fundingRate"]) * 100
            if ann < MJ.FUND_OUT:
                out.append(_t(pos["earned"] - (MJ.COST_RT + 0.09), 2.0, coin))
                pos = None
    return out


def bt_alts():
    """Store altcoins: samme signal og exit som live (krypto/alts.py) på Coinbase 1 t-lys, ~37 døgn."""
    from krypto import alts as AL
    out = []
    for sym in AL.UNIVERSE:
        rows = cb_rows(AL.prod(sym), AL.GRAN, 3)
        r15 = cb_rows(AL.prod(sym), 900, 3)          # ~9 døgn 15-min lys til volumen
        if len(rows) < 200 or len(r15) < 100:
            continue
        t15 = [x[0] for x in r15]
        import bisect
        pos = None
        for i in range(80, len(rows)):
            if pos is None:
                end = rows[i][0] + AL.GRAN          # timen er lukket: 15-min lys til og med dens sidste kvarter
                j = bisect.bisect_left(t15, end)
                if j < 40:
                    continue
                ok, stop, _t2 = AL.signal(rows[:i + 1], False, r15[:j])
                if ok:
                    pos = {"entry_price": rows[i][4], "sl_used": stop, "max_price": rows[i][4], "opened": rows[i][0],
                           "sold": 0.0, "pnl": 0.0}
                continue
            # lav først (konservativt), så høj, så luk
            for px in (rows[i][1], rows[i][2], rows[i][4]):
                kind, _w = AL.exit_step(pos, px, rows[i][0])
                if kind == "half":
                    pos["pnl"] += 0.5 * ((px / pos["entry_price"] - 1) * 100)
                    pos["sold"] = 0.5
                elif kind == "close":
                    fill = min(px, pos.get("stop_px") or px) if px == rows[i][1] else px
                    pct = pos["pnl"] + (1 - pos["sold"]) * ((fill / pos["entry_price"] - 1) * 100) - MJ.COST_RT
                    out.append(_t(pct, pos["sl_used"], sym))
                    pos = None
                    break
    return out


def majors_backtest():
    res = {}
    rows = {sym: cb_rows(prod, 900, 5) for sym, prod in MJ.COINS.items()}   # ~15 døgn x 15 min
    for sid, fn in (("grid", bt_grid), ("dca", bt_dca), ("ema", bt_ema), ("short", bt_short)):
        ts = []
        for sym, rr in rows.items():
            if len(rr) > 300:
                ts += fn(sym, rr)
        res[sid] = ts
    res["alts"] = bt_alts()
    res["sentiment"] = bt_sentiment()
    res["funding"] = bt_funding()
    return res


def polymarket_backtest():
    res = {"windows": 0, "brier": None, "buckets": {}, "assets": {}}
    preds = []
    for asset in ("btc", "eth", "sol", "xrp"):
        product = pmodel.PRODUCT[asset]
        end = int(time.time() // 900 * 900)
        rows = []
        for k in range(6):        # 6 x 300 minutter = 30 timer
            e = end - k * 300 * 60
            try:
                rows += pmodel.candles(product, e - 300 * 60, e, timeout=20)
            except Exception as exc:  # noqa
                print(f"  coinbase {asset}: {exc}")
            time.sleep(0.4)
        by = {r[0]: r for r in rows}
        ts_sorted = sorted(by)
        n_a = 0
        for start in range(ts_sorted[0] // 900 * 900 + 900 * 5, ts_sorted[-1] - 900, 900):
            t_dec = start + 600                  # 5 min før slut
            if start not in by or t_dec not in by or (start + 900 - 60) not in by:
                continue
            p_open = by[start][3]
            p_now = by[t_dec][4]
            p_end = by[start + 900 - 60][4]
            hist = [by[t][4] for t in range(t_dec - 3600, t_dec + 60, 60) if t in by]
            p = pmodel.prob_up(p_open, p_now, pmodel.sigma(hist), 5)
            if p is None:
                continue
            up = 1 if p_end >= p_open else 0
            preds.append((p, up))
            n_a += 1
        res["assets"][asset] = n_a
    if not preds:
        return res
    res["windows"] = len(preds)
    res["brier"] = round(sum((p - y) ** 2 for p, y in preds) / len(preds), 4)
    # kalibrering for den side, modellen favoriserer
    buckets = {}
    for p, y in preds:
        conf = max(p, 1 - p)
        hit = y if p >= 0.5 else 1 - y
        b = f"{int(conf * 10) / 10:.1f}"
        x = buckets.setdefault(b, [0, 0])
        x[0] += 1
        x[1] += hit
    res["buckets"] = {b: {"n": v[0], "hitRate": round(v[1] / v[0] * 100, 1)} for b, v in sorted(buckets.items())}
    strong = [(p, y) for p, y in preds if max(p, 1 - p) >= 0.8]
    if strong:
        res["strong"] = {"n": len(strong), "avgModel": round(sum(max(p, 1 - p) for p, _ in strong) / len(strong) * 100, 1),
                         "hitRate": round(sum((y if p >= 0.5 else 1 - y) for p, y in strong) / len(strong) * 100, 1)}
    return res


def main():
    t0 = time.time()
    all_pools = []
    for net in NETS:
        ps = pools(net)
        print(f"{net}: {len(ps)} puljer over ${samlet.MIN_LIQ/1000:.0f}k")
        all_pools += ps[:45]
    trades = {sid: [] for sid in samlet.STRATS}
    used = 0
    for p in all_pools:
        try:
            rows = ohlcv(p["net"], p["addr"])
        except Exception as exc:  # noqa
            print(f"  {p['name']}: {exc}")
            continue
        if len(rows) < 300:
            continue
        used += 1
        for sid in samlet.STRATS:
            trades[sid] += simulate(sid, p, rows)
    strategies = {}
    for sid, ts in trades.items():
        s = summarize(ts)
        s["label"] = samlet.STRATS[sid]["label"]
        s["approved"] = s["n"] >= samlet.BT_MIN_N and s["pf"] >= samlet.BT_PF
        strategies[sid] = s
        print(f"{s['label']}: {json.dumps(s, ensure_ascii=False)}")
    for sid, ts in majors_backtest().items():
        sm = summarize(ts)
        sm["label"] = MJ.STRATS[sid]["label"]
        sm["approved"] = sm["n"] >= samlet.BT_MIN_N and sm["pf"] >= samlet.BT_PF
        strategies[sid] = sm
        print(f"{sm['label']}: {json.dumps(sm, ensure_ascii=False)}")
    pm = polymarket_backtest()
    print("Polymarket-model:", json.dumps(pm, ensure_ascii=False))
    res = {
        "ts": int(time.time()), "pools": used, "candles": "5m, op til 1000 pr. pulje (~3,5 døgn)",
        "costs": f"gebyr {FEE}% hver vej + slippage {BASE_SLIP}% + størrelse/likviditet (${SIZE:.0f} pr. handel)",
        "note": ("Memecoins: kun puljer, der findes i dag (overlevelses-skævhed), likviditet er dagens tal. "
                 "Store mønter: Coinbase 15 min (~15 døgn), Fear & Greed dagligt, Hyperliquid funding 30 døgn. "
                 "Køb/salg-flow og rug-tjek kan ikke backtestes. Godkendt = PF >= 1,1 på mindst 20 handler."),
        "strategies": strategies, "polymarket": pm, "seconds": round(time.time() - t0),
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1) + "\n")
    print(f"skrevet {OUT}")


if __name__ == "__main__":
    main()
