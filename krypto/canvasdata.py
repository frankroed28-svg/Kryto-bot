"""Export the v2 snapshot for the Canvas Page (PAPIRPENGE only).
  python bot.py canvas-data   -> data/canvas-data.json + data/canvas-new.txt (ONE line: const SNAPSHOT: Snapshot = {...};)
  python bot.py canvas-mark-published -> copies canvas-new.txt to canvas-old.txt (= what the Page contains)"""
from __future__ import annotations

import json
from datetime import datetime
from zoneinfo import ZoneInfo

from . import engine as E, pressure, rounds, samlet, sides, team, vote
from .config import DATA_DIR, ROOT
from .equity import read_curves
from .regime import text as regime_text
from .state import load, now

ZONE = ZoneInfo("Europe/Copenhagen")
ZONE_LABEL = "Europe/Copenhagen"
MONTHS = ["jan.", "feb.", "mar.", "apr.", "maj", "jun.", "jul.", "aug.", "sep.", "okt.", "nov.", "dec."]


def _dt(ts):
    return datetime.fromtimestamp(float(ts), ZONE)


def _full(ts):
    if not ts:
        return "—"
    d = _dt(ts)
    return f"{d.day}. {MONTHS[d.month - 1]} {d.year} kl. {d.strftime('%H:%M')} ({ZONE_LABEL})"


def _short(ts):
    if not ts:
        return "—"
    d = _dt(ts)
    return f"{d.day}/{d.month} {d.strftime('%H:%M')}"


def _hm(ts):
    return _dt(ts).strftime("%H:%M:%S") if ts else "—"


def _jsonl(path, n=None):
    if not path.exists():
        return []
    out = []
    for line in path.read_text().splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out[-n:] if n else out


def _label(cfg, n):
    if n == "live":
        return cfg.live_strategy.label
    if n == "polymarket":
        return "Polymarket"
    if n == "leder":
        return "Følg lederen"
    if n == samlet.NAME:
        return samlet.LABEL
    arm = cfg.arms.get(n)
    return arm.label if arm else rounds.label_of(cfg, n)


def _round_file(n):
    try:
        return json.loads((DATA_DIR / "rounds" / f"round-{n}.json").read_text())
    except (OSError, ValueError):
        return None


def _prev_summary(n):
    """Kort udgave af en afsluttet runde til dashboardet."""
    r = _round_file(n)
    if not r:
        return None
    return {"n": r.get("n"), "startCph": r.get("startCph"), "endCph": r.get("endCph"),
            "total": r.get("total"), "lessons": r.get("lessons") or [],
            "leaderboard": [{k: x.get(k) for k in ("id", "label", "equity", "pnlUsd", "pnlPct", "capital", "wins", "losses")}
                            for x in r.get("leaderboard") or []]}


def snapshot_preview(cfg, st):
    """Runde 1 er slut, og runde 2 er ikke startet: vis den samlede bot, klar til start."""
    rnd = st.get("round") or {}
    n_next = int(rnd.get("n") or 1) + 1
    tmp = {"accounts": samlet.new_accounts(cfg), "regime": st.get("regime") or {},
           "round": {"n": n_next, "status": "klar", "start": now()}, "control": {"paused": True, "reason": "klar"},
           "samlet": {"results": (st.get("samlet") or {}).get("results") or {}, "log": [], "reviews": []},
           "knowledge": [{"ts": now(), "acct": "samlet", "text":
                          f"Runde {rnd.get('n')} er slut. Den samlede bot er klar til runde {n_next} og venter på, at du trykker start."}],
           "last_tick": st.get("last_tick"), "agents": st.get("agents") or {}}
    score = float((st.get("regime") or {}).get("score") or 50)
    bname, cap, allowed = samlet.band(score)
    w = samlet.weights(tmp, allowed, samlet.backtest())
    tmp["samlet"]["now"] = {"band": bname, "capPct": cap, "allowed": list(allowed), "investedPct": 0.0,
                            "score": score, "weights": {k: round(v, 3) for k, v in w.items()}}
    d = snapshot_samlet(cfg, tmp, preview=True)
    d["prev"] = _prev_summary(rnd.get("n") or 1)
    d["ready"] = True
    d["pauseReason"] = f"klar til runde {n_next} · tryk start"
    return d


