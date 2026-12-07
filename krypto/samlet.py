"""DEN SAMLEDE BOT (runde 2 og frem). Papirpenge, ingen rigtige penge, nøgler eller wallets.

Én konto ("samlet") med tre krypto-strategier og en lille Polymarket-test ("polymarket").
Bygget på erfaringerne fra runde 1 (4.-5. dec. 2026):
- Trend var eneste i plus: få, stramme handler vinder i et koldt marked.
- Mellem-pool var bedst i 22 timer, men tabte, da likviditeten forsvandt.
- Gebyrer og slippage (~2 % pr. tur) åd alle små gevinster.
- Blind kopiering, scalping, helt nye pools og "frit slag" tabte. De er droppet.

Faste regler (kan ikke slås fra af botten selv):
- Rug-tjekket er det samme som i runde 1.
- Hver handel: stop -1R, halvt salg ved +1R (stop til breakeven), trailing fra +0,6R der strammes jo højere toppen er.
- Målet (+2R) skal være mindst 1,5x de anslåede omkostninger (gebyr + slippage).
- Størrelse ud fra risiko: rammes stoppet, tabes højst 1 % af kontoen.
- Pool mindst $50k, stabil likviditet de seneste ticks, og handlen højst 0,5 % af poolen.
- Markedshumør: i et koldt marked højst 15 % investeret, resten står i kontanter.
- En strategi handler med 25 % størrelse, indtil backtest (eller egne handler) har vist, at den virker.
- -10 % fra toppen: botten sælger alt og handler ikke mere i runden.
- Kapitalen flyttes mod den strategi, der virker bedst (profit factor i R).
- Logbog med begrundelse for hver handel og en gennemgang hver 6. time og ved rundeslut.
"""
import json
import math
import sys
from collections import Counter
from types import SimpleNamespace

from . import config as C
from . import engine as E
from . import alts, hive, logger, majors, security, strateg, tuning
from .config import ROOT, DATA_DIR
from .state import now

NAME = "samlet"
PM = "polymarket"
LABEL = "Samlet bot"
PM_START = 0.0                  # Polymarket handles fra samme konto (højst 5 % af den)
RISK_PCT = 1.0                  # % af kontoen, der tabes, hvis stoppet rammes
MAX_OPEN = 10                   # ejeren: højst 10 åbne handler ad gangen (alle strategier + Polymarket)
MAX_POS_PCT = 20.0              # højst så stor en del af kontoen i én handel
POOL_PCT = 0.5                  # højst så stor en del af poolens likviditet
MIN_LIQ = 40000.0               # laveste pulje for nogen memecoin-strategi (hver strategi har sin egen grænse)
LIQ_STABLE = 0.92               # højst 8 % fald i likviditet over de seneste ticks (var 15 %)
COST_X = 1.5                    # målet skal være mindst så mange gange omkostningerne
DD_STOP = 10.0                  # % fald fra toppen, hvor botten stopper runden
REVIEW_SEC = 6 * 3600
BT_FILE = ROOT / "backtest" / "results.json"
BT_PF = 1.1
BT_MIN_N = 20
SMALL = 0.25                    # størrelse før en strategi er godkendt
TINY = 0.10                     # størrelse når backtesten har underkendt strategien
BT_FAIL_PF = 0.8                # PF under dette på mindst BT_MIN_N handler = underkendt

# Markedshumør -> (navn, højst investeret %, strategier der må foreslå).
# Chefen afgør hvert forslag. De hårde regler er allerede tjekket inden.
BANDS = [
    (35, "svagt", 15.0, ("trend", "dyk", "mellem", "dca", "grid", "funding", "sentiment", "hive")),
    (50, "køligt", 30.0, ("trend", "dyk", "mellem", "dca", "grid", "ema", "alts", "funding", "sentiment", "hive")),
    (65, "neutralt", 45.0, ("mellem", "dyk", "trend", "ema", "alts", "grid", "funding", "sentiment", "hive")),
    (101, "stærkt", 60.0, ("mellem", "dyk", "trend", "ema", "alts", "funding", "sentiment", "hive")),
]

STRATS = {
    "mellem": {
        "label": "Mellem-pool-trend", "kind": "midtrend",
        "desc": "Mellemstore puljer i optrend med god volumen (hovedstrategi)",
        # Runde 1: Mellem-pool tjente på puljer på $20-80k. Grænsen er $25k; handlen højst 0,5 % af puljen.
        "min_liq": 40000, "max_liq": 600000, "min_age_min": 90, "max_age_h": 24 * 7,
        "sl_pct": 6.0, "trail_pct": 3.5, "time_stop_min": 150, "stale_min": 60, "stale_gain_pct": 1.5,
        "max_open": 3, "cooldown_min": 60,
    },
    "dyk": {
        "label": "Dyk i optrend", "kind": "pullback",
        "desc": "Køb kun et kort fald i en mønt, der allerede stiger",
        "min_liq": 40000, "max_liq": 3_000_000, "min_age_min": 120, "max_age_h": 24 * 14,
        "sl_pct": 5.0, "trail_pct": 3.0, "time_stop_min": 120, "stale_min": 50, "stale_gain_pct": 1.5,
        "max_open": 3, "cooldown_min": 60,
    },
    "trend": {
        "label": "Trend-følger", "kind": "trend",
        "desc": "Længere hold i klare trends, få handler",
        "min_liq": 75000, "max_liq": 20_000_000, "min_age_min": 240, "max_age_h": 24 * 60,
        "sl_pct": 7.0, "trail_pct": 4.5, "time_stop_min": 300, "stale_min": 120, "stale_gain_pct": 2.0,
        "max_open": 2, "cooldown_min": 120,
    },
}


