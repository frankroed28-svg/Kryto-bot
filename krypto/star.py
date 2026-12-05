"""STJERNEN: holdets bedste bot handler med mange flere penge (papirpenge).

Den bot, der står bedst i runden (samme valg som Følg lederen bruger), bliver holdets stjerne.
Når den finder en handel, går den stort ind, fordi den har bevist, at dens regler virker:
- op til STAR_POS_PCT % af sin saldo i én handel (normalt 6-10 %)
- 4,5x risiko pr. handel
- op til STAR_TOTAL_PCT % af saldoen i spil på én gang
- må tage en større bid af poolen og tåle lidt mere slippage
Holdets afstemning om mindre positioner gælder ikke for stjernen.
Rug-tjekket, stop og exits er de samme som før.
Mister den førstepladsen, overtager den nye nummer ét.
"""
from .state import now

STAR_POS_PCT = 30.0
STAR_TOTAL_PCT = 90.0
STAR_RISK_X = 6.0
STAR_LIQ_PCT = 2.0
STAR_SLIP_CAP = 3.0


def apply(st, cfg, lead, label_of):
    """Giv stjernen store positioner denne tick. Returnerer stjernens navn (eller None)."""
    if not lead or lead not in cfg.arms:
        return None
    arm = cfg.arms[lead]
    arm.max_pos_pct = max(float(arm.max_pos_pct), STAR_POS_PCT)
    arm.max_total_pct = max(float(arm.max_total_pct), STAR_TOTAL_PCT)
    arm.risk_pct = float(arm.risk_pct) * STAR_RISK_X
    arm.max_pos_liq_pct = max(float(arm.max_pos_liq_pct), STAR_LIQ_PCT)
    arm.slip_cap = max(float(arm.slip_cap), STAR_SLIP_CAP)
    box = st.setdefault("star", {})
    if box.get("id") != lead:
        old = box.get("id")
        box.update({"id": lead, "since": now()})
        text = (f"STJERNE: {label_of(lead)} har holdets kapital og handler nu med op til "
                f"{STAR_POS_PCT:.0f}% af saldoen pr. handel (4,5x risiko)"
                + (f". Overtager efter {label_of(old)}." if old else "."))
        st.setdefault("knowledge", []).append({"ts": now(), "acct": "hold", "text": text})
    return lead
