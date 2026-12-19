"""Kryptobot v1: agenterne og papirhandlen. Reglerne ligger i rules.py (de samme som backtesten bruger).

Dataagenten   henter Hyperliquids 4t-lys, funding og priser.
Trend         foreslår long/short, når alle tre trendmål er enige; lukker når flertallet vender.
Carry         foreslår long spot + short perp, når funding er høj og stabil.
Skeptikeren   afviser gamle data og trængte handler, venter ét lys efter et voldsomt hop.
Risiko        regner størrelsen (0,75 % risiko), holder lofterne og tabsgrænserne.
Udføreren     papirhandel med gebyr, slippage og funding hver time.
Revisoren     obduktion af hvert tab, kontrol hver 6. time: halverer eller parkerer en strategi, der holder op med at virke.
Forskeren     The Hive og Strategens BTC/ETH-metoder kører kun i skyggen.
"""
import json
import time
from pathlib import Path

from .. import logger
from . import hl, rules as R

ROOT = Path(__file__).resolve().parents[2]
GATE_FILE = ROOT / "backtest" / "v1.json"
START = 500.0                       # ejeren 8/12: startpuljen er $500
BAR = 14400
REVIEW_EVERY = 6 * 3600
LABEL = {"trend": "Trend", "carry": "Carry"}


def now():
    return time.time()


def box(st):
    return st["v1"]


def new_box(n):
    t = round(now())
    return {"round": n, "start": t, "cash": START, "peak": START, "positions": [], "closed": [], "log": [],
            "bars": {}, "next_bar": {}, "cool": {}, "wait": {}, "fund": {}, "fund_ts": 0, "accr_ts": t,
            "day": {"d": _day(t), "eq": START}, "paused_until": 0, "halted": False, "size": {"trend": 1.0, "carry": 1.0},
            "review_ts": t, "curve": [[t, START]], "next_id": 1, "skeptic": {"godkendt": 0, "vent": 0, "afvist": 0},
            "last": {}, "errors": []}


def _day(t):
    return time.strftime("%Y-%m-%d", time.gmtime(t + 3600))


def say(st, agent, text, kind="info"):
    b = box(st)
    b["log"].append({"ts": round(now()), "agent": agent, "text": str(text)[:300], "kind": kind})
    del b["log"][:-250]
    logger.event("V1", f"[{agent}] {text}")


# ---------------------------------------------------------------- port fra backtesten
def gate():
    try:
        return json.loads(GATE_FILE.read_text())
    except Exception:  # noqa
        return {}


def base_size(strat, st=None):
    """Fuld størrelse når backtesten er bestået - eller når 30+ live-handler har PF >= 1,3 (bevist live)."""
    g = (gate().get(strat) or {})
    if g.get("pass"):
        return 1.0
    if st is not None:
        rs = (((st.get("v1") or {}).get("results") or {}).get(strat) or [])[-30:]
        if len(rs) >= 30 and R.pf(rs) >= 1.3:
            return 1.0
    return 0.25


def size_mult(st, strat):
    return base_size(strat, st) * float(box(st)["size"].get(strat, 1.0))


# ---------------------------------------------------------------- konto
def pos_pnl(p, px):
    if p["strat"] == "carry":
        return 0.0                      # long spot + short perp: kursen udligner sig selv
    return p["qty"] * ((px - p["entry"]) if p["side"] == "long" else (p["entry"] - px))


def equity(st, marks):
    b = box(st)
    return b["cash"] + sum(p["notional"] + pos_pnl(p, marks.get(p["coin"], p["last"])) for p in b["positions"])


def exposure(st, marks):
    gross = net = 0.0
    for p in box(st)["positions"]:
        if p["strat"] == "carry":
            continue
        v = p["qty"] * marks.get(p["coin"], p["last"])
        gross += v
        net += v if p["side"] == "long" else -v
    return gross, net


def open_pos(st, strat, coin, side, px, notional, stop, a, why, risk_usd):
    b = box(st)
    cost_pct = R.PERP_COST + (R.SPOT_COST if strat == "carry" else 0)
    cost = notional * cost_pct / 100
    if notional + cost > b["cash"]:
        return None
    b["cash"] -= notional + cost
    p = {"id": b["next_id"], "strat": strat, "coin": coin, "side": side, "entry": px, "qty": notional / px,
         "notional": notional, "stop": stop, "atr": a, "best": px, "last": px, "opened": round(now()),
         "fees": round(cost, 4), "funding": 0.0, "why": why, "risk_usd": risk_usd}
    b["next_id"] += 1
    b["positions"].append(p)
    return p


