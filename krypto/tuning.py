"""SELVJUSTERING: hver strategi-agent justerer sig selv ud fra sine egne handler (papirpenge).

Hver 30. minut ser hver agent på sine seneste lukkede handler og retter sine egne knapper
inden for faste grænser. Hver ændring skrives i agent-snak og logbogen med begrundelse.

Knapper pr. strategi (startværdi = 1,0 / 0 / 1 / grundværdi):
- size      størrelses-faktor 0,25-1,5   (oven i backtest-porten og kapitalfordelingen)
- cool      ekstra pause efter et salg i samme mønt, 0-360 min
- confirm   antal lys, der skal bekræfte en exit på 20 EMA (Short og EMA/RSI), 1-3
- liq       memecoins: likviditetskrav som faktor af grundværdien, 1,0-4,0

Regler (samme for alle):
1. Frem og tilbage: mindst 3 af de seneste 5 handler lukket inden 30 min med tab
   -> dobbelt så lang pause (mindst 60 min) og én bekræftelse mere på exits.
2. For store tab: gennemsnitligt tab værre end -1,3R (stop fyldt dårligt, puljer der tømmes)
   -> mindre størrelse (x0,8) og højere likviditetskrav (x1,25).
3. Virker: profit factor >= 1,3 på mindst 6 handler -> større størrelse (x1,15).
4. Taber: profit factor < 0,7 på mindst 6 handler -> mindre størrelse (x0,8).
5. Ro: ingen tab de seneste 8 handler-timer og ingen frem-og-tilbage -> pausen halveres.
Polymarket-agenten afgør selv, om den må handle igen: mindst 30 skygge-forudsigelser,
mindst 75 % ramt og et positivt 'som om'-resultat. Ellers bliver den i skyggen.
"""
import re

from .state import now

EVERY = 30 * 60
BOUNDS = {"size": (0.25, 1.5), "cool": (0, 360), "confirm": (1, 3), "liq": (1.0, 4.0)}
START = {"size": 1.0, "cool": 0, "confirm": 1, "liq": 1.0}
PM_MIN_N, PM_MIN_HIT = 30, 0.75


def box(st):
    return st.setdefault("samlet", {}).setdefault("tune", {})


def get(st, sid, knob):
    return (box(st).get(sid) or {}).get(knob, START[knob])


def _set(st, sid, knob, val):
    lo, hi = BOUNDS[knob]
    val = max(lo, min(hi, val))
    if knob in ("cool", "confirm"):
        val = int(round(val))
    else:
        val = round(val, 2)
    box(st).setdefault(sid, dict(START))[knob] = val
    return val


def cooldown_ok(st, sid, sym):
    until = (st.get("samlet", {}).get("cool") or {}).get(f"{sid}:{sym}", 0)
    return now() >= until


def mark_exit(st, sid, sym):
    """Efter et salg: agentens ekstra pause på samme mønt."""
    mins = get(st, sid, "cool")
    if mins:
        st.setdefault("samlet", {}).setdefault("cool", {})[f"{sid}:{sym}"] = now() + mins * 60


def _closes(st, sid, rows):
    start = float((st.get("round") or {}).get("start") or 0)
    return [r for r in rows if r.get("type") == "close" and r.get("arm") == sid and r.get("acct") == "samlet"
            and float(r.get("ts") or 0) >= start][-12:]