# Alle strategier: tre memecoin-strategier her + fem på store mønter i majors.py
ALL = {**{k: {"label": v["label"], "desc": v["desc"], "sl_pct": v["sl_pct"]} for k, v in STRATS.items()},
       **{k: {"label": v["label"], "desc": v["desc"], "sl_pct": v["risk"]} for k, v in majors.STRATS.items()}}


# ---------------- opsætning ----------------
def build_arms():
    """Strategierne som 'arms', så engine og rug-tjek kan bruge dem uændret."""
    arms = {}
    for sid, s in STRATS.items():
        d = dict(C.ARM_BASE)          # rug-tjek og markedsfiltre fra runde 1
        sl = float(s["sl_pct"])
        d.update({
            "name": sid, "label": s["label"], "desc": s["desc"], "signal": "samlet",
            "min_liq": s["min_liq"], "max_liq": s["max_liq"],
            "min_age_min": s["min_age_min"], "max_age_h": s["max_age_h"],
            # stop -1R, præcist: ingen volatilitets-udvidelse
            "sl_pct": sl, "sl_cap": sl, "sl_vol_k": 0.0,
            # 7/12 (ejeren: for lidt profit): halvt salg allerede ved +1R, stop til breakeven,
            # trailing fra +0,6R og strammere jo højere toppen er (profit-lås)
            "tp1_pct": sl, "tp1_frac": 0.5, "be_after_tp1": True,
            "trail_act_pct": round(0.6 * sl, 2), "trail_pct": s["trail_pct"], "trail_dyn": True,
            "time_stop_min": s["time_stop_min"], "stale_min": s["stale_min"], "stale_gain_pct": s["stale_gain_pct"],
            "max_open": s["max_open"], "cooldown_min": s["cooldown_min"],
            "risk_pct": RISK_PCT, "assumed_stop_loss_pct": sl,
            "max_pos_pct": MAX_POS_PCT, "max_total_pct": 100.0, "max_pos_liq_pct": POOL_PCT,
            "slip_cap": 1.5, "min_pos_usd": 10, "regime_min": 0,
            "liq_tick_drop_pct": 8.0, "liq_drain_pct": 8.0,
        })
        arms[sid] = SimpleNamespace(**d)
    return arms


def install(cfg):
    cfg.arms = build_arms()
    cfg.samlet = True
    return cfg.arms


def new_accounts(cfg):
    """ÉN konto. Krypto og Polymarket handles herfra."""
    a = E.new_account(NAME, cfg)
    a["cash"] = a["start"] = float(cfg.start_balance)
    a["peak_equity"] = a["cash"]
    return {NAME: a}


def drain_pm_log(st):
    a = st["accounts"].get(NAME) or {}
    rows = a.pop("_samlet_log", None) or []
    b = box(st)
    seen = a.pop("_pm_seen", None)
    if seen is not None:
        b["pmSeen"] = seen[-6:]
    for r in rows:
        b["log"].append(r)
        if r.get("kind") == "luk":
            pm = b.setdefault("pm", {"n": 0, "wins": 0, "usd": 0.0})
            pm["n"] += 1
            pm["wins"] += 1 if (r.get("usd") or 0) > 0 else 0
            pm["usd"] = round(pm["usd"] + float(r.get("usd") or 0), 2)
    del b["log"][:-300]


def box(st):
    b = st.setdefault("samlet", {})
    b.setdefault("results", {s: [] for s in ALL})
    for s in ALL:
        b["results"].setdefault(s, [])
    b.setdefault("log", [])
    b.setdefault("reviews", [])
    b.setdefault("peak", None)
    b.setdefault("halted", False)
    return b


# ---------------- signaler ----------------
def signal(f, kind):
    """f: ch_m5, ch_h1, ch_h24, vol_ratio, vol_m5 og evt. buys_h1/sells_h1. Samme regler i live og backtest."""
    m5, h1, h24 = f["ch_m5"], f["ch_h1"], f["ch_h24"]
    vr = f.get("vol_ratio")
    vol = f.get("vol_m5") or 0
    b, s = f.get("buys_h1"), f.get("sells_h1")
    flags = []
    if kind == "midtrend":
        # Åbnet 6/12: optrend på 1 time er nok (24 t må være let negativ), volumen-kravet lavere.
        ok = (0.5 <= h1 <= 25 and -5 <= h24 <= 120 and 0.2 <= m5 <= 6
              and ((vr is not None and vr >= 1.1) or vol >= 1500)
              and (b is None or b >= 0.9 * s))
        if ok:
            flags.append(f"optrend 1t {h1:+.1f}% 24t {h24:+.0f}%, 5m {m5:+.1f}%" + (f", vol {vr:.1f}x" if vr else ""))
    elif kind == "pullback":
        ok = (1.0 <= h1 <= 30 and 2 <= h24 <= 150 and -8 <= m5 <= -0.5
              and ((vr is not None and vr >= 1.0) or vol >= 1500)
              and (b is None or b >= 0.8 * s))
        if ok:
            flags.append(f"dyk 5m {m5:+.1f}% i optrend 1t {h1:+.1f}% 24t {h24:+.0f}%")
    elif kind == "trend":
        ok = (1.5 < h1 < 50 and 4 < h24 < 200 and -0.5 <= m5 <= 4 and vol >= 800 and (b is None or b >= s))
        if ok:
            flags.append(f"klar trend 1t {h1:+.1f}% 24t {h24:+.0f}%, 5m {m5:+.1f}%")
    else:
        ok = False
    return ok, flags


