#!/usr/bin/env python3
"""Krypto PAPER-trading bot v2 — PAPIRPENGE ONLY. No exchange keys, no wallets, no real orders.

Usage:
  python bot.py tick                   one full pipeline pass (all accounts)
  python bot.py status                 balances for all paper accounts
  python bot.py trades [N]             last N LIVE trade records
  python bot.py dashboard              render data/dashboard.png
  python bot.py reset                  archive data/ and start fresh ($1000 per account)
  python bot.py stop                   sell ALL open paper positions now ("manuel stop") + pause new entries
  python bot.py start                  resume trading
  python bot.py check                  data-source health check
  python bot.py canvas-data            build the Page SNAPSHOT line (UPDATE/NOOP/NO_OLD)
  python bot.py canvas-mark-published  after a successful EditCanvas
"""
import json
import os
import re
import shutil
import sys
import time
from collections import Counter

from krypto import config, data as D, engine as E, equity, lab, leader, learner, logger, polymarket, regime, rounds, scanner, chance, forum, pressure, samlet, security, sides, star, state, team, vote
from krypto.state import now

cfg = config.load()
DATA = config.DATA_DIR


def cat(x):
    return re.sub(r"\s+", " ", re.sub(r"(^|\s)([$0-9<>≥+(?-][^\s]*)", " ", x.split(";")[0])).strip()


def short_flag(f):
    """Signal-tekst fra det spejlvendte marked, skrevet som det rigtige fald."""
    if f.startswith("tilbageslag"):
        # Spejlet tilbageslag = et kort opspring i en nedtrend.
        f = f.replace("tilbageslag 5m -", "opspring 5m +").replace("i optrend", "i nedtrend")
        return re.sub(r"(1t|24t) \+", r"\1 -", f)
    if f.startswith("major dip 5m -"):
        return f.replace("major dip 5m -", "major pop 5m +")
    f = f.replace("køb/salg", "salg/køb")
    if f.startswith("trend "):
        f = "fald " + f[len("trend "):]
    return re.sub(r"(5m|1t|24t) \+", r"\1 -", f)


def bump(st, agent, key, n=1):
    s = st.setdefault("stats", {}).setdefault(agent, {})
    s[key] = s.get(key, 0) + n


def acct_label(n):
    if n == "live":
        return cfg.live_strategy.label
    if n == "polymarket":
        return "Polymarket"
    if n == leader.NAME:
        return leader.LABEL
    if n == samlet.NAME:
        return samlet.LABEL
    arm = cfg.arms.get(n)
    return arm.label if arm else rounds.label_of(cfg, n)


def liquidate(st, why):
    """Sell every open paper position at the latest quote, or the last mark if the quote is missing."""
    pos = [(n, p) for n, a in st["accounts"].items() for p in a["positions"]]
    by_chain = {}
    for _, p in pos:
        if p.get("chain") == "polymarket":
            continue
        by_chain.setdefault(p["chain"], set()).add(p["token"])
    mk = {}
    qs = {x.upper() for x in cfg.quote_symbols}
    for chain, toks in by_chain.items():
        try:
            pairs = D.dex_tokens(chain, sorted(toks), cfg.http_timeout)
        except Exception as e:  # noqa
            logger.event("EXECUTOR", f"stop: kurs-opslag fejlede for {chain}: {e}")
            continue
        for t in toks:
            pr = scanner.pick_pair(pairs, t, qs)
            if pr:
                mk[f"{chain}:{t}"] = scanner.summarize(pr, pairs)
    out = []
    for n, p in pos:
        a = st["accounts"][n]
        m = mk.get(p["key"])
        if m is None:
            m = {"price": p.get("last_price") or p.get("entry_price") or 0, "liq": p.get("prev_liq") or p.get("entry_liq") or 1}
            reason = why + " (sidste kendte pris)" if why == "runde slut" else why + " (ingen frisk kurs - sidste kendte pris brugt)"
        else:
            reason = why
        arm = cfg.arms.get(p.get("arm")) or (cfg.live_strategy if n == "live" else None)
        cool = arm.cooldown_min if arm is not None else 0
        pnl, pct = E.close(a, p, m, cfg, reason, cool)
        if n == samlet.NAME:
            samlet.record_close(st, p, pct, reason)
        sides.record(st, n, p.get("side"), pct)
        team.record(st, n, p, pct)
        rounds.remember(st, n, p, pct)
        lab.record(st, n, pct, p.get("lab"))
        out.append(f"{acct_label(n)}: {p['symbol']} {pct:+.1f}% (${pnl:+.2f})")
    return out