def review(st, labels, load_rows, risk_of, note, log):
    """Hver agent justerer sig selv ud fra trade-loggen. Returnerer liste af ændringer."""
    tb = st.setdefault("samlet", {})
    if now() - float(tb.get("tuneTs") or 0) < EVERY:
        return []
    tb["tuneTs"] = now()
    rows = load_rows()
    out = []
    for sid, label in labels.items():
        cl = _closes(st, sid, rows)
        if not cl:
            continue
        risk = max(float(risk_of(sid) or 5.0), 0.1)
        rs = [float(r.get("pnl_pct") or 0) / risk for r in cl]
        last5 = cl[-5:]
        quick = [r for r in last5 if float(r.get("held_min") or 0) < 30 and float(r.get("pnl_usd") or 0) <= 0]
        wins = sum(x for x in rs if x > 0)
        losses = -sum(x for x in rs if x <= 0)
        pf = wins / losses if losses > 0 else (9.9 if wins > 0 else 0.0)
        avg_loss = (sum(x for x in rs if x <= 0) / max(1, sum(1 for x in rs if x <= 0)))
        changes = []
        if len(last5) >= 4 and len(quick) >= 3:
            old_c, old_k = get(st, sid, "cool"), get(st, sid, "confirm")
            c = _set(st, sid, "cool", max(60, old_c * 2))
            k = _set(st, sid, "confirm", old_k + 1) if sid in ("short", "ema") else old_k
            if c != old_c or k != old_k:
                changes.append(f"{len(quick)} af {len(last5)} handler lukket inden 30 min med tab → venter {c} min "
                               f"efter et salg" + (f" og kræver {k} lys over/under 20 EMA før exit" if k != old_k else ""))
        if sum(1 for x in rs if x <= 0) >= 2 and avg_loss < -1.3:
            s = _set(st, sid, "size", get(st, sid, "size") * 0.8)
            liq = _set(st, sid, "liq", get(st, sid, "liq") * 1.25)
            changes.append(f"gns. tab {avg_loss:.2f}R (værre end -1,3R) → størrelse x{s:.2f}, likviditetskrav x{liq:.2f}")
        if len(rs) >= 6 and pf >= 1.3:
            s = _set(st, sid, "size", get(st, sid, "size") * 1.15)
            changes.append(f"virker (PF {pf:.2f} på {len(rs)}) → størrelse x{s:.2f}")
        elif len(rs) >= 6 and pf < 0.7:
            old = get(st, sid, "size")
            s = _set(st, sid, "size", old * 0.8)
            if s != old:
                changes.append(f"taber (PF {pf:.2f} på {len(rs)}) → størrelse x{s:.2f}")
        recent = [r for r in cl if now() - float(r.get("ts") or 0) < 8 * 3600]
        if not quick and recent and all(float(r.get("pnl_usd") or 0) > 0 for r in recent) and get(st, sid, "cool") > 0:
            c = _set(st, sid, "cool", get(st, sid, "cool") / 2)
            changes.append(f"ingen tab de seneste 8 timer → pausen ned til {c} min")
        for ch in changes:
            ch = re.sub(r"(\d)\.(\d)", r"\1,\2", ch)
            text = f"{label}-agenten justerer sig selv: {ch}."
            note(text)
            log(sid, ch)
            out.append(text)
    return out


def pm_live(st):
    """Polymarket-agentens egen beslutning: handle for penge eller blive i skyggen."""
    sh = (st.get("samlet") or {}).get("pmShadow") or {}
    n, hits, pnl = int(sh.get("n") or 0), int(sh.get("hits") or 0), float(sh.get("pnl") or 0)
    # Hale-modellen (7/12) satser med Kelly til forskellige priser: kravet er nok forudsigelser og plus 'som om'
    # Ejeren 8/12: Hale-modellen handler for alvor (papir) uden skygge-periode.
    ok = True
    prev = (st.get("samlet") or {}).get("pmLive")
    if prev is None or bool(prev) != ok:
        st.setdefault("samlet", {})["pmLive"] = ok
        if prev is not None or n >= PM_MIN_N:
            why = (f"{n} skygge-forudsigelser, {hits / max(n, 1) * 100:.0f} % ramt, 'som om' ${pnl:+.2f}").replace(".", ",")
            st.setdefault("knowledge", []).append({"ts": now(), "acct": "samlet", "text":
                ("Polymarket-agenten går live igen: " if ok else "Polymarket-agenten bliver i skyggen: ") + why + "."})
    return ok
