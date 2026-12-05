"""Organisation lab. Invents a few strategies, tries them small, and sizes by results.

Rug gates are never written. Cash stays on its own account. A loser may sit out.
"""
from .engine import equity
from .state import now

# Safe knobs only. Mint, LP lock, honeypot, top-holder and the $8k floor are not here.
SAFE = {
    "min_liq", "max_liq", "min_age_min", "max_age_h", "m5_min", "m5_max", "m5_txns_min",
    "vol_x_min", "vol_m5_min", "sl_pct", "sl_cap", "tp1_pct", "tp1_frac",
    "trail_act_pct", "trail_pct", "time_stop_min", "stale_min", "stale_gain_pct",
    "max_pos_pct", "max_open", "risk_pct", "assumed_stop_loss_pct", "cooldown_min",
}

# What the council puts on the table. Each one is a mix of the book that actually made money.
CATALOG = (
    {
        "id": "mellem-exit",
        "label": "Mellem-exit",
        "kind": "crypto",
        "signal": "either",
        "params": {
            "min_liq": 20000, "max_liq": 80000, "min_age_min": 45, "max_age_h": 10,
            "m5_min": 1.0, "m5_max": 14, "vol_x_min": 1.6, "vol_m5_min": 800,
            "sl_pct": 9, "tp1_pct": 8, "trail_act_pct": 8, "trail_pct": 4,
            "time_stop_min": 50, "stale_min": 30, "stale_gain_pct": 2.5,
            "max_pos_pct": 3.5, "max_open": 2, "risk_pct": 0.55, "cooldown_min": 30,
        },
    },
    {
        "id": "dip-mellem",
        "label": "Dip-mellem",
        "kind": "crypto",
        "signal": "pullback",
        "params": {
            "min_liq": 25000, "max_liq": 150000, "min_age_min": 90, "max_age_h": 48,
            "sl_pct": 6.5, "tp1_pct": 6, "trail_act_pct": 6, "trail_pct": 3,
            "time_stop_min": 45, "stale_min": 25, "stale_gain_pct": 2.2,
            "max_pos_pct": 3.5, "max_open": 2, "risk_pct": 0.5, "cooldown_min": 30,
        },
    },
    {
        "id": "breakout",
        "label": "Breakout",
        "kind": "crypto",
        "signal": "breakout",
        "params": {
            "min_liq": 40000, "min_age_min": 60, "max_age_h": 72,
            "m5_min": 2.0, "m5_max": 12, "m5_txns_min": 8, "vol_x_min": 2.5, "vol_m5_min": 2000,
            "sl_pct": 6, "tp1_pct": 6.5, "trail_act_pct": 6.5, "trail_pct": 3,
            "time_stop_min": 35, "stale_min": 20, "stale_gain_pct": 2.2,
            "max_pos_pct": 3.5, "max_open": 1, "risk_pct": 0.5, "cooldown_min": 25,
        },
    },
    {
        "id": "trend-rytter",
        "label": "Trend-rytter",
        "kind": "crypto",
        "signal": "trend",
        "params": {
            "min_liq": 30000, "min_age_min": 120, "max_age_h": 96,
            "m5_min": 0.3, "m5_max": 6, "sl_pct": 7, "tp1_pct": 9, "trail_act_pct": 7, "trail_pct": 4,
            "time_stop_min": 120, "stale_min": 50, "stale_gain_pct": 2.0,
            "max_pos_pct": 4, "max_open": 2, "risk_pct": 0.5, "cooldown_min": 40,
        },
    },
    {
        "id": "volumen-scalp",
        "label": "Volumen-scalp",
        "kind": "crypto",
        "signal": "both",
        "params": {
            "min_liq": 50000, "min_age_min": 60, "max_age_h": 72,
            "m5_min": 0.8, "m5_max": 6, "m5_txns_min": 10, "vol_x_min": 2.0, "vol_m5_min": 2500,
            "sl_pct": 3.5, "tp1_pct": 3.5, "trail_act_pct": 3.5, "trail_pct": 1.6,
            "time_stop_min": 18, "stale_min": 10, "stale_gain_pct": 1.4,
            "max_pos_pct": 3.5, "max_open": 2, "risk_pct": 0.4, "cooldown_min": 20,
        },
    },
    {
        "id": "major-trend",
        "label": "Major-trend",
        "kind": "majors",
        "signal": "trend",
        "params": {
            "sl_pct": 2.8, "tp1_pct": 3.2, "trail_act_pct": 3.0, "trail_pct": 1.5,
            "time_stop_min": 150, "stale_min": 90, "stale_gain_pct": 2.2,
            "max_pos_pct": 4, "max_open": 1, "risk_pct": 0.3, "cooldown_min": 45,
        },
    },
    {
        "id": "major-dip",
        "label": "Major-dip",
        "kind": "majors",
        "signal": "reversion",
        "params": {
            "sl_pct": 3.2, "tp1_pct": 2.8, "trail_act_pct": 2.8, "trail_pct": 1.4,
            "time_stop_min": 90, "stale_min": 80, "stale_gain_pct": 2.4,
            "max_pos_pct": 4, "max_open": 1, "risk_pct": 0.3, "cooldown_min": 50,
        },
    },
    {
        "id": "sen-kontrakt",
        "label": "Sen-kontrakt",
        "kind": "polymarket",
        "signal": "",
        "params": {},
    },
)

