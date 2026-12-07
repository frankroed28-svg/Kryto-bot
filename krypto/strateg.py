"""STRATEGEN: agenten, der kun tænker på strategier (papirpenge).

* Har et laboratorium med kendte trading-metoder fra litteraturen (breakout, Bollinger, RSI-2, MACD,
  volumen-udbrud, breakdown-short og tre memecoin-metoder).
* Afprøver dem i skyggehandel på live-data: hver metode tager virtuelle handler med stop, mål og tidsgrænse,
  og hver handel måles i R efter omkostninger. Ingen penge i spil.
* Søger på nettet (Google News-søgninger + Chefens medier) efter trading-metoder: metoder, der omtales,
  testes med lidt lavere krav; metoder, der omtales men mangler i laboratoriet, kommer på ønskelisten.
* Når en metode består (mindst 15 handler, PF >= 1,3 og plus i alt), spørger Strategen Chefen. Chefen godkender,
  medmindre nyhederne og markedet taler imod. Så handler metoden for alvor (papir) med halv størrelse.
  Taber den live (8+ handler og under -3R), sender Strategen den tilbage i laboratoriet.
* Holder øje med de faste strategier og foreslår justeringer i forummet.
"""
import time
import xml.etree.ElementTree as ET
from types import SimpleNamespace

from . import forum, logger, majors as MJ, tuning

PASS_N, PASS_PF = 15, 1.3
DROP_N, DROP_R = 8, -3.0
LIVE_RISK = 0.5            # % af egenkapital pr. live lab-handel (halv af de faste strategier)
LIVE_MAX_PCT = 15.0
LAB_W = 0.15               # andel af humør-loftet, en live meme-metode må bruge
MEME_COST = 2.0            # % omkostning pr. meme-handel (gebyr + slippage, begge veje)
SEARCH_EVERY = 60 * 60
REPORT_EVERY = 2 * 3600
GNEWS = "https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en"
QUERIES = ("crypto trading strategy", "bitcoin technical analysis", "memecoin trading strategy",
           "crypto breakout strategy", "crypto mean reversion")

# id: label, type, kort beskrivelse, nøgleord på nettet
METHODS = {
    "lab_donchian": ("Donchian-breakout", "cex", "Køb når 15m-lukket bryder over 20-lysets top i stigende 50 EMA; stop 1,5x ATR, mål 2R",
                     ("breakout", "donchian", "turtle", "all-time high", "resistance")),
    "lab_bollinger": ("Bollinger-rebound", "cex", "Køb når kursen lukker tilbage over nederste Bollinger-bånd; stop 1,5x ATR, mål 1,5R",
                      ("bollinger", "mean reversion", "oversold", "support", "bounce")),
    "lab_rsi2": ("RSI-2 dyk", "cex", "I optrend (over 100 EMA): køb når RSI(2) < 10; stop 2x ATR, mål 1,5R",
                 ("rsi", "dip", "buy the dip", "oversold")),
    "lab_macd": ("MACD-kryds", "cex", "Køb når MACD krydser over signallinjen over 50 EMA; stop 1,5x ATR, mål 2R",
                 ("macd", "momentum", "golden cross", "crossover")),
    "lab_volbreak": ("Volumen-udbrud", "cex", "Køb når volumen er 3x normalen og lyset lukker +0,5 % over 20 EMA; stop 1,5x ATR, mål 2R",
                     ("volume", "whale", "inflow", "accumulation")),
    "lab_breakdown": ("Breakdown-short", "cex", "Short når 15m-lukket bryder under 20-lysets bund i faldende 50 EMA; stop 1,5x ATR, mål 2R",
                      ("breakdown", "short", "bear", "sell-off", "liquidation", "crash")),
    "lab_meme_vol": ("Meme volumen-eksplosion", "meme", "Memecoin: 5m-volumen 3x normalen, 5m +0,5-5 %, flere køb end salg; stop 7 %, mål 14 %, 90 min",
                     ("memecoin", "meme coin", "volume", "pump", "viral")),
    "lab_meme_launch": ("Meme ny lancering", "meme", "Memecoin 1-6 timer gammel, 1t +10 % og stadig stigende, pulje mindst $40k; stop 8 %, mål 16 %, 2 t",
                        ("launch", "pump.fun", "new token", "presale", "airdrop")),
    "lab_meme_climb": ("Meme rolig klatrer", "meme", "Memecoin i rolig optrend: 1t +2-8 %, 24t +10-60 %, 5m 0-1,5 %; stop 5 %, mål 10 %, 4 t",
                       ("trend", "uptrend", "steady", "higher lows")),
}
HOST = "mellem"            # live meme-metoder låner rug-tjek og exit-regler fra Mellem-pool-trend
WISH = ("ichimoku", "fibonacci", "vwap", "elliott", "order block", "liquidity sweep", "stochastic", "supertrend",
        "parabolic sar", "heikin", "copy trading", "smart money", "wyckoff", "pivot point", "keltner", "obv",
        "arbitrage", "market making", "sniper")