def band(score):
    for lim, name, cap, allowed in BANDS:
        if score < lim:
            return name, cap, allowed
    return BANDS[-1][1:]


# ---------------- omkostninger, backtest, vægte ----------------
def est_cost_pct(size, liq, cfg):
    """Anslået pris for en hel tur i %: gebyr begge veje + slippage begge veje."""
    return 2 * cfg.fee_pct + 2 * E.slippage(size, liq, cfg)


def backtest():
    try:
        return json.loads(BT_FILE.read_text())
    except (OSError, ValueError):
        return {}


def pf_of(rs):
    wins = sum(r for r in rs if r > 0)
    losses = -sum(r for r in rs if r <= 0)
    if not rs:
        return None
    return wins / losses if losses > 0 else (wins if wins > 0 else 0.0) + 9.99


def approved(st, sid, bt):
    """(godkendt, hvorfor). Backtest PF >= 1,1 på mindst 20 handler, eller egne 10 handler med PF >= 1,2."""
    s = (bt.get("strategies") or {}).get(sid) or {}
    if s.get("n", 0) >= BT_MIN_N and (s.get("pf") or 0) >= BT_PF:
        return True, f"backtest PF {_num(s['pf'], 2)} på {s['n']} handler"
    own = box(st)["results"].get(sid) or []
    if len(own) >= 10 and (pf_of(own[-30:]) or 0) >= 1.2:
        return True, f"egne {len(own)} handler, PF {_num(pf_of(own[-30:]), 2)}"
    if s:
        return False, f"backtest PF {_num(s.get('pf') or 0, 2)} på {s.get('n', 0)} handler"
    return False, "ingen backtest endnu"


# Ejerens tro på BTC (6/12): BTC-long-strategierne handler mindst med denne størrelse.
OWNER_FLOOR = {"sentiment": 0.75, "ema": 0.6}


def size_mult(st, sid, bt):
    """1,0 når godkendt, 0,10 når backtesten har underkendt strategien, ellers 0,25."""
    if sid.startswith("lab_"):
        return 0.5, "Strategens metode: bestod skyggetesten, halv størrelse"
    ok, why = approved(st, sid, bt)
    if ok:
        return 1.0, why
    if sid in OWNER_FLOOR:
        return OWNER_FLOOR[sid], why + f" - ejeren tror på BTC: {OWNER_FLOOR[sid] * 100:.0f} % størrelse"
    s = (bt.get("strategies") or {}).get(sid) or {}
    if s.get("n", 0) >= BT_MIN_N and (s.get("pf") or 0) < BT_FAIL_PF:
        return TINY, why + " - underkendt, 10 % størrelse"
    return SMALL, why + " - 25 % størrelse"


def weights(st, allowed, bt):
    """Kapital mod det, der virker: glattet profit factor af de seneste 30 R-resultater (+ backtest)."""
    w = {}
    for sid in allowed:
        rs = box(st)["results"].get(sid) or []
        wins = sum(r for r in rs[-30:] if r > 0) + 2.0
        losses = -sum(r for r in rs[-30:] if r <= 0) + 2.0
        live_pf = wins / losses
        btpf = ((bt.get("strategies") or {}).get(sid) or {}).get("pf")
        score = live_pf * (min(1.5, max(0.5, btpf)) if btpf else 1.0)
        w[sid] = max(0.15, min(3.0, score))
    tot = sum(w.values()) or 1.0
    return {k: v / tot for k, v in w.items()}


def _usd(x):
    return ("-" if x < 0 else "") + "$" + f"{abs(x):,.0f}".replace(",", ".")


def _num(x, d=1, sign=False):
    return (f"{x:+.{d}f}" if sign else f"{x:.{d}f}").replace(".", ",")


# ---------------- logbog og gennemgang ----------------
def log(st, kind, **kw):
    b = box(st)
    row = {"ts": round(now()), "kind": kind}
    row.update(kw)
    b["log"].append(row)
    del b["log"][:-300]


def note(st, text):
    st.setdefault("knowledge", []).append({"ts": now(), "acct": NAME, "text": text})


def record_close(st, pos, pct, reason):
    sid = pos.get("arm")
    if pos.get("chain") == "polymarket":
        log(st, "luk", sym=pos.get("symbol"), strat=PM, pct=round(pct, 1), why=str(reason)[:140])
        return 0.0
    r = pct / max(float(pos.get("sl_used") or ALL.get(sid, {}).get("sl_pct") or 5.0), 0.1)
    if str(sid).startswith("lab_"):
        strateg.note_live_close(st, sid, r)
    b = box(st)
    b["results"].setdefault(sid, []).append(round(r, 2))
    del b["results"][sid][:-200]
    log(st, "luk", sym=pos.get("symbol"), strat=sid, pct=round(pct, 1), r=round(r, 2), why=str(reason)[:140])
    if r < 0:
        try:
            from . import forum, skeptiker
            label = (ALL.get(sid) or {}).get("label") or strateg.LABELS.get(sid, sid)
            rep = skeptiker.postmortem(st, pos, pct, r, reason, label)
            forum.post(st, "obduktion", f"{rep['sym']} ({label}) {r:+.2f}R. Forkert antagelse: {rep['failed']}. "
                                        f"Stop det næste gang: {rep['block']}.", "obduktion")
        except Exception as exc:  # noqa
            logger.event("SAMLET", f"obduktion sprang over: {exc}")
    return r


