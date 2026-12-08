"""Fem strategier på store mønter (BTC, ETH, SOL) i den samlede bot. Papirpenge.

1. Grid trading      - sidelæns marked: køb små portioner på gitterlinjer, sælg en linje højere.
2. Smart DCA         - fald: køb et dyk, køb igen ved -3/-6/-9 % (højst 3 ekstra), sælg samlet ved +2 %.
3. EMA/RSI-trend     - 20 EMA krydser over 50 EMA og RSI 50-70: køb. Sælg ved RSI > 75 eller luk under 20 EMA.
4. Sentiment         - Fear & Greed-indekset: køb BTC, når ekstrem frygt vender, med trailing stop.
                       (Ingen nyheder/X: botten har ingen nøgler til det. Fear & Greed er gratis og offentligt.)
5. Funding-arbitrage - markedsneutral: spot long + perp short, når fundingrenten er høj. Tjener renten.
6. Short             - faldende marked: sats på fald, når kursen er i nedtrend (20 EMA under 50 EMA,
                       kurs under 20 EMA, -3 % på 24 t, RSI 35-55). Stop 2x ATR over indgang = 1R,
                       trailing efter +1R, lukkes hvis kursen lukker over 20 EMA eller efter 24 t.

Kurser: Coinbase (offentlige 15-minutters lys). Funding: Hyperliquid (offentlig). Frygt/grådighed: alternative.me.
Omkostninger på store mønter er lavere end på memecoins: 0,1 % gebyr + 0,05 % slippage pr. vej.
Alle strategier følger den samlede bots faste regler: humør-loft, strategi-budget, backtest-port og -10 % stop.
Reglerne for signaler ligger som rene funktioner, så backtesten bruger præcis de samme.
"""
import math
import time

import requests

from . import logger, tuning
from . import engine as E
from .state import now

COINS = {"BTC": "BTC-USD", "ETH": "ETH-USD", "SOL": "SOL-USD"}
FEE = 0.10                 # % pr. vej
SLIP = 0.05                # % pr. vej
COST_RT = 2 * (FEE + SLIP)  # hel tur i %
CB = "https://api.exchange.coinbase.com/products/{}/candles"
HL = "https://api.hyperliquid.xyz/info"
FNG = "https://api.alternative.me/fng/"
_s = requests.Session()
_s.headers["User-Agent"] = "krypto-paper-bot/1.0 (paper trading, read-only)"

STRATS = {
    "grid": {"label": "Grid trading", "desc": "Sidelæns marked: køb på gitterlinjer, sælg en linje højere", "risk": 8.0},
    "dca": {"label": "Smart DCA", "desc": "Køb dyk, køb mere ved -3/-6/-9 %, sælg samlet ved +2 %", "risk": 15.0},
    "ema": {"label": "EMA/RSI-trend", "desc": "20 EMA over 50 EMA og RSI 50-70 på 15 min", "risk": 3.0},
    "sentiment": {"label": "Sentiment", "desc": "Fear & Greed: køb BTC, når ekstrem frygt vender", "risk": 5.0},
    "funding": {"label": "Funding-arbitrage", "desc": "Spot long + perp short: tjen fundingrenten, prisneutral", "risk": 2.0},
    "hive": {"label": "The Hive", "desc": "Følger de 20 bedste Hyperliquid-wallets, når 3+ åbner samme vej inden for 2 min", "risk": 3.0},
    "alts": {"label": "Store altcoins", "desc": "Kendte altcoins på Coinbase (PEPE, DOGE, XRP, SUI ...) i klar optrend på 1 t", "risk": 4.0},
}
SHORT_BORROW_H = 0.01      # % pr. time (som en perp-short: lån/funding)

GRID_N = 8
GRID_MAX_RANGE = 8.0       # % (24t). Bredere = ikke sidelæns
GRID_MIN_STEP = 3 * COST_RT
DCA_DROP = 3.0             # % under 24t-top for første køb
DCA_STEPS = [(3.0, 1.0), (6.0, 1.5), (9.0, 2.0)]   # (% under første køb, størrelse x første)
DCA_TP = 2.0               # % over gennemsnit (efter omkostninger)
DCA_STOP = 15.0            # % under første køb: sælg alt
FUND_IN = 15.0             # % om året for at åbne
LAST_ROWS = {}
FUND_OUT = 5.0             # % om året for at lukke
FNG_FEAR = 20