def close_pos(st, p, px, why):
    b = box(st)
    cost_pct = R.PERP_COST + (R.SPOT_COST if p["strat"] == "carry" else 0)
    cost = p["notional"] * cost_pct / 100
    pnl_px = pos_pnl(p, px)
    b["cash"] += p["notional"] + pnl_px - cost
    total = pnl_px - cost - p["fees"] + p["funding"]
    r = total / max(p["risk_usd"], 0.01)
    b["positions"] = [x for x in b["positions"] if x["id"] != p["id"]]
    row = {"id": p["id"], "strat": p["strat"], "coin": p["coin"], "side": p["side"], "entry": p["entry"], "exit": px,
           "notional": round(p["notional"], 2), "pnl": round(total, 2), "pct": round(total / p["notional"] * 100, 2),
           "r": round(r, 2), "fees": round(p["fees"] + cost, 3), "funding": round(p["funding"], 3),
           "opened": p["opened"], "closed": round(now()), "why": p["why"], "exit_why": why,
           "best": p["best"]}
    b["closed"].append(row)
    del b["closed"][:-400]
    b.setdefault("results", {}).setdefault(p["strat"], []).append(round(r, 2))
    held = (now() - p["opened"]) / 3600
    say(st, "Udføreren", f"LUK {p['side']} {p['coin']} ({LABEL[p['strat']]}): {total:+.2f} $ = {r:+.2f}R efter "
                         f"{held:.0f} t. {why}.", "luk")
    if r < 0:
        _postmortem(st, p, row, held)
    return row


def _postmortem(st, p, row, held):
    """Revisorens obduktion: hvad var antagelsen, hvad skete der."""
    best_pct = ((p["best"] / p["entry"] - 1) * 100) * (1 if p["side"] == "long" else -1)
    if p["strat"] == "carry":
        txt = f"funding faldt, før den dækkede omkostningerne ({row['funding']:+.2f} $ funding mod {row['fees']:.2f} $ gebyr)"
    elif best_pct < 0.5 and held < 12:
        txt = "trenden fortsatte ikke efter indgangen - typisk et sidelæns marked"
    elif best_pct >= 2:
        txt = f"handlen var +{best_pct:.1f} % på det bedste, men trailing-stoppet gav det tilbage"
    else:
        txt = "trenden vendte, før den kom i gang"
    say(st, "Revisoren", f"Obduktion {p['coin']} {row['r']:+.2f}R: {txt}.", "obduktion")


# ---------------------------------------------------------------- funding
def accrue(st, ctx):
    """Funding hver time: longs betaler positiv rente, shorts modtager. Carry er short perp og modtager."""
    b = box(st)
    t = now()
    hours = max(0.0, (t - b.get("accr_ts", t)) / 3600)
    b["accr_ts"] = t
    if hours <= 0:
        return
    for p in b["positions"]:
        rate = (ctx.get(p["coin"]) or {}).get("funding", 0.0)
        v = p["notional"] if p["strat"] == "carry" else p["qty"] * p["last"]
        sign = 1 if (p["strat"] == "carry" or p["side"] == "short") else -1
        amt = sign * rate * v * hours
        p["funding"] = p.get("funding", 0.0) + amt
        b["cash"] += amt


def sample_funding(st, ctx):
    """Én funding-måling i timen pr. mønt (til Carry's 24-timers snit)."""
    b = box(st)
    t = now()
    if t - b.get("fund_ts", 0) < 3600:
        return
    b["fund_ts"] = t
    for coin, c in ctx.items():
        if coin in R.COINS or c["vol"] >= R.CARRY_MIN_VOL:
            h = b["fund"].setdefault(coin, [])
            h.append(round(c["funding"], 9))
            del h[:-48]
    for coin in [k for k in b["fund"] if k not in ctx]:
        del b["fund"][coin]


