"""AFSTEMNING: holdet ændrer de fælles regler, når et klart flertal er enige (papirpenge).

Hver 20. minut stemmer hver krypto-bot om hver fælles regel ud fra sine egne lukkede handler:
op, ned eller blank. Får én retning mindst MAJORITY stemmer, flyttes reglen ét trin
inden for sine (vide) grænser. Simpelt flertal af dem, der stemte, og mindst 3 enige. Resultatet og stemmetallet skrives i agent-snak.

Rug-tjekket er IKKE en af reglerne og kan ikke stemmes væk.
Reglerne ligger i state["rules"] og overlever en ny runde.
"""
import json

from .config import DATA_DIR
from .state import now

EVERY_SEC = 20 * 60
MIN_YES = 3            # simpelt flertal af dem, der stemte, og mindst så mange enige
MIN_CLOSES = 3         # en bot skal have så mange lukkede handler for at stemme
VOTERS_SKIP = ("live", "polymarket")

# navn: (start, min, max, trin, dansk tekst, enhed)
RULES = {
    "size_mult": (1.0, 0.3, 2.0, 0.1, "positionsstørrelse", "×"),
    "sl_mult": (1.0, 0.5, 2.0, 0.1, "stop-afstand", "×"),
    "short_bias": (1.0, 0.4, 2.0, 0.1, "vægt på short", "×"),
    "short_min_liq": (50000.0, 10000.0, 300000.0, 15000.0, "mindste likviditet for short", "$"),
    "max_crowd": (3, 1, 6, 1, "højst bots i samme mønt", ""),
}


def current(st):
    rules = st.setdefault("rules", {})
    for k, spec in RULES.items():
        rules.setdefault(k, spec[0])
    return rules


def apply(st, cfg):
    """Læg de vedtagne regler ud på config og holdets moduler. Kaldes hver tick."""
    from . import team
    r = current(st)
    cfg.team_size_mult = float(r["size_mult"])
    cfg.team_sl_mult = float(r["sl_mult"])
    cfg.team_short_bias = float(r["short_bias"])
    cfg.short_min_liq = float(r["short_min_liq"])
    team.MAX_CROWD = int(r["max_crowd"])


RECENT_SEC = 2 * 3600   # kun de seneste 2 timers handler tæller i en stemme


def _closes(names):
    out = {n: [] for n in names}
    cut = now() - RECENT_SEC
    p = DATA_DIR / "shadow_trades.jsonl"
    if not p.exists():
        return out
    for line in p.read_text().splitlines()[-3000:]:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if r.get("type") == "close" and r.get("acct") in out and float(r.get("ts") or 0) >= cut:
            out[r["acct"]].append(r)
    return {n: rows[-15:] for n, rows in out.items()}


def _ballot(rows):
    """Én bots stemmer: +1 op, -1 ned, 0 blank. Begrundet i dens egne handler."""
    pcts = [float(r.get("pnl_pct") or 0) for r in rows]
    mean = sum(pcts) / len(pcts)
    wins = [x for x in pcts if x > 0]
    losses = [x for x in pcts if x <= 0]
    avg_w = sum(wins) / len(wins) if wins else 0.0
    avg_l = -sum(losses) / len(losses) if losses else 0.0
    stops = sum(1 for r in rows if str(r.get("reason") or "").startswith("stop-loss"))
    shorts = [float(r.get("pnl_pct") or 0) for r in rows if r.get("side") == "short"]
    longs = [float(r.get("pnl_pct") or 0) for r in rows if r.get("side", "long") == "long"]
    b = {}
    b["size_mult"] = 1 if mean > 0.5 else -1 if mean < -1.0 else 0
    # Rammes stoppet i over halvdelen af handlerne, er det for stramt. Er tabene langt større end gevinsterne, for løst.
    if stops / len(rows) > 0.5 and avg_l <= avg_w * 1.5:
        b["sl_mult"] = 1
    elif avg_w and avg_l > avg_w * 1.5:
        b["sl_mult"] = -1
    else:
        b["sl_mult"] = 0
    if len(shorts) >= 2 and len(longs) >= 2:
        sm, lm = sum(shorts) / len(shorts), sum(longs) / len(longs)
        b["short_bias"] = 1 if sm > lm + 1 else -1 if lm > sm + 1 else 0
    elif len(shorts) >= 2:
        b["short_bias"] = 1 if sum(shorts) / len(shorts) > 0 else -1
    else:
        b["short_bias"] = 0
    if len(shorts) >= 3:
        b["short_min_liq"] = -1 if sum(shorts) / len(shorts) > 0.5 else 1 if sum(shorts) / len(shorts) < -1 else 0
    else:
        b["short_min_liq"] = 0
    # Mange tab på samme mønt som andre: færre i flokken. Klarer botten sig fint: plads til flere.
    b["max_crowd"] = -1 if mean < -2 else 1 if mean > 1.5 else 0
    return b