# ---------------- indikatorer ----------------
def ema(xs, n):
    if not xs:
        return []
    k = 2 / (n + 1)
    out = [xs[0]]
    for x in xs[1:]:
        out.append(out[-1] + k * (x - out[-1]))
    return out


def rsi(xs, n=14):
    if len(xs) < n + 1:
        return [50.0] * len(xs)
    out = [50.0] * n
    gains = [max(0.0, xs[i] - xs[i - 1]) for i in range(1, n + 1)]
    losses = [max(0.0, xs[i - 1] - xs[i]) for i in range(1, n + 1)]
    ag, al = sum(gains) / n, sum(losses) / n
    out.append(100.0 if al == 0 else 100 - 100 / (1 + ag / al))
    for i in range(n + 1, len(xs)):
        d = xs[i] - xs[i - 1]
        ag = (ag * (n - 1) + max(0.0, d)) / n
        al = (al * (n - 1) + max(0.0, -d)) / n
        out.append(100.0 if al == 0 else 100 - 100 / (1 + ag / al))
    return out


def atr_pct(rows, n=14):
    """rows: [ts, low, high, open, close, vol]. ATR i % af seneste luk."""
    if len(rows) < n + 1:
        return 1.0
    trs = [max(rows[i][2] - rows[i][1], abs(rows[i][2] - rows[i - 1][4]), abs(rows[i][1] - rows[i - 1][4]))
           for i in range(len(rows) - n, len(rows))]
    return sum(trs) / n / rows[-1][4] * 100


# ---------------- rene signaler (live og backtest) ----------------
def ema_signal(closes):
    """('køb'|'sælg'|None, tekst). Kryds inden for de to seneste lys."""
    if len(closes) < 60:
        return None, ""
    e20, e50, r = ema(closes, 20), ema(closes, 50), rsi(closes)
    crossed = any(e20[-k - 1] <= e50[-k - 1] and e20[-k] > e50[-k] for k in (1, 2))
    if crossed and 50 <= r[-1] <= 70:
        return "køb", f"20 EMA krydsede over 50 EMA, RSI {r[-1]:.0f}"
    # Tilbagefald i optrend: 20 EMA over en stigende 50 EMA, kursen har rørt 20 EMA og lukker igen over den.
    up = e20[-1] > e50[-1] and e50[-1] > e50[-6]
    touched = min(closes[-3:-1]) <= max(e20[-3:-1]) * 1.002
    bounce = closes[-1] > e20[-1] and closes[-1] > closes[-2]
    if up and touched and bounce and 45 <= r[-1] <= 65:
        return "køb", f"optrend (20 EMA over stigende 50 EMA), rørte 20 EMA og vendte op, RSI {r[-1]:.0f}"
    return None, ""


def ema_exit(closes, confirm=1):
    if len(closes) < 20 + confirm:
        return None
    e20, r = ema(closes, 20), rsi(closes)
    if r[-1] > 75:
        return f"RSI {r[-1]:.0f} > 75 (overkøbt)"
    if all(closes[-k] < e20[-k] for k in range(1, confirm + 1)):
        return "lukkede under 20 EMA" + (f" ({confirm} lys i træk)" if confirm > 1 else "")
    return None