def _idle(st, label):
    st["ticks"] = st.get("ticks", 0) + 1
    st["last_tick"] = now()
    st["flow"] = {"tiles": [], "opens": [], "closes": [], "paused": True, "active": "LOGGER",
                  "checked": 0, "checkedTick": 0, "filtered": 0, "skipped": 0}
    equity.update(st, label)
    state.save(st)


def start_v1(st):
    """Skift til Kryptobot v1: afslut runde 6 (sælg, gem historikken) og start runde 7 med v1's startpulje ($500)."""
    from krypto.v1 import core as v1
    n_old = int((st.get("round") or {}).get("n") or 6)
    try:
        sold = liquidate(st, "runde slut (skift til v1)")
        logger.event("CONTROL", f"Runde {n_old} slut før v1: {len(sold)} positioner solgt")
    except Exception as exc:  # noqa
        logger.event("CONTROL", f"salg ved skift til v1 sprang over: {exc}")
    try:
        samlet.install(cfg)
        rounds.finish(st, cfg)
    except Exception as exc:  # noqa
        logger.event("CONTROL", f"afslutning af runde {n_old} sprang over: {exc}")
    rounds.archive_history(n_old)
    rounds.wipe_history()
    st["mode"] = "v1"
    st["v1"] = v1.new_box(n_old + 1)
    st["round"] = {"n": n_old + 1, "start": now(), "end": None, "status": "running", "mode": "v1"}
    # "since" og resetGen skal være nyere end main's, ellers overskriver merge_control sessionens state
    st["control"] = {"paused": False, "since": now(), "reason": f"runde {n_old + 1}: Kryptobot v1"}
    st["resetGen"] = st["control"]["since"]
    v1.say(st, "Risiko", f"Runde {n_old + 1} starter med Kryptobot v1: ${v1.START:,.0f} papirpenge, Trend og Carry på Hyperliquid.", "start")


def v1_tick(st):
    from krypto.v1 import core as v1
    if st.get("control", {}).get("paused"):
        st["ticks"] = st.get("ticks", 0) + 1
        st["last_tick"] = now()
        state.save(st)
        return st
    v1.tick(st)
    st["ticks"] = st.get("ticks", 0) + 1
    st["last_tick"] = now()
    state.save(st)
    return st