def trade_plan(p, arms, st=None):
    """Planen for en åben handel: trin med pris og status (done / next / wait)."""
    from . import majors as MJ, polymarket as PMM
    e = float(p.get("entry_price") or 0)
    last = float(p.get("last_price") or e)
    held = (now() - float(p.get("opened") or now())) / 60
    sid = p.get("arm")
    steps = []

    def add(text, price=None, state="wait"):
        steps.append({"t": text, "px": price, "state": state})
    if p.get("chain") == "polymarket":
        avg = float(p.get("avg_px") or e)
        add(f"Købt {p.get('outcome', '')} til {avg:.2f} pr. andel", avg, "done")
        add(f"Sælg før tid, hvis buddet når {PMM.TP_BID:.2f} eller +{PMM.TP_GAIN * 100:.0f} % ({avg * (1 + PMM.TP_GAIN):.2f})",
            min(PMM.TP_BID, avg * (1 + PMM.TP_GAIN)), "next")
        add("Ellers afgøres den ved vinduets slut: $1 pr. andel ved rigtigt, $0 ved forkert")
        return steps
    if p.get("chain") in ("cex", "hl"):
        if sid == "dca":
            first = float(p.get("first_px") or e)
            add(f"Første køb {first:,.2f}", first, "done")
            for i, (d, mult) in enumerate(MJ.DCA_STEPS):
                done = len(p.get("adds") or []) > i
                add(f"Køb mere (x{_g(mult)}) ved -{_g(d)} %", first * (1 - d / 100), "done" if done else "wait")
            add(f"Sælg alt ved +{_g(MJ.DCA_TP)} % over gennemsnit", e * (1 + (MJ.DCA_TP + MJ.COST_RT) / 100), "next")
            add(f"Stop: sælg alt {_g(MJ.DCA_STOP)} % under første køb", first * (1 - MJ.DCA_STOP / 100))
        elif sid == "grid":
            add(f"Købt på gitterlinje {e:,.2f}", e, "done")
            if p.get("target"):
                add("Sælg en linje højere", float(p["target"]), "next")
            add("Stop, hvis kursen falder 3 % under gitteret")
        elif sid == "ema":
            sl = float(p.get("sl_used") or 3)
            add(f"Købt {e:,.2f}", e, "done")
            add(f"Stop -{_g(round(sl, 1))} % (2x ATR) = 1R", e * (1 - sl / 100), "next")
            add("Sælg, når RSI går over 75 (overkøbt)", None, "next")
            add("Sælg, når kursen lukker under 20 EMA", None, "next")
        elif sid == "sentiment":
            add(f"Købt {e:,.2f}" + (" (fyldt op)" if p.get("topped") else ""), e, "done")
            trail_on = float(p.get("max_price") or e) > e * 1.01
            add("Stop -5 %", e * 0.95, "wait" if trail_on else "next")
            add("Trailing aktiv: sælg 3 % under toppen" if trail_on else "Trailing starter ved +1 %: sælg 3 % under toppen",
                float(p.get("max_price") or e) * 0.97 if trail_on else e * 1.01, "next" if trail_on else "wait")
            add(f"Sælg senest efter 48 timer (om {max(0, 48 * 60 - held) / 60:.0f} t)")
        elif sid == "short":
            sl = float(p.get("sl_used") or 3)
            add(f"Short fra {e:,.2f} (tjener når kursen falder)", e, "done")
            add(f"Stop, hvis kursen stiger {_g(round(sl, 1))} % = 1R", e * (1 + sl / 100), "next")
            add(f"Trailing efter -{_g(round(sl, 1))} %: luk {_g(round(sl / 2, 1))} % over bunden", e * (1 - sl / 100))
            add("Luk, når kursen lukker over 20 EMA (nedtrend brudt)", None, "next")
            add(f"Luk senest efter 24 timer (om {max(0, 24 * 60 - held) / 60:.0f} t)")
        elif sid == "hive":
            sl = float(p.get("sl_used") or 3)
            short = p.get("side") == "short"
            sg = -1 if short else 1
            add(f"{'Short' if short else 'Long'} sammen med {len(p.get('addrs') or [])} hvaler (Hyperliquid)", e, "done")
            add(f"Stop {'+' if short else '-'}{_g(sl)} % = 1R", e * (1 - sg * sl / 100), "done" if p.get("tp1_done") else "next")
            add(f"Halvt salg ved {'-' if short else '+'}{_g(sl)} % (1R)", e * (1 + sg * sl / 100), "done" if p.get("tp1_done") else "wait")
            add("Trailing fra +0,6R: højst 35 % af toppen gives tilbage", None, "next" if p.get("trail_on") else "wait")
            add("Ud når halvdelen af hvalerne har lukket", None, "next")
            add(f"Senest efter 24 timer (om {max(0, 24 * 60 - held) / 60:.0f} t)")
        elif sid == "alts":
            sl = float(p.get("sl_used") or 4)
            add("Købt (Store altcoins, Coinbase)", e, "done")
            add(f"Stop -{_g(round(sl, 1))} % (2x ATR) = 1R", e * (1 - sl / 100), "done" if p.get("tp1_done") else "next")
            add(f"Sælg halvdelen ved +{_g(round(sl, 1))} % (1R), stop til breakeven", e * (1 + sl / 100),
                "done" if p.get("tp1_done") else "wait")
            add(f"Trailing fra +{_g(round(0.6 * sl, 1))} %: højst 35 % af toppen gives tilbage",
                p.get("stop_px") if p.get("trail_on") else e * (1 + 0.6 * sl / 100), "next" if p.get("trail_on") else "wait")
            add(f"Sælg resten senest efter 72 timer (om {max(0, 72 * 60 - held) / 60:.0f} t)")
        elif str(sid).startswith("lab_"):
            sl = float(p.get("sl_used") or 1)
            tp = float(p.get("tp_pct") or 2 * sl)
            short = p.get("side") == "short"
            add(f"{'Short' if short else 'Købt'} (Strategens metode, godkendt af Chefen)", e, "done")
            add(f"Stop {'+' if short else '-'}{_g(round(sl, 1))} % = 1R", e * (1 + sl / 100) if short else e * (1 - sl / 100), "next")
            add(f"Mål {'-' if short else '+'}{_g(round(tp, 1))} %: sælg alt", e * (1 - tp / 100) if short else e * (1 + tp / 100), "next")
            add(f"Sælg senest efter 24 timer (om {max(0, 24 * 60 - held) / 60:.0f} t)")
        elif sid == "funding":
            add(f"Spot long + perp short fra {e:,.2f}: kursen er ligegyldig, renten tjenes", e, "done")
            add(f"Tjent indtil nu ${float(p.get('funding_usd') or 0):.2f}", None, "done")
            add(f"Luk, når renten falder under {_g(MJ.FUND_OUT)} % om året", None, "next")
        return steps
    a = arms.get(sid)
    if a is None:
        return steps
    sl, tp1, ta, tr = float(p.get("sl_used") or a.sl_pct), float(a.tp1_pct), float(a.trail_act_pct), float(a.trail_pct)
    tp_done, trailing = bool(p.get("tp1_done")), bool(p.get("trailing"))
    add("Købt", e, "done")
    add(f"Stop -{_g(sl)} % = 1R" + (" (flyttet til breakeven)" if tp_done and not trailing else ""),
        float(p.get("sl") or e * (1 - sl / 100)), "done" if trailing else "next")
    dyn = getattr(a, "trail_dyn", False)
    add(f"Trailing fra +{_g(ta)} %: stop følger " + ("toppen, højst 35 % af gevinsten gives tilbage" if dyn else f"{_g(tr)} % under toppen"),
        e * (1 + ta / 100), "done" if trailing else "wait")
    add(f"Sælg halvdelen ved +{_g(tp1)} % ({_g(round(tp1 / sl, 1))}R), stop til breakeven", e * (1 + tp1 / 100), "done" if tp_done else "wait")
    add("Resten løber med trailing-stoppet; alt sælges ved +100 %", e * 2, "wait")
    if not tp_done:
        add(f"Tids-exit: ikke +{_g(float(a.stale_gain_pct))} % inden {_g(float(a.stale_min))} min"
            f" (om {max(0, float(a.stale_min) - held):.0f} min)", None, "wait")
    add(f"Tids-stop efter {_g(float(a.time_stop_min) / 60)} t", None, "wait")
    add("Nødexit, hvis puljens likviditet styrtdykker (rug-vagt)", None, "wait")
    return steps