def grid_plan(rows):
    """Gitter fra de seneste 24 timer (96 x 15 min), hvis markedet er sidelæns. None ellers."""
    day = rows[-96:]
    if len(day) < 90:
        return None
    lo, hi = min(r[1] for r in day), max(r[2] for r in day)
    mid = (lo + hi) / 2
    rng = (hi - lo) / mid * 100
    closes = [r[4] for r in rows]
    e20, e50 = ema(closes, 20), ema(closes, 50)
    flat = abs(e20[-1] - e50[-1]) / closes[-1] * 100 < 0.7
    # Så mange linjer, at hvert trin mindst er 3x omkostningerne (højst GRID_N, mindst 3).
    n = min(GRID_N, int(rng // GRID_MIN_STEP))
    if rng > GRID_MAX_RANGE or not flat or n < 3:
        return None
    levels = [lo + (hi - lo) * i / n for i in range(n)]
    return {"lo": lo, "hi": hi, "levels": levels, "step": (hi - lo) / n, "range": round(rng, 2), "n": n}


def dca_start(rows):
    day = rows[-96:]
    if len(day) < 60:
        return None
    top = max(r[2] for r in day)
    px = rows[-1][4]
    r = rsi([x[4] for x in rows])[-1]
    drop = (1 - px / top) * 100
    if drop >= DCA_DROP and r < 35:
        return f"{drop:.1f} % under 24t-top, RSI {r:.0f}"
    return None


def short_signal(rows):
    """Nedtrend: 20 EMA under 50 EMA, kurs under 20 EMA, mindst -3 % på 24 t, RSI 35-55 (ikke oversolgt)."""
    if len(rows) < 100:
        return None
    closes = [r[4] for r in rows]
    e20, e50, r = ema(closes, 20), ema(closes, 50), rsi(closes)[-1]
    ch24 = (closes[-1] / closes[-96] - 1) * 100
    if e20[-1] < e50[-1] and closes[-1] < e20[-1] and ch24 <= -3 and 35 <= r <= 55:
        return f"nedtrend: 20 EMA under 50 EMA, kurs under 20 EMA, 24t {ch24:+.1f} %, RSI {r:.0f}"
    return None


def short_exit(rows, entry, stop_pct, low_seen, confirm=1):
    """None eller grunden til at lukke en short."""
    px = rows[-1][4]
    gain = (1 - px / entry) * 100
    if px >= entry * (1 + stop_pct / 100):
        return f"stop: kursen steg {stop_pct:.1f} % (1R)"
    best = (1 - low_seen / entry) * 100
    if best >= stop_pct and px >= low_seen * (1 + stop_pct / 2 / 100):
        return f"trailing: {stop_pct / 2:.1f} % fra bunden (bedst {best:+.1f} %, nu {gain:+.1f} %)"
    closes = [r[4] for r in rows]
    e20 = ema(closes, 20)
    if gain < stop_pct and len(closes) > confirm and all(closes[-k] > e20[-k] for k in range(1, confirm + 1)):
        return "lukkede over 20 EMA: nedtrenden er brudt" + (f" ({confirm} lys i træk)" if confirm > 1 else "")
    return None


def sentiment_signal(fng_now, fng_prev, closes):
    if fng_now is None or fng_prev is None or len(closes) < 25:
        return None
    e20 = ema(closes, 20)
    if fng_prev <= FNG_FEAR and fng_now >= fng_prev + 3 and closes[-1] > e20[-1]:
        return f"Fear & Greed {fng_prev} → {fng_now} (ekstrem frygt vender), kurs over 20 EMA"
    return None


def funding_ann(rate_h):
    return rate_h * 24 * 365 * 100


# ---------------- data ----------------
def candles(product, gran=900, n=150):
    end = int(time.time())
    start = end - gran * n
    r = _s.get(CB.format(product), params={"granularity": gran,
               "start": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(start)),
               "end": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(end))}, timeout=8)
    r.raise_for_status()
    return sorted(r.json(), key=lambda x: x[0])


def hl_funding():
    r = _s.post(HL, json={"type": "metaAndAssetCtxs"}, timeout=8)
    r.raise_for_status()
    meta, ctxs = r.json()
    out = {}
    for u, c in zip(meta["universe"], ctxs):
        if u["name"] in COINS:
            out[u["name"]] = float(c.get("funding") or 0)
    return out


def fng(st):
    box = st.setdefault("mx", {})
    if now() - float(box.get("fngTs") or 0) < 3600 and box.get("fng"):
        return box["fng"]
    try:
        r = _s.get(FNG, params={"limit": 2}, timeout=8)
        r.raise_for_status()
        d = r.json()["data"]
        box["fng"] = [int(d[0]["value"]), int(d[1]["value"])]
        box["fngTs"] = now()
    except Exception as exc:  # noqa
        logger.event("SAMLET", f"Fear & Greed kunne ikke hentes: {str(exc)[:80]}")
    return box.get("fng")


# ---------------- papir-handler ----------------
def _feat_of(sym, px):
    """Skeptikerens data for BTC/ETH/SOL ud fra de seneste 15-min lys (m5 = seneste kvarter)."""
    rows = (LAST_ROWS or {}).get(sym) or []
    c = [r[4] for r in rows]
    if len(c) < 6:
        return {"px": px}
    f = {"px": px, "m5": round((c[-1] / c[-2] - 1) * 100, 2), "h1": round((c[-1] / c[-5] - 1) * 100, 2)}
    if len(c) > 96:
        f["h24"] = round((c[-1] / c[-97] - 1) * 100, 2)
    return f