def stats(rs):
    n = len(rs)
    if not n:
        return {"n": 0}
    wins = [r for r in rs if r > 0]
    losses = [r for r in rs if r <= 0]
    return {
        "n": n, "winRate": round(len(wins) / n * 100, 1),
        "avgWinR": round(sum(wins) / len(wins), 2) if wins else 0.0,
        "avgLossR": round(sum(losses) / len(losses), 2) if losses else 0.0,
        "pf": round(pf_of(rs), 2), "sumR": round(sum(rs), 2),
    }


def _lesson(sid, s):
    label = ALL[sid]["label"]
    if s["n"] < 3:
        return f"{label}: for få handler ({s['n']}) til en konklusion."
    if s["pf"] >= 1.5:
        return f"{label}: virker (PF {_num(s['pf'], 2)}, {s['winRate']:.0f} % vundet). Får mere kapital."
    if s["pf"] >= 1.0:
        return f"{label}: lige over nul (PF {_num(s['pf'], 2)}). Beholder størrelsen."
    if s["avgLossR"] < -1.3:
        return f"{label}: tab større end 1R (gns. {_num(s['avgLossR'], 2)}R) - stop fyldes for dårligt. Mindre kapital."
    return f"{label}: taber (PF {_num(s['pf'], 2)}). Mindre kapital, indtil den vender."


def review(st, cfg, final=False):
    b = box(st)
    last = float(b.get("lastReview") or (st.get("round") or {}).get("start") or now())
    if not final and now() - last < REVIEW_SEC:
        return None
    b["lastReview"] = now()
    per = {sid: stats(b["results"].get(sid) or []) for sid in ALL}
    allr = [r for sid in ALL for r in b["results"].get(sid) or []]
    tot = stats(allr)
    lessons = [_lesson(sid, s) for sid, s in per.items() if s.get("n")] or ["Ingen lukkede handler endnu."]
    eq = total_equity(st)
    start = float(cfg.start_balance)
    rv = {"ts": round(now()), "final": final, "round": (st.get("round") or {}).get("n"),
          "equity": round(eq, 2), "pnlPct": round((eq / start - 1) * 100, 2),
          "total": tot, "strategies": per, "lessons": lessons}
    b["reviews"].append(rv)
    del b["reviews"][:-20]
    st.setdefault("lessons", []).append(rv)        # overlever næste runde
    del st["lessons"][:-40]
    head = (f"GENNEMGANG{' (rundeslut)' if final else ''}: {_usd(eq)} ({_num(rv['pnlPct'], 1, True)} %), "
            f"{tot.get('n', 0)} handler" + (f", {tot['winRate']:.0f} % vundet, PF {_num(tot['pf'], 2)}" if tot.get("n") else ""))
    note(st, head + ". " + " ".join(lessons))
    if final:
        n = (st.get("round") or {}).get("n") or 0
        folder = DATA_DIR / "rounds"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"round-{n}-review.json").write_text(json.dumps(rv, ensure_ascii=False, indent=1) + "\n")
    return rv


def _load_trades():
    p = DATA_DIR / "shadow_trades.jsonl"
    if not p.exists():
        return []
    out = []
    for line in p.read_text().splitlines()[-3000:]:
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


# ---------------- konto ----------------
def total_equity(st):
    return sum(E.equity(st["accounts"][n]) for n in (NAME, PM) if n in st["accounts"])


def invested(acct, sid=None):
    return sum(p["cost_open"] for p in acct["positions"] if sid is None or p.get("arm") == sid)


def check_drawdown(st, cfg, markets):
    """-10 % fra toppen: sælg alt og stop runden. Returnerer True, hvis botten er stoppet."""
    b = box(st)
    eq = total_equity(st)
    b["peak"] = max(float(b.get("peak") or 0), eq, float(cfg.start_balance))
    if b.get("halted"):
        return True
    dd = (1 - eq / b["peak"]) * 100
    if dd < DD_STOP:
        return False
    a = st["accounts"][NAME]
    for pos in list(a["positions"]):
        m = markets.get(pos["key"]) or {"price": pos.get("last_price") or pos["entry_price"],
                                         "liq": pos.get("prev_liq") or pos.get("entry_liq") or 1}
        why = f"-{DD_STOP:.0f} % drawdown: botten stopper runden"
        pnl, pct = E.close(a, pos, m, cfg, why, 0)
        record_close(st, pos, pct, why)
    b["halted"] = True
    b["haltedAt"] = now()
    text = f"STOP: -{_num(dd)} % fra toppen ({_usd(b['peak'])} → {_usd(eq)}). Alt solgt, ingen flere køb i denne runde."
    note(st, text)
    logger.event("SAMLET", text)
    return True