def _g(x):
    return f"{float(x):g}".replace(".", ",")


def _px(x):
    x = float(x or 0)
    return f"{x:,.2f}" if x >= 1 else f"{x:.6g}"


def snapshot_samlet(cfg, st, preview=False):
    """Runde 2+: dashboard-data for ÉN samlet bot."""
    samlet.install(cfg)
    from . import strateg as _st0
    _st0.register(st, cfg)
    accts = st["accounts"]
    rg = st.get("regime", {})
    lt = st.get("last_tick")
    ctrl = st.get("control") or {}
    rnd = st.get("round") or {}
    view = samlet.view(st, cfg)
    from . import strateg as _strateg
    names = {**{s: samlet.ALL[s]["label"] for s in samlet.ALL}, **_strateg.LABELS, "optimist": "Optimisten (fjernet)"}
    positions = []
    for n in (samlet.NAME, samlet.PM):
        for p in (accts.get(n) or {}).get("positions", []):
            sl = float(p.get("sl_used") or 0)
            pnl = E.pos_pnl_pct(p)
            positions.append({
                "acctId": n, "strat": p.get("arm"), "stratLabel": names.get(p.get("arm"), "Polymarket"),
                "symbol": p["symbol"], "chain": p.get("chain"), "size": round(p.get("cost_open") or p["cost"], 2),
                "pnlPct": round(pnl, 1), "r": round(pnl / sl, 2) if sl else None,
                "heldMin": round((now() - p["opened"]) / 60), "tp1": bool(p.get("tp1_done")),
                "trailing": bool(p.get("trailing")), "entry": p["entry_price"], "last": p["last_price"],
                "stop": p.get("sl"), "slPct": sl or None, "url": p.get("url"),
                "reason": _cut(p.get("entry_reason"), 400),
                "plan": trade_plan(p, cfg.arms or {}, st), "side": p.get("side", "long"),
                "maxPct": round(E.pos_pnl_pct(p, p.get("min_price") if p.get("side") == "short" else p.get("max_price")), 1)
                          if p.get("max_price") else None,
            })
    start_r = float(rnd.get("start") or 0)
    trades = []
    for r in ([] if preview else _jsonl(DATA_DIR / "shadow_trades.jsonl")):
        if r.get("type") != "close" or r.get("acct") not in (samlet.NAME, samlet.PM) or (r.get("ts") or 0) < start_r:
            continue
        sl = None
        if r.get("acct") == samlet.NAME:
            sl = float(samlet.ALL.get(r.get("arm"), {}).get("sl_pct") or 0) or None
        pct = float(r.get("pnl_pct") or 0)
        trades.append({"time": _short(r.get("ts")), "ts": r.get("ts"), "acctId": r.get("acct"),
                       "strat": r.get("arm"), "stratLabel": names.get(r.get("arm"), "Polymarket"),
                       "symbol": r.get("symbol", "?"), "pnlPct": round(pct, 1), "pnlUsd": round(r.get("pnl_usd") or 0, 2),
                       "r": round(pct / sl, 2) if sl else None, "size": round(r.get("size_usd") or 0, 2),
                       "heldMin": round(r.get("held_min") or 0), "exit": _cut(r.get("reason"), 160),
                       "entry": _cut(r.get("entry_reason", ""), 400), "url": r.get("url")})
    trades = trades[-200:][::-1]
    head, crow = ([], []) if preview else read_curves()
    idx = [i for i, n in enumerate(head) if n in (samlet.NAME, samlet.PM)]
    if len(crow) > 160:
        step = len(crow) / 160.0
        crow = [crow[int(i * step)] for i in range(160)] + [crow[-1]]
    curve = {"t": [_hm(r[0])[:5] for r in crow], "values": [round(sum(r[i] for i in idx), 2) for r in crow]}
    talk = [{"t": _dt(float(k.get("ts") or now())).strftime("%H:%M"), "text": k.get("text") or ""}
            for k in (st.get("knowledge") or [])[-20:]][::-1]
    tail = []
    log_path = DATA_DIR / "log.txt"
    if log_path.exists() and not preview:
        tail = [x.replace("[2026-", "[") for x in log_path.read_text().splitlines()[-14:]]
    # ---- agenterne: hvad hver del af botten gjorde i seneste tick
    ag = st.get("agents") or {}
    fl = st.get("flow") or {}
    sb = st.get("samlet") or {}
    nw = sb.get("now") or {}
    watch = (st.get("mx") or {}).get("watch") or {}
    feed = []
    if log_path.exists() and not preview:
        for line in log_path.read_text().splitlines()[-60:]:
            if len(line) < 32 or not line.startswith("["):
                continue
            try:
                t = line[12:17]
                tag = line[23:31].strip()
                text = line[33:].strip()
            except Exception:  # noqa
                continue
            feed.append({"t": t, "agent": tag, "text": _cut(text, 220)})
        feed = feed[-30:][::-1]
    agents = {
        "scanner": {**(ag.get("scanner") or {}),
                    "sources": dict(sorted(__import__("collections").Counter(
                        s_ for w in (st.get("watchlist") or {}).values() for s_ in (w.get("src") or [])).items(),
                        key=lambda kv: -kv[1]))},
        "regime": {"band": nw.get("band"), "score": nw.get("score"), "cap": nw.get("capPct"),
                   "allowed": nw.get("allowed") or [], "label": rg.get("label"), "sol": rg.get("sol"), "eth": rg.get("eth")},
        "signal": {"candidates": (ag.get("signal") or {}).get("candidates", 0), "funnel": sb.get("funnel") or {},
                   "fails": (ag.get("signal") or {}).get("market_fail_top") or [],
                   "list": fl.get("candidates") or []},
        "rug": {"fetched": (ag.get("rugcheck") or {}).get("fetched", 0),
                "rejected": (ag.get("rugcheck") or {}).get("rejected_top") or [], "last": fl.get("rug")},
        "sizer": fl.get("sizer"),
        "executor": {"opens": fl.get("opens") or [], "closes": fl.get("closes") or []},
        "majors": watch,
        "pm": sb.get("pmSeen") or [],
        "risk": {"dd": None, "invested": nw.get("investedPct"), "cap": nw.get("capPct")},
        "tickS": ag.get("tick_s"),
    }
    prev_n = (st.get("prevRound") or {}).get("n") or (rnd.get("n") or 2) - 1
    return {
        "mode": "samlet",
        "updated": _full(now()), "updatedTs": now(),
        "lastTick": _full(lt), "lastTickTs": lt, "lastTickShort": _short(lt),
        "running": not ctrl.get("paused") and rnd.get("status") == "running",
        "paused": bool(ctrl.get("paused")), "pauseReason": ctrl.get("reason") or "",
        "start": float(cfg.start_balance),
        "samlet": view, "positions": positions, "trades": trades, "curve": curve,
        "regime": {"score": rg.get("score"), "label": rg.get("label"), "sol": rg.get("sol"), "eth": rg.get("eth"),
                   "text": regime_text(rg) if rg else ""},
        "round": {"n": rnd.get("n"), "status": rnd.get("status"), "start": rnd.get("start"), "end": rnd.get("end"),
                  "startLabel": rounds.cph(rnd["start"]) if rnd.get("start") else "",
                  "endLabel": rounds.cph(rnd["end"]) if rnd.get("end") else "",
                  "sellUntil": (float(rnd["end"]) + rounds.SELL_WINDOW_SEC) if rnd.get("end") else None,
                  "ended": rnd.get("status") == "finished",
                  "winding": rnd.get("status") == "running" and bool(rnd.get("end")) and now() >= float(rnd["end"])},
        "talk": talk, "tail": tail, "agents": agents, "feed": feed,
        "forum": {"posts": [{"t": _dt(float(p["ts"])).strftime("%H:%M"), "agent": p["agent"], "name": p["name"],
                             "text": p["text"], "kind": p.get("kind")}
                            for p in ((st.get("forum") or {}).get("posts") or [])[-80:]][::-1],
                  "chef": {k: v for k, v in ((st.get("forum") or {}).get("chef") or {}).items() if k != "hot"},
                  "hot": len(((st.get("forum") or {}).get("chef") or {}).get("hot") or {}),
                  "lab": _strateg.view(st), "skeptiker": __import__("krypto.skeptiker", fromlist=["view"]).view(st),
                  "hive": __import__("krypto.hive", fromlist=["view"]).view(st)},
        "prev": _prev_summary(prev_n) if prev_n >= 1 else None,
        "markets": (st.get("agents") or {}).get("scanner", {}).get("markets") or 0,
        "candidates": (st.get("flow") or {}).get("candidates") or [],
        "marketFails": (st.get("flow") or {}).get("marketFails") or [],
    }


