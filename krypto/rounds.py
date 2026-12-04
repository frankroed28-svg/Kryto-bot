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

ROUND_SEC = 24 * 3600
HANDOFF_REASON = "runde klargøres"
END_REASON = "runde slut"
PREV_SHOW_SEC = 20 * 60
TALK_EVERY_SEC = 10 * 60
ZONE = ZoneInfo("Europe/Copenhagen")

# Technique knobs only. Hard rug fields (mint, LP lock, honeypot, top10, $8k floor) are absent.
BOUNDS = {
    "live": {"sl_pct": (4.0, 8.0), "tp1_pct": (4.5, 9.0), "trail_pct": (2.0, 5.0),
             "time_stop_min": (25, 80), "max_pos_pct": (5.0, 12.0)},
    "forsigtig": {"min_age_min": (30, 240), "sl_pct": (5.0, 10.0), "time_stop_min": (20, 90),
                  "max_pos_pct": (5.0, 10.0), "vol_x_min": (1.5, 4.0)},
    "momentum": {"m5_min": (0.6, 3.0), "sl_pct": (6.0, 12.0), "tp1_pct": (6.0, 14.0),
                 "time_stop_min": (20, 70), "max_pos_pct": (5.0, 12.0)},
    "sweetspot": {"min_liq": (15000, 40000), "max_liq": (50000, 120000), "sl_pct": (8.0, 16.0),
                  "time_stop_min": (20, 80), "max_pos_pct": (5.0, 10.0)},
    "vild": {"min_age_min": (20, 90), "sl_pct": (8.0, 14.0), "tp1_pct": (8.0, 18.0),
             "time_stop_min": (20, 70), "max_pos_pct": (5.0, 12.0)},
    "trend": {"sl_pct": (6.0, 12.0), "time_stop_min": (40, 180), "trail_pct": (2.5, 6.0),
              "max_pos_pct": (5.0, 12.0)},
    "scalper": {"m5_min": (0.2, 1.5), "sl_pct": (3.5, 6.5), "time_stop_min": (12, 40),
                "max_pos_pct": (5.0, 10.0)},
    "majors": {"sl_pct": (1.8, 4.0), "tp1_pct": (2.5, 6.0), "time_stop_min": (15, 70),
               "max_pos_pct": (6.0, 14.0)},
    "polymarket": {"clip_pct": (0.015, 0.03)},
}

HISTORY_FILES = (
    "trades.jsonl", "shadow_trades.jsonl", "features.jsonl",
    "curves.csv", "equity.csv", "log.txt", "events.jsonl",
)


def label_of(cfg, name):
    if name == "live":
        return cfg.live_strategy.label
    if name == "polymarket":
        return "Polymarket"
    arm = cfg.arms.get(name)
    return arm.label if arm else name


def cph(ts):
    return datetime.fromtimestamp(float(ts), ZONE).strftime("%Y-%m-%d %H:%M")


def _iso(ts):
    return datetime.fromtimestamp(float(ts), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def wipe_history():
    """Drop trade logs and equity curves so the dashboard of a new round starts empty."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    for name in HISTORY_FILES:
        p = DATA_DIR / name
        p.write_text("")


def _account_names(cfg):
    return ["live", *list(cfg.arms), "polymarket"]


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
        "n": n, "status": "running", "start": start, "end": start + ROUND_SEC,
        "finishedAt": None, "closes": [], "talkTs": {}, "leaderboard": [],
    }
    st["knowledge"] = board[-40:]
    st["learned"] = learned
    if prev_lb:
        st["prevRound"] = {"n": prev.get("n"), "leaderboard": prev_lb, "showUntil": start + PREV_SHOW_SEC}
    else:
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
    if rnd.get("status") == "finished":
        return "idle"
    if now() >= float(rnd.get("end") or 0):
        return "end"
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
    """Each book with enough closes posts one short note, then nudges its own knobs."""
    rnd = st.get("round") or {}
    if rnd.get("status") != "running":
        return []
    _collect_pending(st)
    notes = st.setdefault("knowledge", [])
    by = {}
    for row in rnd.get("closes") or []:
        by.setdefault(row.get("acct"), []).append(row)
    talk_ts = rnd.setdefault("talkTs", {})
    posted = []
    for name, rows in by.items():
        if len(rows) < 2 or now() - float(talk_ts.get(name) or 0) < TALK_EVERY_SEC:
            continue
        text = _note(cfg, name, rows, notes)
        if not text:
            continue
        changed = _nudge(st, cfg, name, rows, notes)
        if changed:
            text = text[:-1] + ". " + changed
        item = {"ts": now(), "acct": name, "text": text}
        notes.append(item)
        talk_ts[name] = now()
        posted.append(text)
    del notes[:-24]
    return posted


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
    "vol_x_min": "volumen-krav", "m5_min": "5m-krav", "min_liq": "min. pool",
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
    rows = []
    for name, acct in st.get("accounts", {}).items():
        eq = round(equity(acct), 2)
        start = float(st.get("start_balance") or cfg.start_balance)
        rows.append({
            "id": name,
            "label": label_of(cfg, name),
            "equity": eq,
            "pnlPct": round((eq / start - 1) * 100, 2) if start else 0,
            "wins": acct.get("wins", 0),
            "losses": acct.get("losses", 0),
        })
    rows.sort(key=lambda r: (-r["equity"], r["label"]))
    return rows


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
    for note in (st.get("knowledge") or [])[-6:]:
        talk.append({"t": datetime.fromtimestamp(float(note.get("ts") or now()), ZONE).strftime("%H:%M"),
                     "text": note.get("text") or ""})
    talk.reverse()
    frozen = rnd.get("leaderboard") if rnd.get("status") == "finished" and rnd.get("leaderboard") else None
    board = frozen or leaderboard(st, cfg)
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
    return {
        "n": rnd.get("n") or 1,
        "status": rnd.get("status") or "running",
        "start": rnd.get("start"),
        "end": rnd.get("end"),
        "startLabel": cph(rnd["start"]) if rnd.get("start") else "",
        "endLabel": cph(rnd["end"]) if rnd.get("end") else "",
        "handoff": reason == HANDOFF_REASON and rnd.get("status") == "running",
        "ended": rnd.get("status") == "finished",
        "leaderboard": board,
        "talk": talk,
        "prev": prev_view,
    }
