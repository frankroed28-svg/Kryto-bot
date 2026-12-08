"""24-hour paper rounds. Timing lives in state, so a new Actions session continues the same round.

Accounts may nudge their own technique (size, stop, hold) from a shared note board.
Rug gates are not on that list and are never written.
"""
import json
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from .config import DATA_DIR
from .engine import equity, new_account
from .state import now
from . import lab

ROUND_SEC = 24 * 3600
HANDOFF_REASON = "runde klargøres"
END_REASON = "runde slut"
SELL_WINDOW_SEC = 20 * 60   # efter rundens slut: ingen nye køb, 20 min til at sælge
WIND_REASON = "salgsvindue"
PREV_SHOW_SEC = 20 * 60
TALK_EVERY_SEC = 10 * 60
COUNCIL_SEC = 30 * 60
ZONE = ZoneInfo("Europe/Copenhagen")

# Technique knobs only. Hard rug fields (mint, LP lock, honeypot, top10, $8k floor) are absent.
BOUNDS = {
    "live": {"sl_pct": (4.0, 8.0), "tp1_pct": (4.5, 9.0), "trail_pct": (2.0, 5.0),
             "time_stop_min": (25, 80), "max_pos_pct": (5.0, 12.0)},
    "forsigtig": {"min_age_min": (30, 240), "sl_pct": (5.0, 10.0), "time_stop_min": (20, 90),
                  "max_pos_pct": (4.0, 10.0), "vol_x_min": (1.5, 4.0), "m5_min": (1.0, 3.0)},
    "momentum": {"m5_min": (0.6, 3.0), "sl_pct": (6.0, 12.0), "tp1_pct": (6.0, 14.0),
                 "time_stop_min": (20, 70), "max_pos_pct": (4.0, 12.0)},
    "sweetspot": {"min_liq": (15000, 40000), "max_liq": (50000, 120000), "sl_pct": (8.0, 16.0),
                  "time_stop_min": (20, 90), "max_pos_pct": (5.0, 10.0), "m5_min": (1.5, 4.0)},
    "vild": {"min_age_min": (20, 90), "sl_pct": (8.0, 14.0), "tp1_pct": (8.0, 18.0),
             "time_stop_min": (20, 70), "max_pos_pct": (4.0, 12.0), "m5_min": (1.0, 3.5)},
    "trend": {"sl_pct": (6.0, 12.0), "time_stop_min": (40, 180), "trail_pct": (2.5, 6.0),
              "max_pos_pct": (4.0, 12.0), "m5_min": (0.3, 2.0)},
    "scalper": {"m5_min": (0.2, 1.5), "sl_pct": (3.5, 6.5), "time_stop_min": (12, 40),
                "max_pos_pct": (4.0, 10.0)},
    "majors": {"sl_pct": (2.0, 4.5), "tp1_pct": (2.6, 6.0), "time_stop_min": (60, 180),
               "max_pos_pct": (4.0, 8.0), "stale_min": (60, 120)},
    "polymarket": {"clip_pct": (0.006, 0.012)},
}

# Pulled toward a winner, never across technique bounds. Rug gates are not here.
BLEND_KEYS = ("sl_pct", "tp1_pct", "trail_pct", "time_stop_min", "max_pos_pct",
              "min_age_min", "m5_min", "vol_x_min", "min_liq", "stale_min")
STRICT_HIGH = ("min_age_min", "m5_min", "vol_x_min", "min_liq", "stale_min")

HISTORY_FILES = (
    "trades.jsonl", "shadow_trades.jsonl", "features.jsonl",
    "curves.csv", "equity.csv", "log.txt", "events.jsonl",
)


def label_of(cfg, name):
    if name == "live":
        return cfg.live_strategy.label
    if name == "polymarket":
        return "Polymarket"
    if name == "leder":
        return "Følg lederen"
    if name == "samlet":
        return "Samlet bot"
    arm = cfg.arms.get(name)
    if arm:
        return arm.label
    return OLD_LABELS.get(name, name)


OLD_LABELS = {"live": "Dip-køb", "forsigtig": "Forsigtig", "momentum": "Momentum", "sweetspot": "Mellem-pool",
              "vild": "Tidlig", "trend": "Trend", "scalper": "Scalping", "majors": "Store mønter",
              "leder": "Følg lederen", "polymarket": "Polymarket"}


def cph(ts):
    return datetime.fromtimestamp(float(ts), ZONE).strftime("%Y-%m-%d %H:%M")