def _fmt(key, v):
    unit = RULES[key][5]
    if unit == "$":
        return f"${v/1000:.0f}k"
    if unit == "×":
        return f"×{v:.1f}".replace(".", ",")
    return f"{int(v)}"


def run(st, cfg, label_of):
    """Afstemning hvert 30. minut. Returnerer noter om vedtagne ændringer."""
    box = st.setdefault("votes", {})
    if now() - float(box.get("ts") or 0) < EVERY_SEC:
        return []
    box["ts"] = now()
    names = [n for n in st.get("accounts", {}) if n not in VOTERS_SKIP]
    closes = _closes(names)
    ballots = {n: _ballot(rows) for n, rows in closes.items() if len(rows) >= MIN_CLOSES}
    # En bot uden nok nye handler, der har stået stille i 45 min, mens holdet er bagud,
    # stemmer for at løsne op: større positioner og flere bots i samme mønt.
    from .pressure import team_status
    eq, start = team_status(st, cfg)
    for n in names:
        if n in ballots:
            continue
        acct = st["accounts"].get(n) or {}
        idle = now() - max(float(acct.get("last_entry_ts") or 0), float((st.get("round") or {}).get("start") or 0))
        if idle >= 45 * 60 and eq < start:
            ballots[n] = {"size_mult": 1, "max_crowd": 1, "sl_mult": 0, "short_bias": 0, "short_min_liq": -1}
    rules = current(st)
    notes, tally_view = [], {}
    for key, (_start, lo, hi, step, text, _u) in RULES.items():
        up = [n for n, b in ballots.items() if b.get(key) == 1]
        down = [n for n, b in ballots.items() if b.get(key) == -1]
        tally_view[key] = {"op": len(up), "ned": len(down), "stemmer": len(ballots)}
        need = max(MIN_YES, len(ballots) // 2 + 1)
        won, d = (up, 1) if len(up) >= need and len(up) > len(down) else \
                 (down, -1) if len(down) >= need and len(down) > len(up) else (None, 0)
        if not won:
            continue
        old = float(rules[key])
        new = min(hi, max(lo, old + d * step))
        if isinstance(_start, int):
            new = int(round(new))
        else:
            new = round(new, 2)
        if new == old:
            continue
        rules[key] = new
        word = "op" if d > 0 else "ned"
        yes, no = (len(up), len(down)) if d > 0 else (len(down), len(up))
        note = (f"Afstemning: {yes} mod {no} for {text} {word}. "
                f"{_fmt(key, old)} → {_fmt(key, new)}.")
        st.setdefault("knowledge", []).append({"ts": now(), "acct": "hold", "text": note})
        box.setdefault("history", []).append({"ts": now(), "key": key, "from": old, "to": new,
                                              "up": len(up), "down": len(down)})
        del box["history"][:-30]
        notes.append(note)
    box["last"] = tally_view
    apply(st, cfg)
    return notes


def view(st):
    r = current(st)
    box = st.get("votes") or {}
    return {
        "rules": [{"key": k, "label": RULES[k][4], "value": _fmt(k, float(r[k])),
                   "start": _fmt(k, float(RULES[k][0])), "changed": float(r[k]) != float(RULES[k][0])}
                  for k in RULES],
        "last": box.get("last") or {},
        "history": [{"t": h["ts"], "key": h["key"], "label": RULES.get(h["key"], ("", 0, 0, 0, h["key"]))[4],
                     "from": _fmt(h["key"], h["from"]), "to": _fmt(h["key"], h["to"]),
                     "up": h["up"], "down": h["down"]} for h in (box.get("history") or [])[-6:]][::-1],
    }
