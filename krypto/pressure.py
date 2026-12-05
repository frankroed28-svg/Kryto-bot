"""PROFIT-PRES: holdet får at vide, når det ikke tjener nok, og skal reagere (papirpenge).

1) Profit-mål. Hvert 30. minut skriver holdet i agent-snak, hvor langt det er fra målet:
   tilbage over startbeløbet inden rundens slut. Hvor mange dollar i timen kræver det,
   og hvad tjente holdet den seneste time?
2) Sult. En bot, der ikke har købt noget i 30 min, bliver "sulten". For hvert 30. minut uden
   handel løsner den sine EGNE indgangskrav ét trin (momentum, volumen, alder,
   likviditetsvindue, antal handler). Er holdet samlet bagud, er den ét trin mere sulten.
   Når den køber igen, falder sulten automatisk, fordi uret starter forfra.
   Rug-tjekket og det hårde likviditetsgulv på $8k røres IKKE.
"""
from .engine import equity
from .state import now

STEP_MIN = 15          # all in: sulten hurtigere
MAX_LEVEL = 4
LOOSEN = 0.15          # 15 % løsere krav pr. trin
NOTE_EVERY = 30 * 60
SKIP = ("live", "polymarket")


def team_status(st, cfg):
    accts = {n: a for n, a in st.get("accounts", {}).items() if n != "live"}
    eq = sum(equity(a) for a in accts.values())
    start = float(cfg.start_balance) * len(accts)
    return eq, start


def level(st, cfg, name, behind):
    acct = st["accounts"].get(name) or {}
    rnd = st.get("round") or {}
    last = max(float(acct.get("last_entry_ts") or 0), float(rnd.get("start") or 0))
    idle = (now() - last) / 60
    if idle < STEP_MIN:
        return 0, idle
    lv = int(idle // STEP_MIN) + (1 if behind else 0)
    return min(MAX_LEVEL, lv), idle


def _loosen(arm, lv):
    f = max(0.4, 1 - LOOSEN * lv)
    if getattr(arm, "m5_min", 0) > 0:
        arm.m5_min = round(arm.m5_min * f, 2)
    if getattr(arm, "vol_x_min", 0) > 1.2:
        arm.vol_x_min = round(max(1.2, arm.vol_x_min * f), 2)
    if hasattr(arm, "vol_m5_min"):
        arm.vol_m5_min = round(arm.vol_m5_min * f)
    if hasattr(arm, "m5_txns_min"):
        arm.m5_txns_min = max(3, int(arm.m5_txns_min * f))
    if hasattr(arm, "h1_txns_min"):
        arm.h1_txns_min = max(5, int(arm.h1_txns_min * f))
    if hasattr(arm, "min_age_min"):
        arm.min_age_min = round(arm.min_age_min * f)
    if hasattr(arm, "min_liq"):
        arm.min_liq = max(8000.0, arm.min_liq * f)      # hårdt gulv bliver
    if hasattr(arm, "max_liq"):
        arm.max_liq = arm.max_liq / f
    if hasattr(arm, "max_age_h"):
        arm.max_age_h = arm.max_age_h / f


def apply(st, cfg, label_of):
    """Kaldes hver tick efter lab og afstemning. Returnerer {bot: sult-niveau}."""
    eq, start = team_status(st, cfg)
    behind = eq < start
    levels = {}
    for name, arm in cfg.arms.items():
        if name not in st.get("accounts", {}):
            continue
        lv, idle = level(st, cfg, name, behind)
        levels[name] = lv
        if lv:
            _loosen(arm, lv)
    box = st.setdefault("pressure", {})
    prev = box.get("levels") or {}
    for name, lv in levels.items():
        if lv >= 2 and lv > int(prev.get(name) or 0):
            st.setdefault("knowledge", []).append({"ts": now(), "acct": name, "text":
                f"{label_of(name)}: har ikke købt i {int(level(st, cfg, name, behind)[1])} min. "
                f"Sult {lv}/{MAX_LEVEL}: løsner mine indgangskrav {int(min(60, LOOSEN * 100 * lv))} %."})
    box["levels"] = levels
    _goal_note(st, cfg, eq, start)
    return levels


def _goal_note(st, cfg, eq, start):
    box = st.setdefault("pressure", {})
    hist = box.setdefault("eqHist", [])
    hist.append([round(now()), round(eq, 2)])
    cut = now() - 3 * 3600
    box["eqHist"] = [h for h in hist if h[0] >= cut][-400:]
    if now() - float(box.get("noteTs") or 0) < NOTE_EVERY:
        return
    box["noteTs"] = now()
    rnd = st.get("round") or {}
    hours_left = max(0.1, (float(rnd.get("end") or now()) - now()) / 3600)
    hour_ago = [h for h in box["eqHist"] if h[0] <= now() - 3600]
    last_hour = eq - hour_ago[-1][1] if hour_ago else None
    gap = start - eq
    usd = lambda x, sign=False: (("+" if sign and x > 0 else "-" if x < 0 else "") + "$" + f"{abs(x):,.0f}".replace(",", "."))
    pc = f"{(eq/start-1)*100:+.1f}%".replace(".", ",")
    if gap > 0:
        need = gap / hours_left
        text = (f"PROFIT-MÅL: Holdet står {usd(eq)} af {usd(start)} ({pc}). "
                f"Vi tjener ikke nok. For at nå over start inden slut skal vi tjene {usd(need)} i timen"
                + (f", og vi tjente {usd(last_hour, True)} den seneste time." if last_hour is not None else ".")
                + " Find handler, lær af vinderne, og drop det, der taber.")
    else:
        text = f"PROFIT-MÅL: Holdet er i plus: {usd(eq)} af {usd(start)} ({pc}). Bliv ved, men pas på gevinsten."
    st.setdefault("knowledge", []).append({"ts": now(), "acct": "hold", "text": text})
    box["goal"] = {"eq": round(eq, 2), "start": round(start, 2),
                   "needPerHour": round(max(0.0, gap) / hours_left, 2),
                   "lastHour": round(last_hour, 2) if last_hour is not None else None}


def view(st):
    box = st.get("pressure") or {}
    return {"levels": box.get("levels") or {}, "goal": box.get("goal")}
