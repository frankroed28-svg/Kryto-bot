"""OPTIMISTEN: agenten, der presser på for at komme ind i handler (papirpenge).

De andre strategier er kræsne. Optimisten kigger på de memecoins, der *næsten* gav signal, og leder efter
data, der taler for et køb: Chefens varme puljer, volumen over normalen, flere købere end sælgere og stigning
på 1 og 24 timer. Har en mønt nok gode tegn, presser han på i forummet og køber med halv størrelse.

Han kan ikke snyde reglerne: rug-tjek, stabil likviditet, højst 0,5 % af puljen, stop -1R, halvt salg ved 2R og
humørets loft gælder. Han presser kun, når der er plads (under 85 % af humørets loft brugt) og markedet ikke er svagt.
Taber han (8+ handler og -4R), holder han selv pause i 6 timer og siger det i forummet.
"""
import time
from types import SimpleNamespace

from . import forum

SID = "optimist"
LABEL = "Optimisten"
HOST = "mellem"
SL = 6.0
OPT_W = 0.15            # andel af humørets loft, Optimisten må bruge
MAX_OPEN_OPT = 2
MAX_PICKS = 2           # højst 2 nye pres pr. tick
MIN_SCORE = 3
ROOM = 0.85             # presser kun når under 85 % af loftet er brugt
PAUSE_H = 6
STATUS_EVERY = 3600


def now():
    return time.time()


def box(st):
    return st.setdefault("optimist", {"meta": {}, "pushes": 0})


def register(st, cfg):
    arms = cfg.arms or {}
    host = arms.get(HOST)
    if host is None:
        return
    d = dict(vars(host))
    d.update({"name": SID, "label": LABEL, "desc": "Presser på: køber memecoins med mange gode tegn, halv størrelse",
              "sl_pct": SL, "sl_cap": SL, "assumed_stop_loss_pct": SL, "tp1_pct": 2 * SL, "trail_act_pct": SL,
              "time_stop_min": 180, "stale_min": 60, "max_open": MAX_OPEN_OPT, "max_liq": 5_000_000,
              "min_age_min": 45, "max_age_h": 24 * 60})
    arms[SID] = SimpleNamespace(**d)


def evidence(m, hot):
    """-> (point, [grunde]) for en mønt, der ikke gav signal i de faste strategier."""
    h1, h24, m5 = m["ch_h1"], m["ch_h24"], m["ch_m5"]
    b, s = m.get("buys_h1") or 0, m.get("sells_h1") or 0
    vr = m.get("vol_ratio") or 0
    if h1 < -2 or m5 < -1 or m5 > 10 or h24 < -10 or h1 > 40 or (s and b < 0.9 * s) or (m.get("age_min") or 0) < 45:
        return 0, []
    pts, why = 0, []
    if hot:
        pts += 2; why.append("varm hos Chefen")
    if vr >= 1.5:
        pts += 1 + (vr >= 3); why.append(f"volumen {vr:.1f}x normalen")
    if s and b >= 1.3 * s:
        pts += 1; why.append(f"{b / s:.1f}x flere køb end salg")
    if h1 >= 3:
        pts += 1; why.append(f"1t {h1:+.1f}%")
    if h24 >= 20:
        pts += 1; why.append(f"24t {h24:+.0f}%")
    if m5 >= 0.3:
        pts += 1; why.append(f"5m {m5:+.1f}% (stiger nu)")
    return pts, why


def can_push(st, now_box, acct, eq, results):
    """Er der plads, og har Optimisten lov? -> (ok, grund)."""
    b = box(st)
    if now() < b.get("pause_until", 0):
        return False, "holder pause efter tab"
    rs = (results or {}).get(SID) or []
    if len(rs) >= 8 and sum(rs[-8:]) <= -4:
        b["pause_until"] = now() + PAUSE_H * 3600
        forum.post(st, SID, f"Jeg har taget fejl for ofte ({sum(rs[-8:]):+.1f}R på de seneste 8). "
                            f"Jeg holder pause i {PAUSE_H} timer og lader de kræsne strategier styre.", "juster")
        return False, "holder pause efter tab"
    if now_box.get("band") == "svagt":
        return False, "markedet er svagt"
    if float(now_box.get("investedPct") or 0) >= ROOM * float(now_box.get("capPct") or 0):
        return False, "der er ikke plads under loftet"
    if sum(1 for p in acct["positions"] if p.get("arm") == SID) >= MAX_OPEN_OPT:
        return False, f"har allerede {MAX_OPEN_OPT} åbne"
    return True, ""


def pick(st, near, now_box, acct, eq, results, markets):
    """near = [(key, point, grunde)]. -> {key: [(SID, flags)]} for de bedste, når der er plads."""
    b = box(st)
    ok, why = can_push(st, now_box, acct, eq, results)
    good = sorted([x for x in near if x[1] >= MIN_SCORE], key=lambda x: -x[1])
    b["last"] = {"ts": round(now()), "near": len(near), "good": len(good), "ok": ok, "why": why,
                 "top": [{"sym": markets[k]["symbol"], "pts": p, "why": w[:4]} for k, p, w in good[:5]]}
    _status(st, now_box, good, markets, ok, why)
    if not ok:
        return {}
    held = {p["key"] for p in acct["positions"]}
    out = {}
    for k, p, w in good:
        if k in held or len(out) >= MAX_PICKS:
            continue
        out[k] = [(SID, [f"🚀 Optimisten: {p} gode tegn"] + w)]
        b["pushes"] = b.get("pushes", 0) + 1
        forum.post(st, SID, f"Jeg presser på: {markets[k]['symbol']} har {p} gode tegn - {', '.join(w)}. "
                            "Køber med halv størrelse, stop -6 %.", "pres")
    return out


def _status(st, now_box, good, markets, ok, why):
    b = box(st)
    meta = b["meta"]
    if now() - meta.get("status_ts", 0) < STATUS_EVERY:
        return
    meta["status_ts"] = now()
    inv, cap = float(now_box.get("investedPct") or 0), float(now_box.get("capPct") or 0)
    if good:
        tops = ", ".join(f"{markets[k]['symbol']} ({p})" for k, p, _w in good[:3])
        msg = f"Vi er kun investeret {inv:.0f} % af et loft på {cap:.0f} %. Jeg ser muligheder: {tops}."
    else:
        msg = f"Investeret {inv:.0f} % af {cap:.0f} %. Ingen mønter med nok gode tegn lige nu - jeg leder videre."
    if not ok:
        msg += f" Jeg holder igen: {why}."
    forum.post(st, SID, msg, "pres")
    if ok and good:
        forum.post(st, "risk", "OK, Optimist - men kun halv størrelse og de normale stop. Rug-tjekket har sidste ord.", "svar")