def tick():
    st = state.load(cfg)
    if getattr(cfg, "mode", "") == "v1":
        if st.get("mode") != "v1":
            start_v1(st)
        return v1_tick(st)
    phase = rounds.prepare(st, cfg)
    if st.get("mode") == "samlet":
        samlet.install(cfg)
    if phase == "end":
        if st.get("mode") == "samlet":
            samlet.review(st, cfg, final=True)
        sold = liquidate(st, rounds.END_REASON)
        rounds.share(st, cfg)
        rounds.finish(st, cfg)
        equity.update(st, "round-end")
        st["ticks"] = st.get("ticks", 0) + 1
        st["last_tick"] = now()
        state.save(st)
        logger.event("CONTROL", f"RUNDE SLUT: {len(sold)} positioner solgt, køb pauset"
                     + (" | " + "; ".join(sold) if sold else ""))
        return st
    if phase == "idle":
        if rounds.fix_round1(st, cfg):
            logger.event("CONTROL", "Runde 1's stilling rettet: hver konto viser nu sin egen gevinst/tab, lektier gemt")
        _idle(st, "idle")
        logger.event("TICK", f"[PAUSE] runde slut #{st['ticks']}")
        return st
    winding = phase == "wind"  # runden er slut: ingen nye køb, kun salg i 20 min
    if st.get("mode") == "samlet":
        return samlet_tick(st, winding)
    free = chance.free_now() and not winding  # FRIT SLAG: ingen regler til 16:23
    chance.free_note(st)
    st["_no_buy"] = winding or (chance.PM_OFF and not free)  # læses kun af Polymarket
    lab.sync(st, cfg)
    vote.apply(st, cfg)  # holdets vedtagne fælles regler
    pressure.apply(st, cfg, acct_label)  # profit-mål og sult: står en bot stille, løsner den op
    accts = st["accounts"]
    t0 = now()
    ag = {}
    all_pos = [(n, p) for n, a in accts.items() for p in a["positions"]]
    st["_pos_keys"] = {p["key"] for _, p in all_pos}
    extra = [(p["key"], p["chain"], p["token"]) for _, p in all_pos]
    # 1 SCANNER
    markets, sstats = scanner.refresh(st, cfg, extra)
    st.pop("_pos_keys", None)
    for e in sstats["errors"][:3]:
        logger.event("SCANNER", f"datakilde-fejl: {e}")
    bump(st, "SCANNER", "ticks")
    bump(st, "SCANNER", "new_tokens", sstats["new"])
    lh = st.setdefault("liqhist", {})
    for k, m in markets.items():
        h = lh.setdefault(k, [])
        h.append([round(t0), round(m["liq"]), m["price"]])
        del h[:-cfg.liqhist_len]
    for k in list(lh):
        if k not in markets and k not in st["watchlist"]:
            del lh[k]
    # 2 REGIME
    rg = regime.update(st, markets, cfg)
    # 3 LEARNER (before entries)
    L = learner.update(st, cfg)
    live_arm = cfg.live_strategy
    # 4 EXITS (all accounts)
    flow_close, flow_open, flow_rug, flow_size = [], [], [], []
    for name, a in accts.items():
        if name == "polymarket":
            continue
        for pos in list(a["positions"]):
            arm = cfg.arms.get(pos.get("arm"), live_arm)
            m = markets.get(pos["key"])
            why = E.manage(a, pos, m, arm, cfg)
            if not why and winding and m is not None and E.pos_pnl_pct(pos, m["price"]) > 0.5:
                why = "salgsvindue: sælger med gevinst før runden lukker"
            if why:
                pnl, pct = E.close(a, pos, m, cfg, why, arm.cooldown_min)
                sides.record(st, name, pos.get("side"), pct)
                team.record(st, name, pos, pct)
                rounds.remember(st, name, pos, pct)
                lab.record(st, name, pct, pos.get("lab"))
                bump(st, "EXECUTOR", "closes")
                flow_close.append({"acct": name, "sym": pos["symbol"], "pnl": round(pnl, 2), "pct": round(pct, 1), "why": why,
                                   "side": pos.get("side", "long")})
                if name == "live":
                    logger.event("EXECUTOR", f"LUK {pos['symbol']} {pct:+.1f}% (${pnl:+.2f}) | {why}")
    # 5 SIGNALS per arm. LIVE (Dip-køb) er slået fra: den køber ikke længere og vises ikke.
    plans = {n: cfg.arms[n] for n in accts if n in cfg.arms and (free or n not in chance.PAUSED)}
    # Bot nr. 9 handler med reglerne fra den bot, der står bedst lige nu.
    lead = leader.pick(st, cfg)
    star_id = star.apply(st, cfg, chance.STAR_FIXED, acct_label)  # Mellem-pool handler stort
    note = chance.transfer_once(st, cfg, star_id, acct_label)  # én gang: kapital til stjernen
    if note:
        logger.event("KAPITAL", note)
    note = chance.transfer_bleeders(st, cfg, acct_label)
    if note:
        logger.event("KAPITAL", note)
    chance.boost(cfg, star_id)  # alle tager større chancer
    chance.cost_rules(cfg, star_id)  # gevinster skal kunne betale gebyr og slippage
    if leader.NAME in accts and lead:
        plans[leader.NAME] = leader.arm(cfg, lead)
    cand = {}
    mfail = Counter()
    short_floor = float(getattr(cfg, "short_min_liq", 50000))
    for k, m in markets.items():
        mm = E.mirror(m)
        hist = lh.get(k, [])[:-1]
        for n, arm in plans.items():
            # Hver bot ser markedet begge veje og vælger selv: LONG hvis kursen ser ud til at stige,
            # SHORT hvis det spejlvendte marked giver signal (kursen ser ud til at falde).
            lok, lflags = E.signal(m, arm) if free or sides.allowed(st, n, "long") else (False, [])
            can_short = free or m.get("major") or m["liq"] >= short_floor
            sok, sflags = E.signal(mm, arm) if can_short and (free or sides.allowed(st, n, "short")) else (False, [])
            if lok and sok:
                # Begge veje giver signal (fx kun en volumen-spike): kursens retning afgør.
                lok, sok = (m["ch_m5"] >= 0), (m["ch_m5"] < 0)
            if lok:
                side, view, flags = "long", m, lflags
            elif sok:
                side, view, flags = "short", mm, ["SHORT"] + [short_flag(f) for f in sflags]
            else:
                continue
            fails = [] if free else security.market_rules(view, arm, hist)
            if fails:
                mfail[cat(fails[0])] += 1
                continue
            cand.setdefault(k, {})[n] = (flags, side)
    bump(st, "SIGNAL", "signals", len(cand))
    ranked = sorted(cand, key=lambda k: (len(cand[k]), markets[k].get("vol_ratio") or 0, markets[k]["vol_m5"]), reverse=True)
    # 6 RUG CHECK v2 + SIZER + EXECUTOR
    fetched, opened, rejected = 0, [], Counter()
    skipped = 0
    opened_n = Counter()
    paused = st.get("control", {}).get("paused", False)
    for k in ([] if paused or winding else ranked):
        m = markets[k]
        cached = (st.get("seccache", {}).get(k) or {})
        if fetched >= cfg.max_security_checks_per_tick and not cached:
            skipped += 1
            continue
        f, err, did = security.facts(m, st, cfg)
        fetched += 1 if did else 0
        feats = learner.features(m, f, rg)
        for n, (flags, side) in cand[k].items():
            a, arm = accts[n], plans[n]
            view = m if side == "long" else E.mirror(m)
            if opened_n[n] >= cfg.max_opens_per_tick:
                skipped += 1
                continue
            if any(p["key"] == k for p in a["positions"]) or (not free and a["cooldowns"].get(k, 0) > now()):
                skipped += 1
                continue
            if not free and (lab.sitting_out(st, n) or rounds.repair_blocks(st, n, view, arm)):
                skipped += 1
                continue
            # Spørg holdet: har de andre allerede lært noget om denne mønt i denne retning?
            team_ok, team_mult, team_why = (True, 1.0, "") if free else team.check(st, n, k, side, m["symbol"], accts, acct_label)
            if not team_ok:
                skipped += 1
                continue
            if free:
                fails, notes = [], ["frit slag: ingen rug-tjek"]
            else:
                fails, notes = security.security_rules(f, arm, m["chain"]) if not err else ([err], [])
            if fails:
                rejected[cat(fails[0])] += 1
                bump(st, "RUGCHECK", "fail")
                flow_rug.append({"sym": m["symbol"], "ok": False, "note": "; ".join(fails[:2]), "acct": n})
                if n == "live":
                    logger.event("RUGCHECK", f"{m['symbol']} AFVIST: " + "; ".join(fails[:3]))
                continue
            bump(st, "RUGCHECK", "pass")
            flow_rug.append({"sym": m["symbol"], "ok": True, "note": ", ".join(notes[:3]), "acct": n})
            if n == "live" and rg["score"] < arm.regime_min:  # shadows explore every regime (learner sees regime as a feature)
                skipped += 1
                logger.event("REGIME", f"{m['symbol']}: springer over, regime {rg['score']:.0f} < {arm.regime_min}")
                continue
            size_vote = max(1.0, cfg.team_size_mult) if n in (star_id, leader.NAME) else cfg.team_size_mult
            mult = (sides.size_mult(st, n, side, rg) * team_mult * size_vote
                    * (cfg.team_short_bias if side == "short" else 1.0))
            if n == "live":
                why = learner.blocked_reason(L, feats)
                if why:
                    logger.event("LEARNER", f"{m['symbol']}: {why}")
                    bump(st, "LEARNER", "blocked")
                    skipped += 1
                    continue
                eq = E.equity(a)
                if eq < cfg.start_balance * (1 - cfg.kill_switch_dd_pct / 100):
                    skipped += 1
                    continue
                dd = (1 - eq / a["peak_equity"]) * 100 if a["peak_equity"] else 0
                ddm = 1.0
                for lim, mm in cfg.dd_tiers:
                    if dd >= lim:
                        ddm = mm
                mult = round(rg["mult"] * L["kelly_mult"] * ddm, 2)
            sz_usd, sz = E.size(a, m, arm, cfg, mult)
            if sz_usd <= 0:
                bump(st, "SIZER", "rejected")
                flow_size.append({"sym": m["symbol"], "ok": False, "note": sz, "acct": n, "pct": 0})
                if n == "live":
                    logger.event("SIZER", f"{m['symbol']}: {sz}")
                continue
            bump(st, "SIZER", "sized")
            eq_now = max(E.equity(a), 1e-9)
            flow_size.append({"sym": m["symbol"], "ok": True, "note": sz, "acct": n, "pct": round(sz_usd / eq_now * 100, 1)})
            reason = (f"[{arm.label}]{' SHORT' if side == 'short' else ''} signal: {', '.join(flags)}"
                      f"{' | holdet: ' + team_why if team_why else ''} | rug-check v2 OK: {', '.join(notes)} | "
                      f"regime {rg['label']} {rg['score']:.0f} | størrelse {sz}")
            pos = E.open_pos(a, m, sz_usd, arm, cfg, reason, feats, side=side)
            if pos:
                pos["lab"] = lab.active_id(st, n)
                opened_n[n] += 1
                bump(st, "EXECUTOR", "opens")
                flow_open.append({"acct": n, "sym": m["symbol"], "size": sz_usd, "slip": pos["entry_slip"], "reason": reason,
                                  "side": side})
                if n == "live":
                    opened.append(m["symbol"])
                    logger.event("EXECUTOR", f"KØB {m['symbol']} ${sz_usd:.2f} [{arm.label}] | {reason}")
    for note in sides.review(st, acct_label):
        logger.event("RETNING", note)
    for note in vote.run(st, cfg, acct_label):
        logger.event("AFSTEMNING", note)
    # Polymarket is its own paper book. A dead API must not fail the crypto tick.
    try:
        polymarket.tick(st, cfg)
    except Exception as exc:  # noqa
        logger.event("POLYMARKET", f"tick sprunget over: {exc}")
    rounds.share(st, cfg)
    # 7 EQUITY
    vals = equity.update(st, "tick")
    st["ticks"] = st.get("ticks", 0) + 1
    st["last_tick"] = now()
    st["agents"] = {
        "scanner": {"markets": len(markets), "new": sstats["new"], "errors": len(sstats["errors"])},
        "signal": {"candidates": len(cand), "market_fail_top": mfail.most_common(4)},
        "rugcheck": {"fetched": fetched, "rejected_top": rejected.most_common(4)},
        "regime": {k: rg.get(k) for k in ("score", "label", "sol", "eth", "breadth", "active", "mult")},
        "learner": {"arm": L["arm"], "kelly": L["kelly_mult"], "blocked": list(L["blocked"])},
        "executor": {"opened": opened}, "tick_s": round(now() - t0, 1),
    }
    tiles, seen = [], set()
    for m in sorted(markets.values(), key=lambda x: (x.get("vol_ratio") or 0, x["vol_m5"]), reverse=True):
        if m["symbol"] in seen:
            continue
        seen.add(m["symbol"])
        metric = f"vol {m['vol_ratio']:.1f}x" if m.get("vol_ratio") else f"5m {m['ch_m5']:+.1f}%"
        tiles.append({"sym": m["symbol"], "metric": metric, "up": m["ch_m5"] >= 0, "chain": m["chain"]})
        if len(tiles) >= 4:
            break
    nxt = None
    if ranked:
        m0 = markets[ranked[0]]
        nxt = {"sym": m0["symbol"], "metric": (f"vol {m0['vol_ratio']:.1f}x" if m0.get("vol_ratio") else f"5m {m0['ch_m5']:+.1f}%")}
    bump(st, "RUGCHECK", "checked", fetched)
    if flow_open:
        active = "EXECUTOR"
    elif flow_close:
        active = "EXECUTOR"
    elif flow_rug:
        active = "RUGCHECK"
    elif fetched:
        active = "RUGCHECK"
    elif paused:
        active = "LOGGER"
    else:
        active = "SCANNER"
    st["flow"] = {
        "tiles": tiles, "next": nxt,
        "checkedTick": fetched,
        "checked": st["stats"].get("RUGCHECK", {}).get("checked", fetched),
        "filtered": int(sum(mfail.values())),
        "skipped": skipped + (len(cand) if paused else 0),
        "rug": flow_rug[-1] if flow_rug else None,
        "sizer": flow_size[-1] if flow_size else None,
        "opens": flow_open, "closes": flow_close,
        "candidates": [{"sym": markets[k]["symbol"], "vol_x": markets[k].get("vol_ratio"), "n": len(v)} for k, v in list(cand.items())[:6]],
        "active": active, "paused": paused, "tick_s": round(now() - t0, 1),
        "marketFails": mfail.most_common(4),
    }
    st.pop("_no_buy", None)
    state.save(st)
    logger.event("TICK", ("[STOPPET] " if paused else "[SALGSVINDUE] " if winding else "") + f"#{st['ticks']} {len(markets)} markeder, {len(cand)} kandidater, {fetched} sikkerhedsopslag, "
                         f"regime {rg['label']} {rg['score']:.0f} | " + " ".join(f"{n}=${v:.0f}" for n, v in vals.items() if n != "live")
                 + f" ({now()-t0:.0f}s)")
    return st


