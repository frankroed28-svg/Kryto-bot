"""STORE ALTCOINS (papirpenge): kendte altcoins på Coinbase i en klar optrend.

Hullet mellem BTC/ETH/SOL og de små DEX-memecoins: PEPE, DOGE, XRP, SUI, ZEC osv., der ofte stiger 10-20 % på en dag.
Kurser: Coinbase offentlige 1-times lys. Mønter, Coinbase ikke har, slås automatisk fra i et døgn.

Signal (1 t-lys): 20 EMA over en stigende 50 EMA og kursen over 20 EMA, højst 6 % over den (ikke jagte),
+4 til +30 % på 24 t (+2 % er nok, hvis Chefen melder mønten trending på CoinGecko), RSI 55-78,
seneste kvarter grønt og volumen de seneste 2 kvarterer mindst 1,5x snittet af de 8 timer før (15-min lys).
Risiko: stop 2x ATR (2,5-8 %) = 1R. Halvt salg ved +1R, stop til breakeven, trailing fra +0,6R
(højst 35 % af toppen gives tilbage), sælg alt efter 72 t. Godkendelse via Chefen/Strategen som alle andre.
Reglerne er rene funktioner, så backtesten bruger præcis de samme.
"""
import time

from . import logger, majors as MJ, tuning
from .state import now

SID = "alts"
LABEL = "Store altcoins"
UNIVERSE = ("DOGE", "SHIB", "PEPE", "BONK", "WIF", "FLOKI", "PENGU", "TRUMP", "XRP", "ADA", "AVAX", "LINK", "DOT",
            "LTC", "BCH", "NEAR", "APT", "SUI", "ARB", "OP", "INJ", "SEI", "TIA", "FET", "RENDER", "HBAR", "XLM",
            "FIL", "ATOM", "AAVE", "UNI", "ZEC", "ALGO", "CRO", "POL", "ONDO", "JUP", "HYPE", "ETC", "XTZ")
PER_TICK = 5               # mønter der tjekkes for signal pr. minut (alle 40 på 8 min); 2 kald hver
MAX_OPEN = 3
GRAN = 3600
TIME_H = 72
MAX_POS_PCT = 15.0


def box(st):
    return st.setdefault("samlet", {}).setdefault("alts", {"cursor": 0, "off": {}, "watch": {}})


def prod(sym):
    return f"{sym}-USD"


# ---------------- signal og exit (rene funktioner) ----------------
def vol15(rows15):
    """Volumen på de seneste 2 lukkede 15-min lys mod snittet af de 32 før (8 timer). -> (ratio, grøn)."""
    if not rows15 or len(rows15) < 40:
        return None, None
    v = [r[5] for r in rows15]
    base = sum(v[-34:-2]) / 32
    ratio = (v[-1] + v[-2]) / 2 / base if base else 0
    return ratio, rows15[-1][4] > rows15[-1][3]


def signal(rows, trending=False, rows15=None):
    """rows = lukkede 1 t-lys, rows15 = lukkede 15-min lys (volumen og retning). -> (ok, stop %, tekst)."""
    if len(rows) < 80:
        return False, 0, ""
    c = [r[4] for r in rows]
    v = [r[5] for r in rows]
    e20, e50 = MJ.ema(c, 20), MJ.ema(c, 50)
    r14 = MJ.rsi(c)[-1]
    ch24 = (c[-1] / c[-25] - 1) * 100
    over = (c[-1] / e20[-1] - 1) * 100
    vr, green = vol15(rows15)
    if vr is None:      # ingen 15-min lys: brug de seneste 3 timer
        vol3 = sum(v[-3:])
        base = sum(v[-51:-3]) / 16 if len(v) >= 51 else 0
        vr, green = (vol3 / base if base else 0), c[-1] > rows[-1][3]
    checks = (("ingen optrend (20/50 EMA)", e20[-1] > e50[-1] and e50[-1] > e50[-6]),
              ("under 20 EMA", c[-1] > e20[-1]),
              (f"{over:.1f} % over 20 EMA (for strakt)", over <= 6),
              (f"24t {ch24:+.1f} %", (4 <= ch24 <= 30) or (trending and 2 <= ch24 <= 30)),
              (f"RSI {r14:.0f}", 55 <= r14 <= 78),
              ("seneste kvarter rødt", green),
              (f"volumen 15 min {vr:.1f}x", vr >= 1.5))
    fails = [n for n, good in checks if not good]
    ok = not fails
    stop = min(8.0, max(2.5, 2 * MJ.atr_pct(rows)))
    txt = (f"optrend på 1 t (20 EMA over stigende 50 EMA), 24t {ch24:+.1f} %, RSI {r14:.0f}, "
           f"volumen de seneste 15 min {vr:.1f}x normalen, {over:.1f} % over 20 EMA" + (", trending hos Chefen" if trending else ""))
    return ok, stop, (txt if ok else "nej: " + ", ".join(fails))


