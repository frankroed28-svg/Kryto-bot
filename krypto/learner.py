"""LEARNER agent.
1) Logs entry features + outcome for every closed trade (all accounts) -> data/features.jsonl
2) Feature table: win-rate / mean P/L% per feature bucket (v1 history as weighted prior);
   buckets with enough samples and clearly negative expectancy are BLOCKED for LIVE entries.
3) Discounted Thompson sampling over the shadow arms -> which arm LIVE follows (with guardrails).
4) Quarter-Kelly size multiplier from the followed arm's recent trades.
Shadow arms are never blocked (they keep exploring = fresh data)."""
import json
import math
import random

from .config import DATA_DIR, ROOT
from .state import now, fmt_ts
from . import logger


def features(m, f, regime):
    return {
        "liq_k": round(m["liq"] / 1000, 1), "age_h": round((m["age_min"] or 0) / 60, 2),
        "fdv_k": round(m["fdv"] / 1000, 1), "vol_x": round(m["vol_ratio"], 1) if m.get("vol_ratio") else None,
        "m5": m["ch_m5"], "chain": m["chain"], "top10": (f or {}).get("top10"), "holders": (f or {}).get("holders"),
        "regime": regime.get("label"),
    }


def _b(v, edges, names):
    if v is None:
        return None
    for e, n in zip(edges, names):
        if v < e:
            return n
    return names[-1]


def buckets(x):
    return {
        "likviditet": _b(x.get("liq_k"), [20, 50, 1e18], ["<$20k", "$20-50k", "≥$50k"]),
        "alder": _b(x.get("age_h"), [1, 6, 48, 1e18], ["<1t", "1-6t", "6-48t", ">48t"]),
        "5m-momentum": _b(x.get("m5"), [5, 20, 1e18], ["<5%", "5-20%", "≥20%"]),
        "volumen-spike": ("ingen" if not x.get("vol_x") else _b(x.get("vol_x"), [5, 1e18], ["<5x", "≥5x"])),
        "FDV": _b(x.get("fdv_k"), [50, 300, 1e18], ["<$50k", "$50-300k", "≥$300k"]),
        "top10": _b(x.get("top10"), [15, 25, 1e18], ["<15%", "15-25%", "≥25%"]),
        "kæde": x.get("chain"),
        "regime": x.get("regime"),
    }


def _v1_rows():
    p = ROOT / "data-v1" / "v1_features.json"
    if not p.exists():
        return []
    rows = []
    for t in json.loads(p.read_text()):
        rows.append({"x": {"liq_k": t.get("liq_k"), "age_h": t.get("age_h"), "fdv_k": t.get("fdv_k"),
                           "vol_x": t.get("vol_x"), "m5": t.get("m5"), "chain": t.get("chain")},
                     "pct": t["pct"], "w": None, "src": "v1"})
    return rows


def record(acct_name, pos, pnl_pct, reason):
    rec = {"ts": now(), "time": fmt_ts(), "acct": acct_name, "symbol": pos["symbol"], "pct": round(pnl_pct, 2),
           "win": pnl_pct > 0, "reason": reason, "x": pos.get("features", {})}
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with open(DATA_DIR / "features.jsonl", "a") as fh:
        fh.write(json.dumps(rec, default=str) + "\n")


def _rows(cfg):
    rows = []
    p = DATA_DIR / "features.jsonl"
    if p.exists():
        for line in p.read_text().splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("acct") == "live":
                continue  # live mirrors an arm -> avoid double counting
            rows.append({"x": r["x"], "pct": r["pct"], "w": 1.0, "src": "v2"})
    for r in _v1_rows():
        r["w"] = cfg.v1_prior_weight
        rows.append(r)
    return rows


def feature_table(cfg):
    tab = {}
    for r in _rows(cfg):
        for feat, b in buckets(r["x"]).items():
            if b is None:
                continue
            t = tab.setdefault(feat, {}).setdefault(b, {"n": 0.0, "w": 0.0, "sum": 0.0, "n_v2": 0})
            t["n"] += r["w"]
            t["sum"] += r["w"] * r["pct"]
            t["w"] += r["w"] * (1 if r["pct"] > 0 else 0)
            if r["src"] == "v2":
                t["n_v2"] += 1
    out = {}
    for feat, bs in tab.items():
        out[feat] = {b: {"n": round(t["n"], 1), "n_v2": t["n_v2"], "mean": round(t["sum"] / t["n"], 1) if t["n"] else 0,
                         "winrate": round(t["w"] / t["n"] * 100) if t["n"] else 0} for b, t in bs.items()}
    return out


