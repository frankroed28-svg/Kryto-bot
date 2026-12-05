"""CHANCER: holdet satser mere for at skabe profit (papirpenge).

1) Kapitalflytning (én gang, ejerens ønske 5/12 kl. 11:19):
   40 % af KONTANTERNE (ikke åbne positioner) fra de fire konti, der taber mest,
   flyttes til holdets stjerne, så den kan handle med flere penge.
   Flytningen er ikke gevinst eller tab. Den gemmes som "capital_adj" på hver konto,
   så procent-resultatet og stillingen stadig viser, hvad hver bot selv har tjent.
   Holdets samlede saldo er den samme før og efter.
2) Større chancer for alle: 1,5x risiko og positionsstørrelse (højst 15 % pr. handel),
   og stop 20 % længere væk, så handler får lidt mere plads, før de bliver solgt.
Rug-tjekket røres ikke.
"""
from .engine import equity
from .state import now

TRANSFER_ID = "2026-12-05-stjerne"
TRANSFER2_ID = "2026-12-05-stop-bloedning"
STAR_FIXED = "sweetspot"            # ejeren: Mellem-pool handler stort, uanset hvem der leder
PAUSED = ("majors",)                # 1 gevinst i 92: køber ikke mere
PM_OFF = True                       # Polymarket -38 %: ingen nye væddemål
FROM2 = ("majors", "polymarket")
FRACTION2 = 0.80
FROM = ("majors", "polymarket", "vild", "forsigtig")
FRACTION = 0.40
RISK_X = 1.5
POS_X = 1.5
POS_CAP = 15.0
SL_X = 1.2
STAR_ALLIN_POS = 40.0


def perf(acct):
    """Saldo minus flyttet kapital: det, botten selv har tjent eller tabt."""
    return equity(acct) - float(acct.get("capital_adj") or 0)


def transfer_once(st, cfg, star_id, label_of):
    done = st.setdefault("transfers", {})
    if TRANSFER_ID in done or not star_id:
        return None
    rnd = st.get("round") or {}
    if rnd.get("status") != "running" or now() >= float(rnd.get("end") or 0):
        return None
    accts = st["accounts"]
    if star_id not in accts:
        return None
    moved, parts = 0.0, []
    for name in FROM:
        if name == star_id or name not in accts:
            continue
        a = accts[name]
        amt = round(max(0.0, float(a["cash"])) * FRACTION, 2)
        if amt < 1:
            continue
        a["cash"] -= amt
        a["capital_adj"] = round(float(a.get("capital_adj") or 0) - amt, 2)
        moved += amt
        parts.append(f"{label_of(name)} $" + f"{amt:,.0f}".replace(",", "."))
    if moved <= 0:
        done[TRANSFER_ID] = {"ts": now(), "to": star_id, "usd": 0}
        return None
    s = accts[star_id]
    s["cash"] += moved
    s["capital_adj"] = round(float(s.get("capital_adj") or 0) + moved, 2)
    # Toppen flyttes med, så drawdown-tal ikke snyder.
    s["peak_equity"] = max(float(s.get("peak_equity") or 0) + moved, equity(s))
    for name in FROM:
        if name in accts and name != star_id:
            accts[name]["peak_equity"] = max(equity(accts[name]), float(accts[name].get("peak_equity") or 0) * (1 - FRACTION))
    done[TRANSFER_ID] = {"ts": now(), "to": star_id, "usd": round(moved, 2), "from": parts}
    text = (f"KAPITAL: Holdet satser på {label_of(star_id)}. "
            f"{', '.join(parts)} flyttes over, i alt $" + f"{moved:,.0f}".replace(",", ".") + ". "
            + "Det tæller ikke som gevinst eller tab for nogen.")
    st.setdefault("knowledge", []).append({"ts": now(), "acct": "hold", "text": text})
    return text


def transfer_bleeders(st, cfg, label_of):
    """Én gang: de to bots, der er sat på pause, sender 80 % af kontanterne til Mellem-pool."""
    done = st.setdefault("transfers", {})
    if TRANSFER2_ID in done:
        return None
    rnd = st.get("round") or {}
    if rnd.get("status") != "running" or now() >= float(rnd.get("end") or 0):
        return None
    accts = st["accounts"]
    if STAR_FIXED not in accts:
        return None
    moved, parts = 0.0, []
    for name in FROM2:
        if name not in accts:
            continue
        a = accts[name]
        amt = round(max(0.0, float(a["cash"])) * FRACTION2, 2)
        if amt < 1:
            continue
        a["cash"] -= amt
        a["capital_adj"] = round(float(a.get("capital_adj") or 0) - amt, 2)
        a["peak_equity"] = max(equity(a), float(a.get("peak_equity") or 0) * (1 - FRACTION2))
        moved += amt
        parts.append(f"{label_of(name)} $" + f"{amt:,.0f}".replace(",", "."))
    s = accts[STAR_FIXED]
    s["cash"] += moved
    s["capital_adj"] = round(float(s.get("capital_adj") or 0) + moved, 2)
    s["peak_equity"] = float(s.get("peak_equity") or 0) + moved
    done[TRANSFER2_ID] = {"ts": now(), "to": STAR_FIXED, "usd": round(moved, 2), "from": parts}
    text = (f"KAPITAL: Store mønter og Polymarket stopper med at købe, fordi de taber. "
            f"{', '.join(parts)} går til {label_of(STAR_FIXED)}, i alt $" + f"{moved:,.0f}".replace(",", ".") + ".")
    st.setdefault("knowledge", []).append({"ts": now(), "acct": "hold", "text": text})
    return text