def samlet_tick(st, winding):
    """Runde 2+: ÉN samlet bot. Scanner, regime og liquidity-historik som før; beslutninger i krypto/samlet.py."""
    t0 = now()
    accts = st["accounts"]
    all_pos = [(n, p) for n, a in accts.items() for p in a["positions"] if p.get("chain") != "polymarket"]
    st["_pos_keys"] = {p["key"] for _, p in all_pos}
    extra = [(p["key"], p["chain"], p["token"]) for _, p in all_pos]
    # Chefens varme puljer (fra medierne) scannes også
    have = {e[0] for e in extra}
    extra += [h for h in forum.hot_tokens(st, cfg.chains) if h[0] not in have and h[0] not in st["watchlist"]]
    markets, sstats = scanner.refresh(st, cfg, extra)
    st.pop("_pos_keys", None)
    for e in sstats["errors"][:3]:
        logger.event("SCANNER", f"datakilde-fejl: {e}")
    lh = st.setdefault("liqhist", {})
    for k, m in markets.items():
        h = lh.setdefault(k, [])
        h.append([round(t0), round(m["liq"]), m["price"]])
        del h[:-cfg.liqhist_len]
    for k in list(lh):
        if k not in markets and k not in st["watchlist"]:
            del lh[k]
    rg = regime.update(st, markets, cfg)
    paused = st.get("control", {}).get("paused", False)
    # Runden startet 8/12 06:40 fik fejlagtigt nummer 5 (samme som forrige): det er runde 6
    rnd = st.get("round") or {}
    if rnd.get("n") == 5 and float(rnd.get("start") or 0) > 1796700000:
        rnd["n"] = 6
        st["control"]["reason"] = "runde 6"
    # Chefen og Dommeren er fjernet (ejeren 7/12 18:21): ryd Chefens nyheds- og trendbillede
    fb = forum.box(st)
    if not fb.get("chef", {}).get("removed"):
        fb["chef"] = {"removed": True}
    fl = samlet.tick(st, cfg, markets, rg, lh, winding, paused)
    # Polymarket-testen: kun med modellens kant, små beløb, aldrig efter et drawdown-stop.
    st["_no_buy"] = bool(winding or fl.get("halted"))
    try:
        polymarket.tick(st, cfg)
    except Exception as exc:  # noqa
        logger.event("POLYMARKET", f"tick sprunget over: {exc}")
    samlet.drain_pm_log(st)
    st.pop("_no_buy", None)
    try:
        forum.talk(st, fl, rg, {k: v.get("label", k) for k, v in samlet.ALL.items()})
    except Exception as exc:  # noqa
        logger.event("FORUM", f"forum sprang over: {exc}")
    vals = equity.update(st, "tick")
    st["ticks"] = st.get("ticks", 0) + 1
    st["last_tick"] = now()
    cand = fl.get("cand") or {}
    st["agents"] = {
        "scanner": {"markets": len(markets), "new": sstats["new"], "errors": len(sstats["errors"])},
        "signal": {"candidates": len(cand), "market_fail_top": fl["mfail"].most_common(4)},
        "rugcheck": {"fetched": fl.get("fetched", 0), "rejected_top": fl["rejected"].most_common(4)},
        "regime": {k: rg.get(k) for k in ("score", "label", "sol", "eth", "breadth", "active", "mult")},
        "executor": {"opened": [o["sym"] for o in fl["opens"]]}, "tick_s": round(now() - t0, 1),
    }
    st["flow"] = {
        "tiles": [], "next": None, "checkedTick": fl.get("fetched", 0), "checked": fl.get("fetched", 0),
        "filtered": int(sum(fl["mfail"].values())), "skipped": 0,
        "rug": fl["rug"][-1] if fl["rug"] else None, "sizer": fl["sizes"][-1] if fl["sizes"] else None,
        "opens": fl["opens"], "closes": fl["closes"],
        "candidates": [{"sym": markets[k]["symbol"], "strat": v[0][0]} for k, v in list(cand.items())[:6]],
        "active": "EXECUTOR" if (fl["opens"] or fl["closes"]) else "SCANNER", "paused": paused,
        "tick_s": round(now() - t0, 1), "marketFails": fl["mfail"].most_common(4),
    }
    state.save(st)
    sv = st.get("samlet", {}).get("now") or {}
    logger.event("TICK", ("[STOPPET] " if paused else "[SALGSVINDUE] " if winding else "[DRAWDOWN-STOP] " if fl.get("halted") else "")
                 + f"#{st['ticks']} {len(markets)} markeder, {len(cand)} kandidater, humør {sv.get('band')} {rg['score']:.0f} "
                 f"(loft {sv.get('capPct')}%, investeret {sv.get('investedPct')}%) | "
                 + " ".join(f"{n}=${v:.0f}" for n, v in vals.items()) + f" ({now()-t0:.0f}s)")
    return st