# ---------------- én tick ----------------
def tick(st, cfg, markets, rg, lh, winding, paused):
    """Exits og entries for den samlede bot. Returnerer flow til dashboardet."""
    b = box(st)
    a = st["accounts"][NAME]
    arms = cfg.arms
    strateg.register(st, cfg)   # Strategens live-metoder
    # Optimisten er fjernet (ejeren 6/12 20:08): ryd hans spor
    st.pop("optimist", None)
    b.pop("optimistWhy", None)
    (b.get("results") or {}).pop("optimist", None)
    for sid in STRATS:   # agentens eget likviditetskrav (selvjustering)
        if sid in arms:
            arms[sid].min_liq = float(STRATS[sid]["min_liq"]) * tuning.get(st, sid, "liq")
    bt = backtest()
    closes, opens, rug, sizes = [], [], [], []
    mfail, rejected = Counter(), Counter()
    # EXITS
    for pos in list(a["positions"]):
        arm = arms.get(pos.get("arm"))
        if arm is None:
            continue
        m = markets.get(pos["key"])
        why = E.manage(a, pos, m, arm, cfg)
        if not why and winding and m is not None and E.pos_pnl_pct(pos, m["price"]) > 0.5:
            why = "salgsvindue: sælger med gevinst før runden lukker"
        if why:
            pnl, pct = E.close(a, pos, m, cfg, why, arm.cooldown_min)
            r = record_close(st, pos, pct, why)
            tuning.mark_exit(st, pos.get("arm"), pos["key"])
            closes.append({"acct": NAME, "sym": pos["symbol"], "pnl": round(pnl, 2), "pct": round(pct, 1),
                           "why": why, "side": "long", "r": round(r, 2), "strat": pos.get("arm")})
            logger.event("SAMLET", f"LUK {pos['symbol']} [{arm.label}] {pct:+.1f}% = {r:+.2f}R (${pnl:+.2f}) | {why}")
    halted = check_drawdown(st, cfg, markets)
    score = float(rg.get("score") or 50)
    bname, cap_pct, allowed = band(score)
    w = weights(st, allowed, bt)
    eq = total_equity(st)
    eq_c = E.equity(a)
    b["now"] = {"band": bname, "capPct": cap_pct, "allowed": list(allowed), "weights": {k: round(v, 3) for k, v in w.items()},
                "investedPct": round(invested(a) / max(eq, 1e-9) * 100, 1), "score": score,
                "approved": {sid: approved(st, sid, bt)[0] for sid in STRATS}}
    if halted or paused or winding:
        if not halted:
            _o, mc, _u = majors.tick(st, cfg, a, [], budget_of=lambda sid: 0.0, size_mult_of=lambda sid: 0.0,
                                     cap_left=0.0, samlet_mod=sys.modules[__name__], entries_ok=False)
            _so, sc, _su = strateg.tick(st, cfg, a, markets, 0.0, 0.0, sys.modules[__name__], False,
                                        {k: v["label"] for k, v in ALL.items()})
            _ao, ac, _au = alts.tick(st, a, total_equity(st), 0.0, 0.0, sys.modules[__name__], False, set())
            _ho, hc, _hu = hive.tick(st, a, total_equity(st), 0.0, sys.modules[__name__], False)
            mc = mc + sc + ac + hc
            closes += [{"acct": NAME, "sym": c["sym"], "pnl": c["pnl"], "pct": c["pct"], "why": c["why"],
                        "strat": c["strat"]} for c in mc]
        return {"closes": closes, "opens": [], "rug": rug, "sizes": sizes, "cand": {}, "mfail": mfail,
                "rejected": rejected, "fetched": 0, "halted": halted}
    # SIGNALER (+ tragt: hvor mange klarer hvert trin)
    cand = {}
    from . import forum as _forum
    fun = {"set": 0, "likviditet": 0, "stabil": 0, "signal": 0, "filtre": 0}
    for k, m in markets.items():
        if m.get("major"):
            continue
        fun["set"] += 1
        if m["liq"] < MIN_LIQ:
            mfail["likviditet under $40k"] += 1
            continue
        fun["likviditet"] += 1
        hist = lh.get(k, [])
        if len(hist) >= 3:
            liqs = [x[1] for x in hist[-10:]]
            if min(liqs) / max(max(liqs), 1) < LIQ_STABLE:
                mfail["ustabil likviditet"] += 1
                continue
        fun["stabil"] += 1
        sig_hit = False
        for sid in [x for x in allowed if x in STRATS]:
            ok_l, flags_l = signal(m, STRATS[sid]["kind"])
            ok_s, flags_s = signal(E.mirror(m), STRATS[sid]["kind"])
            if ok_l and not ok_s:
                side, flags = "long", flags_l
            elif ok_s and not ok_l:
                side, flags = "short", ["PAPIR-SHORT"] + flags_s
            elif ok_l and ok_s:
                side = "long" if m["ch_m5"] >= 0 else "short"
                flags = (flags_l if side == "long" else ["PAPIR-SHORT"] + flags_s)
            else:
                continue
            sig_hit = True
            view = m if side == "long" else E.mirror(m)
            fails = security.market_rules(view, arms[sid], hist[:-1])
            if fails:
                mfail[fails[0].split(" ")[0]] += 1
                continue
            cand.setdefault(k, []).append((sid, flags, side))
            break           # én strategi pr. mønt: den første tilladte i humørets rækkefølge
        if k not in cand and allowed:
            for lid in strateg.live_meme(st):      # Strategens godkendte meme-metoder
                if lid in arms and strateg.meme_hit(lid, m):
                    sig_hit = True
                    if not security.market_rules(m, arms[lid], hist[:-1]):
                        cand[k] = [(lid, strateg.meme_flags(lid, m), "long")]
                        break
        fun["signal"] += 1 if sig_hit else 0
        fun["filtre"] += 1 if k in cand else 0
    b["funnel"] = fun
    # Chefens varme puljer først, ellers efter volumen
    for k in cand:
        if _forum.is_hot(st, k):
            cand[k] = [(sid, list(flags) + ["varm hos Chefen"], side) for sid, flags, side in cand[k]]
    ranked = sorted(cand, key=lambda k: (_forum.is_hot(st, k), markets[k].get("vol_ratio") or 0, markets[k]["vol_m5"]),
                    reverse=True)
    fetched = 0
    cap_left = eq * cap_pct / 100 - invested(a)
    for k in ranked:
        if cap_left < 10 or len(a["positions"]) >= MAX_OPEN:
            break
        m = markets[k]
        sid, flags, side = cand[k][0]
        arm = arms[sid]
        if (any(p["key"] == k for p in a["positions"]) or a["cooldowns"].get(k, 0) > now()
                or not tuning.cooldown_ok(st, sid, k)):
            continue
        if sum(1 for p in a["positions"] if p.get("arm") == sid) >= arm.max_open:
            continue
        cached = (st.get("seccache", {}).get(k) or {})
        if fetched >= cfg.max_security_checks_per_tick and not cached:
            continue
        f, err, did = security.facts(m, st, cfg)
        fetched += 1 if did else 0
        fails, notes = security.security_rules(f, arm, m["chain"]) if not err else ([err], [])
        if fails:
            rejected[fails[0].split(" ")[0]] += 1
            rug.append({"sym": m["symbol"], "ok": False, "note": "; ".join(fails[:2]), "acct": NAME})
            continue
        rug.append({"sym": m["symbol"], "ok": True, "note": ", ".join(notes[:3]), "acct": NAME})
        fun["rug"] = fun.get("rug", 0) + 1
        mult, bt_why = size_mult(st, sid, bt)
        ok_bt = mult >= 1.0
        risk_ask = 1.0 if not ok_bt else min(3.0, 1.0 * max(mult, 1.0))
        w_sid = w.get(sid, strateg.LAB_W if sid.startswith("lab_") else 0)
        budget = eq * cap_pct / 100 * w_sid - invested(a, sid)
        borrow = (arm.time_stop_min / 60.0) * float(getattr(cfg, "short_borrow_pct_h", 0.05)) if side == "short" else 0.0
        cost = est_cost_pct(max(eq_c * 0.01 / (arm.sl_pct / 100), 10), m["liq"], cfg) + borrow
        target = 2 * arm.sl_pct
        if target < COST_X * cost or target <= cost:
            sizes.append({"sym": m["symbol"], "ok": False, "acct": NAME, "pct": 0,
                          "note": f"mål +{target:.0f}% dækker ikke omkostninger {cost:.1f}%"})
            continue
        from . import forum
        lq = [x[1] for x in (lh.get(k) or [])[-6:]]
        feat = {"px": m["price"], "m5": m.get("ch_m5"), "h1": m.get("ch_h1"), "h24": m.get("ch_h24"),
                "vr": m.get("vol_ratio"), "liq": m["liq"], "buys": m.get("buys_h1"), "sells": m.get("sells_h1"),
                "liq_drop": round((max(lq) - m["liq"]) / max(lq) * 100, 1) if lq and max(lq) > 0 else None}
        verdict = forum.approve_trade(st, {
            "agent": sid, "kind": "handel", "symbol": m["symbol"], "side": side, "feat": feat,
            "stop_pct": arm.sl_pct, "target_pct": target, "cost_pct": cost,
            "risk_ask": risk_ask, "pool": True, "liq": m["liq"],
            "min_liq": arm.min_liq, "age_min": m.get("age_min"), "min_age": arm.min_age_min,
            "summary": f"{side} {m['symbol']} [{arm.label}] stop {arm.sl_pct:g}% mål {target:g}%",
        })
        if not verdict:
            continue
        risk = float(verdict["risk_pct"])
        risk_size = eq_c * risk / 100 / (arm.sl_pct / 100) * tuning.get(st, sid, "size")   # Selvjustering
        caps = {f"aftalt risiko {risk:g}%": risk_size,
                f"humør-loft {cap_pct:.0f}%": cap_left, f"strategi-budget": max(budget, 0),
                "0,5% af poolen": m["liq"] * POOL_PCT / 100, "kontanter": a["cash"]}
        bind = min(caps, key=caps.get)
        size = caps[bind]
        if size < arm.min_pos_usd:
            continue
        reason = (f"[{arm.label}] {side.upper()} {', '.join(flags)} | humør {bname} {score:.0f} (loft {cap_pct:.0f}%) | "
                  f"stop {arm.sl_pct:g}% = 1R, mål {target:g}% = 2R | "
                  f"risiko {risk:g}% → ${size:.0f} ({bind}){'' if ok_bt else ' · ' + bt_why} | "
                  f"omkostning ~{cost:.1f}%{' inkl. lånegebyr' if side == 'short' else ''} | "
                  f"{'papir-short' if side == 'short' else 'long'} | rug-tjek OK: {', '.join(notes[:2])}")
        pos = E.open_pos(a, m, size, arm, cfg, reason, {"strat": sid, "regime": score}, side=side)
        if not pos:
            continue
        pos["feat"] = feat
        cap_left -= size
        fun["købt"] = fun.get("købt", 0) + 1
        sizes.append({"sym": m["symbol"], "ok": True, "note": f"${size:.0f} ({bind})", "acct": NAME,
                      "pct": round(size / max(eq_c, 1e-9) * 100, 1)})
        opens.append({"acct": NAME, "sym": m["symbol"], "size": size, "slip": pos["entry_slip"], "reason": reason,
                      "side": side, "strat": sid})
        log(st, "køb", sym=m["symbol"], strat=sid, size=round(size, 2), why=reason[:300])
        logger.event("SAMLET", f"KØB {m['symbol']} ${size:.2f} [{arm.label}] | {reason}")
    # De fem strategier på store mønter (grid, DCA, EMA/RSI, sentiment, funding)
    me = sys.modules[__name__]
    mo, mc, _used = majors.tick(
        st, cfg, a, [x for x in allowed if x in majors.STRATS],
        # En gennemsnitlig strategi må bruge halvdelen af loftet; den bedste hele loftet. Loftet gælder samlet.
        budget_of=lambda sid: eq * cap_pct / 100 * max(0.25, min(1.0, w.get(sid, 0.0) * len(w) / 2)),
        size_mult_of=lambda sid: size_mult(st, sid, bt)[0] * tuning.get(st, sid, "size"),
        cap_left=max(0.0, cap_left), samlet_mod=me, entries_ok=True)
    for o in mo:
        opens.append({"acct": NAME, "sym": o["sym"], "size": o["size"], "side": "long", "strat": o["strat"]})
        log(st, "køb", sym=o["sym"], strat=o["strat"], size=round(o["size"], 2), why=str(o.get("why") or "")[:300])
    for c in mc:
        closes.append({"acct": NAME, "sym": c["sym"], "pnl": c["pnl"], "pct": c["pct"], "why": c["why"], "strat": c["strat"]})
    # Strategens laboratorium: skyggetest, søgning på nettet, live-metoder på store mønter
    so, sc, _su = strateg.tick(st, cfg, a, markets, eq, max(0.0, cap_left - _used), me, True,
                               {k: v["label"] for k, v in ALL.items()})
    for o in so:
        opens.append({"acct": NAME, "sym": o["sym"], "size": o["size"], "side": "long", "strat": o["strat"]})
        log(st, "køb", sym=o["sym"], strat=o["strat"], size=round(o["size"], 2), why=str(o.get("why") or "")[:300])
        logger.event("SAMLET", f"KØB {o['sym']} ${o['size']:.2f} [{strateg.LABELS.get(o['strat'], o['strat'])}] | {o['why']}")
    for c in sc:
        closes.append({"acct": NAME, "sym": c["sym"], "pnl": c["pnl"], "pct": c["pct"], "why": c["why"], "strat": c["strat"]})
    # Store altcoins på Coinbase (PEPE, DOGE, XRP, SUI ...)
    a_budget = 0.0
    if "alts" in allowed:
        a_budget = eq * cap_pct / 100 * max(0.25, min(1.0, w.get("alts", 0.0) * len(w) / 2)) - invested(a, "alts")
        a_budget = max(0.0, min(a_budget, cap_left - _used - _su))
    trending = {c.get("sym") for c in (((st.get("forum") or {}).get("chef") or {}).get("coins") or [])}
    ao, ac, _au = alts.tick(st, a, eq, a_budget, size_mult(st, "alts", bt)[0] * tuning.get(st, "alts", "size"),
                            me, True, trending)
    for o in ao:
        opens.append({"acct": NAME, "sym": o["sym"], "size": o["size"], "side": "long", "strat": o["strat"]})
        log(st, "køb", sym=o["sym"], strat=o["strat"], size=round(o["size"], 2), why=str(o.get("why") or "")[:300])
        logger.event("SAMLET", f"KØB {o['sym']} ${o['size']:.2f} [Store altcoins] | {o['why']}")
    for c in ac:
        closes.append({"acct": NAME, "sym": c["sym"], "pnl": c["pnl"], "pct": c["pct"], "why": c["why"], "strat": c["strat"]})
    # The Hive: følg de bedste Hyperliquid-wallets, når 3+ er enige (skygge indtil den har bevist sig)
    h_budget = 0.0
    if "hive" in allowed:
        h_budget = eq * cap_pct / 100 * max(0.25, min(1.0, w.get("hive", 0.0) * len(w) / 2)) - invested(a, "hive")
        h_budget = max(0.0, min(h_budget, cap_left - _used - _su - _au))
    ho, hc, _hu = hive.tick(st, a, eq, h_budget, me, True)
    for o in ho:
        opens.append({"acct": NAME, "sym": o["sym"], "size": o["size"], "side": o["side"], "strat": o["strat"]})
        log(st, "køb", sym=o["sym"], strat=o["strat"], size=round(o["size"], 2), why=str(o.get("why") or "")[:300])
        logger.event("SAMLET", f"KØB {o['side']} {o['sym']} ${o['size']:.2f} [The Hive] | {o['why']}")
    for c in hc:
        closes.append({"acct": NAME, "sym": c["sym"], "pnl": c["pnl"], "pct": c["pct"], "why": c["why"], "strat": c["strat"]})
    tuning.review(st, {k: v["label"] for k, v in ALL.items()}, _load_trades,
                  lambda sid: ALL.get(sid, {}).get("sl_pct"),
                  note=lambda t: note(st, t), log=lambda sid, ch: log(st, "juster", strat=sid, why=ch))
    tuning.pm_live(st)
    review(st, cfg)
    return {"closes": closes, "opens": opens, "rug": rug, "sizes": sizes, "cand": cand, "mfail": mfail,
            "rejected": rejected, "fetched": fetched, "halted": halted}