# FRIT SLAG: ejeren 5/12 kl. 15:53: "De næste 30 min er der ikke nogen regler."
# Til kl. 16:23: alle bots køber (også Store mønter og Polymarket), ingen rug-tjek,
# ingen markedsfiltre, ingen pauser, ingen holdregler, slippage op til 5 %.
# Signal, størrelse, stop og exits virker stadig, ellers kan botterne ikke vælge eller sælge.
FREE_UNTIL = 1796484180.0  # 2026-12-05 16:23 Europe/Copenhagen


def free_now():
    return now() < FREE_UNTIL


def free_note(st):
    if not free_now() or st.get("_free_said"):
        return
    st["_free_said"] = True
    st.setdefault("knowledge", []).append({"ts": now(), "acct": "hold", "text":
        "FRIT SLAG til kl. 16:23: ingen regler. Alle bots køber, rug-tjek og filtre er slået fra. Kun stop og exits gælder."})


def cost_rules(cfg, star_id):
    """Gevinster skal kunne betale for handlen. Gebyr + slippage koster ca. 2-4 % pr. handel,
    så ingen bot tager gevinst under 8 %, og trailing-stoppet får plads til at lade vinderne løbe.
    Dyre, tynde pools springes over: højst 1,5 % slippage (stjernen 2 %)."""
    for name, arm in cfg.arms.items():
        if name in PAUSED:
            continue
        arm.tp1_pct = max(float(arm.tp1_pct), 8.0)
        arm.trail_act_pct = max(float(arm.trail_act_pct), 8.0)
        arm.trail_pct = max(float(arm.trail_pct), 3.0)
        arm.slip_cap = 5.0 if free_now() else min(float(arm.slip_cap), 2.0 if name == star_id else 1.5)
        arm.max_pos_liq_pct = min(float(arm.max_pos_liq_pct), 1.5 if name == star_id else 1.0)


def boost(cfg, star_id):
    """ALL IN (ejerens ønske 5/12 kl. 11:46): alle bots tager større chancer denne tick.

    - Alle: 1,5x risiko og størrelse (højst 15 %), stop 20 % længere væk,
      handler i ethvert marked (intet regime-krav) og kortere pause på samme mønt.
    - Løsere rug-krav på de bløde punkter: top-10 andel +10 point, flere insidere,
      større udvikler-andel, lavere holder-krav og højere RugCheck-score.
      De hårde punkter bliver: mint/freeze-rettigheder, låst likviditet, skat/honeypot
      og likviditetsgulvet på $8k. Dem kan man ikke overleve at slække på.
    - Stjernen: bredere marked (pools $15k-300k, mønter op til 48 t), så den finder
      flere handler, op til 40 % af saldoen pr. handel og 100 % i spil.
    """
    for name, arm in cfg.arms.items():
        arm.regime_min = 0
        arm.cooldown_min = min(float(arm.cooldown_min), 20)
        if hasattr(arm, "top10_max"):
            arm.top10_max = float(arm.top10_max) + 10
            arm.insiders_max = int(arm.insiders_max) + 2
            arm.creator_pct_max = float(arm.creator_pct_max) + 5
            arm.sol_score_max = float(arm.sol_score_max) + 15
            arm.holders_min = int(float(arm.holders_min) * 0.5)
        if name == star_id:
            arm.min_liq = max(15000.0, min(float(arm.min_liq), 15000.0))
            arm.max_liq = max(float(arm.max_liq), 300000.0)
            arm.max_age_h = max(float(arm.max_age_h), 48.0)
            arm.max_pos_pct = max(float(arm.max_pos_pct), STAR_ALLIN_POS)
            arm.max_total_pct = max(float(arm.max_total_pct), 100.0)
            arm.max_open = max(int(arm.max_open), 6)
            continue
        arm.risk_pct = float(arm.risk_pct) * RISK_X
        arm.max_pos_pct = min(POS_CAP, float(arm.max_pos_pct) * POS_X)
    cfg.team_sl_mult = float(getattr(cfg, "team_sl_mult", 1.0)) * SL_X