LABELS = {k: v[0] for k, v in METHODS.items()}


def now():
    return time.time()


def box(st):
    b = st.setdefault("strateg", {})
    b.setdefault("methods", {})
    for k in METHODS:
        b["methods"].setdefault(k, {"n": 0, "wins": 0, "sumR": 0.0, "gw": 0.0, "gl": 0.0, "state": "test",
                                    "live": {"n": 0, "sumR": 0.0}, "last": [], "interest": 0.0})
    b.setdefault("open", [])
    b.setdefault("bars", {})
    b.setdefault("recent", {})
    b.setdefault("meta", {})
    b.setdefault("wish", {})
    return b


def pf(m):
    return (m["gw"] / m["gl"]) if m["gl"] > 0 else (99.0 if m["gw"] > 0 else 0.0)


# ---------------------------------------------------------------- registrering (hvert tick)
def register(st, cfg):
    """Live meme-metoder (og dem med åbne positioner) får en 'arm', så samlet kan købe og sælge dem."""
    b = box(st)
    arms = cfg.arms or {}
    host = arms.get(HOST)
    if host is None:
        return
    held = {p.get("arm") for a in st.get("accounts", {}).values() for p in a.get("positions", [])}
    for k, (label, typ, desc, _kw) in METHODS.items():
        if typ != "meme" or not (b["methods"][k]["state"] == "live" or k in held):
            continue
        sl, tp, mins = MEME_RULES[k][1:]
        d = dict(vars(host))
        d.update({"name": k, "label": label, "desc": desc, "sl_pct": sl, "sl_cap": sl, "assumed_stop_loss_pct": sl,
                  "tp1_pct": 2 * sl, "trail_act_pct": sl, "time_stop_min": mins, "stale_min": max(30, mins // 2),
                  "max_open": 2})
        arms[k] = SimpleNamespace(**d)
    MJ.STRATS.update({k: {"label": v[0], "desc": v[2], "risk": 2.0} for k, v in METHODS.items() if v[1] == "cex"})


def live_meme(st):
    b = box(st)
    return [k for k, v in METHODS.items() if v[1] == "meme" and b["methods"][k]["state"] == "live"]


# ---------------------------------------------------------------- signaler
def _bb(closes, n=20, k=2.0):
    w = closes[-n:]
    mu = sum(w) / n
    sd = (sum((x - mu) ** 2 for x in w) / n) ** 0.5
    return mu - k * sd, mu, mu + k * sd


def cex_signal(mid, rows):
    """rows = lukkede 15m-lys. -> (side, stop %, mål i R, tekst) eller None."""
    if len(rows) < 110:
        return None
    c = [r[4] for r in rows]
    atr = MJ.atr_pct(rows)
    e20, e50 = MJ.ema(c, 20), MJ.ema(c, 50)
    if mid == "lab_donchian":
        top = max(r[2] for r in rows[-21:-1])
        if c[-1] > top and e50[-1] > e50[-6]:
            return "long", 1.5 * atr, 2.0, f"lukkede over 20-lysets top {top:,.2f}, 50 EMA stiger"
    elif mid == "lab_bollinger":
        lo_prev = _bb(c[:-1])[0]
        lo, mu, _hi = _bb(c)
        if c[-2] < lo_prev and c[-1] > lo:
            return "long", 1.5 * atr, 1.5, f"lukkede tilbage over nederste Bollinger-bånd ({lo:,.2f})"
    elif mid == "lab_rsi2":
        r2 = MJ.rsi(c, 2)[-1]
        if c[-1] > MJ.ema(c, 100)[-1] and r2 < 10:
            return "long", 2.0 * atr, 1.5, f"RSI(2) {r2:.0f} i optrend over 100 EMA"
    elif mid == "lab_macd":
        e12, e26 = MJ.ema(c, 12), MJ.ema(c, 26)
        macd = [a - b for a, b in zip(e12, e26)]
        sig = MJ.ema(macd, 9)
        if macd[-2] <= sig[-2] and macd[-1] > sig[-1] and c[-1] > e50[-1]:
            return "long", 1.5 * atr, 2.0, "MACD krydsede over signallinjen, kurs over 50 EMA"
    elif mid == "lab_volbreak":
        v = [r[5] for r in rows]
        avg = sum(v[-21:-1]) / 20
        if avg > 0 and v[-1] >= 3 * avg and c[-1] >= rows[-1][3] * 1.005 and c[-1] > e20[-1]:
            return "long", 1.5 * atr, 2.0, f"volumen {v[-1] / avg:.1f}x normalen, grønt lys over 20 EMA"
    elif mid == "lab_breakdown":
        bot = min(r[1] for r in rows[-21:-1])
        if c[-1] < bot and e50[-1] < e50[-6]:
            return "short", 1.5 * atr, 2.0, f"lukkede under 20-lysets bund {bot:,.2f}, 50 EMA falder"
    return None


# (signal, stop %, mål %, minutter)
MEME_RULES = {
    "lab_meme_vol": (lambda m: (m.get("vol_ratio") or 0) >= 3 and 0.5 <= m["ch_m5"] <= 5 and m["ch_h1"] > 0
                     and m["buys_h1"] >= m["sells_h1"], 7.0, 14.0, 90),
    "lab_meme_launch": (lambda m: m.get("age_min") is not None and 60 <= m["age_min"] <= 360 and m["ch_h1"] >= 10
                        and m["ch_m5"] >= 0 and m["liq"] >= 40000, 8.0, 16.0, 120),
    "lab_meme_climb": (lambda m: 2 <= m["ch_h1"] <= 8 and 10 <= m["ch_h24"] <= 60 and 0 <= m["ch_m5"] <= 1.5
                       and 1.0 <= (m.get("vol_ratio") or 0) <= 2.0, 5.0, 10.0, 240),
}


def meme_hit(mid, m):
    try:
        return bool(MEME_RULES[mid][0](m))
    except Exception:  # noqa
        return False


def meme_flags(mid, m):
    return [f"🧪 {LABELS[mid]}", f"1t {m['ch_h1']:+.1f}% 24t {m['ch_h24']:+.0f}%, 5m {m['ch_m5']:+.1f}%",
            f"vol {(m.get('vol_ratio') or 0):.1f}x"]


# ---------------------------------------------------------------- skyggehandel
def _result(st, v, px, why):
    b = box(st)
    gain = ((v["entry"] - px) / v["entry"] if v["side"] == "short" else (px - v["entry"]) / v["entry"]) * 100
    gain -= MEME_COST if v["kind"] == "meme" else MJ.COST_RT
    r = gain / v["stop"]
    m = b["methods"][v["m"]]
    m["n"] += 1
    m["wins"] += 1 if r > 0 else 0
    m["sumR"] = round(m["sumR"] + r, 2)
    if r > 0:
        m["gw"] += r
    else:
        m["gl"] += -r
    m["last"] = (m["last"] + [round(r, 2)])[-20:]
    b.setdefault("log", []).append({"ts": round(now()), "m": v["m"], "sym": v["sym"], "r": round(r, 2), "why": why})
    del b["log"][:-60]


def shadow(st, markets, rows):
    """Åbn og luk virtuelle handler for alle metoder."""
    b = box(st)
    t = now()
    px = {s: r[-1][4] for s, r in rows.items() if r}
    # exits
    keep = []
    for v in b["open"]:
        p = px.get(v["sym"]) if v["kind"] == "cex" else (markets.get(v["key"]) or {}).get("price")
        if not p:
            v["missing"] = v.get("missing", 0) + 1
            if v["missing"] > 30:
                _result(st, v, v.get("last") or v["entry"], "forsvandt fra data")
                continue
            keep.append(v)
            continue
        v["last"] = p
        g = ((v["entry"] - p) / v["entry"] if v["side"] == "short" else (p - v["entry"]) / v["entry"]) * 100
        if g <= -v["stop"]:
            _result(st, v, p, "stop")
        elif g >= v["tp"]:
            _result(st, v, p, "mål")
        elif t >= v["until"]:
            _result(st, v, p, "tid")
        else:
            keep.append(v)
    b["open"] = keep
    have = {(v["m"], v.get("key") or v["sym"]) for v in keep}
    # cex: kun på et nyt, lukket 15m-lys
    for sym, rr in rows.items():
        if not rr or len(rr) < 3:
            continue
        closed = rr[:-1]
        if b["bars"].get(sym) == closed[-1][0]:
            continue
        b["bars"][sym] = closed[-1][0]
        for mid, (_l, typ, _d, _k) in METHODS.items():
            if typ != "cex" or (mid, sym) in have:
                continue
            sig = cex_signal(mid, closed)
            if sig:
                side, stop, rr_, why = sig
                stop = max(0.6, stop)
                b["open"].append({"m": mid, "kind": "cex", "sym": sym, "side": side, "entry": px[sym], "stop": stop,
                                  "tp": stop * rr_, "until": t + 24 * 3600, "ts": round(t), "why": why})
    # memecoins
    for k, m in markets.items():
        if m.get("major") or m["liq"] < 25000 or (m.get("age_min") or 0) < 30:
            continue
        for mid, (sig, sl, tp, mins) in MEME_RULES.items():
            if (mid, k) in have or b["recent"].get(f"{mid}|{k}", 0) > t:
                continue
            if sum(1 for v in b["open"] if v["m"] == mid) >= 8 or not meme_hit(mid, m):
                continue
            b["open"].append({"m": mid, "kind": "meme", "key": k, "sym": m["symbol"], "side": "long", "entry": m["price"],
                              "stop": sl, "tp": tp, "until": t + mins * 60, "ts": round(t)})
            b["recent"][f"{mid}|{k}"] = t + 2 * 3600
    for k in [k for k, v in b["recent"].items() if v < t]:
        del b["recent"][k]


# ---------------------------------------------------------------- nettet
def search_web(st):
    """Google News-søgninger + Chefens overskrifter -> interesse pr. metode og ønskeliste."""
    b = box(st)
    meta = b["meta"]
    if now() - meta.get("search_ts", 0) < SEARCH_EVERY:
        return
    meta["search_ts"] = now()
    titles, errs = [], []
    for q in QUERIES:
        try:
            xml = forum._get(GNEWS.format(q=q.replace(" ", "+")), js=False)
            root = ET.fromstring(xml.encode("utf-8", "ignore"))
            titles += [(it.findtext("title") or "").strip() for it in list(root.iter("item"))[:20]]
        except Exception as e:  # noqa
            errs.append(f"{q}: {str(e)[:50]}")
    titles += [h.get("title", "") for h in (((st.get("forum") or {}).get("chef") or {}).get("headlines") or [])]
    meta["searchErrors"] = errs[:3]
    meta["titles"] = len(titles)
    hits = {}
    for mid, m in b["methods"].items():
        kws = METHODS[mid][3]
        n = sum(1 for t in titles if any(k in t.lower() for k in kws))
        m["interest"] = round(0.5 * float(m.get("interest") or 0) + n, 1)
        if n:
            hits[mid] = n
    new_wish = []
    for w in WISH:
        ex = next((t for t in titles if w in t.lower()), None)
        if ex:
            e = b["wish"].setdefault(w, {"n": 0, "example": ex[:140], "ts": round(now())})
            e["n"] += 1
            if e["n"] == 1:
                new_wish.append((w, ex))
    if titles:
        top = sorted(hits.items(), key=lambda kv: -kv[1])[:3]
        forum.post(st, "strateg", f"Søgte på nettet: {len(titles)} artikler om trading. "
                   + ("Mest omtalt: " + ", ".join(f"{LABELS[k]} ({n})" for k, n in top) + " - dem tester jeg med lidt lavere krav."
                      if top else "Ingen af mine metoder blev nævnt denne gang."), "research")
        for w, ex in new_wish[:2]:
            forum.post(st, "strateg", f"Ny metode fundet på nettet: {w.upper()} (fx “{ex[:100]}”). Den mangler i laboratoriet - på ønskelisten.", "research")
    elif errs:
        forum.post(st, "strateg", "Kunne ikke søge på nettet denne gang: " + errs[0], "fejl")


# ---------------------------------------------------------------- forfremmelse (med Chefen)
def promote(st):
    b = box(st)
    ch = ((st.get("forum") or {}).get("chef") or {})
    mood = float(ch.get("mood") or 0)
    band = ((st.get("samlet") or {}).get("now") or {}).get("band") or "neutralt"
    for mid, m in b["methods"].items():
        label, typ = METHODS[mid][0], METHODS[mid][1]
        need = PASS_N - (3 if m.get("interest", 0) >= 3 else 0)
        if m["state"] in ("test", "venter") and m["n"] >= need and pf(m) >= PASS_PF and m["sumR"] > 0:
            short = mid == "lab_breakdown"
            against = (mood > 0.25 and band == "stærkt") if short else (mood < -0.25 and band == "svagt")
            if m["state"] == "test":
                forum.post(st, "strateg", f"Chef: {label} har bestået skyggetesten ({m['n']} handler, PF {pf(m):.2f}, "
                           f"{m['sumR']:+.1f}R). Må den handle for alvor?", "forslag")
            ok = forum.decide(st, {
                "agent": "strateg", "kind": "strategi", "symbol": label,
                "side": "short" if short else "long",
                "summary": f"{label} bestod skyggetesten ({m['n']} handler, PF {pf(m):.2f}, {m['sumR']:+.1f}R)",
            })
            if not ok or against:
                if m["state"] != "venter":
                    forum.post(st, "chef", f"Ikke endnu, Strateg. {label} venter.", "ordre")
                m["state"] = "venter"
            else:
                m["state"] = "live"
                m["live"] = {"n": 0, "sumR": 0.0}
                logger.event("STRATEG", f"{label} går live (skygge: {m['n']} handler, PF {pf(m):.2f}, {m['sumR']:+.1f}R)")
        elif m["state"] == "live":
            lv = m["live"]
            if (lv["n"] >= DROP_N and lv["sumR"] <= DROP_R) or (m["n"] >= 25 and pf(m) < 1.0):
                m["state"] = "test"
                forum.post(st, "strateg", f"{label} taber ({lv['n']} live-handler, {lv['sumR']:+.1f}R). Tilbage i laboratoriet.", "juster")
                logger.event("STRATEG", f"{label} tilbage i laboratoriet ({lv['sumR']:+.1f}R live)")


def note_live_close(st, sid, r):
    b = box(st)
    if sid in b["methods"]:
        lv = b["methods"][sid].setdefault("live", {"n": 0, "sumR": 0.0})
        lv["n"] += 1
        lv["sumR"] = round(lv["sumR"] + r, 2)


# ---------------------------------------------------------------- live handel (store mønter)
def trade_cex(st, acct, rows, eq, cap_left, samlet_mod, entries_ok):
    """Live cex-metoder: exits hvert tick, entries på nye lys. Returnerer (opens, closes, brugt)."""
    b = box(st)
    opens, closes, used = [], [], 0.0
    px = {s: r[-1][4] for s, r in rows.items() if r}
    for p in [p for p in acct["positions"] if str(p.get("arm", "")).startswith("lab_") and p.get("chain") == "cex"]:
        price = px.get(p["token"])
        if not price:
            continue
        e = p["entry_price"]
        g = ((e - price) / e if p.get("side") == "short" else (price - e) / e) * 100
        why = None
        if g <= -p["sl_used"]:
            why = f"stop -{p['sl_used']:.1f} % = 1R"
        elif g >= p.get("tp_pct", 2 * p["sl_used"]):
            why = f"mål +{p.get('tp_pct', 0):.1f} % nået"
        elif now() - p["opened"] > 24 * 3600:
            why = "24 timer gået"
        if why:
            pnl, pct = MJ._close(st, acct, p, price, why, samlet_mod)   # record_close tæller live-R
            closes.append({"sym": p["symbol"], "strat": p["arm"], "pnl": round(pnl, 2), "pct": round(pct, 2), "why": why})
    if not entries_ok:
        return opens, closes, used
    for sym, rr in rows.items():
        if not rr or len(rr) < 3 or sym not in px:
            continue
        closed = rr[:-1]
        if b["meta"].get(f"livebar|{sym}") == closed[-1][0]:
            continue
        b["meta"][f"livebar|{sym}"] = closed[-1][0]
        for mid, (label, typ, _d, _k) in METHODS.items():
            if typ != "cex" or b["methods"][mid]["state"] != "live":
                continue
            if any(p.get("arm") == mid and p.get("token") == sym for p in acct["positions"]):
                continue
            sig = cex_signal(mid, closed)
            if not sig:
                continue
            side, stop, rr_, why = sig
            stop = max(0.6, stop)
            usd = min(eq * LIVE_RISK / 100 / (stop / 100), eq * LIVE_MAX_PCT / 100, cap_left - used, acct["cash"] - 5)
            if usd < 10 or len(acct["positions"]) >= getattr(samlet_mod, "MAX_OPEN", 10):
                continue
            pos = MJ._open(acct, sym, px[sym], usd, mid,
                           f"[🧪 {label}] {sym}: {why}. Stop -{stop:.1f} % = 1R, mål +{stop * rr_:.1f} % ({rr_:g}R), "
                           f"højst 24 t. Bestod Strategens skyggetest.", risk=stop, side=side, st=st,
                           target_pct=stop * rr_)
            if not pos:
                continue
            pos["tp_pct"] = round(stop * rr_, 2)
            used += usd
            opens.append({"sym": sym, "strat": mid, "size": usd, "why": pos["entry_reason"]})
    return opens, closes, used


# ---------------------------------------------------------------- rapport og forslag
def report(st, labels):
    b = box(st)
    meta = b["meta"]
    if now() - meta.get("report_ts", 0) < REPORT_EVERY:
        return
    meta["report_ts"] = now()
    ms = sorted(b["methods"].items(), key=lambda kv: -kv[1]["sumR"])
    tested = [(k, m) for k, m in ms if m["n"]]
    if tested:
        forum.post(st, "strateg", "Laboratoriet: " + "; ".join(
            f"{LABELS[k]} {m['n']} h, PF {pf(m):.2f}, {m['sumR']:+.1f}R{' (LIVE)' if m['state'] == 'live' else ''}"
            for k, m in tested[:4]) + ".", "status")
    res = ((st.get("samlet") or {}).get("results") or {})
    for sid, rs in res.items():
        if sid.startswith("lab_") or len(rs) < 8:
            continue
        s = sum(rs[-15:])
        if s <= -2:
            forum.post(st, "strateg", f"{labels.get(sid, sid)} har {s:+.1f}R på de seneste {min(15, len(rs))} handler. "
                       "Forslag: mindre størrelse - Selvjustering, tag den.", "forslag")
            old = tuning.get(st, sid, "size")
            new = tuning._set(st, sid, "size", old * 0.7)
            if new != old:
                forum.post(st, "tuning", f"Følger Strategen: {labels.get(sid, sid)} størrelse {old:g} → {new:g}.", "juster")
        elif s >= 3:
            forum.post(st, "strateg", f"{labels.get(sid, sid)} kører godt ({s:+.1f}R). Forslag: giv den mere af kapitalen.", "forslag")
            old = tuning.get(st, sid, "size")
            new = tuning._set(st, sid, "size", old * 1.2)
            if new != old:
                forum.post(st, "tuning", f"Følger Strategen: {labels.get(sid, sid)} størrelse {old:g} → {new:g}.", "juster")


def tick(st, cfg, acct, markets, eq, cap_left, samlet_mod, entries_ok, labels):
    rows = getattr(MJ, "LAST_ROWS", {}) or {}
    try:
        shadow(st, markets, rows)
    except Exception as exc:  # noqa
        logger.event("STRATEG", f"skyggetest sprang over: {exc}")
    try:
        search_web(st)
    except Exception as exc:  # noqa
        logger.event("STRATEG", f"søgning sprang over: {exc}")
    promote(st)
    report(st, labels)
    return trade_cex(st, acct, rows, eq, cap_left, samlet_mod, entries_ok)


def view(st):
    b = box(st)
    out = []
    for k, m in b["methods"].items():
        label, typ, desc, _kw = METHODS[k]
        out.append({"id": k, "label": label, "type": typ, "desc": desc, "state": m["state"], "n": m["n"],
                    "hit": round(100.0 * m["wins"] / m["n"]) if m["n"] else None, "pf": round(pf(m), 2) if m["n"] else None,
                    "sumR": m["sumR"], "live": m.get("live") or {}, "interest": m.get("interest", 0),
                    "open": sum(1 for v in b["open"] if v["m"] == k)})
    order = {"live": 0, "venter": 1, "test": 2}
    out.sort(key=lambda x: (order.get(x["state"], 3), -(x["sumR"] or 0)))
    wish = sorted(b["wish"].items(), key=lambda kv: -kv[1]["n"])[:6]
    return {"methods": out, "wish": [{"name": w, "n": e["n"], "example": e["example"]} for w, e in wish],
            "titles": b["meta"].get("titles"), "errors": b["meta"].get("searchErrors") or [],
            "pass": f"Bestået = mindst {PASS_N} handler, PF {str(PASS_PF).replace('.', ',')}+ og plus i alt"}