# First experiment for each losing book. Winners are not on this list.
FIRST = {
    "forsigtig": "mellem-exit",
    "momentum": "breakout",
    "vild": "dip-mellem",
    "trend": "dip-mellem",
    "scalper": "breakout",
    "majors": "major-dip",
    "polymarket": "sen-kontrakt",
}

TRIAL_CLOSES = 3
TRIAL_SIZE = 3.5


def _by_id(vid):
    for row in CATALOG:
        if row["id"] == vid:
            return row
    return None


def _box(st):
    lab = st.setdefault("lab", {})
    lab.setdefault("runs", {})
    lab.setdefault("assign", {})
    lab.setdefault("out", {})
    lab.setdefault("said", [])
    return lab


def _mean(run):
    n = int(run.get("n") or 0)
    if n <= 0:
        return 0.0
    return float(run.get("sumPct") or 0) / n


def _expect(acct):
    res = acct.get("results") or []
    if len(res) < 4:
        return None
    return sum(res) / len(res)


def sitting_out(st, name):
    return bool((_box(st).get("out") or {}).get(name))


def active_id(st, name):
    row = (_box(st).get("assign") or {}).get(name) or {}
    if row.get("status") == "dropped":
        return None
    return row.get("id")


def strategy_label(st, name):
    if sitting_out(st, name):
        return "sidder over"
    vid = active_id(st, name)
    spec = _by_id(vid) if vid else None
    return spec["label"] if spec else ""


def pm_overlay(st):
    """Extra limits for the Polymarket book. Empty when it keeps the normal band."""
    if sitting_out(st, "polymarket"):
        return {"sit": True}
    if active_id(st, "polymarket") != "sen-kontrakt":
        return {}
    run = _run(st, "polymarket")
    promoted = run.get("status") == "promoted"
    return {
        "late": True,
        "ask_min": 0.70,
        "ask_max": 0.76,
        "max_open": 3 if promoted else 2,
        "book_cap": 0.08 if promoted else 0.05,
        "clip_cap": 0.012 if promoted else 0.008,
    }


def _run(st, name):
    lab = _box(st)
    vid = (lab["assign"].get(name) or {}).get("id")
    if not vid:
        return {}
    return lab["runs"].setdefault(f"{name}:{vid}", {"id": vid, "acct": name, "n": 0, "wins": 0, "losses": 0, "sumPct": 0.0, "status": "trial"})


def _say(st, key, text):
    lab = _box(st)
    if key in lab["said"]:
        return
    lab["said"].append(key)
    del lab["said"][:-40]
    st.setdefault("knowledge", []).append({"ts": now(), "acct": "lab", "text": text})
    notes = st["knowledge"]
    del notes[:-48]