# ---------------- visning ----------------
def view(st, cfg):
    b = box(st)
    bt = backtest()
    eq = total_equity(st)
    a = st["accounts"].get(NAME) or {}
    pm = st["accounts"].get(PM) or {}
    start = float(cfg.start_balance)
    now_ = b.get("now") or {}
    strategies = []
    for sid, s in ALL.items():
        rs = b["results"].get(sid) or []
        ok, why = approved(st, sid, bt)
        strategies.append({
            "id": sid, "label": s["label"], "desc": s["desc"], "stats": stats(rs),
            "weight": (now_.get("weights") or {}).get(sid, 0.0),
            "active": sid in (now_.get("allowed") or []), "approved": ok, "approvedWhy": size_mult(st, sid, bt)[1],
            "sizeMult": size_mult(st, sid, bt)[0],
            "open": sum(1 for p in a.get("positions", []) if p.get("arm") == sid),
            "backtest": (bt.get("strategies") or {}).get(sid),
            "slPct": s["sl_pct"], "group": "meme" if sid in STRATS else "major",
            "tune": {**tuning.START, **((b.get("tune") or {}).get(sid) or {})},
        })
    return {
        "equity": round(eq, 2), "start": start, "pnlPct": round((eq / start - 1) * 100, 2),
        "pnlUsd": round(eq - start, 2), "cash": round(float(a.get("cash") or 0), 2),
        "pm": {**(b.get("pm") or {"n": 0, "wins": 0, "usd": 0.0}), "shadow": b.get("pmShadow") or {"n": 0, "hits": 0, "pnl": 0.0},
               "live": bool(b.get("pmLive")),
               "open": sum(1 for p in a.get("positions", []) if p.get("chain") == "polymarket"),
               "invested": round(sum(p.get("cost_open") or 0 for p in a.get("positions", []) if p.get("chain") == "polymarket"), 2)},
        "realized": round(float(a.get("realized_pnl") or 0) + float(pm.get("realized_pnl") or 0), 2),
        "fees": round(float(a.get("fees_paid") or 0) + float(pm.get("fees_paid") or 0), 2),
        "slip": round(float(a.get("slip_cost") or 0), 2),
        "wins": int(a.get("wins") or 0), "losses": int(a.get("losses") or 0),
        "band": now_.get("band"), "capPct": now_.get("capPct"), "investedPct": now_.get("investedPct", 0.0),
        "score": now_.get("score"), "strategies": strategies,
        "halted": bool(b.get("halted")), "peak": round(float(b.get("peak") or start), 2),
        "ddPct": round((1 - eq / max(float(b.get("peak") or start), 1e-9)) * 100, 2),
        "ddStop": DD_STOP,
        "log": b["log"][-60:][::-1],
        "reviews": b["reviews"][-4:][::-1],
        "backtest": {"ts": bt.get("ts"), "note": bt.get("note"), "pools": bt.get("pools"),
                     "polymarket": bt.get("polymarket")},
        "rules": RULES_TEXT,
    }