def seed_funding(st, ctx):
    """Første gang: hent 24 timers funding-historik for de mønter, der kan blive Carry-kandidater."""
    b = box(st)
    if b.get("fund_seeded"):
        return
    b["fund_seeded"] = True
    cands = [k for k, c in ctx.items() if (k in R.COINS or c["vol"] >= R.CARRY_MIN_VOL)]
    start = int((now() - 26 * 3600) * 1000)
    for coin in cands[:40]:
        try:
            h = hl.funding_history(coin, start)
            b["fund"][coin] = [round(x[1], 9) for x in h][-24:]
        except Exception:  # noqa
            continue


def avg24(st, coin):
    h = box(st)["fund"].get(coin) or []
    return sum(h[-24:]) / len(h[-24:]) if len(h) >= 12 else None


# ---------------------------------------------------------------- Trend
def trend_bars(st, ctx, eq, entries_ok, marks):
    b = box(st)
    t = now()
    for coin in R.COINS:
        if t < b["next_bar"].get(coin, 0) or coin not in ctx:
            continue
        try:
            rows = hl.candles(coin, "4h", n=600)
        except Exception as exc:  # noqa
            b["errors"] = [f"{coin}: {str(exc)[:80]}"]
            continue
        closed = [r for r in rows if r[0] + BAR <= t]
        if len(closed) < R.MIN_BARS:
            b["next_bar"][coin] = t + 3600
            continue
        last_t = closed[-1][0]
        b["next_bar"][coin] = last_t + 2 * BAR + 60          # næste lys lukker
        if b["bars"].get(coin) == last_t:
            continue
        b["bars"][coin] = last_t
        a = R.atr(closed)
        c_last = closed[-1][4]
        sig, _a, txt = R.trend_entry(closed)
        b["last"][coin] = {"ts": round(t), "score": round(R.trend_score([r[4] for r in closed]), 2), "sig": sig,
                           "px": c_last, "atrPct": round(a / c_last * 100, 2)}
        # åbne positioner: trailing-stop følger lukkekursen, exit når flertallet vender
        for p in [p for p in b["positions"] if p["strat"] == "trend" and p["coin"] == coin]:
            p["atr"] = a
            if (p["side"] == "long" and c_last > p["best"]) or (p["side"] == "short" and c_last < p["best"]):
                p["best"] = c_last
            ns = R.chandelier(p["best"], a, p["side"])
            p["stop"] = max(p["stop"], ns) if p["side"] == "long" else min(p["stop"], ns)
            why = R.trend_exit_signal(closed, p["side"])
            if why:
                close_pos(st, p, marks.get(coin, c_last), why)
        # ny indgang
        if not sig or not entries_ok:
            b["wait"].pop(coin, None)
            continue
        if any(p["coin"] == coin and p["strat"] == "trend" for p in b["positions"]):
            continue
        if b["cool"].get(f"{coin}|{sig}", 0) > t:
            continue
        same = sum(1 for p in b["positions"] if p["strat"] == "trend" and p["side"] == sig)
        if same >= R.MAX_SAME_DIR:
            b["last"][coin]["blocked"] = f"allerede {same} {sig}-positioner"
            continue
        verdict, swhy = R.skeptic(closed, sig, (ctx.get(coin) or {}).get("funding"), t)
        if verdict == "vent" and b["wait"].get(coin) != sig:
            b["wait"][coin] = sig
            b["skeptic"]["vent"] += 1
            say(st, "Skeptikeren", f"{sig} {coin}: {swhy}.", "skeptiker")
            continue
        if verdict == "afvist":
            b["skeptic"]["afvist"] += 1
            say(st, "Skeptikeren", f"Afviser {sig} {coin}: {swhy}.", "skeptiker")
            continue
        b["skeptic"]["godkendt"] += 1
        b["wait"].pop(coin, None)
        px = marks.get(coin, c_last)
        mult = size_mult(st, "trend")
        if mult <= 0:
            continue
        notional = R.trend_size(eq, px, a, mult)
        gross, net = exposure(st, marks)
        room_g = eq * R.MAX_GROSS_PCT / 100 - gross
        room_n = eq * R.MAX_NET_PCT / 100 - (net if sig == "long" else -net)
        want = notional
        notional = min(notional, room_g, room_n, b["cash"] * 0.98)
        if notional < 5:
            say(st, "Risiko", f"Ingen plads til {sig} {coin}: " + ("lofterne er nået." if want >= 5 else
                f"positionen ville kun blive {want:.2f} $."), "risiko")
            continue
        stop = R.chandelier(px, a, sig)
        risk_usd = notional * abs(px - stop) / px
        why = (f"[Trend] {sig} {coin}: {txt}. Stop {R.STOP_ATR:g} x ATR ({abs(px - stop) / px * 100:.1f} %) "
               f"følger kursen; ud når flertallet af trendmålene vender. Risiko {risk_usd:.2f} $ "
               f"({R.RISK_PCT:g} % x størrelse {mult:g}). Skeptikeren: {swhy}.")
        p = open_pos(st, "trend", coin, sig, px, notional, stop, a, why, risk_usd)
        if p:
            say(st, "Udføreren", f"KØB {sig} {coin} for {notional:.0f} $ til {px:g}. {txt}.", "køb")