def stop_all(why="manuel stop"):
    """Close ALL open paper positions in every account at the current price and pause new entries."""
    with state.lock(wait=True):
        st = state.load(cfg)
        if st.get("mode") == "v1":
            from krypto.v1 import core as v1
            out = [f"{p_['coin']} {p_['side']}" for p_ in list(st["v1"]["positions"])]
            for p_ in list(st["v1"]["positions"]):
                v1.close_pos(st, p_, p_["last"], why)
            st["control"] = {"paused": True, "since": now(), "reason": why}
            state.save(st)
            logger.event("CONTROL", f"STOP (v1): {len(out)} positioner lukket, nye køb pauset")
            return out
        if st.get("mode") == "samlet":
            samlet.install(cfg)
        out = liquidate(st, why)
        st["control"] = {"paused": True, "since": now(), "reason": why}
        equity.update(st, "stop")
        state.save(st)
        logger.event("CONTROL", f"STOP: {len(out)} positioner solgt, nye køb pauset" + (" | " + "; ".join(out) if out else ""))
    return out


def start_trading():
    """Afslut den nuværende runde (også hvis drawdown har stoppet den) og start den næste fra $1.000."""
    with state.lock(wait=True):
        st = state.load(cfg)
        if getattr(cfg, "mode", "") == "v1":
            from krypto.v1 import core as v1
            if st.get("mode") != "v1":
                start_v1(st)
            else:
                # Ny runde i v1: luk alt, gem runden, start forfra med startpuljen
                b = st["v1"]
                for p_ in list(b["positions"]):
                    v1.close_pos(st, p_, p_["last"], "runde slut")
                n_old = int(b.get("round") or (st.get("round") or {}).get("n") or 7)
                hist = st.setdefault("v1_history", [])
                hist.append({"n": n_old, "start": b["start"], "end": round(now()), "equity": b.get("eq", b["cash"]),
                             "closed": len(b["closed"]), "results": b.get("results") or {}})
                rounds.archive_history(n_old)
                rounds.wipe_history()
                st["v1"] = v1.new_box(n_old + 1)
                st["round"] = {"n": n_old + 1, "start": now(), "end": None, "status": "running", "mode": "v1"}
                v1.say(st, "Risiko", f"Runde {n_old + 1} starter: ${v1.START:,.0f} papirpenge.", "start")
            st["control"] = {"paused": False, "since": now(), "reason": f"runde {st['round']['n']}: Kryptobot v1"}
            st["resetGen"] = st["control"]["since"]
            state.save(st)
            logger.event("CONTROL", f"START: runde {st['round']['n']} (Kryptobot v1)")
            return
        if getattr(cfg, "mode", "") == "samlet" or st.get("mode") == "samlet":
            samlet.install(cfg)
        rnd = st.get("round") or {}
        halted = bool((st.get("samlet") or {}).get("halted"))
        status = rnd.get("status")
        if status in ("running", "finished") or halted:
            n_prev = int(rnd.get("n") or 0)
            if status != "finished":
                try:
                    samlet.review(st, cfg, final=True)
                except Exception as exc:  # noqa
                    logger.event("SAMLET", f"slut-gennemgang sprang over: {exc}")
                rounds.finish(st, cfg)
            rounds.archive_history(n_prev)
            rounds.begin_round(st, cfg, keep_learning=False)
            rounds.wipe_history()
            st.pop("_restart", None)
            n = st["round"]["n"]
            st["control"] = {"paused": False, "since": now(), "reason": f"runde {n}"}
            st["resetGen"] = st["control"]["since"]
            state.save(st)
            logger.event("CONTROL", f"START: runde {n} efter runde {n_prev}. Saldo $1000, erfaring nulstillet.")
        else:
            st["control"] = {"paused": False, "since": now(), "reason": "manuel start"}
            state.save(st)
            logger.event("CONTROL", "START: handel genoptaget (PAPIRPENGE)")


