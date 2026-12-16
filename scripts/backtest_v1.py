"""Backtest af Kryptobot v1 (Trend og Carry) på Hyperliquids historik. Skriver backtest/v1.json.

Samme regler som live (krypto/v1/rules.py). Faste parametre, ingen optimering (undgår kurvetilpasning).
Trend: ca. 2,3 års 4t-lys for 12 mønter. Indgang på lukkekursen, stop tjekkes mod lysets høj/lav
(gap = åbningskursen), exit-signal på lukkekursen. Omkostninger 0,095 % pr. side; funding tilnærmet:
longs betaler 10 % om året, shorts modtager intet (forsigtigt).
Carry: ca. 1 års timefunding for de 12 mønter; omkostninger 0,49 % pr. handel (to ben ind og ud).
Bestået = PF >= 1,3, største fald < 25 % og plus i både første og anden halvdel.
"""
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from krypto.v1 import hl, rules as R  # noqa: E402

LONG_FUND_APR = 10.0
# Kun til information (påvirker ikke porten): robuste standard-varianter, ikke optimeret
VARIANTS = {
    "hurtig_stop2.5 (v1-udkast)": {"pairs": ((8, 32), (16, 64), (32, 128)), "min_bars": 200, "stop_atr": 2.5},
    "langsom_stop2.5": {"stop_atr": 2.5},
}


def bt_trend(rows, pairs=R.PAIRS, stop_atr=R.STOP_ATR, min_bars=R.MIN_BARS):
    """Samme regler som live, men med EMA og ATR regnet én gang (live bruger 600 lys, så starten er glemt)."""
    c = [r[4] for r in rows]
    emas = [(R.ema(c, f), R.ema(c, sl)) for f, sl in pairs]
    score = [sum((1 if a[i] > b[i] else -1 if a[i] < b[i] else 0) for a, b in emas) / len(pairs) for i in range(len(c))]
    tr = [0.0] + [max(rows[i][2] - rows[i][1], abs(rows[i][2] - c[i - 1]), abs(rows[i][1] - c[i - 1])) for i in range(1, len(rows))]
    atr = [sum(tr[max(1, i - R.ATR_N + 1):i + 1]) / max(1, min(R.ATR_N, i)) for i in range(len(rows))]
    out = []
    pos = None
    for i in range(min_bars, len(rows)):
        bar = rows[i]
        if pos:
            lo, hi, op = bar[1], bar[2], bar[3]
            hit = (lo <= pos["stop"]) if pos["side"] == "long" else (hi >= pos["stop"])
            fill = None
            if hit:
                fill = (min(op, pos["stop"]) if pos["side"] == "long" else max(op, pos["stop"]))
                why = "stop"
            else:
                if (pos["side"] == "long" and c[i] > pos["best"]) or (pos["side"] == "short" and c[i] < pos["best"]):
                    pos["best"] = c[i]
                ns = pos["best"] - stop_atr * atr[i] if pos["side"] == "long" else pos["best"] + stop_atr * atr[i]
                pos["stop"] = max(pos["stop"], ns) if pos["side"] == "long" else min(pos["stop"], ns)
                if (pos["side"] == "long" and score[i] < 0) or (pos["side"] == "short" and score[i] > 0):
                    fill, why = c[i], "signal"
            if fill is not None:
                sgn = 1 if pos["side"] == "long" else -1
                gross = sgn * (fill / pos["entry"] - 1) * 100
                hours = (bar[0] - pos["t"]) / 3600
                fund = LONG_FUND_APR / 8760 * hours if pos["side"] == "long" else 0.0
                net = gross - 2 * R.PERP_COST - fund
                out.append({"t": bar[0], "r": net / pos["stop_pct"], "pct": net, "side": pos["side"], "why": why,
                            "hours": hours})
                pos = None
                continue
        if not pos and abs(score[i]) >= 1 and atr[i] > 0:
            sig = "long" if score[i] > 0 else "short"
            stop = c[i] - stop_atr * atr[i] if sig == "long" else c[i] + stop_atr * atr[i]
            pos = {"side": sig, "entry": c[i], "stop": stop, "best": c[i], "t": bar[0],
                   "stop_pct": abs(c[i] - stop) / c[i] * 100}
    return out


