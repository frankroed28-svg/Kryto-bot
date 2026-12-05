"""RETNING: hver bot vælger selv mellem LONG (køb) og SHORT (sats på fald). Papirpenge.

Ingen bot får en fast retning. De lærer af deres egne lukkede handler:
- Begge retninger er åbne fra start.
- Har en retning mindst MIN_N handler med et klart dårligere snit end den anden,
  lukker botten selv den retning i PAUSE_MIN minutter og skriver hvorfor i agent-snak.
- Bagefter prøver den igen med halv størrelse, så den kan opdage, at markedet har vendt.
- Markedsstemningen (regime) skubber størrelsen: koldt marked -> større short, mindre long.

Erfaringerne ligger i state["sides"] og overlever en ny runde.
"""
from .state import now

MIN_N = 6
GAP = 1.0            # procentpoint i snit-resultat før en retning lukkes
PAUSE_MIN = 45
WINDOW = 30
SIDES = ("long", "short")


def _box(st, name):
    box = st.setdefault("sides", {}).setdefault(name, {})
    for s in SIDES:
        box.setdefault(s, [])
    box.setdefault("blocked", {})
    box.setdefault("retry", {})
    return box


def record(st, name, side, pct):
    box = _box(st, name)
    box[side or "long"].append(round(float(pct), 2))
    del box[side or "long"][:-WINDOW]
    if box["retry"].get(side):
        box["retry"].pop(side, None)


def _mean(xs):
    return sum(xs) / len(xs) if xs else None


def stats(st, name):
    box = _box(st, name)
    return {s: {"n": len(box[s]), "mean": _mean(box[s])} for s in SIDES}


def allowed(st, name, side):
    box = _box(st, name)
    until = box["blocked"].get(side)
    if until and now() < until:
        return False
    if until:
        box["blocked"].pop(side, None)
        box["retry"][side] = True
    return True


def size_mult(st, name, side, regime):
    score = float((regime or {}).get("score") or 50)
    if side == "short":
        m = 1.25 if score < 35 else 0.6 if score > 65 else 1.0
    else:
        m = 0.6 if score < 35 else 1.2 if score > 65 else 1.0
    if _box(st, name)["retry"].get(side):
        m *= 0.5
    return m


def review(st, label_of):
    """Kaldes hver tick. Lukker en retning, der klart taber mod den anden. Returnerer nye noter."""
    out = []
    for name, box in (st.get("sides") or {}).items():
        lm, sm = _mean(box.get("long") or []), _mean(box.get("short") or [])
        ln, sn = len(box.get("long") or []), len(box.get("short") or [])
        for bad, good, bn, bm, gm in (("long", "short", ln, lm, sm), ("short", "long", sn, sm, lm)):
            if bn < MIN_N or bm is None or bm >= 0:
                continue
            if gm is not None and gm < bm + GAP:
                continue
            if (box.get("blocked") or {}).get(bad, 0) > now():
                continue
            box.setdefault("blocked", {})[bad] = now() + PAUSE_MIN * 60
            other = f"{good} giver {gm:+.1f}%".replace(".", ",") if gm is not None else f"prøver {good}"
            text = (f"{label_of(name)}: {bad} giver {bm:+.1f}% i snit over {bn} handler, {other}. "
                    f"Holder pause med {bad} i {PAUSE_MIN} min.").replace("+-", "-")
            text = text.replace(f"{bm:+.1f}%", f"{bm:+.1f}%".replace(".", ","))
            st.setdefault("knowledge", []).append({"ts": now(), "acct": name, "text": text})
            out.append(text)
    return out


def view(st):
    res = {}
    for name, box in (st.get("sides") or {}).items():
        if name == "live":
            continue
        res[name] = {
            "long": {"n": len(box.get("long") or []), "mean": round(_mean(box.get("long") or []) or 0, 2)},
            "short": {"n": len(box.get("short") or []), "mean": round(_mean(box.get("short") or []) or 0, 2)},
            "blocked": [s for s, t in (box.get("blocked") or {}).items() if t and t > now()],
        }
    return res