def status_text():
    st = state.load(cfg)
    c = st.get("control", {})
    if st.get("mode") == "v1":
        b = st["v1"]
        return (("PAUSE — " if c.get("paused") else "KØRER — ") + f"Kryptobot v1 runde {b.get('round')} — kasse ${b.get('eq', b['cash']):.2f}"
                + f" — {len(b['positions'])} åbne, {len(b['closed'])} lukkede" + (" — STOP (-10 %)" if b.get("halted") else ""))
    out = [("STOPPET (nye køb pauset) — " if c.get("paused") else "KØRER — ") + "PAPIRPENGE v2 — " + time.strftime("%Y-%m-%d %H:%M", time.localtime(st.get("last_tick") or now()))]
    rnd = st.get("round") or {}
    if rnd:
        out.append(f"RUNDE {rnd.get('n')} {rnd.get('status')}  {rounds.cph(rnd.get('start') or now())} → {rounds.cph(rnd.get('end') or now())} København")
    for n, a in st["accounts"].items():
        if n == "live":
            continue
        out.append(f"{acct_label(n):<12} ${E.equity(a):8.2f}  W/L {a['wins']}/{a['losses']}  åbne {len(a['positions'])}  "
                   f"realiseret ${a['realized_pnl']:+.2f}  gebyr ${a['fees_paid']:.2f} slip ${a['slip_cost']:.2f}")
    out.append("REGIME: " + regime.text(st.get("regime", {})))
    return "\n".join(out)