def _cut(s, n=160):
    s = str(s or "")
    return s if len(s) <= n else s[: n - 1] + "…"


def _count_lines(path):
    if not path.exists():
        return 0
    return sum(1 for _ in open(path))


def _agent_cards(st, cfg, live, rg, L, flow, stats):
    """Real badges + one-line details from the last tick / cumulative stats."""
    sc, sg, rc = st.get("agents", {}).get("scanner", {}), st.get("agents", {}).get("signal", {}), st.get("agents", {}).get("rugcheck", {})
    paused = bool((st.get("control") or {}).get("paused") or flow.get("paused"))
    nxt = flow.get("next") or {}
    rug = flow.get("rug")
    sizer = flow.get("sizer")
    opens = flow.get("opens") or []
    closes = flow.get("closes") or []
    n_markets = sc.get("markets") or 0
    n_cand = sg.get("candidates") or 0
    log_n = _count_lines(DATA_DIR / "log.txt")
    live_eq = E.equity(live)
    n_closes_live = live["trades_closed"]
    open_n = sum(len(a["positions"]) for a in st["accounts"].values())

    # SCANNER
    if n_markets:
        scan_badge, scan_tone = "SCAN", "blue"
        if nxt:
            scan_detail = f"next ${nxt['sym']} · {nxt['metric']}"
        elif n_cand:
            scan_detail = f"{n_cand} kandidater · {n_markets} markeder"
        else:
            scan_detail = f"{n_markets} markeder overvåget · {sc.get('new', 0)} nye"
    else:
        scan_badge, scan_tone, scan_detail = "IDLE", "idle", "ingen markeder denne tick"

    # RUGCHECK
    if rug:
        if rug["ok"]:
            rug_badge, rug_tone, rug_detail = "PASS", "ok", f"passed ${rug['sym']}" + (f" · {rug['note']}" if rug.get("note") else "")
        else:
            rug_badge, rug_tone, rug_detail = "FAIL", "bad", f"afvist ${rug['sym']}" + (f" · {rug['note']}" if rug.get("note") else "")
    elif rc.get("fetched"):
        rug_badge, rug_tone, rug_detail = "SCAN", "blue", f"{rc['fetched']} opslag denne tick"
    else:
        top = (rc.get("rejected_top") or sg.get("market_fail_top") or [])
        extra = (", ".join(f"{k} ({v})" for k, v in top[:2]) if top else "ingen opslag")
        rug_badge, rug_tone, rug_detail = "IDLE", "idle", extra

    # REGIME
    score = rg.get("score") or 0
    lab = rg.get("label") or "?"
    if score >= 60:
        reg_badge, reg_tone = "LIVE", "ok"
    elif score >= 45:
        reg_badge, reg_tone = "UPDATE", "warm"
    else:
        reg_badge, reg_tone = "WAIT", "warn"
    reg_detail = f"{lab} {score:.0f}/100 · SOL {rg.get('sol', 0):+.1f}% ETH {rg.get('eth', 0):+.1f}%"

    # SIZER
    if sizer and sizer.get("ok"):
        size_badge, size_tone = "LIVE", "ok"
        size_detail = f"{sizer['pct']:g}% of ${live_eq:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".") if False else f"{sizer['pct']:g}% eq · ${sizer['sym']}"
        size_detail = f"{sizer['pct']:g}% eq · ${sizer['sym']}"
    elif sizer:
        size_badge, size_tone, size_detail = "IDLE", "idle", _cut(sizer.get("note") or "ingen størrelse", 90)
    else:
        size_badge, size_tone = "IDLE", "idle"
        size_detail = f"¼-Kelly {L.get('kelly_mult', 1):.2f}x · regime x{rg.get('mult', 1):.2f}"

    # EXECUTOR
    if paused:
        ex_badge, ex_tone, ex_detail = "STOP", "bad", "pauset — ingen nye køb"
    elif opens:
        o = opens[-1]
        acct = "LIVE" if o["acct"] == "live" else _label(cfg, o["acct"])
        ex_badge, ex_tone = "LIVE", "ok"
        ex_detail = f"{(o.get('side') or 'long').upper()} ${o['sym']} slip {o.get('slip', 0):.1f}% · {acct}"
    elif closes:
        c = closes[-1]
        ex_badge, ex_tone = "WRITE", "warn"
        ex_detail = f"EXIT ${c['sym']} {c['pct']:+.1f}% · {_label(cfg, c['acct'])}"
    elif open_n:
        # leftover open (shadow or live) from earlier ticks
        pos = next(p for a in st["accounts"].values() for p in a["positions"])
        pnl = E.pos_pnl_pct(pos)
        ex_badge, ex_tone = "LIVE", "ok"
        ex_detail = f"{(pos.get('side') or 'long').upper()} ${pos['symbol']} {pnl:+.1f}% live · slip {pos.get('entry_slip', 0):.1f}%"
    else:
        ex_badge, ex_tone, ex_detail = "IDLE", "idle", "ingen åben LIVE-handel"

    # LEARNER
    blocked = list((L.get("blocked") or {}))
    chg = L.get("changes") or []
    if chg and now() - chg[-1]["ts"] < 15 * 60:
        lr_badge, lr_tone = "UPDATE", "warm"
    else:
        lr_badge, lr_tone = "IDLE", "idle"
    lr_detail = f"Dip-køb · {len(blocked)} blokerede"

    # LOGGER
    last_trade = None
    for rec in reversed(_jsonl(DATA_DIR / "trades.jsonl") + _jsonl(DATA_DIR / "shadow_trades.jsonl")):
        last_trade = rec
        break
    if last_trade:
        log_badge, log_tone = "WRITE", "ok"
        kind = "enter" if last_trade.get("type") == "open" else ("exit" if last_trade.get("type") == "close" else last_trade.get("type"))
        log_detail = f"line #{log_n} · {kind} ${last_trade.get('symbol', '?')}"
    else:
        log_badge, log_tone, log_detail = "IDLE", "idle", f"line #{log_n} · venter på første handel"

    # EQUITY
    eq_badge, eq_tone = "UPDATE", "ok"
    if closes:
        c = closes[-1]
        eq_detail = f"{c['pnl']:+.2f} last close · ${c['sym']}"
    else:
        eq_detail = f"${live_eq:,.2f} · {n_closes_live} closes".replace(",", " ")

    active = flow.get("active") or ("LOGGER" if paused else "SCANNER")
    cards = [
        {"name": "SCANNER", "role": "Finder markeder", "badge": scan_badge, "tone": scan_tone,
         "detail": scan_detail, "stat": f"{stats.get('SCANNER', {}).get('new_tokens', 0)} tokens fundet", "icon": "scan"},
        {"name": "RUGCHECK", "role": "Holdere, insidere, LP", "badge": rug_badge, "tone": rug_tone,
         "detail": _cut(rug_detail, 90), "stat": f"{stats.get('RUGCHECK', {}).get('pass', 0)} pass / {stats.get('RUGCHECK', {}).get('fail', 0)} fail", "icon": "rug"},
        {"name": "REGIME", "role": "Markedshumør", "badge": reg_badge, "tone": reg_tone,
         "detail": reg_detail, "stat": f"størrelse x{rg.get('mult', 1):.2f}", "icon": "reg"},
        {"name": "SIZER", "role": "Rug-sikker størrelse", "badge": size_badge, "tone": size_tone,
         "detail": _cut(size_detail, 90), "stat": f"{stats.get('SIZER', {}).get('sized', 0)} sized", "icon": "size"},
        {"name": "EXECUTOR", "role": "Simulerede fills", "badge": ex_badge, "tone": ex_tone,
         "detail": ex_detail, "stat": f"{stats.get('EXECUTOR', {}).get('opens', 0)} køb / {stats.get('EXECUTOR', {}).get('closes', 0)} salg", "icon": "exec"},
        {"name": "LEARNER", "role": "Lærer af handler", "badge": lr_badge, "tone": lr_tone,
         "detail": lr_detail, "stat": f"{len(chg)} ændringer", "icon": "learn"},
        {"name": "LOGGER", "role": "Ingen handel uden grund", "badge": log_badge, "tone": log_tone,
         "detail": log_detail, "stat": f"{log_n} linjer", "icon": "log"},
        {"name": "EQUITY", "role": "Saldo pr. konto", "badge": eq_badge, "tone": eq_tone,
         "detail": eq_detail, "stat": f"{st.get('ticks', 0)} ticks", "icon": "eq"},
    ]
    for c in cards:
        c["active"] = c["name"] == active
        if paused and c["name"] == "EXECUTOR":
            c["active"] = True
    return cards, log_n, active