def harvest(st):
    """Score closes that the Polymarket book stashed on the account."""
    for name, acct in st.get("accounts", {}).items():
        for row in acct.pop("_lab_rows", []) or []:
            record(st, name, row.get("pct") or 0, row.get("lab"))


def record(st, name, pct, variant_id):
    if not variant_id:
        return
    lab = _box(st)
    run = lab["runs"].setdefault(
        f"{name}:{variant_id}",
        {"id": variant_id, "acct": name, "n": 0, "wins": 0, "losses": 0, "sumPct": 0.0, "status": "trial"},
    )
    run["n"] = int(run.get("n") or 0) + 1
    run["sumPct"] = round(float(run.get("sumPct") or 0) + float(pct), 2)
    if pct > 0:
        run["wins"] = int(run.get("wins") or 0) + 1
    else:
        run["losses"] = int(run.get("losses") or 0) + 1


def sync(st, cfg):
    """Assign experiments, promote or drop them, then paint the arms for this tick."""
    if (st.get("round") or {}).get("status") != "running":
        return []
    harvest(st)
    lab = _box(st)
    _say(st, "intro", (
        "Laboratoriet: fire nye ideer. Mellem-exit (mellem-pool og trailing), "
        "Dip-mellem (dip i etablerede pools), Breakout (volumen, kort hold) og "
        "Sen-kontrakt (Polymarket tæt på afgørelse). Små prøver. Tabere sidder over."
    ))
    notes = []
    # Følg lederen kopierer en anden bots regler og har ingen egne forsøg.
    for name, acct in st.get("accounts", {}).items():
        if name in ("live", "leder"):
            continue
        notes += _consider(st, cfg, name, acct)
    for name in list(st.get("accounts") or {}):
        if name in ("live", "leder"):
            continue
        _paint(st, cfg, name)
    return notes


def _consider(st, cfg, name, acct):
    lab = _box(st)
    exp = _expect(acct)
    assign = lab["assign"].get(name)
    # A book that is already earning keeps its technique and may size up.
    if exp is not None and exp > 0 and not assign:
        _boost(st, cfg, name)
        return []
    if exp is None and name not in FIRST:
        return []
    if assign and assign.get("status") == "dropped":
        return []  # alle ideer prøvet: kører egen stil
    if exp is not None and exp > 0 and assign and assign.get("status") == "promoted":
        return []
    vid = FIRST.get(name)
    if assign and assign.get("status") != "dropped":
        vid = assign.get("id") or vid
    if not vid:
        return []
    spec = _by_id(vid)
    if spec is None:
        return []
    run = lab["runs"].setdefault(
        f"{name}:{vid}",
        {"id": vid, "acct": name, "n": 0, "wins": 0, "losses": 0, "sumPct": 0.0, "status": "trial"},
    )
    label = _who(cfg, name)
    if not assign or assign.get("id") != vid:
        lab["assign"][name] = {"id": vid, "status": "trial", "since": now()}
        lab["out"].pop(name, None)
        text = f"{label} prøver {spec['label']} i lille størrelse. De andre stemmer for en prøve, ikke for at kopiere en taber."
        _say(st, f"adopt:{name}:{vid}", text)
        return [text]
    n = int(run.get("n") or 0)
    if n < TRIAL_CLOSES or run.get("status") == "promoted":
        if run.get("status") == "promoted":
            lab["assign"][name]["status"] = "promoted"
        return []
    mean = _mean(run)
    if mean > 0:
        run["status"] = "promoted"
        lab["assign"][name]["status"] = "promoted"
        lab["out"].pop(name, None)
        text = (f"{label}: {spec['label']} {run['wins']}/{run['losses']}, snit {mean:+.1f}%. "
                f"Prøven bliver. Størrelsen op.")
        _say(st, f"up:{name}:{vid}:{n}", text)
        return [text]
    run["status"] = "dropped"
    lab["out"].pop(name, None)
    # Fri leg: ingen sidder over. Den næste idé, botten ikke har prøvet, kommer på bordet.
    nxt = _next_idea(st, name, spec.get("kind"))
    if nxt:
        lab["assign"][name] = {"id": nxt["id"], "status": "trial", "since": now()}
        lab["runs"].setdefault(
            f"{name}:{nxt['id']}",
            {"id": nxt["id"], "acct": name, "n": 0, "wins": 0, "losses": 0, "sumPct": 0.0, "status": "trial"},
        )
        text = (f"{label}: {spec['label']} {run['wins']}/{run['losses']}, snit {mean:+.1f}%. "
                f"Droppet. Prøver nu {nxt['label']}.")
    else:
        lab["assign"][name] = {"id": vid, "status": "dropped", "since": now()}
        text = (f"{label}: {spec['label']} {run['wins']}/{run['losses']}, snit {mean:+.1f}%. "
                f"Alle ideer er prøvet. Tilbage til egen stil i lille størrelse.")
    _say(st, f"drop:{name}:{vid}:{n}", text)
    return [text]