def check():
    ok = True
    for name, fn in (("DexScreener", lambda: D.dex_discovery(15)), ("CoinGecko", lambda: D.coingecko_prices()),
                     ("RugCheck", lambda: D.rugcheck_summary("So11111111111111111111111111111111111111112"))):
        try:
            fn()
            print("OK  ", name)
        except Exception as e:  # noqa
            ok = False
            print("FAIL", name, e)
    return ok


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "help"
    if cmd == "tick":
        try:
            with state.lock():
                tick()
        except Exception:
            import traceback
            tb = traceback.format_exc()
            logger.event("FEJL", "tick fejlede: " + tb.replace("\n", " | ")[-1500:])
            raise
        print(status_text())
        if os.environ.get("KRYPTO_NO_PNG") == "1":
            print("dashboard skipped: KRYPTO_NO_PNG=1")
        else:
            try:
                from krypto import dashboard
                dashboard.render(cfg)
            except Exception as e:  # noqa
                print("dashboard skipped:", e)
    elif cmd == "status":
        print(status_text())
    elif cmd == "dashboard":
        from krypto import dashboard
        print(dashboard.render(cfg))
    elif cmd == "trades":
        p = DATA / "trades.jsonl"
        n = int(sys.argv[2]) if len(sys.argv) > 2 else 10
        for line in (p.read_text().splitlines()[-n:] if p.exists() else []):
            print(line)
    elif cmd == "round-reset":
        if (state.load(cfg).get("round") or {}).get("status") == "running" and os.environ.get("KRYPTO_FORCE_RESET") != "1":
            raise SystemExit("en runde kører allerede")
        with state.lock(wait=True):
            st = state.load(cfg)
            rounds.wipe_history()
            rounds.begin_round(st, cfg, keep_learning=False)
            st["control"] = {"paused": False, "since": now(), "reason": f"runde {st['round']['n']}"}
            st["resetGen"] = st["control"]["since"]
            state.save(st)
        print(f"runde {st['round']['n']}  {rounds.cph(st['round']['start'])} → {rounds.cph(st['round']['end'])} København")
    elif cmd == "reset":
        if DATA.exists():
            dst = DATA.parent / f"{DATA.name}-archive-{time.strftime('%Y%m%d-%H%M%S')}"
            shutil.move(str(DATA), str(dst))
            print("archived to", dst)
        print("fresh state: $%.0f paper per account" % cfg.start_balance)
    elif cmd == "stop":
        sold = stop_all()
        print(f"STOPPET: {len(sold)} papir-positioner solgt (manuel stop); nye køb pauset til 'python bot.py start'.")
        for x in sold:
            print("  ", x)
    elif cmd == "start":
        start_trading()
        print("KØRER: handel genoptaget fra næste tick.")
    elif cmd == "check":
        sys.exit(0 if check() else 1)
    elif cmd == "canvas-data":
        from krypto import canvasdata
        d, status = canvasdata.write(cfg)
        print(f"{status} lastTick={d['lastTick']} -> {DATA / 'canvas-new.txt'} (published copy: {DATA / 'canvas-old.txt'})")
    elif cmd == "canvas-mark-published":
        from krypto import canvasdata
        canvasdata.mark_published()
        print("marked published")
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