def _uniq_tiles(tiles):
    out, seen = [], set()
    for t in tiles:
        k = t.get("sym")
        if k in seen:
            continue
        seen.add(k)
        out.append(t)
    return out[:4]


def _pad_tiles(tiles, positions):
    seen = {t["sym"] for t in tiles}
    for p in positions:
        if len(tiles) >= 4:
            break
        if p["symbol"] in seen:
            continue
        seen.add(p["symbol"])
        tiles.append({"sym": p["symbol"], "metric": f"{p['pnlPct']:+.1f}% live", "up": p["pnlPct"] >= 0, "chain": p["chain"]})
    return tiles[:4]


def snapshot(cfg):
    st = load(cfg)
    if st.get("mode") == "v1":
        from .v1 import view as v1view
        return v1view.snapshot(cfg, st)
    if st.get("mode") == "samlet":
        return snapshot_samlet(cfg, st)
    if getattr(cfg, "mode", "") == "samlet" and (st.get("round") or {}).get("status") == "finished":
        return snapshot_preview(cfg, st)
    accts = st["accounts"]
    L = st.get("learner", {})
    rg = st.get("regime", {})
    stats = st.get("stats", {})
    flow = st.get("flow") or {}
    lt = st.get("last_tick")
    follow = L.get("arm", cfg.learner_default_arm)
    post = L.get("posterior", {})
    live = accts["live"]
    cards, log_n, active = _agent_cards(st, cfg, live, rg, L, flow, stats)

    lead_box = st.get("leader") or {}
    lead_id = lead_box.get("arm") if lead_box.get("arm") in cfg.arms else None

    def acct_row(n, a):
        eq = E.equity(a)
        cap = float(a.get("capital_adj") or 0)  # flyttet kapital: ikke gevinst/tab
        tc = a["wins"] + a["losses"]
        desc = ("Køb et dip i en optrend" if n == "live"
                else "Korte krypto Up/Down, papirpenge" if n == "polymarket"
                else "Handler med reglerne fra den bot, der tjener mest i runden" if n == "leder"
                else cfg.arms[n].desc)
        start = float(a.get("start") or cfg.start_balance)
        own_usd = eq - cap - start
        base = start + max(0.0, cap)
        return {"id": n, "label": _label(cfg, n), "desc": desc,
                "equity": round(eq, 2), "pnlPct": round(own_usd / base * 100, 2) if base else 0,
                "pnlUsd": round(own_usd, 2),
                "capital": round(cap, 2),
                "realized": round(a["realized_pnl"], 2), "wins": a["wins"], "losses": a["losses"], "trades": tc,
                "winRate": round(a["wins"] / tc * 100) if tc else None, "open": len(a["positions"]),
                "fees": round(a["fees_paid"], 2), "slip": round(a.get("slip_cost", 0), 2),
                "ddPct": round((1 - eq / a["peak_equity"]) * 100, 1) if a["peak_equity"] else 0,
                "post": post.get(n, {}).get("mean"), "followed": n == follow,
                "tweak": (st.get("tweaks") or {}).get(n) or "",
                "strategy": (f"følger {_label(cfg, lead_id)}" if n == "leder" and lead_id
                             else (st.get("strategies") or {}).get(n) or ""),
                "isLeader": n == lead_id}

    # LIVE (Dip-køb) er fjernet fra visningen.
    order = [*list(cfg.arms), "leder", "polymarket"]
    rows = [acct_row(n, accts[n]) for n in order if n in accts]
    head, crow = read_curves()
    if len(crow) > 120:
        step = len(crow) / 120.0
        crow = [crow[int(i * step)] for i in range(120)] + [crow[-1]]
    curve = {"t": [_hm(r[0])[:5] for r in crow], "series": [{"id": n, "label": _label(cfg, n),
                                                           "values": [round(r[i], 2) for r in crow]}
                                                          for i, n in enumerate(head[1:], start=1) if n != "live"]}

    positions = []
    for n, a in accts.items():
        if n == "live":
            continue
        for p in a["positions"]:
            pnl = E.pos_pnl_pct(p)
            positions.append({
                "side": p.get("side", "long"),
                "acct": _label(cfg, n), "acctId": n, "symbol": p["symbol"], "chain": p["chain"],
                "size": round(p.get("cost_open") or p["cost"], 2), "cost": round(p["cost"], 2),
                "pnlPct": round(pnl, 1),
                "heldMin": round((now() - p["opened"]) / 60),
                "tp1": bool(p.get("tp1_done")), "trailing": bool(p.get("trailing")),
                "entry": p["entry_price"], "last": p["last_price"],
                "slip": round(p.get("entry_slip") or 0, 2),
                "url": p.get("url"), "reason": _cut(p["entry_reason"], 200),
            })

    raw = [r for r in _jsonl(DATA_DIR / "shadow_trades.jsonl") if r.get("acct") and r.get("acct") != "live"]
    raw.sort(key=lambda r: r.get("ts") or 0)
    log_rows = []
    trades = []
    round_start = float((st.get("round") or {}).get("start") or 0)
    acct_trades = {r["id"]: [] for r in rows}
    for r in raw:
        kind = r.get("type")
        pill = "ENTER" if kind == "open" else ("EXIT" if kind == "close" else "PART")
        right = money_plain(r.get("size_usd") or r.get("net") or 0) if pill != "EXIT" else (
            f"{r.get('pnl_usd', 0):+.2f} ({r.get('pnl_pct', 0):+.1f}%)"
        )
        log_rows.append({
            "time": _hm(r.get("ts")),
            "pill": pill,
            "symbol": r.get("symbol", "?"),
            "acct": _label(cfg, r["acct"]),
            "reason": _cut(r.get("reason") or r.get("entry_reason") or "", 140),
            "right": right,
        })
        if kind == "close" and r["acct"] in acct_trades and (r.get("ts") or 0) >= round_start:
            acct_trades[r["acct"]].append({
                "time": _short(r["ts"]), "symbol": r.get("symbol", "?"),
                "pnlPct": round(r.get("pnl_pct") or 0, 1), "pnlUsd": round(r.get("pnl_usd") or 0, 2),
                "size": round(r.get("size_usd") or 0, 2), "heldMin": round(r.get("held_min") or 0),
                "exit": _cut(r.get("reason"), 110), "entry": _cut(r.get("entry_reason", ""), 220),
                "url": r.get("url"), "side": r.get("side", "long")})
        if kind == "close":
            trades.append({"time": _short(r["ts"]), "acct": _label(cfg, r["acct"]), "acctId": r["acct"], "symbol": r["symbol"],
                           "side": r.get("side", "long"),
                           "pnlPct": round(r["pnl_pct"], 1), "pnlUsd": round(r["pnl_usd"], 2),
                           "heldMin": round(r.get("held_min", 0)),
                           "exit": _cut(r["reason"], 90), "entry": _cut(r.get("entry_reason", ""), 170)})
    trades = trades[-16:][::-1]
    acct_trades = {k: v[-150:][::-1] for k, v in acct_trades.items()}
    log_rows = log_rows[-16:][::-1]

    table = []
    for feat, bs in (L.get("table") or {}).items():
        for b, t in bs.items():
            table.append([feat, b, t["n"], t["n_v2"], t["mean"], t["winrate"]])
    logs = [_cut(x, 160) for x in ((DATA_DIR / "log.txt").read_text().splitlines()[-14:] if (DATA_DIR / "log.txt").exists() else [])]
    tail = [x.split("] ", 1)[-1] if "] " in x else x for x in (
        (DATA_DIR / "log.txt").read_text().splitlines()[-8:] if (DATA_DIR / "log.txt").exists() else [])]

    # headline pill
    opens = flow.get("opens") or []
    closes = flow.get("closes") or []
    round_view = rounds.view(st, cfg, rows)
    running = not st.get("control", {}).get("paused", False)
    if round_view and round_view.get("ended"):
        headline = {"agent": "CONTROL", "text": "Pause — runde slut", "tone": "bad"}
    elif not running:
        headline = {"agent": "CONTROL", "text": "STOPPET · alle solgt / ingen nye køb", "tone": "bad"}
    elif opens:
        o = opens[-1]
        who = f" ({_label(cfg, o['acct'])})"
        headline = {"agent": "EXECUTOR", "text": f"ENTERED ${o['sym']}{who}", "tone": "ok"}
    elif closes:
        c = closes[-1]
        headline = {"agent": "EXECUTOR", "text": f"EXIT ${c['sym']} {c['pct']:+.1f}%", "tone": "warn"}
    elif n_cand := (st.get("agents", {}).get("signal", {}) or {}).get("candidates"):
        headline = {"agent": "SCANNER", "text": f"WATCHING {flow.get('tiles') and flow['tiles'][0]['sym'] or (str(n_cand) + ' kandidater')}", "tone": "ok"}
    else:
        headline = {"agent": "SCANNER", "text": f"{(st.get('agents') or {}).get('scanner', {}).get('markets', 0)} MARKETS", "tone": "ok"}

    sizer_box = "ingen size denne tick"
    if flow.get("sizer") and flow["sizer"].get("ok"):
        sizer_box = f"{flow['sizer']['pct']:g}% eq · ${flow['sizer']['sym']}"
    elif L.get("kelly_note"):
        sizer_box = L["kelly_note"]
    last_close = None
    if closes:
        last_close = f"{closes[-1]['pnl']:+.2f} last close"
    return {
        "v": 2, "updated": _full(now()), "updatedTs": round(now()), "lastTick": _full(lt), "lastTickTs": round(lt or 0),
        "lastTickShort": _short(lt), "ticks": st.get("ticks", 0), "start": cfg.start_balance,
        "createdTs": round(st.get("created") or now()),
        "running": running,
        "controlSince": _full(st.get("control", {}).get("since")), "controlReason": st.get("control", {}).get("reason", ""),
        "follow": follow, "followLabel": _label(cfg, follow), "accounts": rows, "curve": curve,
        "regime": {k: rg.get(k) for k in ("score", "label", "sol", "eth", "bnb", "breadth", "active", "mult", "median_h1")},
        "regimeHist": [[_hm(t)[:5], sc_] for t, sc_ in st.get("regime_hist", [])[-60:]],
        "agents": cards,
        "positions": positions, "trades": trades, "acctTrades": acct_trades,
        "learner": {"kelly": L.get("kelly_mult", 1), "kellyNote": L.get("kelly_note", ""),
                    "blocked": [{"k": k, "mean": v["mean"], "n": v["n"]} for k, v in (L.get("blocked") or {}).items()],
                    "changes": [{"t": _short(c["ts"]), "msg": c["msg"]} for c in L.get("changes", [])[-10:]][::-1],
                    "post": [{"id": k, "label": _label(cfg, k), "mean": v["mean"], "n": v["n"], "a": v["a"], "b": v["b"]}
                             for k, v in post.items()],
                    "table": table},
        "log": [_cut(x, 170).replace("[2026-", "[") for x in logs][::-1],
        "tail": tail,
        "logRows": log_rows,
        "logLine": log_n,
        "headline": headline,
        "active": active,
        "flow": {
            "tiles": _pad_tiles(_uniq_tiles(flow.get("tiles") or []), positions),
            "checked": flow.get("checked") or 0,
            "checkedTick": flow.get("checkedTick") or 0,
            "filtered": flow.get("filtered") or 0,
            "skipped": flow.get("skipped") or 0,
            "rug": flow.get("rug"),
            "sizer": sizer_box,
            "lastClose": last_close,
            "next": flow.get("next"),
        },
        "watching": (st.get("agents") or {}).get("scanner", {}).get("markets") or 0,
        "round": round_view,
        "mode": "multi",
        "next": samlet.preview(st, cfg) if getattr(cfg, "mode", "") == "samlet" else None,
        "prev1": _prev_summary(1) if (st.get("round") or {}).get("status") == "finished" else None,
        "sides": sides.view(st),
        "team": team.view(st),
        "vote": vote.view(st),
        "pressure": pressure.view(st),
        "leader": ({"id": lead_id, "label": _label(cfg, lead_id), "since": _short(lead_box.get("since")),
                    "switches": len(lead_box.get("switches") or [])} if lead_id else None),
    }


def money_plain(x):
    try:
        return f"${float(x):,.2f}"
    except (TypeError, ValueError):
        return "$0.00"


def line(data):
    return "const SNAPSHOT: Snapshot = " + json.dumps(data, ensure_ascii=False, separators=(",", ":")) + ";"


def write(cfg):
    data = snapshot(cfg)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    (DATA_DIR / "canvas-data.json").write_text(payload)
    docs = ROOT / "docs"
    docs.mkdir(parents=True, exist_ok=True)
    (docs / "data.json").write_text(payload)
    (DATA_DIR / "canvas-new.txt").write_text(line(data))
    old = DATA_DIR / "canvas-old.txt"
    status = "UPDATE"
    if old.exists():
        try:
            prev = json.loads(old.read_text()[len("const SNAPSHOT: Snapshot = "):-1])
            if (prev.get("lastTickTs") == data.get("lastTickTs") and prev.get("positions") == data.get("positions")
                    and prev.get("log") == data.get("log")):
                status = "NOOP"
        except Exception:  # noqa
            status = "UPDATE"
    else:
        status = "NO_OLD"
    return data, status


def mark_published():
    new, old = DATA_DIR / "canvas-new.txt", DATA_DIR / "canvas-old.txt"
    old.write_text(new.read_text())