def _open(acct, sym, px, usd, sid, reason, tag="", risk=None, side="long", st=None, target_pct=None, feat=None):
    feat = feat or _feat_of(sym, px)
    if st is not None:
        from . import forum
        stop = float(risk or STRATS.get(sid, {}).get("risk") or 0)
        target = float(target_pct if target_pct is not None else stop * 2)
        verdict = forum.approve_trade(st, {
            "agent": sid, "kind": "handel", "symbol": sym, "side": side, "feat": feat,
            "stop_pct": stop, "target_pct": target, "cost_pct": COST_RT,
            "risk_ask": 1.0, "pool": False, "summary": reason[:180],
        })
        if not verdict:
            return None
        usd = min(usd * (float(verdict["risk_pct"]) / 1.0), acct["cash"] - 5)
        if usd < 5:
            return None
    from . import flip
    orig_side = side
    if flip.applies(sid):
        side = flip.side(side)
        reason = f"{flip.TAG} (signalet sagde {orig_side}, vi går {side}) " + reason
    # En short sælger først: slippage trækker salgsprisen ned.
    fill = px * (1 - SLIP / 100) if side == "short" else px * (1 + SLIP / 100)
    fee = usd * FEE / 100
    qty = (usd - fee) / fill
    acct["cash"] -= usd
    acct["fees_paid"] += fee
    acct["slip_cost"] += usd * SLIP / 100
    pid = acct["next_id"]
    acct["next_id"] += 1
    acct["last_entry_ts"] = now()
    pos = {"id": pid, "key": f"cb:{sym}:{sid}{tag}", "chain": "cex", "token": sym, "symbol": sym,
           "url": f"https://www.coinbase.com/advanced-trade/spot/{COINS.get(sym, sym + '-USD')}", "dex": "coinbase",
           "opened": now(), "arm": sid, "entry_price": fill, "qty": qty, "cost": usd, "cost_open": usd,
           "proceeds": 0.0, "last_price": px, "max_price": px, "min_price": px, "sl": 0, "sl_used": risk or STRATS[sid]["risk"],
           "side": side, "tp1_done": False, "trailing": False, "missing": 0, "entry_reason": reason,
           "features": {"strat": sid}, "partials": [], "entry_slip": SLIP, "first_px": fill,
           "entry_liq": 1e12, "prev_liq": 1e12}
    acct["positions"].append(pos)
    E._trade_log(acct, {"type": "open", "reason": reason, "id": pid, "symbol": sym, "chain": "cex", "token": sym,
                        "arm": sid, "size_usd": usd, "entry_price": fill, "slippage_pct": SLIP, "fee_usd": fee,
                        "url": pos["url"], "side": side})
    pos["feat"] = feat
    pos["orig_side"] = orig_side
    return pos


def _add(acct, pos, px, usd, reason):
    fill = px * (1 + SLIP / 100)
    fee = usd * FEE / 100
    q = (usd - fee) / fill
    acct["cash"] -= usd
    acct["fees_paid"] += fee
    pos["entry_price"] = (pos["entry_price"] * pos["qty"] + fill * q) / (pos["qty"] + q)
    pos["qty"] += q
    pos["cost"] += usd
    pos["cost_open"] += usd
    pos.setdefault("adds", []).append({"ts": round(now()), "px": fill, "usd": round(usd, 2)})
    pos["entry_reason"] += f" | +køb ${usd:.0f} @ {fill:.2f}: {reason}"