def summarize(trades, risk_pct):
    if not trades:
        return {"n": 0, "pass": False}
    trades = sorted(trades, key=lambda x: x["t"])
    rs = [x["r"] for x in trades]
    eq, curve = 1.0, []
    for r in rs:
        eq *= 1 + r * risk_pct / 100
        curve.append(eq)
    mid = trades[len(trades) // 2]["t"]
    h1 = sum(x["r"] for x in trades if x["t"] < mid)
    h2 = sum(x["r"] for x in trades if x["t"] >= mid)
    pf = R.pf(rs)
    dd = R.max_dd([1.0] + curve)
    days = (trades[-1]["t"] - trades[0]["t"]) / 86400 or 1
    return {"n": len(rs), "pf": round(pf, 2), "sumR": round(sum(rs), 2), "hit": round(100 * sum(1 for r in rs if r > 0) / len(rs)),
            "maxDD": round(dd, 1), "h1R": round(h1, 2), "h2R": round(h2, 2), "returnPct": round((eq - 1) * 100, 1),
            "days": round(days), "pass": pf >= 1.3 and dd < 25 and h1 > 0 and h2 > 0}


def bt_carry(fund):
    """fund = [(t, timerente)] stigende."""
    out, pos = [], None
    for i in range(24, len(fund)):
        t, rate = fund[i]
        a = sum(x[1] for x in fund[i - 24:i]) / 24
        if pos:
            pos["acc"] += rate * 100
            if R.apr(a) < R.CARRY_OUT_APR or t - pos["t"] > R.CARRY_DAYS * 86400:
                net = pos["acc"] - 2 * (R.PERP_COST + R.SPOT_COST)
                out.append({"t": t, "r": net / 1.0, "pct": net, "days": (t - pos["t"]) / 86400})
                pos = None
        elif R.apr(a) >= R.CARRY_IN_APR and R.apr(rate) >= R.CARRY_NOW_APR:
            pos = {"t": t, "acc": 0.0}
    return out


def main():
    res = {"ts": time.time(), "trend": {}, "carry": {}, "coins": {}}
    all_trend, all_carry = [], []
    var_tr = {}
    end = int(time.time() * 1000)
    for coin in R.COINS:
        try:
            rows = hl.candles(coin, "4h", start_ms=end - 830 * 86400 * 1000, end_ms=end)
            rows = [r for r in rows if r[0] + 14400 <= end / 1000]
        except Exception as exc:  # noqa
            res["coins"][coin] = {"error": str(exc)[:100]}
            continue
        tr = bt_trend(rows)
        all_trend += tr
        for vk, kw in VARIANTS.items():
            var_tr.setdefault(vk, []).extend(bt_trend(rows, **kw))
        res["coins"][coin] = {"bars": len(rows), **summarize(tr, R.RISK_PCT)}
        time.sleep(2.0)
        try:
            f = hl.funding_history(coin, end - 365 * 86400 * 1000, end)
            cr = bt_carry(f)
            all_carry += cr
            res["coins"][coin]["carry"] = {"hours": len(f), "n": len(cr), "pct": round(sum(x["pct"] for x in cr), 2)}
        except Exception as exc:  # noqa
            res["coins"][coin]["carry"] = {"error": str(exc)[:100]}
        time.sleep(3.0)
        print(coin, res["coins"][coin], flush=True)
    # Kandidater: kun til information, påvirker ikke porten eller live-handlen
    res["candidates"] = {}
    cand_tr = []
    for coin in getattr(R, "CANDIDATES", ()):
        try:
            rows = hl.candles(coin, "4h", start_ms=end - 830 * 86400 * 1000, end_ms=end)
            rows = [r for r in rows if r[0] + 14400 <= end / 1000]
        except Exception as exc:  # noqa
            res["candidates"][coin] = {"error": str(exc)[:100]}
            continue
        if len(rows) < R.MIN_BARS + 100:
            res["candidates"][coin] = {"bars": len(rows), "error": "for kort historik"}
            continue
        tr = bt_trend(rows)
        cand_tr.append((coin, tr))
        res["candidates"][coin] = {"bars": len(rows), **summarize(tr, R.RISK_PCT)}
        print("KANDIDAT", coin, res["candidates"][coin], flush=True)
        time.sleep(2.0)
    if cand_tr:
        res["candidates_all"] = summarize([x for _, tr in cand_tr for x in tr], R.RISK_PCT)
    res["trend"] = summarize(all_trend, R.RISK_PCT)
    res["trend"]["long"] = summarize([x for x in all_trend if x["side"] == "long"], R.RISK_PCT)
    res["trend"]["short"] = summarize([x for x in all_trend if x["side"] == "short"], R.RISK_PCT)
    res["variants"] = {k: summarize(v, R.RISK_PCT) for k, v in var_tr.items()}
    res["carry"] = summarize(all_carry, R.CARRY_POS_PCT / 100)   # r er her % afkast af positionen
    out = ROOT / "backtest" / "v1.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(res, indent=1))
    print("TREND", {k: v for k, v in res["trend"].items() if k not in ("long", "short")})
    print("CARRY", res["carry"])


if __name__ == "__main__":
    main()