def _iso(ts):
    return datetime.fromtimestamp(float(ts), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def archive_history(n):
    """Gem rundens lukkede handler og log, før en ny runde tømmer filerne. Historikken bevares."""
    folder = DATA_DIR / "rounds"
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / f"round-{n}-handler.jsonl"
    if not out.exists():
        rows = []
        for name in ("trades.jsonl", "shadow_trades.jsonl"):
            p = DATA_DIR / name
            if p.exists():
                for line in p.read_text().splitlines():
                    if '"type": "close"' in line:
                        rows.append(line)
        out.write_text("\n".join(rows) + ("\n" if rows else ""))
    log = DATA_DIR / "log.txt"
    if log.exists() and not (folder / f"round-{n}-log.txt").exists():
        (folder / f"round-{n}-log.txt").write_text(log.read_text())


def wipe_history():
    """Drop trade logs and equity curves so the dashboard of a new round starts empty."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    for name in HISTORY_FILES:
        p = DATA_DIR / name
        p.write_text("")


def _account_names(cfg):
    return ["live", *list(cfg.arms), "leder", "polymarket"]


def begin_round(st, cfg, keep_learning):
    """New 24h clock. Balances go back to the start amount. Learnings stay only when asked."""
    prev = st.get("round") or {}
    learned = dict(st.get("learned") or {}) if keep_learning else {}
    board = list(st.get("knowledge") or []) if keep_learning else []
    prev_lb = list(prev.get("leaderboard") or []) if keep_learning else []
    n = int(prev.get("n") or 0) + 1 if keep_learning else 1
    if not keep_learning:
        n = 1
    start = now()
    # En runde, der sluttede inden for 15 min uden handler, er en fejlstart: genstart samme nummer.
    restart = (prev.get("status") == "finished" and not prev.get("closes")
               and float(prev.get("finishedAt") or 0) - float(prev.get("start") or 0) < 15 * 60)
    if restart:
        n = int(prev.get("n") or n)
        prev_lb = []
    st["_restart"] = restart
    if getattr(cfg, "mode", "") == "samlet":
        # Den samlede bot. Ejeren kalder den runde 3 (runde 2 blev aldrig kørt).
        from . import samlet
        n = n if restart else max(int(prev.get("n") or 0) + 1, int(getattr(cfg, "next_round", 0) or 0))
        st["mode"] = "samlet"
        st["accounts"] = samlet.new_accounts(cfg)
        sb = samlet.box(st)
        sb.update({"log": [], "reviews": [], "peak": float(cfg.start_balance), "halted": False,
                   "lastReview": start, "now": {}, "results": {s: [] for s in samlet.ALL},
                   "tune": {}, "pm": {"n": 0, "wins": 0, "usd": 0.0}, "pmShadow": {}, "grid": {}})
        for key in ("learned", "strateg", "forum", "sides", "team", "vote", "leader",
                    "pressure", "lab", "optimist", "lessons", "knowledge"):
            st.pop(key, None)
        board = [{"ts": start, "acct": "samlet", "text":
                  f"RUNDE {n} STARTER på $1.000. Ingen erfaring fra tidligere runder bruges. "
                  "Alle må foreslå. Skeptikeren og Strategen godkender. "
                  "Standard 1 % risiko, større kun ved enighed. Stop, mål, ingen tynde puljer."}]
    else:
        st["accounts"] = {name: new_account(name, cfg) for name in _account_names(cfg)}
    st["learner"] = {"arm": cfg.learner_default_arm, "since": start, "changes": [], "blocked": {}, "posterior": {}}
    st["stats"] = {}
    st["agents"] = {}
    st["flow"] = {}
    st["ticks"] = 0
    st["last_tick"] = start
    st["created"] = start
    st["liqhist"] = {}
    st["round"] = {
        "n": n, "status": "running", "start": start,
        # round_hours = 0: ingen tidsgrænse. Runden kører, til den stoppes (eller -10 % drawdown).
        "end": (start + float(cfg.round_hours) * 3600) if float(getattr(cfg, "round_hours", 24) or 0) > 0 else None,
        "finishedAt": None, "closes": [], "talkTs": {}, "leaderboard": [],
    }
    st["knowledge"] = board[-40:]
    st["learned"] = learned
    if prev_lb:
        st["prevRound"] = {"n": prev.get("n"), "leaderboard": prev_lb, "showUntil": start + PREV_SHOW_SEC}
    elif not restart:
        st.pop("prevRound", None)
    return st


def apply_learned(cfg, st):
    """Copy saved technique knobs onto the live config. Unknown keys, including rug gates, are ignored."""
    learned = st.get("learned") or {}
    for name, overs in learned.items():
        if not isinstance(overs, dict):
            continue
        bounds = BOUNDS.get(name) or {}
        target = None
        if name == "live":
            target = cfg.live_strategy
        elif name != "polymarket":
            target = cfg.arms.get(name)
        for key in list(overs):
            if key not in bounds:
                overs.pop(key, None)
                continue
            value = _clamp(name, key, overs[key])
            overs[key] = value
            if target is not None and hasattr(target, key):
                setattr(target, key, value)


def _clamp(name, key, raw):
    lo, hi = BOUNDS[name][key]
    value = max(lo, min(hi, float(raw)))
    if isinstance(lo, float):
        return round(value, 3 if key == "clip_pct" else 2)
    return int(round(value))


def prepare(st, cfg):
    """'end' when the clock is done, 'idle' when the round is already finished, else None."""
    rnd = st.get("round")
    if not rnd:
        return None
    apply_learned(cfg, st)
    apply_structural(cfg)
    if rnd.get("status") == "finished":
        return "idle"
    if not rnd.get("end"):
        # Ingen tidsgrænse: ingen salgsvindue og ingen automatisk rundeslut.
        ctrl = st.get("control") or {}
        if ctrl.get("paused") and ctrl.get("reason") == HANDOFF_REASON:
            st["control"] = {"paused": False, "since": now(), "reason": f"runde {rnd.get('n')}"}
        return None
    end = float(rnd.get("end") or 0)
    if now() >= end + SELL_WINDOW_SEC:
        return "end"
    if now() >= end:
        return "wind"
    ctrl = st.get("control") or {}
    if ctrl.get("paused") and ctrl.get("reason") == HANDOFF_REASON:
        st["control"] = {"paused": False, "since": now(), "reason": f"runde {rnd.get('n')}"}
    return None


def remember(st, name, pos, pct):
    rnd = st.get("round") or {}
    if rnd.get("status") != "running":
        return
    feat = pos.get("features") or {}
    rnd.setdefault("closes", []).append({
        "acct": name,
        "symbol": pos.get("symbol") or "?",
        "pct": round(float(pct), 2),
        "held": round((now() - float(pos.get("opened") or now())) / 60, 1),
        "x": {
            "liq_k": feat.get("liq_k"),
            "age_h": feat.get("age_h"),
            "chain": feat.get("chain"),
            "m5": feat.get("m5"),
        },
        "ts": now(),
    })
    del rnd["closes"][:-120]


def _collect_pending(st):
    rnd = st.get("round") or {}
    if rnd.get("status") != "running":
        return
    for acct in st.get("accounts", {}).values():
        pending = acct.pop("_round_closes", None) or []
        for row in pending:
            rnd.setdefault("closes", []).append(row)
    if rnd.get("closes"):
        del rnd["closes"][:-120]


def share(st, cfg):
    """Council: every account speaks, losers move toward whoever is actually ahead."""
    return council(st, cfg)


def apply_structural(cfg):
    """Store mønter cannot be talked back into a 20-minute scratch."""
    arm = cfg.arms.get("majors")
    if arm is None:
        return
    arm.time_stop_min = max(float(arm.time_stop_min), 75)
    arm.stale_min = max(float(arm.stale_min), 70)
    arm.stale_gain_pct = max(float(arm.stale_gain_pct), 2.4)
    arm.tp1_pct = max(float(arm.tp1_pct), 2.6)
    arm.max_pos_pct = min(float(arm.max_pos_pct), 8)
    arm.max_open = min(int(arm.max_open), 2)
    arm.cooldown_min = max(float(arm.cooldown_min), 40)


def pm_limits(st):
    """Entry band and size. Repair mode is the narrower book used under -15%."""
    repair = bool((st.get("repair") or {}).get("polymarket"))
    if repair:
        return {"ask_min": 0.68, "ask_max": 0.72, "max_open": 2, "book_cap": 0.06, "clip_cap": 0.008}
    return {"ask_min": 0.66, "ask_max": 0.74, "max_open": 4, "book_cap": 0.12, "clip_cap": 0.012}


def repair_blocks(st, name, market, arm):
    """True when this setup is too loose for an account in repair."""
    if not (st.get("repair") or {}).get(name):
        return False
    return not _quality(market, arm)


def _quality(market, arm):
    m5 = market.get("ch_m5") or 0
    if getattr(arm, "majors_only", False):
        return m5 <= -1.6
    if arm.signal == "pullback":
        return m5 <= -2.0 and (market.get("vol_m5") or 0) >= 4000
    if arm.signal == "momentum":
        return m5 >= max(float(arm.m5_min) + 0.8, 2.0) and (market.get("vol_ratio") or 0) >= 2
    if arm.signal == "trend":
        return (market.get("ch_h1") or 0) >= 4 and (market.get("ch_h24") or 0) >= 8
    return (market.get("vol_ratio") or 0) >= 2.2 and m5 >= 2


def council(st, cfg):
    """Speak every half hour, and at once after three losses in a row."""
    rnd = st.get("round") or {}
    if rnd.get("status") != "running":
        return []
    _collect_pending(st)
    _sync_repair(st)
    notes = st.setdefault("knowledge", [])
    posted = []
    if "diagnosed" not in rnd:
        for text, acct in _diagnoses(st, cfg):
            if text and not _duplicate(notes, acct, text):
                _post(st, acct, text)
                posted.append(text)
        rnd["diagnosed"] = True
    due = now() - float(rnd.get("councilTs") or 0) >= COUNCIL_SEC or not rnd.get("councilTs")
    streaks = _new_streaks(st)
    if not due and not streaks:
        del notes[:-48]
        return posted
    names = [n for n in (list(st["accounts"]) if due else streaks) if n not in ("live", "leder")]
    best = _best_name(st, cfg)
    for name in names:
        text, tweak = _advise(st, cfg, name, best)
        if not text or _duplicate(notes, name, text):
            continue
        _post(st, name, text)
        if tweak:
            st.setdefault("tweaks", {})[name] = tweak
        if name in streaks:
            res = (st["accounts"].get(name) or {}).get("results") or []
            rnd.setdefault("streakFp", {})[name] = [round(x, 2) for x in res[-3:]]
        posted.append(text)
    if due:
        rnd["councilTs"] = now()
    del notes[:-48]
    return posted


def _post(st, acct, text):
    st.setdefault("knowledge", []).append({"ts": now(), "acct": acct, "text": text})
    rnd = st.setdefault("round", {})
    rnd.setdefault("talkTs", {})[acct] = now()


def _duplicate(notes, acct, text):
    for note in reversed(notes):
        if note.get("acct") == acct:
            return (note.get("text") or "") == text
    return False


def _new_streaks(st):
    rnd = st.get("round") or {}
    seen = rnd.get("streakFp") or {}
    out = []
    for name, acct in st.get("accounts", {}).items():
        res = acct.get("results") or []
        if len(res) < 3 or any(x > 0 for x in res[-3:]):
            continue
        fp = [round(x, 2) for x in res[-3:]]
        if seen.get(name) == fp:
            continue
        out.append(name)
    return out


def _best_name(st, cfg):
    start = float(cfg.start_balance)
    best, best_eq = None, -1e18
    for name, acct in st.get("accounts", {}).items():
        if name in ("polymarket", "live", "leder"):
            continue
        from .chance import perf
        eq = perf(acct)
        if eq > best_eq:
            best, best_eq = name, eq
    return best or "sweetspot"


def _pnl(st, cfg, name):
    from .chance import perf
    acct = st["accounts"][name]
    start = float(st.get("start_balance") or cfg.start_balance)
    eq = perf(acct)
    return (eq / start - 1) * 100 if start else 0.0, eq


def _da(n, digits=1, sign=True):
    body = f"{n:+.{digits}f}" if sign else f"{n:.{digits}f}"
    return body.replace(".", ",")


def _advise(st, cfg, name, best):
    acct = st["accounts"][name]
    pnl, _eq = _pnl(st, cfg, name)
    wins_n = int(acct.get("wins") or 0)
    losses_n = int(acct.get("losses") or 0)
    res = acct.get("results") or []
    win_pcts = [x for x in res if x > 0]
    loss_pcts = [x for x in res if x <= 0]
    avg_w = sum(win_pcts) / len(win_pcts) if win_pcts else 0.0
    avg_l = sum(loss_pcts) / len(loss_pcts) if loss_pcts else 0.0
    changes = []
    if name != "polymarket" and best and name != best and pnl < 0:
        changes += _blend_toward(st, cfg, name, best, 0.45)
    if pnl <= -5:
        changes += _cut_down(st, cfg, name, deep=pnl <= -15)
    if pnl <= -15:
        _enter_repair(st, name)
        if "reparation" not in " ".join(changes):
            changes.insert(0, "reparation, lille størrelse")
    elif (st.get("repair") or {}).get(name) and pnl > -10:
        pass
    tweak = _tweak_line(changes)
    label = label_of(cfg, name)
    if pnl >= 0 and name == best:
        action = "Fører. Holder grebene."
    elif changes:
        action = " ".join(changes[:3])
    else:
        action = "Ingen ændring denne gang."
    text = (f"{label}: {_da(pnl)}% · {wins_n}/{losses_n} · "
            f"gevinst {_da(avg_w)}% mod tab {_da(avg_l)}%. {action}")
    return text, tweak


def _blend_toward(st, cfg, name, best, frac):
    bits = []
    for key in BLEND_KEYS:
        if key not in (BOUNDS.get(name) or {}):
            continue
        cur = _get(cfg, st, name, key, None)
        src = _get(cfg, st, best, key, None)
        if cur is None or src is None:
            continue
        nxt = float(cur) + (float(src) - float(cur)) * frac
        before = cur
        if _set(cfg, st, name, key, nxt):
            after = st["learned"][name][key]
            bits.append(f"{_KNOB_DA.get(key, key)} {_fmt_num(key, before)}→{_fmt_num(key, after)}")
    if not bits:
        return []
    return [f"mod {label_of(cfg, best)}: " + ", ".join(bits[:2])]


def _cut_down(st, cfg, name, deep):
    bits = []
    bounds = BOUNDS.get(name) or {}
    if "max_pos_pct" in bounds:
        lo, _hi = bounds["max_pos_pct"]
        cur = float(_get(cfg, st, name, "max_pos_pct", lo))
        nxt = lo if deep else max(lo, cur * 0.6)
        if _set(cfg, st, name, "max_pos_pct", nxt):
            bits.append("størrelse ned" if not deep else "størrelse i bund")
    if name == "polymarket" and "clip_pct" in bounds:
        lo, _hi = bounds["clip_pct"]
        cur = float(_get(cfg, st, name, "clip_pct", 0.012))
        nxt = lo if deep else max(lo, cur * 0.6)
        if _set(cfg, st, name, "clip_pct", nxt):
            bits.append("klip ned")
    for key in STRICT_HIGH:
        if key not in bounds:
            continue
        _lo, hi = bounds[key]
        cur = float(_get(cfg, st, name, key, _lo))
        nxt = hi if deep else min(hi, cur + (20 if key == "min_age_min" else 0.4))
        if _set(cfg, st, name, key, nxt):
            bits.append(f"strammere {_KNOB_DA.get(key, key)}")
    return bits[:3]


def _enter_repair(st, name):
    box = st.setdefault("repair", {})
    if name in box:
        return
    n = len((st["accounts"].get(name) or {}).get("results") or [])
    box[name] = {"since": now(), "n": n}


def _sync_repair(st):
    repair = st.get("repair") or {}
    for name in list(repair):
        res = (st["accounts"].get(name) or {}).get("results") or []
        n0 = int(repair[name].get("n") or 0)
        if sum(1 for x in res[n0:] if x > 0) >= 2:
            repair.pop(name, None)


def _tweak_line(changes):
    bits = []
    for change in changes:
        bits.append(change.split(": ", 1)[1] if ": " in change else change)
    return " · ".join(bits)[:70]


def _diagnoses(st, cfg):
    """One-time notes from the closed book. Settlement math is checked, not assumed."""
    out = []
    majors = _file_closes("majors")
    if majors:
        wins = [r for r in majors if (r.get("pnl_pct") or 0) > 0]
        theta = [r for r in majors if str(r.get("reason") or "").startswith("theta")]
        out.append((
            f"Store mønter diagnose: {len(wins)} gevinst/{len(majors) - len(wins)} tab. "
            f"{len(theta)} salg var scratch, men gebyr og slip koster omkring 2% pr. handel, "
            f"så et fladt salg er et tab. Likviditetshop lukkede sunde handler. "
            f"Nu længere hold, stop efter udsving, kun rigtige dip, færre handler.",
            "majors",
        ))
    pm = _file_closes("polymarket")
    if pm:
        wins = [r for r in pm if (r.get("pnl_usd") or 0) > 0]
        cheap = [r for r in pm if (r.get("entry_price") or 1) <= 0.65]
        cheap_pnl = sum(r.get("pnl_usd") or 0 for r in cheap)
        # A resolved win pays $1/share and a loss pays $0. Recompute one win and one loss.
        ok = _settlement_ok(pm)
        wr = 100 * len(wins) / len(pm)
        word = "rigtig" if ok else "ikke i orden"
        out.append((
            f"Polymarket diagnose: afregning er {word} ($1 eller $0). "
            f"{wr:.0f}% gevinster, men et tab koster hele indsatsen og en gevinst ved 0,60 kun ca. 60%. "
            f"Køb til 0,65 eller derunder gav {cheap_pnl:+.0f}$. "
            f"Nu kun pris 0,66-0,74, mindre klip, højst 4 åbne.",
            "polymarket",
        ))
    return out


def _file_closes(acct):
    rows = []
    path = DATA_DIR / ("trades.jsonl" if acct == "live" else "shadow_trades.jsonl")
    if not path.exists():
        return rows
    for line in path.read_text().splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if rec.get("type") != "close":
            continue
        who = rec.get("acct") or "live"
        if who == acct:
            rows.append(rec)
    return rows


def _settlement_ok(rows):
    """Win pays $1 per share, loss pays $0. Cost is the stake."""
    checked = 0
    for rec in rows:
        price = rec.get("entry_price") or 0
        size = rec.get("size_usd") or 0
        pnl = rec.get("pnl_usd")
        exit_px = rec.get("exit_price")
        if not price or not size or pnl is None or exit_px is None:
            continue
        shares = size / price
        expect = shares * float(exit_px) - size
        if abs(expect - float(pnl)) > 1.5:
            return False
        checked += 1
        if checked >= 30:
            break
    return checked > 0


def _note(cfg, name, rows, notes):
    wins = [r for r in rows if r.get("pct", 0) > 0]
    losses = [r for r in rows if r.get("pct", 0) <= 0]
    bits = []
    best = _trait(wins, True) or _symbol_trait(wins, True)
    worst = _trait(losses, False) or _symbol_trait(losses, False)
    if best:
        bits.append(f"plus ved {best}")
    if worst:
        bits.append(f"tab ved {worst}")
    holds = [r.get("held") for r in (wins or rows) if r.get("held")]
    if holds:
        holds = sorted(holds)
        bits.append(f"hold ca. {holds[len(holds) // 2]:.0f} min")
    if not bits:
        return None
    heard = _heard(notes, name)
    if heard:
        bits.append(heard)
    return f"{label_of(cfg, name)}: " + ", ".join(bits) + "."


def _heard(notes, name):
    young = 0
    for note in notes[-12:]:
        if note.get("acct") == name:
            continue
        text = note.get("text") or ""
        if "under 1 time" in text and "tab" in text:
            young += 1
    if young >= 2:
        return "de andre taber på mønter under 1 time"
    return ""


def _symbol_trait(rows, want_high):
    groups = {}
    for row in rows:
        sym = str(row.get("symbol") or "")
        parts = sym.split()
        key = " ".join(parts[:2]) if len(parts) >= 2 else sym
        if not key:
            continue
        groups.setdefault(key, []).append(row.get("pct") or 0)
    return _pick(groups, want_high, len(rows))


def _trait(rows, want_high):
    groups = {}
    for row in rows:
        x = row.get("x") or {}
        keys = []
        age = x.get("age_h")
        if age is not None:
            keys.append("under 1 time" if age < 1 else ("1-6 timer" if age < 6 else "over 6 timer"))
        liq = x.get("liq_k")
        if liq is not None:
            keys.append("pool under $40k" if liq < 40 else ("pool $40-100k" if liq < 100 else "pool over $100k"))
        if x.get("chain"):
            keys.append(str(x["chain"]))
        for key in keys:
            groups.setdefault(key, []).append(row.get("pct") or 0)
    return _pick(groups, want_high, len(rows))


def _pick(groups, want_high, n_rows):
    best = None
    for key, pcts in groups.items():
        if len(pcts) < 2 and n_rows >= 4:
            continue
        mean = sum(pcts) / len(pcts)
        if want_high and mean <= 0:
            continue
        if not want_high and mean >= 0:
            continue
        if best is None or (want_high and mean > best[0]) or (not want_high and mean < best[0]):
            best = (mean, key)
    return best[1] if best else None


def _target(cfg, name):
    if name == "live":
        return cfg.live_strategy
    return cfg.arms.get(name)


def _get(cfg, st, name, key, default=None):
    saved = ((st.get("learned") or {}).get(name) or {}).get(key)
    if saved is not None:
        return saved
    target = _target(cfg, name)
    if target is not None and hasattr(target, key):
        return getattr(target, key)
    return default


def _set(cfg, st, name, key, raw):
    if key not in (BOUNDS.get(name) or {}):
        return False
    floor = {"majors": {"time_stop_min": 75, "stale_min": 70, "tp1_pct": 2.6}}.get(name, {}).get(key)
    if floor is not None:
        raw = max(float(raw), floor)
    value = _clamp(name, key, raw)
    current = _get(cfg, st, name, key, value)
    if abs(float(current) - float(value)) < 1e-9:
        return False
    st.setdefault("learned", {}).setdefault(name, {})[key] = value
    target = _target(cfg, name)
    if target is not None and hasattr(target, key):
        setattr(target, key, value)
    return True


def _fmt_num(key, value):
    if key == "clip_pct":
        return f"{float(value) * 100:.1f}%"
    if key.endswith("_min") and "age" in key:
        return f"{int(value)} min"
    if key.endswith("_min"):
        return f"{int(value)} min"
    if key in ("min_liq", "max_liq"):
        return f"${float(value) / 1000:.0f}k"
    return f"{float(value):.1f}".replace(".", ",")


_KNOB_DA = {
    "sl_pct": "stop", "tp1_pct": "delvis gevinst", "trail_pct": "trailing",
    "time_stop_min": "tidsstop", "max_pos_pct": "størrelse", "min_age_min": "min. alder",
    "vol_x_min": "volumen-krav", "m5_min": "5m-krav", "min_liq": "min. pool", "stale_min": "scratch",
    "max_liq": "maks. pool", "clip_pct": "klip",
}


def _nudge(st, cfg, name, rows, notes):
    """One step per knob, inside the technique's range, toward whatever just made money."""
    wins = [r for r in rows if r.get("pct", 0) > 0]
    mean = sum(r.get("pct") or 0 for r in rows) / len(rows)
    holds = sorted(r.get("held") or 0 for r in (wins or rows))
    hold = holds[len(holds) // 2] if holds else None
    changed = []

    def step(key, proposed):
        if _set(cfg, st, name, key, proposed):
            value = st["learned"][name][key]
            changed.append(f"{_KNOB_DA.get(key, key)} {_fmt_num(key, value)}")

    if "sl_pct" in (BOUNDS.get(name) or {}):
        sl = float(_get(cfg, st, name, "sl_pct"))
        step("sl_pct", sl - 0.5 if mean < -3 else (sl + 0.4 if mean > 4 else sl))
    if "max_pos_pct" in (BOUNDS.get(name) or {}):
        size = float(_get(cfg, st, name, "max_pos_pct"))
        step("max_pos_pct", size - 1 if mean < -3 else (size + 1 if mean > 3 else size))
    if hold is not None and "time_stop_min" in (BOUNDS.get(name) or {}):
        cur = float(_get(cfg, st, name, "time_stop_min"))
        if hold + 8 < cur:
            step("time_stop_min", cur - 10)
        elif hold > cur + 15 and mean > 0:
            step("time_stop_min", cur + 10)
    young_loss = sum(1 for n in notes[-12:] if n.get("acct") != name and "under 1 time" in (n.get("text") or "") and "tab" in (n.get("text") or ""))
    own_young_loss = _trait([r for r in rows if r.get("pct", 0) <= 0], False) == "under 1 time"
    if (young_loss >= 2 or own_young_loss) and "min_age_min" in (BOUNDS.get(name) or {}):
        step("min_age_min", float(_get(cfg, st, name, "min_age_min")) + 20)
    if name == "polymarket" and len(rows) >= 2:
        clip = float(_get(cfg, st, name, "clip_pct", 0.02))
        step("clip_pct", clip - 0.005 if mean < 0 else (clip + 0.005 if mean > 2 else clip))
    if not changed:
        return ""
    return "justerer " + ", ".join(changed[:3]) + "."


def leaderboard(st, cfg):
    from .chance import perf
    rows = []
    for name, acct in st.get("accounts", {}).items():
        if name == "live":
            continue
        eq = round(equity(acct), 2)
        own = perf(acct)
        start = float(acct.get("start") or st.get("start_balance") or cfg.start_balance)
        cap = float(acct.get("capital_adj") or 0)
        own_usd = own - start                     # egen gevinst/tab: saldo minus start minus flyttet kapital
        base = start + max(0.0, cap)              # den kapital, botten faktisk havde at handle med
        rows.append({
            "id": name,
            "label": label_of(cfg, name),
            "equity": eq,
            "pnlUsd": round(own_usd, 2),
            "pnlPct": round(own_usd / base * 100, 2) if base else 0,
            "capital": round(cap, 2),
            "realized": round(float(acct.get("realized_pnl") or 0), 2),
            "wins": acct.get("wins", 0),
            "losses": acct.get("losses", 0),
        })
    rows.sort(key=lambda r: (-r["pnlUsd"], r["label"]))
    return rows


ROUND1_LESSONS = [
    "Trend var eneste i plus (+$9, 5/3) med kun 8 handler og 0,4 % drawdown. Få, stramme handler vinder i koldt marked.",
    "Mellem-pool var bedst i 22 timer (7/1, ca. +5 %), men tabte stort i frit slag 15:54-16:23 og ved nødsalg, da likviditeten forsvandt.",
    "Dip-køb: 1/0, +$2,90.",
    "Momentum -$46, Scalping -$53, Tidlig -$67, Forsigtig -$67: gebyrer (~2 % pr. tur) åd de små gevinster.",
    "Store mønter: 2/91. Solgte for hurtigt uden bevægelse, så gebyrerne gav tab.",
    "Polymarket: 57 % gevinster men stort tab. Købte omkring 0,60-0,74, så vinderraten slog ikke prisen.",
    "Følg lederen: -$968 på 9 handler. Kopierede blindt og købte i tynde pools.",
    "Bedste handel: Mellem-pool miao +$235. Værste: Følg lederen EI -$382 (likviditet væk på ét tick).",
]


def fix_round1(st, cfg):
    """Én gang: ret runde 1's stilling, så hver konto viser sin egen gevinst/tab
    (saldo minus start minus flyttet kapital), og gem lektierne i round-1.json."""
    fixes = st.setdefault("fixes", {})
    rnd = st.get("round") or {}
    if fixes.get("round1Own") or rnd.get("n") != 1 or rnd.get("status") != "finished" or st.get("mode") == "samlet":
        return False
    board = leaderboard(st, cfg)
    rnd["leaderboard"] = board
    path = DATA_DIR / "rounds" / "round-1.json"
    try:
        summary = json.loads(path.read_text())
    except (OSError, ValueError):
        summary = {"n": 1}
    summary["leaderboard"] = board
    accs = summary.setdefault("accounts", {})
    for r in board:
        a = accs.setdefault(r["id"], {"label": r["label"]})
        a.update({"equity": r["equity"], "pnlUsd": r["pnlUsd"], "pnlPct": r["pnlPct"],
                  "capital": r["capital"], "realized": r["realized"]})
    live = (st.get("accounts") or {}).get("live")
    if live:
        a = accs.setdefault("live", {"label": "Dip-køb"})
        a.update({"equity": round(equity(live), 2), "pnlUsd": round(equity(live) - cfg.start_balance, 2),
                  "realized": round(float(live.get("realized_pnl") or 0), 2), "capital": 0.0})
    total = sum(r["equity"] for r in board)
    start = float(cfg.start_balance) * len(board)
    summary["total"] = {"equity": round(total, 2), "start": round(start, 2),
                        "pnlPct": round((total / start - 1) * 100, 2),
                        "note": "9 konti à $1.000 (Dip-køb ikke medregnet). Kapitalflytninger mellem konti ændrer ikke totalen."}
    summary["lessons"] = ROUND1_LESSONS
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(summary, ensure_ascii=False, indent=1) + "\n")
    st.setdefault("lessons", []).insert(0, {"round": 1, "final": True, "lessons": ROUND1_LESSONS,
                                            "equity": round(total, 2), "pnlPct": summary["total"]["pnlPct"]})
    fixes["round1Own"] = now()
    return True


def _best_worst(closes, name):
    rows = [c for c in closes if c.get("acct") == name]
    if not rows:
        return None, None
    best = max(rows, key=lambda c: c.get("pct") or 0)
    worst = min(rows, key=lambda c: c.get("pct") or 0)
    return (
        {"symbol": best.get("symbol"), "pnlPct": best.get("pct")},
        {"symbol": worst.get("symbol"), "pnlPct": worst.get("pct")},
    )


def finish(st, cfg):
    """Mark the round closed, store the summary, and pause buying. Balances stay as the final score."""
    rnd = st.setdefault("round", {})
    _collect_pending(st)
    board = leaderboard(st, cfg)
    rnd["leaderboard"] = board
    rnd["status"] = "finished"
    rnd["finishedAt"] = now()
    n = int(rnd.get("n") or 1)
    accounts = {}
    for name, acct in st.get("accounts", {}).items():
        best, worst = _best_worst(rnd.get("closes") or [], name)
        accounts[name] = {
            "label": label_of(cfg, name),
            "equity": round(equity(acct), 2),
            "wins": acct.get("wins", 0),
            "losses": acct.get("losses", 0),
            "best": best,
            "worst": worst,
            "learned": (st.get("learned") or {}).get(name) or {},
        }
    summary = {
        "n": n,
        "start": _iso(rnd.get("start") or now()),
        "end": _iso(rnd.get("end") or now()),
        "startCph": cph(rnd.get("start") or now()),
        "endCph": cph(rnd.get("end") or now()),
        "finishedAt": _iso(rnd["finishedAt"]),
        "leaderboard": board,
        "accounts": accounts,
        "knowledge": list(st.get("knowledge") or []),
        "learned": st.get("learned") or {},
        "lab": lab.summary(st),
    }
    folder = DATA_DIR / "rounds"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"round-{n}.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1) + "\n")
    st["control"] = {"paused": True, "since": now(), "reason": END_REASON}
    st["resetGen"] = st["control"]["since"]
    return summary


def clip_pct(st):
    raw = ((st.get("learned") or {}).get("polymarket") or {}).get("clip_pct", 0.02)
    try:
        return _clamp("polymarket", "clip_pct", raw)
    except (TypeError, ValueError):
        return 0.02


def view(st, cfg, rows):
    rnd = st.get("round") or {}
    if not rnd:
        return None
    talk = []
    for note in (st.get("knowledge") or [])[-12:]:
        talk.append({"t": datetime.fromtimestamp(float(note.get("ts") or now()), ZONE).strftime("%H:%M"),
                     "text": note.get("text") or ""})
    talk.reverse()
    frozen = rnd.get("leaderboard") if rnd.get("status") == "finished" and rnd.get("leaderboard") else None
    board = [r for r in (frozen or leaderboard(st, cfg)) if r.get("id") != "live"]
    # Prefer labels already on the account rows when the board was just built from live equity.
    if not frozen:
        by_id = {r["id"]: r for r in rows}
        for item in board:
            src = by_id.get(item["id"])
            if src:
                item["equity"] = src["equity"]
                item["pnlPct"] = src["pnlPct"]
                item["label"] = src["label"]
    prev = st.get("prevRound") or {}
    prev_view = None
    if prev.get("leaderboard") and now() < float(prev.get("showUntil") or 0):
        prev_view = {"n": prev.get("n"), "rows": prev.get("leaderboard")}
    reason = (st.get("control") or {}).get("reason") or ""
    eqs = [float(r.get("equity") or 0) for r in rows]
    start_all = float(cfg.start_balance) * max(len(rows), 1)
    org = {
        "equity": round(sum(eqs), 2),
        "start": round(start_all, 2),
        "pnlPct": round((sum(eqs) / start_all - 1) * 100, 2) if start_all else 0,
    }
    return {
        "n": rnd.get("n") or 1,
        "status": rnd.get("status") or "running",
        "start": rnd.get("start"),
        "end": rnd.get("end"),
        "startLabel": cph(rnd["start"]) if rnd.get("start") else "",
        "endLabel": cph(rnd["end"]) if rnd.get("end") else "",
        "sellUntil": (float(rnd["end"]) + SELL_WINDOW_SEC) if rnd.get("end") else None,
        "winding": rnd.get("status") == "running" and bool(rnd.get("end")) and now() >= float(rnd["end"]),
        "handoff": reason == HANDOFF_REASON and rnd.get("status") == "running",
        "ended": rnd.get("status") == "finished",
        "leaderboard": board,
        "talk": talk,
        "prev": prev_view,
        "org": org,
    }