def trend_stops(st, marks):
    """Stop tjekkes hvert minut på markprisen."""
    b = box(st)
    t = now()
    for p in list(b["positions"]):
        if p["strat"] != "trend":
            continue
        px = marks.get(p["coin"])
        if not px:
            continue
        hit = px <= p["stop"] if p["side"] == "long" else px >= p["stop"]
        if hit:
            close_pos(st, p, px, f"stop ramt ({p['stop']:g})")
            b["cool"][f"{p['coin']}|{p['side']}"] = t + R.COOL_BARS * BAR


# ---------------------------------------------------------------- Carry
def carry(st, ctx, eq, entries_ok):
    b = box(st)
    t = now()
    if t - b.get("carry_ts", 0) < 3600:
        return
    b["carry_ts"] = t
    for p in [p for p in b["positions"] if p["strat"] == "carry"]:
        a = avg24(st, p["coin"])
        days = (t - p["opened"]) / 86400
        if a is not None and R.apr(a) < R.CARRY_OUT_APR:
            close_pos(st, p, p["last"], f"funding faldt til {R.apr(a):.1f} % om året")
        elif days > R.CARRY_DAYS:
            close_pos(st, p, p["last"], f"{R.CARRY_DAYS} dage gået")
    if not entries_ok:
        return
    mine = [p for p in b["positions"] if p["strat"] == "carry"]
    if len(mine) >= R.CARRY_MAX:
        return
    mult = size_mult(st, "carry")
    if mult <= 0:
        return
    cands = []
    for coin, c in ctx.items():
        if c["vol"] < R.CARRY_MIN_VOL and coin not in R.COINS:
            continue
        a = avg24(st, coin)
        if a is None or any(p["coin"] == coin for p in mine):
            continue
        if R.apr(a) >= R.CARRY_IN_APR and R.apr(c["funding"]) >= R.CARRY_NOW_APR:
            cands.append((R.apr(a), coin, c))
    for a_apr, coin, c in sorted(cands, reverse=True)[:R.CARRY_MAX - len(mine)]:
        notional = min(eq * R.CARRY_POS_PCT / 100 * mult, b["cash"] * 0.98)
        if notional < 5:
            break
        cost = notional * 2 * (R.PERP_COST + R.SPOT_COST) / 100
        days_be = cost / (notional * a_apr / 100 / 365)
        why = (f"[Carry] long spot + short perp {coin}: funding {a_apr:.0f} % om året de seneste 24 t "
               f"(nu {R.apr(c['funding']):.0f} %). Prisneutral. Omkostninger {cost:.2f} $ tjenes ind på ca. "
               f"{days_be:.0f} dage. Ud under {R.CARRY_OUT_APR:g} % eller efter {R.CARRY_DAYS} dage.")
        p = open_pos(st, "carry", coin, "neutral", c["mark"], notional, 0.0, 0.0, why, notional * 0.01)
        if p:
            say(st, "Udføreren", f"CARRY {coin} for {notional:.0f} $: {a_apr:.0f} % funding om året.", "køb")