def exit_step(pos, px, t=None):
    """-> ('half'|'close'|None, grund). Opdaterer stop og top."""
    e, sl = pos["entry_price"], pos["sl_used"]
    if pos.get("side") == "short":
        return _exit_short(pos, px, t)
    pos["max_price"] = max(pos["max_price"], px)
    gain = (px / e - 1) * 100
    peak = (pos["max_price"] / e - 1) * 100
    stop_px = pos.get("stop_px") or e * (1 - sl / 100)
    if px <= stop_px:
        if pos.get("trail_on"):
            return "close", f"trailing-stop (top +{peak:.1f} %, solgt {gain:+.1f} %)"
        if pos.get("tp1_done"):
            return "close", "breakeven-stop efter halvt salg"
        return "close", f"stop -{sl:.1f} % = 1R"
    act = None
    if not pos.get("tp1_done") and gain >= sl:
        pos["tp1_done"] = True
        stop_px = max(stop_px, e * (1 + MJ.COST_RT / 100))
        act = ("half", f"halvt salg ved +{gain:.1f} % (1R), stop til breakeven")
    if peak >= 0.6 * sl:
        trail = max(1.5, min(sl, peak * 0.35))
        t = pos["max_price"] * (1 - trail / 100)
        if t > stop_px:
            stop_px = t
            pos["trail_on"] = True
    pos["stop_px"] = stop_px
    if act:
        return act
    if (t or now()) - pos["opened"] > TIME_H * 3600:
        return "close", f"{TIME_H} timer gået"
    return None, ""


def _exit_short(pos, px, t=None):
    """Spejlvendt exit for en vendt (short) alt-handel."""
    e, sl = pos["entry_price"], pos["sl_used"]
    pos["min_price"] = min(pos.get("min_price", px), px)
    gain = (e / px - 1) * 100 if px else 0
    peak = (e / pos["min_price"] - 1) * 100
    stop_px = pos.get("stop_px") or e * (1 + sl / 100)
    if px >= stop_px:
        if pos.get("trail_on"):
            return "close", f"trailing-stop (bund {-peak:.1f} %, lukket {gain:+.1f} %)"
        if pos.get("tp1_done"):
            return "close", "breakeven-stop efter halvt salg"
        return "close", f"stop +{sl:.1f} % = 1R"
    act = None
    if not pos.get("tp1_done") and gain >= sl:
        pos["tp1_done"] = True
        stop_px = min(stop_px, e * (1 - MJ.COST_RT / 100))
        act = ("half", f"halvt lukket ved {gain:+.1f} % (1R), stop til breakeven")
    if peak >= 0.6 * sl:
        trail = max(1.5, min(sl, peak * 0.35))
        tt = pos["min_price"] * (1 + trail / 100)
        if tt < stop_px:
            stop_px = tt
            pos["trail_on"] = True
    pos["stop_px"] = stop_px
    if act:
        return act
    if (t or now()) - pos["opened"] > TIME_H * 3600:
        return "close", f"{TIME_H} timer gået"
    return None, ""


# ---------------- handel ----------------
def _half(st, acct, pos, px, why):
    q = pos["qty"] * 0.5
    if pos.get("side") == "short":
        gross = max(0.0, q * (2 * pos["entry_price"] - px * (1 + MJ.SLIP / 100)))
    else:
        gross = q * px * (1 - MJ.SLIP / 100)
    fee = gross * MJ.FEE / 100
    acct["cash"] += gross - fee
    acct["fees_paid"] += fee
    acct["slip_cost"] += q * px * MJ.SLIP / 100
    pos["proceeds"] += gross - fee
    pos["qty"] -= q
    pos.setdefault("partials", []).append({"ts": round(now()), "px": px, "frac": 0.5, "why": why})
    pos["cost_open"] = pos["cost_open"] * 0.5
    logger.event("SAMLET", f"DELSALG {pos['symbol']} [{LABEL}] 50 % ved {px:g} | {why}")