def update(st, cfg):
    L = st.setdefault("learner", {"arm": cfg.learner_default_arm, "since": now(), "changes": [], "blocked": {}})
    tab = feature_table(cfg)
    L["table"] = tab
    # --- feature blocks (guardrail: min samples, clearly negative expectancy, max 4 blocks) ---
    cand = []
    for feat, bs in tab.items():
        for b, t in bs.items():
            # v1 alone must not block the only buckets that still trade.
            if (t["n"] >= cfg.feature_min_samples and t.get("n_v2", 0) >= cfg.feature_min_v2
                    and t["mean"] < cfg.feature_block_expectancy):
                cand.append((t["mean"], feat, b, t))
    cand.sort()
    new_block = {f"{feat}={b}": {"feat": feat, "bucket": b, "mean": t["mean"], "n": t["n"]} for _, feat, b, t in cand[:4]}
    for k in set(new_block) - set(L["blocked"]):
        _change(L, f"Blokerer {k} for LIVE: gns. {new_block[k]['mean']:+.1f}% over {new_block[k]['n']:g} handler")
    for k in set(L["blocked"]) - set(new_block):
        _change(L, f"Fjerner blokering {k} (statistikken er ikke længere klart negativ)")
    L["blocked"] = new_block
    # --- discounted Thompson sampling over arms ---
    post = {}
    for name, acc in st["accounts"].items():
        if name == "live" or name not in cfg.arms:
            continue
        prior = float(getattr(cfg, "learner_prior", 4.0))
        a_, b_ = prior, prior
        hist = acc.get("results", [])
        g = cfg.learner_discount
        for k, pct in enumerate(reversed(hist)):
            w = g ** k
            r = min(1.0, max(0.0, 0.5 + pct / 40.0))
            a_ += w * r
            b_ += w * (1 - r)
        post[name] = {"a": round(a_, 2), "b": round(b_, 2), "mean": round(a_ / (a_ + b_), 3), "n": len(hist),
                      "sample": round(random.betavariate(a_, b_), 3)}
    L["posterior"] = post
    cur = L.get("arm", cfg.learner_default_arm)
    any_trades = any(v["n"] >= 1 for v in post.values())
    elig = {}
    for k, v in post.items():
        if v["n"] < cfg.learner_min_trades:
            continue
        if any_trades and v["n"] < 1:
            continue
        elig[k] = v
    # Don't hand LIVE to a book that is already down. A noisy Thompson sample
    # was switching onto Sweet-spot (0 wins, -6.6%) every few minutes.
    def _healthy(name):
        acc = st["accounts"].get(name) or {}
        eq = acc.get("equity_last") or cfg.start_balance
        return eq >= cfg.start_balance * 0.99
    elig = {k: v for k, v in elig.items() if _healthy(k)}
    if elig and now() - L.get("since", 0) >= cfg.learner_switch_min * 60:
        best = max(elig, key=lambda k: elig[k]["sample"])
        cur_n = post.get(cur, {}).get("n", 0)
        cur_mean = post.get(cur, {}).get("mean", 0.5)
        idle_arm = cur_n == 0
        if best != cur and (idle_arm or elig[best]["mean"] >= cur_mean - 0.05):
            _change(L, f"LIVE skifter strategi {cfg.arms[cur].label} → {cfg.arms[best].label}: "
                       f"Thompson-sample {elig[best]['sample']:.2f} (gns. {elig[best]['mean']:.2f}, {elig[best]['n']} handler) "
                       f"vs {cur_mean:.2f}")
            L["arm"], L["since"] = best, now()
            cur = best
    _idle_fallback(st, cfg, L, post)
    # --- quarter-Kelly multiplier from followed arm ---
    res = st["accounts"].get(L["arm"], {}).get("results", [])[-30:]
    L["kelly_mult"], L["kelly_note"] = 1.0, "for få handler (<8) → 1.0x"
    if len(res) >= 8:
        wins = [x for x in res if x > 0]
        losses = [-x for x in res if x <= 0]
        p = len(wins) / len(res)
        bratio = (sum(wins) / len(wins)) / (sum(losses) / len(losses)) if wins and losses else (3.0 if wins else 0.1)
        f = p - (1 - p) / bratio if bratio > 0 else -1
        mult = max(0.5, min(1.5, 1 + 4 * cfg.kelly_fraction * f))
        L["kelly_mult"] = round(mult, 2)
        L["kelly_note"] = f"p={p:.2f}, gevinst/tab={bratio:.2f}, Kelly f={f:+.2f} → ¼-Kelly {mult:.2f}x"
    return L


def _idle_fallback(st, cfg, L, post):
    """If LIVE has not entered for a while, follow the busiest shadow that is not losing."""
    live = st["accounts"].get("live") or {}
    last = live.get("last_entry_ts") or 0
    anchor = last or st.get("created") or 0
    idle_min = (now() - anchor) / 60 if anchor else 1e9
    need = float(getattr(cfg, "live_idle_min", 12))
    if idle_min < need:
        return
    ranked = []
    for name, acc in st["accounts"].items():
        if name == "live" or name not in cfg.arms:
            continue
        closed = acc.get("trades_closed") or 0
        recent = acc.get("last_entry_ts") or 0
        if closed <= 0 and recent <= 0:
            continue
        eq = acc.get("equity_last") or cfg.start_balance
        rs = acc.get("results") or []
        mean = sum(rs) / len(rs) if rs else 0.0
        fresh = 1 if (acc.get("positions") or (recent and now() - recent < 6 * 3600)) else 0
        # A brand-new fill can sit 1% under start because of the spread. That is still the live book.
        healthy = eq >= cfg.start_balance * 0.985 or mean > 0
        ranked.append((1 if healthy else 0, fresh, recent, eq, closed, name))
    if not ranked:
        return
    ranked.sort(reverse=True)
    best = ranked[0][-1]
    if best == L.get("arm"):
        return
    if not ranked[0][0]:
        return  # nothing is making money; don't chase the least-bad loser
    _change(L, f"LIVE har ikke købt i {idle_min:.0f} min → følger {cfg.arms[best].label} "
               f"(aktiv og ikke i minus, saldo ${st['accounts'][best].get('equity_last', 0):.0f})")
    L["arm"], L["since"] = best, now()


def _change(L, msg):
    L["changes"].append({"ts": now(), "msg": msg})
    del L["changes"][:-30]
    logger.event("LEARNER", msg)


def blocked_reason(L, x):
    bs = buckets(x)
    for k, v in (L.get("blocked") or {}).items():
        if bs.get(v["feat"]) == v["bucket"]:
            return f"LEARNER blokerer {k} (gns. {v['mean']:+.1f}%, n={v['n']:g})"
    return None