RULES_TEXT = [
    "Rug-tjek som i runde 1 (uændret).",
    "Stop -1R, halvt salg ved +1R (stop til breakeven), trailing fra +0,6R: højst 35 % af toppen gives tilbage (mindst 2 % luft).",
    "Målet (+2R) skal være mindst 1,5x gebyr + slippage (~2 % pr. tur).",
    "Standardrisiko 1 % af kontoen hvis stoppet rammes. Større kun når Chefen og Strategen er enige; uenighed afgør Dommeren. Intet fast loft. Stadig begrænset af kontanter og 0,5 % af puljen.",
    "Pulje mindst $40k (Mellem-pool og Dyk) / $75k (Trend), højst 8 % likviditetsfald, handlen højst 0,5 % af puljen.",
    "Chefen godkender hvert forslag efter de hårde regler. Erfaring fra tidligere runder bruges ikke.",
    "Markedshumør: svagt 15 % · køligt 30 % · neutralt 45 % · stærkt 60 % investeret.",
    "25 % størrelse, indtil backtest (PF ≥ 1,1 på 20+ handler) eller egne handler (PF ≥ 1,2 på 10+) godkender strategien. Underkendt i backtest (PF < 0,8 på 20+): 10 % størrelse.",
    "-10 % fra toppen: alt sælges, og botten handler ikke mere i runden.",
    "Kapital flyttes mod den strategi, der virker bedst (profit factor i R).",
    "Polymarket: i skygge (ingen penge) siden 6/12 00:50. Agenten går selv live igen ved 30+ forudsigelser, 75 % ramt og positivt 'som om'-resultat.",
    "Selvjustering hver 30. min: hver agent retter sin egen størrelse, pause efter salg, exit-bekræftelse og likviditetskrav ud fra sine handler.",
    "Store mønter (BTC, ETH, SOL via Coinbase-kurser): Grid i sidelæns marked, Smart DCA i fald (højst 3 ekstra køb, stop -15 %), "
    "EMA/RSI-trend, Sentiment (Fear & Greed) og Funding-arbitrage (Hyperliquid). "
    "Hver strategi kan gå lang eller kort. Short på memecoins er papir-simuleret (lån 0,01 %/t). "
    "Omkostning 0,1 % + 0,05 % pr. vej.",
]


def preview(st, cfg):
    """Til dashboardet, før runde 2 er startet: hvad den samlede bot vil gøre."""
    bt = backtest()
    strategies = []
    for sid, s in ALL.items():
        ok, why = approved(st, sid, bt)
        strategies.append({"id": sid, "label": s["label"], "desc": s["desc"], "slPct": s["sl_pct"],
                           "approved": ok, "approvedWhy": size_mult(st, sid, bt)[1], "sizeMult": size_mult(st, sid, bt)[0],
                           "backtest": (bt.get("strategies") or {}).get(sid)})
    return {"strategies": strategies, "rules": RULES_TEXT, "start": float(cfg.start_balance), "pmStart": PM_START,
            "backtest": {"ts": bt.get("ts"), "note": bt.get("note"), "pools": bt.get("pools"),
                         "polymarket": bt.get("polymarket")}}