def _fetch(sym):
    return MJ.candles(prod(sym), gran=GRAN, n=150)


def tick(st, acct, eq, budget, size_mult, samlet_mod, entries_ok, trending):
    """Exits hvert minut for åbne alts; entries på en roterende del af listen. -> (opens, closes, brugt)."""
    b = box(st)
    t = now()
    opens, closes, used = [], [], 0.0
    off = b.setdefault("off", {})
    for k in [k for k, v in off.items() if v < t]:
        del off[k]
    mine = [p for p in acct["positions"] if p.get("arm") == SID]
    # exits
    for p in mine:
        try:
            rows = _fetch(p["token"])
        except Exception as exc:  # noqa
            logger.event("SAMLET", f"Coinbase {p['token']}: {str(exc)[:60]}")
            continue
        if not rows:
            continue
        px = rows[-1][4]
        p["last_price"] = px
        p["min_price"] = min(p["min_price"], px)
        kind, why = exit_step(p, px)
        if kind == "half":
            _half(st, acct, p, px, why)
        elif kind == "close":
            pnl, pct = MJ._close(st, acct, p, px, why, samlet_mod)
            closes.append({"sym": p["symbol"], "strat": SID, "pnl": round(pnl, 2), "pct": round(pct, 2), "why": why})
    if not entries_ok or budget < 10:
        return opens, closes, used
    held = {p["token"] for p in acct["positions"] if p.get("arm") == SID}
    if len(held) >= MAX_OPEN:
        return opens, closes, used
    pool = [s for s in UNIVERSE if s not in off and s not in held]
    hot = [s for s in pool if s in trending][:3]
    cur = b.get("cursor", 0) % max(len(pool), 1)
    rot = [pool[(cur + i) % len(pool)] for i in range(min(PER_TICK, len(pool)))]
    b["cursor"] = cur + PER_TICK
    watch = b.setdefault("watch", {})
    for sym in dict.fromkeys(hot + rot):
        try:
            rows = _fetch(sym)
        except Exception as exc:  # noqa
            if "404" in str(exc) or "400" in str(exc) or "NotFound" in str(exc):
                off[sym] = t + 24 * 3600       # Coinbase har den ikke
            continue
        if len(rows) < 80:
            off[sym] = t + 6 * 3600
            continue
        # Kun lukkede timer (det løbende lys har halv volumen og er ofte "rødt"); købet sker til kursen nu.
        try:
            r15 = MJ.candles(prod(sym), gran=900, n=60)[:-1]
        except Exception:  # noqa
            r15 = None
        ok, stop, txt = signal(rows[:-1], sym in trending, r15)
        watch[sym] = {"ts": round(t), "ok": ok, "px": rows[-1][4], "why": txt[:120],
                      "ch24": round((rows[-1][4] / rows[-25][4] - 1) * 100, 1)}
        if not ok or not tuning.cooldown_ok(st, SID, sym):
            continue
        if sum(1 for p in acct["positions"] if p.get("arm") == SID) >= MAX_OPEN:
            break
        usd = min(eq * 1.0 / 100 / (stop / 100) * size_mult, eq * MAX_POS_PCT / 100, budget - used, acct["cash"] - 5)
        if usd < 10 or len(acct["positions"]) >= getattr(samlet_mod, "MAX_OPEN", 10):
            continue
        px = rows[-1][4]
        reason = (f"[{LABEL}] {sym}: {txt}. Stop -{stop:.1f} % (2x ATR) = 1R, halvt salg ved +{stop:.1f} %, "
                  f"trailing fra +{0.6 * stop:.1f} %, højst {TIME_H} t. Coinbase {prod(sym)}.")
        feat = {"px": px, "h24": round((px / rows[-25][4] - 1) * 100, 2), "h1": round((px / rows[-2][4] - 1) * 100, 2)}
        if r15 and len(r15) > 2:
            feat["m5"] = round((px / r15[-1][4] - 1) * 100, 2)     # siden sidste lukkede kvarter
            feat["vr"] = round(vol15(r15)[0] or 0, 2)
        pos = MJ._open(acct, sym, px, usd, SID, reason, risk=stop, st=st, target_pct=2 * stop, feat=feat)
        if not pos:
            continue
        pos["url"] = f"https://www.coinbase.com/advanced-trade/spot/{prod(sym)}"
        used += pos["cost"]
        opens.append({"sym": sym, "strat": SID, "size": pos["cost"], "why": reason})
    return opens, closes, used