def _close(st, acct, pos, px, reason, samlet_mod):
    if pos.get("side") == "short":
        # Køb tilbage: slippage trækker købsprisen op. Lånet koster SHORT_BORROW_H % pr. time.
        buy = px * (1 + SLIP / 100)
        hours = (now() - pos["opened"]) / 3600
        borrow = pos["cost"] * SHORT_BORROW_H / 100 * hours
        gross = max(0.0, pos["qty"] * (2 * pos["entry_price"] - buy)) - borrow
        fee = pos["qty"] * buy * FEE / 100
        acct["fees_paid"] += borrow
    else:
        gross = pos["qty"] * px * (1 - SLIP / 100)
        fee = gross * FEE / 100
    net = gross - fee
    acct["cash"] += net
    acct["fees_paid"] += fee
    acct["slip_cost"] += pos["qty"] * px * SLIP / 100
    pos["proceeds"] += net
    pnl = pos["proceeds"] - pos["cost"]
    pct = pnl / pos["cost"] * 100 if pos["cost"] else 0.0
    acct["realized_pnl"] += pnl
    acct["trades_closed"] += 1
    acct["wins" if pnl > 0 else "losses"] += 1
    acct["results"].append(round(pct, 2))
    del acct["results"][:-200]
    acct["positions"] = [p for p in acct["positions"] if p["id"] != pos["id"]]
    E._trade_log(acct, {"type": "close", "reason": reason, "id": pos["id"], "symbol": pos["symbol"], "chain": "cex",
                        "token": pos["token"], "arm": pos["arm"], "size_usd": pos["cost"], "entry_price": pos["entry_price"],
                        "exit_price": px, "proceeds": pos["proceeds"], "pnl_usd": pnl, "pnl_pct": pct,
                        "held_min": (now() - pos["opened"]) / 60, "entry_reason": pos["entry_reason"],
                        "url": pos.get("url"), "side": pos.get("side", "long")})
    r = samlet_mod.record_close(st, pos, pct, reason)
    tuning.mark_exit(st, pos["arm"], pos["token"])
    logger.event("SAMLET", f"LUK {pos['symbol']} [{STRATS.get(pos['arm'], {}).get('label', pos['arm'])}] {pct:+.2f}% (${pnl:+.2f}) = {r:+.2f}R | {reason}")
    return pnl, pct


def mine(acct, sid, sym=None):
    return [p for p in acct["positions"] if p.get("arm") == sid and (sym is None or p.get("token") == sym)]


