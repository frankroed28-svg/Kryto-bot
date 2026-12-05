"""Bot nr. 9: FØLG LEDEREN (papirpenge).

Egen konto ("leder"). Hver tick finder den den krypto-bot, der står bedst i runden,
og handler med netop den bots regler. Positioner bærer leder-bottens arm-navn, så
exits følger samme stop, gevinst og holdetid som lederen.

Skift sker kun, når en udfordrer står mindst SWITCH_USD foran den nuværende leder,
så botten ikke hopper frem og tilbage på støj. Ved en ny runde starter den med
forrige rundes vinder.
"""
from types import SimpleNamespace

from .chance import perf as equity  # flyttet kapital tæller ikke som præstation
from .state import now
from . import logger

NAME = "leder"
LABEL = "Følg lederen"
DESC = "Handler med reglerne fra den bot, der tjener mest i runden"
MIN_CLOSED = 3          # en bot skal have lukket så mange handler for at kunne blive leder
SWITCH_USD = 5.0        # udfordreren skal stå så meget foran for at overtage
SKIP = ("live", NAME, "polymarket")


def candidates(st, cfg):
    return [n for n in cfg.arms if n in st.get("accounts", {}) and n not in SKIP]


def _fallback(st, cfg):
    for row in (st.get("prevRound") or {}).get("leaderboard") or []:
        if row.get("id") in cfg.arms and row.get("id") not in SKIP:
            return row["id"]
    return cfg.learner_default_arm if cfg.learner_default_arm in cfg.arms else next(iter(cfg.arms))


def pick(st, cfg):
    """Returnér navnet på den bot, der følges denne tick (og log et skifte)."""
    box = st.setdefault("leader", {})
    cur = box.get("arm")
    accts = st["accounts"]
    ready = [n for n in candidates(st, cfg) if accts[n].get("trades_closed", 0) >= MIN_CLOSED]
    best = max(ready, key=lambda n: equity(accts[n])) if ready else None
    if cur not in cfg.arms:
        cur = best or _fallback(st, cfg)
        box.update({"arm": cur, "since": now()})
        text = f"{LABEL}: starter med at følge {cfg.arms[cur].label}"
        st.setdefault("knowledge", []).append({"ts": now(), "acct": NAME, "text": text})
        logger.event("LEDER", text)
    if not best:
        return cur
    if best != cur:
        lead_eq = equity(accts[best])
        cur_eq = equity(accts[cur]) if cur in accts else -1e18
        if lead_eq - cur_eq >= SWITCH_USD:
            old = cfg.arms[cur].label
            new = cfg.arms[best].label
            box.update({"arm": best, "since": now(), "prev": cur})
            box.setdefault("switches", []).append({"ts": now(), "from": cur, "to": best})
            del box["switches"][:-20]
            text = f"{LABEL}: skifter fra {old} til {new} (${lead_eq:,.0f} mod ${cur_eq:,.0f})".replace(",", ".")
            st.setdefault("knowledge", []).append({"ts": now(), "acct": NAME, "text": text})
            logger.event("LEDER", text)
            cur = best
    return cur


def arm(cfg, name):
    """En kopi af lederens regler. Navnet beholdes, så exits bruger lederens arm."""
    src = vars(cfg.arms[name]).copy()
    src["label"] = f"{LABEL} → {cfg.arms[name].label}"
    return SimpleNamespace(**src)