def _next_idea(st, name, kind):
    tried = {run.get("id") for key, run in (_box(st).get("runs") or {}).items() if run.get("acct") == name}
    for spec in CATALOG:
        if spec.get("kind") == kind and spec["id"] not in tried:
            return spec
    return None


def _boost(st, cfg, name):
    arm = _arm(cfg, name)
    if arm is None or "max_pos_pct" not in SAFE:
        return
    cap = 10.0 if name != "majors" else 6.0
    bigger = min(cap, float(arm.max_pos_pct) + 2)
    if bigger > float(arm.max_pos_pct) + 0.4:
        arm.max_pos_pct = round(bigger, 2)
        _say(st, f"boost:{name}", f"{_who(cfg, name)} tjener og må bruge mere af sin egen kasse.")


def _paint(st, cfg, name):
    """Copy the active idea onto the arm. Rug fields are left untouched."""
    if sitting_out(st, name):
        arm = _arm(cfg, name)
        if arm is not None:
            arm.max_open = 0
        acct = st["accounts"].get(name)
        if acct is not None:
            acct["_lab_id"] = None
        st.setdefault("strategies", {})[name] = "sidder over"
        return
    vid = active_id(st, name)
    spec = _by_id(vid) if vid else None
    acct = st["accounts"].get(name)
    if acct is not None:
        acct["_lab_id"] = vid
    if spec is None:
        st.setdefault("strategies", {}).pop(name, None)
        return
    st.setdefault("strategies", {})[name] = spec["label"]
    arm = _arm(cfg, name)
    if arm is None:
        return
    if spec.get("signal"):
        arm.signal = spec["signal"]
    run = _run(st, name)
    promoted = run.get("status") == "promoted"
    for key, value in (spec.get("params") or {}).items():
        if key not in SAFE or not hasattr(arm, key):
            continue
        if key == "min_liq":
            value = max(float(value), 8000)
        if key == "max_pos_pct" and promoted:
            value = min(10.0, float(value) + 3)
        setattr(arm, key, value)
    if not promoted and "max_pos_pct" in SAFE and hasattr(arm, "max_pos_pct"):
        arm.max_pos_pct = min(float(arm.max_pos_pct), TRIAL_SIZE)


def _arm(cfg, name):
    if name == "live":
        return cfg.live_strategy
    if name == "polymarket":
        return None
    return cfg.arms.get(name)


def _who(cfg, name):
    if name == "live":
        return cfg.live_strategy.label
    if name == "polymarket":
        return "Polymarket"
    if name == "leder":
        return "Følg lederen"
    arm = cfg.arms.get(name)
    return arm.label if arm else name


def summary(st):
    lab = st.get("lab") or {}
    rows = []
    for key, run in (lab.get("runs") or {}).items():
        spec = _by_id(run.get("id"))
        rows.append({
            "acct": run.get("acct"),
            "id": run.get("id"),
            "label": spec["label"] if spec else run.get("id"),
            "status": run.get("status"),
            "n": run.get("n"),
            "wins": run.get("wins"),
            "losses": run.get("losses"),
            "sumPct": run.get("sumPct"),
        })
    return {"tried": rows, "sittingOut": [k for k, v in (lab.get("out") or {}).items() if v]}