# ---------------- én tick ----------------
def tick(st, cfg, acct, allowed, budget_of, size_mult_of, cap_left, samlet_mod, entries_ok):
    """Kurser, marks, exits og entries for de fem strategier. Returnerer (åbnet, lukket, kapital brugt)."""
    opens, closes = [], []
    rows = {}
    for sym, prod in COINS.items():
        try:
            rows[sym] = candles(prod)
        except Exception as exc:  # noqa
            logger.event("SAMLET", f"Coinbase {sym}: {str(exc)[:80]}")
    try:
        fund = hl_funding()
    except Exception as exc:  # noqa
        fund = {}
        logger.event("SAMLET", f"Hyperliquid funding: {str(exc)[:80]}")
    st.setdefault("mx", {})["funding"] = {k: round(funding_ann(v), 1) for k, v in fund.items()}
    px = {s: r[-1][4] for s, r in rows.items() if r}
    global LAST_ROWS
    LAST_ROWS = rows       # Strategens laboratorium bruger de samme lys
    # marks
    for p in acct["positions"]:
        if p.get("chain") != "cex":
            continue
        if p["arm"] == "funding":
            r_h = fund.get(p["token"], 0.0)
            dt_h = (now() - float(p.get("lastAccrue") or p["opened"])) / 3600
            p["funding_usd"] = round(float(p.get("funding_usd") or 0) + p["cost"] * r_h * dt_h, 6)
            p["lastAccrue"] = now()
            p["last_price"] = p["entry_price"] * (1 + p["funding_usd"] / max(p["cost"], 1e-9))
        elif p["token"] in px:
            p["last_price"] = px[p["token"]]
            p["max_price"] = max(p["max_price"], p["last_price"])
            p["min_price"] = min(p["min_price"], p["last_price"])

    def close(p, price, why):
        pnl, pct = _close(st, acct, p, price, why, samlet_mod)
        closes.append({"sym": p["symbol"], "strat": p["arm"], "pnl": round(pnl, 2), "pct": round(pct, 2), "why": why})

    gb = st.setdefault("samlet", {}).setdefault("grid", {})
    # ---- exits
    for p in list(acct["positions"]):
        if p.get("chain") != "cex":
            continue
        sym, sid = p["token"], p["arm"]
        if p.get("side") == "short" and sym in rows:
            why = short_exit(rows[sym], p["entry_price"], p["sl_used"], p["min_price"], tuning.get(st, sid, "confirm"))
            if not why and now() - p["opened"] > 24 * 3600:
                why = "24 timer gået"
            if why:
                close(p, px[sym], why)
            continue
        if sid == "funding":
            ann = funding_ann(fund.get(sym, 0.0)) if sym in fund else None
            if ann is not None and ann < FUND_OUT:
                # Spot sælges og perp lukkes til samme pris: kun funding og gebyrer tæller.
                close(p, p["last_price"] * (1 - 0.045 / 100) / (1 - SLIP / 100),
                      f"funding {ann:.1f} %/år < {FUND_OUT:.0f} %: lukker (tjent ${p.get('funding_usd', 0):.2f})")
            continue
        if sym not in px:
            continue
        price = px[sym]
        closes_ = [x[4] for x in rows[sym]]
        if sid == "grid":
            g = gb.get(sym) or {}
            if price >= p.get("target", math.inf):
                close(p, price, f"gitter: solgt en linje højere ({p['target']:.2f})")
            elif g and price < g["lo"] * 0.97:
                close(p, price, "gitter brudt: kurs 3 % under gitteret, stop")
                g["off_until"] = now() + 6 * 3600
        elif sid == "dca":
            first = float(p.get("first_px") or p["entry_price"])
            if price >= p["entry_price"] * (1 + (DCA_TP + COST_RT) / 100):
                close(p, price, f"DCA: +{DCA_TP:.0f} % over gennemsnit {p['entry_price']:.2f}")
            elif price <= first * (1 - DCA_STOP / 100):
                close(p, price, f"DCA stop: {DCA_STOP:.0f} % under første køb")
        elif sid == "ema":
            why = ema_exit(closes_, tuning.get(st, "ema", "confirm"))
            stop = p["entry_price"] * (1 - p["sl_used"] / 100)
            top = (p["max_price"] / p["entry_price"] - 1) * 100
            now_g = (price / p["entry_price"] - 1) * 100
            if price <= stop:
                close(p, price, f"stop -{p['sl_used']:.1f} % (2x ATR)")
            elif top >= p["sl_used"] and now_g <= top * 0.5 and now_g > COST_RT:
                close(p, price, f"profit-lås: toppen var +{top:.2f} %, halvdelen givet tilbage - sælger i plus")
            elif why:
                close(p, price, why)
        elif sid == "sentiment":
            trail = p["max_price"] * 0.97
            if price <= trail and p["max_price"] > p["entry_price"] * 1.01:
                close(p, price, "trailing stop -3 % fra top")
            elif price <= p["entry_price"] * 0.95:
                close(p, price, "stop -5 %")
            elif now() - p["opened"] > 48 * 3600:
                close(p, price, "48 timer gået")
    if not entries_ok:
        return opens, closes, 0.0
    # ---- entries
    eq = E.equity(acct)
    used = 0.0

    def room_add(sid):
        return min(budget_of(sid) - sum(q["cost_open"] for q in mine(acct, sid)), cap_left - used, acct["cash"] - 5)

    def room(sid):
        # Ingen ny handel, hvis der allerede er 10 åbne (samlet loft for hele botten).
        if len(acct["positions"]) >= getattr(samlet_mod, "MAX_OPEN", 10):
            return 0.0
        return room_add(sid)

    for sym, rr in rows.items():
        if not rr or sym not in px:
            continue
        price = px[sym]
        closes_ = [x[4] for x in rr]
        # 1 grid
        if "grid" in allowed:
            g = gb.get(sym) or {}
            if now() >= float(g.get("off_until") or 0):
                plan = grid_plan(rr) if not mine(acct, "grid", sym) else (g if g.get("levels") else None)
                if plan:
                    plan["off_until"] = g.get("off_until", 0)
                    gb[sym] = plan
                    held = {round(q.get("level", 0), 8) for q in mine(acct, "grid", sym)}
                    n_grids = max(1, sum(1 for s_ in COINS if (gb.get(s_) or {}).get("levels")))
                    lot = max(5.0, budget_of("grid") * size_mult_of("grid") / n_grids / plan.get("n", GRID_N))
                    for lv in plan["levels"][:-1]:
                        if price <= lv and round(lv, 8) not in held and lot >= 5 and room("grid") >= lot:
                            step_pct = plan["step"] / max(price, 1e-9) * 100
                            pos = _open(acct, sym, price, lot, "grid",
                                        f"[Grid] {sym} ramte gitterlinje {lv:.2f} (gitter {plan['lo']:.2f}-{plan['hi']:.2f}, "
                                        f"24t-spænd {plan['range']:.1f} %, sidelæns). Sælges ved {lv + plan['step']:.2f}.",
                                        tag=f":{lv:.4f}", st=st, risk=3.0, target_pct=step_pct)
                            if not pos:
                                continue
                            pos["level"], pos["target"] = round(lv, 8), lv + plan["step"]
                            used += lot
                            opens.append({"sym": sym, "strat": "grid", "size": lot, "why": pos["entry_reason"]})
                            break
        # 2 DCA
        if "dca" in allowed:
            cur = mine(acct, "dca", sym)
            base = eq * 0.02 * size_mult_of("dca")
            if not cur:
                why = dca_start(rr)
                if why and base >= 5 and room("dca") >= base:
                    pos = _open(acct, sym, price, base, "dca", f"[Smart DCA] {sym}: {why}. Køber mere ved -3/-6/-9 %, "
                                                               f"sælger alt ved +{DCA_TP:.0f} % over gennemsnit, stop -{DCA_STOP:.0f} %.",
                                        st=st, risk=DCA_STOP, target_pct=DCA_TP)
                    if not pos:
                        continue
                    used += base
                    opens.append({"sym": sym, "strat": "dca", "size": base, "why": pos["entry_reason"]})
            else:
                p = cur[0]
                n_adds = len(p.get("adds") or [])
                if n_adds < len(DCA_STEPS):
                    drop, mult = DCA_STEPS[n_adds]
                    if price <= float(p["first_px"]) * (1 - drop / 100):
                        usd = (p["cost"] / (1 + sum(m for _, m in DCA_STEPS[:n_adds]))) * mult
                        if room_add("dca") >= usd and usd >= 5:     # et ekstra DCA-køb er ikke en ny handel
                            _add(acct, p, price, usd, f"-{drop:.0f} % under første køb")
                            used += usd
                            opens.append({"sym": sym, "strat": "dca", "size": usd,
                                          "why": f"[Smart DCA] {sym}: køber mere {drop:.0f} % under første køb (x{mult:g}), "
                                                 f"ny gennemsnitspris {p['entry_price']:.2f}"})
        # 3 EMA/RSI
        if "ema" in allowed and not mine(acct, "ema", sym) and tuning.cooldown_ok(st, "ema", sym):
            sig, why = ema_signal(closes_)
            if sig == "køb":
                stop = max(1.0, 2 * atr_pct(rr))
                usd = min(eq * 0.01 / (stop / 100), eq * 0.2) * size_mult_of("ema")
                if usd >= 10 and room("ema") >= usd and 2 * stop >= 1.5 * COST_RT:
                    pos = _open(acct, sym, price, usd, "ema", f"[EMA/RSI] {sym}: {why}. Stop -{stop:.1f} % (2x ATR) = 1R, "
                                                               "sælger ved RSI > 75 eller luk under 20 EMA.", risk=stop, st=st, target_pct=2 * stop)
                    if not pos:
                        continue
                    used += usd
                    opens.append({"sym": sym, "strat": "ema", "size": usd, "why": pos["entry_reason"]})
        # Short-siden af den strategi, der må handle: samme nedtrend-signal, ikke en særskilt Short-konto.
        why_s = short_signal(rr)
        if why_s and not any(p.get("token") == sym and p.get("side") == "short" for p in acct["positions"]):
            for sid in ("ema", "sentiment", "dca", "grid", "funding"):
                if sid not in allowed or mine(acct, sid, sym):
                    continue
                stop = max(1.5, 2 * atr_pct(rr))
                usd = min(eq * 0.01 / (stop / 100), room(sid))
                if usd >= 10 and 2 * stop >= 1.5 * COST_RT:
                    pos = _open(acct, sym, price, usd, sid,
                                f"[{STRATS[sid]['label']} short] {sym}: {why_s}. Papir-short. "
                                f"Stop +{stop:.1f} % over indgang = 1R, mål -{2 * stop:.1f} % = 2R, inkl. lånegebyr.",
                                risk=stop, side="short", st=st, target_pct=2 * stop)
                    if not pos:
                        break
                    used += usd
                    opens.append({"sym": sym, "strat": sid, "size": usd, "why": pos["entry_reason"]})
                break
    # 4 sentiment (BTC)
    # Opkøb: en åben sentiment-long i plus og over 20 EMA fyldes op til fuld størrelse én gang.
    for p in [x for x in mine(acct, "sentiment") if x.get("side") != "short"]:
        target = min(eq * 0.01 / 0.05, eq * 0.2) * size_mult_of("sentiment")
        c_btc = [x[4] for x in rows.get("BTC") or []]
        if (not p.get("topped") and len(c_btc) > 25 and px.get("BTC", 0) > p["entry_price"]
                and c_btc[-1] > ema(c_btc, 20)[-1] and target - p["cost_open"] >= 10):
            usd = min(target - p["cost_open"], room_add("sentiment"))
            if usd >= 10:
                _add(acct, p, px["BTC"], usd, "BTC i optrend og positionen i plus - fylder op til fuld størrelse")
                p["topped"] = True
                used += usd
                opens.append({"sym": "BTC", "strat": "sentiment", "size": usd,
                              "why": f"[Sentiment] BTC: køber ${usd:.0f} mere (optrend, positionen i plus)"})
    if "sentiment" in allowed and "BTC" in rows and not mine(acct, "sentiment"):
        f = fng(st)
        why = sentiment_signal(f[0], f[1], [x[4] for x in rows["BTC"]]) if f else None
        if why:
            usd = min(eq * 0.01 / 0.05, eq * 0.2) * size_mult_of("sentiment")
            if usd >= 10 and room("sentiment") >= usd:
                pos = _open(acct, "BTC", px["BTC"], usd, "sentiment", f"[Sentiment] {why}. Stop -5 %, trailing -3 %, højst 48 t.",
                            st=st, risk=5.0, target_pct=10.0)
                if pos:
                    used += usd
                    opens.append({"sym": "BTC", "strat": "sentiment", "size": usd, "why": pos["entry_reason"]})
    # 5 funding
    if "funding" in allowed:
        for sym, r_h in fund.items():
            ann = funding_ann(r_h)
            if ann >= FUND_IN and not mine(acct, "funding", sym):
                usd = min(eq * 0.15, budget_of("funding")) * size_mult_of("funding")
                if usd >= 10 and room("funding") >= usd:
                    pos = _open(acct, sym, 1.0, usd, "funding",
                                f"[Funding] {sym} perp-funding {ann:.1f} %/år på Hyperliquid. Spot long + perp short = "
                                f"prisneutral; tjener renten, lukker under {FUND_OUT:.0f} %/år.",
                                st=st, risk=2.0, target_pct=4.0)
                    if not pos:
                        continue
                    # Prisneutral: 'kursen' er positionens værdi pr. $ (1,0 + optjent funding).
                    pos["entry_price"] = 1.0
                    pos["qty"] = pos["cost"] * (1 - FEE / 100) * (1 - 0.045 / 100)
                    pos["last_price"] = 1.0
                    used += usd
                    opens.append({"sym": sym, "strat": "funding", "size": usd, "why": pos["entry_reason"]})
    _watch(st, rows, px, fund, allowed)
    return opens, closes, used