# ---------------------------------------------------------------- Revisoren
def review(st):
    b = box(st)
    t = now()
    if t - b.get("review_ts", 0) < REVIEW_EVERY:
        return
    b["review_ts"] = t
    res = b.get("results") or {}
    lines = []
    for strat in ("trend", "carry"):
        rs = (res.get(strat) or [])[-30:]
        cur = b["size"].get(strat, 1.0)
        new = cur
        if len(rs) >= 10:
            f = R.pf(rs)
            if len(rs) >= 20 and f < 0.8:      # chef 19/12: parkér ved 20+ handler og PF < 0,8 (drejebogen)
                new = 0.0
            elif f < 0.9:
                new = max(0.25, cur * 0.5)
            elif f >= 1.3:
                new = 1.0
            lines.append(f"{LABEL[strat]} PF {f:.2f} på {len(rs)} handler")
        if new != cur:
            b["size"][strat] = new
            say(st, "Revisoren", f"{LABEL[strat]}: størrelse {cur:g} -> {new:g}"
                                 + (" (i skyggen)" if new == 0 else ""), "juster")
    eq = b.get("eq", START)
    say(st, "Revisoren", f"Status: kasse {eq:.2f} $ ({(eq / START - 1) * 100:+.2f} %), "
                         f"{len(b['positions'])} åbne, {len(b['closed'])} lukkede. " + "; ".join(lines), "rapport")


# ---------------------------------------------------------------- tick
def tick(st):
    b = box(st)
    t = now()
    try:
        ctx = hl.contexts()
        b["errors"] = []
    except Exception as exc:  # noqa
        b["errors"] = [f"Hyperliquid: {str(exc)[:100]}"]
        say(st, "Dataagenten", f"Hyperliquid svarer ikke: {str(exc)[:80]}", "fejl")
        return
    marks = {k: v["mark"] for k, v in ctx.items() if v["mark"] > 0}
    for p in b["positions"]:
        p["last"] = marks.get(p["coin"], p["last"])
    seed_funding(st, ctx)
    sample_funding(st, ctx)
    accrue(st, ctx)
    eq = equity(st, marks)
    b["peak"] = max(b["peak"], eq)
    # tabsgrænser
    if _day(t) != b["day"]["d"]:
        b["day"] = {"d": _day(t), "eq": eq}
    dd = (b["peak"] - eq) / b["peak"] * 100
    if not b["halted"] and dd >= R.DD_STOP_PCT:
        b["halted"] = True
        for p in list(b["positions"]):
            close_pos(st, p, marks.get(p["coin"], p["last"]), f"rundens tabsgrænse: -{dd:.1f} % fra toppen")
        say(st, "Risiko", f"STOP: kassen er {dd:.1f} % under toppen. Alt er lukket; botten venter på ejeren.", "stop")
    day_loss = (b["day"]["eq"] - eq) / b["day"]["eq"] * 100
    if day_loss >= R.DAY_LOSS_PCT and t >= b["paused_until"]:
        b["paused_until"] = t + 86400
        say(st, "Risiko", f"Dagens tab {day_loss:.1f} %: ingen nye handler i 24 timer.", "stop")
    entries_ok = not b["halted"] and t >= b["paused_until"]
    trend_stops(st, marks)
    trend_bars(st, ctx, eq, entries_ok, marks)
    carry(st, ctx, eq, entries_ok)
    eq = equity(st, marks)
    b["eq"] = round(eq, 2)
    if t - b["curve"][-1][0] >= 600:
        b["curve"].append([round(t), round(eq, 2)])
        del b["curve"][:-2000]
    review(st)
    _research(st)
    logger.event("TICK", f"#{st.get('ticks', 0)} v1 kasse ${eq:.2f} | {len(b['positions'])} åbne | "
                         f"{'STOP' if b['halted'] else 'pause' if t < b['paused_until'] else 'aktiv'}")


def _research(st):
    """Forskeren: The Hive og Strategens BTC/ETH-metoder kører kun i skyggen."""
    b = box(st)
    t = now()
    try:
        from .. import hive
        dummy = {"positions": [], "cash": 0.0}
        hive.box(st)["live"] = False
        hive.tick(st, dummy, 0.0, 0.0, None, False)
        hive.box(st)["live"] = False
    except Exception as exc:  # noqa
        logger.event("V1", f"Forskeren (Hive) sprang over: {str(exc)[:80]}")
    if t - b.get("lab_ts", 0) < 900:
        return
    b["lab_ts"] = t
    try:
        from .. import strateg
        rows = {c: hl.candles(c, "15m", n=160) for c in ("BTC", "ETH", "SOL")}
        strateg.shadow(st, {}, rows)
        for m in strateg.box(st)["methods"].values():
            m["state"] = "test"                       # i v1 går laboratoriet aldrig live af sig selv
    except Exception as exc:  # noqa
        logger.event("V1", f"Forskeren (lab) sprang over: {str(exc)[:80]}")
