"""HOLDET: fælles hukommelse, så botterne lærer af hinanden (papirpenge).

Alle lukkede handler skrives i én fælles bog pr. mønt og retning (long/short).
Før en bot handler, spørger den holdet:
- Har to andre bots tabt på samme mønt og retning inden for den sidste time, og ingen vundet?
  Så springer den over. Holdet har allerede betalt for den lektie.
- Har en anden bot lige vundet på samme mønt og retning? Så går den lidt større ind.
- Ligger der allerede MAX_CROWD bots i samme mønt og retning? Så venter den,
  så ikke hele holdet taber på den samme mønt på én gang.
Første gang holdet springer over eller følger en vinder, skrives det i agent-snak.
"""
from .state import now

LOSS_WINDOW = 60 * 60
WIN_WINDOW = 30 * 60
KEEP = 2 * 60 * 60
LOSSES_TO_SKIP = 2
MAX_CROWD = 3
WIN_MULT = 1.2


def _box(st):
    box = st.setdefault("team", {})
    box.setdefault("coins", {})
    box.setdefault("said", [])
    box.setdefault("stats", {"skipped": 0, "followed": 0, "crowd": 0})
    return box


def _say(st, key, acct, text):
    box = _box(st)
    if key in box["said"]:
        return
    box["said"].append(key)
    del box["said"][:-60]
    st.setdefault("knowledge", []).append({"ts": now(), "acct": acct, "text": text})


def record(st, name, pos, pct):
    box = _box(st)
    k = f"{pos.get('key')}|{pos.get('side', 'long')}"
    rows = box["coins"].setdefault(k, [])
    rows.append({"ts": now(), "acct": name, "pct": round(float(pct), 2), "sym": pos.get("symbol")})
    cut = now() - KEEP
    for kk in list(box["coins"]):
        box["coins"][kk] = [r for r in box["coins"][kk] if r["ts"] >= cut]
        if not box["coins"][kk]:
            del box["coins"][kk]


def check(st, name, key, side, symbol, accounts, label_of):
    """(ok, size_mult, reason). Kun råd fra de ANDRE bots tæller."""
    box = _box(st)
    rows = [r for r in box["coins"].get(f"{key}|{side}", []) if r["acct"] != name]
    t = now()
    losses = [r for r in rows if r["pct"] <= 0 and t - r["ts"] <= LOSS_WINDOW]
    wins = [r for r in rows if r["pct"] > 0 and t - r["ts"] <= LOSS_WINDOW]
    if len(losses) >= LOSSES_TO_SKIP and not wins:
        box["stats"]["skipped"] += 1
        who = ", ".join(sorted({label_of(r["acct"]) for r in losses}))
        _say(st, f"skip:{key}:{side}:{int(losses[-1]['ts'])}", "hold",
             f"Holdet: {who} har tabt på {symbol} {side} den sidste time. De andre lader den ligge.")
        return False, 1.0, f"holdet har tabt {len(losses)}x på {symbol} {side}"
    crowd = sum(1 for a in accounts.values() for p in a.get("positions", [])
                if p.get("key") == key and p.get("side", "long") == side)
    if crowd >= MAX_CROWD:
        box["stats"]["crowd"] += 1
        return False, 1.0, f"{crowd} bots er allerede i {symbol} {side}"
    recent = [r for r in wins if t - r["ts"] <= WIN_WINDOW]
    if recent:
        box["stats"]["followed"] += 1
        w = recent[-1]
        _say(st, f"follow:{key}:{side}:{int(w['ts'])}", "hold",
             f"Holdet: {label_of(w['acct'])} vandt {w['pct']:+.1f}% på {symbol} {side}. Andre må gå lidt større ind.".replace(".", ",", 1))
        return True, WIN_MULT, f"{label_of(w['acct'])} vandt lige på den"
    return True, 1.0, ""


def view(st):
    box = st.get("team") or {}
    return dict(box.get("stats") or {})