def _watch(st, rows, px, fund, allowed):
    """Til dashboardets agent-visning: hvad strategierne på store mønter ser lige nu."""
    out = {}
    f = (st.get("mx") or {}).get("fng")
    for sym, rr in rows.items():
        if not rr:
            continue
        closes_ = [x[4] for x in rr]
        r = rsi(closes_)[-1] if len(closes_) > 15 else None
        day = rr[-96:]
        lo, hi = min(x[1] for x in day), max(x[2] for x in day)
        g = grid_plan(rr)
        sig, _ = ema_signal(closes_)
        e20, e50 = (ema(closes_, 20)[-1], ema(closes_, 50)[-1]) if len(closes_) > 50 else (None, None)
        out[sym] = {
            "px": round(px.get(sym, 0), 4), "rsi": round(r, 0) if r is not None else None,
            "range24": round((hi - lo) / ((hi + lo) / 2) * 100, 1), "drop": round((1 - closes_[-1] / hi) * 100, 1),
            "grid": bool(g), "dca": bool(dca_start(rr)), "emaUp": bool(e20 and e50 and e20 > e50), "emaCross": sig == "køb",
            "short": bool(short_signal(rr)),
            "funding": round(funding_ann(fund[sym]), 1) if sym in fund else None,
        }
    st.setdefault("mx", {})["watch"] = {"coins": out, "fng": f, "allowed": [a for a in allowed], "ts": round(now())}
