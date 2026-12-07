"""SKEPTIKEREN og OBDUKTIONEN (papirpenge).

Skeptikeren antager, at hvert købsforslag er forkert, indtil data har overlevet hans tjek. Han svarer med ét af tre:
  GODKENDT  - forslaget går videre til Chefen og Strategen
  UDFORDRET - vent: købet sker kun, hvis signalet stadig holder om 1-10 minutter, og kursen ikke er faldet
  AFVIST    - forslaget stopper her
Han tjekker: er stigningen allerede sket (jagter vi?), gamle data, tynd eller ustabil likviditet, tegn på
manipulation (unormal volumen, flere sælgere end købere), modstridende data og de regler, Obduktionen har lært.

Obduktionen: hver tabt handel får en rapport (indgangsdata, hvad gik galt, hvilken antagelse var forkert) og en
regel, der skal stoppe en lignende handel. En regel bliver først aktiv, når to tab peger samme vej, og den udløber
efter 48 timer. Rapporterne gemmes kun - de slettes eller omskrives aldrig (højst de 300 nyeste i state,
alle i data/obduktion.jsonl).
"""
import json
import time

from .config import DATA_DIR
from .state import now

CHALLENGE_MIN_S = 50
CHALLENGE_MAX_S = 10 * 60      # Store altcoins ser hver mønt ca. hvert 8. minut
RULE_TTL = 48 * 3600
RULE_HITS = 2
NAMES = {"m5": "5-min stigning", "h1": "1-times stigning", "vr": "volumen x normalen", "liq_low": "pulje under"}


def box(st):
    return st.setdefault("skeptiker", {"pending": {}, "rules": [], "post": [], "count": {}, "last": []})


def _count(st, verdict):
    b = box(st)
    day = time.strftime("%Y-%m-%d", time.gmtime(now() + 3600))
    c = b["count"]
    if c.get("day") != day:
        c.clear()
        c["day"] = day
    c[verdict] = c.get(verdict, 0) + 1


def _note(st, p, verdict, why):
    _count(st, verdict)
    b = box(st)
    b["last"].append({"ts": round(now()), "agent": p.get("agent"), "sym": p.get("symbol"), "side": p.get("side"),
                      "verdict": verdict, "why": why[:200]})
    del b["last"][:-40]


# ---------------------------------------------------------------- regler fra Obduktionen
def active_rules(st, agent=None):
    t = now()
    return [r for r in box(st)["rules"] if r["hits"] >= RULE_HITS and t - r["ts"] < RULE_TTL
            and (agent is None or r["agent"] == agent)]


def _rule_hit(st, p, f):
    for r in active_rules(st, p.get("agent")):
        v = f.get(r["field"])
        if v is None:
            continue
        if (r["op"] == ">=" and v >= r["value"]) or (r["op"] == "<" and v < r["value"]):
            return r
    return None


# ---------------------------------------------------------------- Skeptikerens dom
def review(st, p):
    """-> ("godkendt"|"udfordret"|"afvist", grund)."""
    if p.get("polymarket") or p.get("kind") == "strategi":
        return "godkendt", "ikke en kursbaseret handel"
    f = p.get("feat") or {}
    side = p.get("side") or "long"
    sign = -1 if side == "short" else 1
    m5, h1, h24 = f.get("m5"), f.get("h1"), f.get("h24")
    vr, liq, px = f.get("vr"), f.get("liq"), f.get("px")
    rej, chal = [], []
    # 1. allerede sket / vi jagter
    if m5 is not None and sign * m5 > (6 if p.get("pool") else 2.5):
        rej.append(f"5 min {m5:+.1f} %: stigningen er allerede sket")
    elif m5 is not None and sign * m5 > (3 if p.get("pool") else 1.2):
        chal.append(f"5 min {m5:+.1f} %: hopper vi på toppen?")
    if h1 is not None and sign * h1 > (30 if p.get("pool") else 8):
        rej.append(f"1 t {h1:+.1f} %: for sent, prisen har det med")
    # 2. gamle data
    if f.get("age_s") is not None and f["age_s"] > 180:
        rej.append(f"data er {f['age_s'] / 60:.0f} min gamle")
    # 3. likviditet
    if liq is not None and p.get("pool"):
        if liq < 50000:
            chal.append(f"tynd pulje ${liq / 1000:.0f}k")
        if f.get("liq_drop") is not None and f["liq_drop"] > 8:
            rej.append(f"puljen er faldet {f['liq_drop']:.0f} % for nylig")
    # 4. manipulation / modstrid
    if vr is not None and vr >= 8:
        chal.append(f"volumen {vr:.0f}x normalen: kan være pumpet")
    b_, s_ = f.get("buys"), f.get("sells")
    if b_ is not None and s_ and side == "long" and b_ < 0.8 * s_:
        rej.append(f"flere sælgere end købere ({s_} mod {b_})")
    if h24 is not None and side == "long" and h24 < -15:
        chal.append(f"24 t {h24:+.0f} %: modstrid mellem kort og lang trend")
    # 5. lærte regler
    r = _rule_hit(st, p, f)
    if r:
        rej.append(f"Obduktionens regel: {r['text']}")
    key = f"{p.get('agent')}|{p.get('symbol')}|{side}"
    pend = box(st)["pending"]
    if rej:
        pend.pop(key, None)
        why = "; ".join(rej)
        _note(st, p, "afvist", why)
        return "afvist", why
    if chal:
        t = now()
        old = pend.get(key)
        if old and CHALLENGE_MIN_S <= t - old["ts"] <= CHALLENGE_MAX_S:
            held = px is None or old.get("px") is None or sign * (px / old["px"] - 1) * 100 >= -0.5
            pend.pop(key, None)
            if held:
                why = f"bekræftet efter {int(t - old['ts'])} s: signalet holder ({'; '.join(chal)})"
                _note(st, p, "godkendt", why)
                return "godkendt", why
            why = "holdt ikke: kursen faldt, mens vi ventede"
            _note(st, p, "afvist", why)
            return "afvist", why
        if not old or t - old["ts"] > CHALLENGE_MAX_S:
            pend[key] = {"ts": round(t), "px": px, "why": "; ".join(chal)}
            for k in [k for k, v in pend.items() if t - v["ts"] > CHALLENGE_MAX_S]:
                del pend[k]
            why = "; ".join(chal) + " - venter på bekræftelse"
            _note(st, p, "udfordret", why)
            return "udfordret", why
        return "udfordret", "venter stadig på bekræftelse"
    _note(st, p, "godkendt", "data holder")
    return "godkendt", "data holder"


# ---------------------------------------------------------------- Obduktionen
def _learn(st, agent, field, op, value, text):
    b = box(st)
    for r in b["rules"]:
        if r["agent"] == agent and r["field"] == field and r["op"] == op:
            r["value"] = round((r["value"] * r["hits"] + value) / (r["hits"] + 1), 2)
            r["hits"] += 1
            r["ts"] = round(now())
            r["text"] = text.format(v=r["value"])
            return r
    r = {"agent": agent, "field": field, "op": op, "value": round(value, 2), "hits": 1, "ts": round(now()),
         "text": text.format(v=value)}
    b["rules"].append(r)
    b["rules"] = [x for x in b["rules"] if now() - x["ts"] < RULE_TTL][-60:]
    return r


def postmortem(st, pos, pct, r, why, label):
    """Kaldes ved hver lukket handel med tab. Returnerer rapporten."""
    f = pos.get("feat") or {}
    agent = pos.get("arm")
    held = (now() - float(pos.get("opened") or now())) / 60
    peak = (float(pos.get("max_price") or pos["entry_price"]) / pos["entry_price"] - 1) * 100
    side = pos.get("side") or "long"
    meme = pos.get("chain") not in ("cex", "polymarket")
    failed, rule = "", None
    w = str(why).lower()
    if side == "long" and peak < 1 and held < 45 and (f.get("m5") or 0) >= (1.5 if meme else 0.5):
        failed = f"at stigningen ville fortsætte (5 min {f['m5']:+.1f} % ved køb), men toppen var kun +{peak:.1f} %"
        rule = _learn(st, agent, "m5", ">=", max(0.3, f["m5"] * 0.8),
                      "køb ikke, når 5-min stigningen er {v:.1f} % eller mere")
    elif side == "long" and (f.get("h1") or 0) >= (10 if meme else 3) and peak < 2:
        failed = f"at 1-times stigningen ({f['h1']:+.1f} %) ikke allerede var prisen ind"
        rule = _learn(st, agent, "h1", ">=", f["h1"] * 0.85, "køb ikke efter en 1-times stigning på {v:.0f} % eller mere")
    elif (f.get("vr") or 0) >= 3 and peak < 2:
        failed = f"at volumen ({f['vr']:.1f}x) var ægte interesse og ikke en kortvarig pumpe"
        rule = _learn(st, agent, "vr", ">=", f["vr"] * 0.85, "køb ikke, når volumen er {v:.1f}x normalen eller mere")
    elif meme and (f.get("liq") or 1e12) < 80000:
        failed = f"at en pulje på ${f['liq'] / 1000:.0f}k var stor nok til et rent salg"
        rule = _learn(st, agent, "liq", "<", f["liq"] * 1.25, "køb ikke i puljer under ${v:,.0f}")
    elif peak >= 1.0 * max(1.0, float(pos.get("sl_used") or 1)):
        failed = f"at exit-reglerne ville holde gevinsten: toppen var +{peak:.1f} %, men handlen endte {pct:+.1f} %"
    elif "tid" in w or "timer" in w or "stale" in w:
        failed = "at mønten ville bevæge sig - den gik ingen vegne"
    else:
        failed = "at signalet holdt - markedet vendte (ingen enkelt fejl i dataene)"
    rep = {"ts": round(now()), "sym": pos.get("symbol"), "agent": agent, "label": label, "side": side,
           "r": round(r, 2), "pct": round(pct, 2), "held_min": round(held), "peak": round(peak, 2), "exit": str(why)[:120],
           "entry": {k: f.get(k) for k in ("px", "m5", "h1", "h24", "vr", "liq") if f.get(k) is not None},
           "failed": failed,
           "block": (rule["text"] + (" (aktiv)" if rule["hits"] >= RULE_HITS else f" (aktiv efter {RULE_HITS} tab - nu {rule['hits']})"))
           if rule else "ingen regel - intet mønster i dataene"}
    b = box(st)
    b["post"].append(rep)
    del b["post"][:-300]
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        with open(DATA_DIR / "obduktion.jsonl", "a") as fh:
            fh.write(json.dumps(rep, ensure_ascii=False) + "\n")
    except OSError:
        pass
    return rep


def view(st):
    b = box(st)
    c = b.get("count") or {}
    return {"today": {k: c.get(k, 0) for k in ("godkendt", "udfordret", "afvist")},
            "last": list(reversed(b["last"][-12:])),
            "waiting": [{"key": k, **v} for k, v in b["pending"].items()],
            "post": list(reversed(b["post"][-8:])),
            "rules": [{**r, "active": r["hits"] >= RULE_HITS} for r in b["rules"] if now() - r["ts"] < RULE_TTL][-12:]}
