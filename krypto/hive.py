"""THE HIVE: følg de 20 dygtigste wallets på Hyperliquid, når de er enige (papirpenge).

Bygget efter et opslag, ejeren delte (7/12). Tallene i opslaget kan ikke efterprøves, så Hive starter i skyggen.

SWARM      hvert minut hentes de 20 wallets med størst 30-dages gevinst (Hyperliquids offentlige rangliste),
           og deres åbne positioner sammenlignes med sidste minut: hvem åbnede, hvem lukkede.
CONSENSUS  K = antal hvaler, der åbnede samme mønt og samme side inden for 2 minutter
           (botten tjekker hvert minut, ikke hvert sekund, så vinduet er 2 min i stedet for 60 s).
STRIKE     kun ind, når K >= 3. Samme retning, også short.
VÆGT       w_i = PnL_30d,i / sum(PnL_30d); signalstyrke S = sum(w_i) for de enige.
SIZE       N = base x (K - 2) x S, normeret så et typisk signal giver vores normale risiko (1 %) og højst 1,5x.
EXIT       når halvdelen af de enige hvaler har lukket. Desuden vores egne regler: stop -1R (3 % BTC/ETH, 5 % andre),
           halvt salg ved +1R, trailing fra +0,6R, højst 24 t.
Kurser: Hyperliquids mids. Gebyr 0,045 % + slippage 0,05 % hver vej.
"""
import time
from concurrent.futures import ThreadPoolExecutor

from . import logger
from . import majors as MJ
from .state import now

SID = "hive"
LABEL = "The Hive"
LB = "https://stats-data.hyperliquid.xyz/Mainnet/leaderboard"
N_WHALES = 20
LB_EVERY = 6 * 3600
MIN_POS_USD = 10000          # mindre positioner end det tæller ikke som en "åbning"
WINDOW_S = 120
K_MIN = 3
MAX_OPEN = 3
TIME_H = 24
LIVE_N, LIVE_PF = 20, 1.2


def box(st):
    return st.setdefault("hive", {"whales": [], "lb_ts": 0, "snap": {}, "events": [], "signals": [],
                                  "shadow": {"open": [], "n": 0, "wins": 0, "sumR": 0.0, "gw": 0.0, "gl": 0.0, "last": []},
                                  "live": False, "errors": []})


def _post(body, timeout=8):
    r = MJ._s.post(MJ.HL, json=body, timeout=timeout)
    r.raise_for_status()
    return r.json()


def refresh_whales(st):
    b = box(st)
    if b["whales"] and now() - b["lb_ts"] < LB_EVERY:
        return
    r = MJ._s.get(LB, timeout=20)
    r.raise_for_status()
    rows = r.json().get("leaderboardRows") or []
    out = []
    for x in rows:
        perf = dict(x.get("windowPerformances") or [])
        try:
            pnl30 = float((perf.get("month") or {}).get("pnl") or 0)
            av = float(x.get("accountValue") or 0)
        except (TypeError, ValueError):
            continue
        if pnl30 > 0 and av > 100000:
            out.append({"addr": x["ethAddress"], "pnl30": pnl30, "name": x.get("displayName") or x["ethAddress"][:8]})
    out.sort(key=lambda w: -w["pnl30"])
    top = out[:N_WHALES]
    tot = sum(w["pnl30"] for w in top) or 1
    for w in top:
        w["w"] = round(w["pnl30"] / tot, 4)
    b["whales"] = top
    b["lb_ts"] = round(now())
    logger.event("HIVE", f"rangliste: top {len(top)} wallets, 30d PnL ${tot / 1e6:,.1f} mio.")


def positions(addr):
    d = _post({"type": "clearinghouseState", "user": addr})
    out = {}
    for ap in d.get("assetPositions") or []:
        p = ap.get("position") or {}
        szi = float(p.get("szi") or 0)
        val = abs(float(p.get("positionValue") or 0))
        if szi and val >= MIN_POS_USD:
            out[p["coin"]] = (1 if szi > 0 else -1, round(val))
    return out


def swarm(st):
    """Hent alle hvalers positioner og find åbninger/lukninger siden sidste minut."""
    b = box(st)
    whales = b["whales"]
    t = round(now())
    with ThreadPoolExecutor(max_workers=8) as ex:
        res = dict(zip([w["addr"] for w in whales], ex.map(lambda w: _safe(positions, w["addr"]), whales)))
    snap = b["snap"]
    for addr, cur in res.items():
        if cur is None:
            continue
        old = snap.get(addr)
        if old is not None:
            for coin, (sd, val) in cur.items():
                if coin not in old or old[coin][0] != sd:
                    b["events"].append({"ts": t, "addr": addr, "coin": coin, "side": "long" if sd > 0 else "short",
                                        "kind": "open", "usd": val})
            for coin, (sd, _v) in old.items():
                if coin not in cur or cur[coin][0] != sd:
                    b["events"].append({"ts": t, "addr": addr, "coin": coin, "side": "long" if sd > 0 else "short",
                                        "kind": "close"})
        snap[addr] = {c: list(v) for c, v in cur.items()}
    keep = {w["addr"] for w in whales}
    for a in [a for a in snap if a not in keep]:
        del snap[a]
    b["events"] = [e for e in b["events"] if t - e["ts"] < 3 * 3600][-600:]


def _safe(fn, *a):
    try:
        return fn(*a)
    except Exception:  # noqa
        return None


def consensus(st):
    """-> [{coin, side, K, S, addrs}] for nye signaler (K >= 3 inden for vinduet)."""
    b = box(st)
    t = now()
    w = {x["addr"]: x["w"] for x in b["whales"]}
    groups = {}
    used = b.setdefault("used", {})
    for e in b["events"]:
        if e["kind"] == "open" and t - e["ts"] <= WINDOW_S and e["ts"] > used.get(f"{e['coin']}|{e['side']}", 0):
            groups.setdefault((e["coin"], e["side"]), set()).add(e["addr"])
    out = []
    for (coin, side), addrs in groups.items():
        if len(addrs) >= K_MIN:
            out.append({"coin": coin, "side": side, "K": len(addrs), "S": round(sum(w.get(a, 0) for a in addrs), 3),
                        "addrs": sorted(addrs)})
    return out


def still_holding(st, coin, side, addrs):
    snap = box(st)["snap"]
    sd = 1 if side == "long" else -1
    return sum(1 for a in addrs if (snap.get(a) or {}).get(coin, [0])[0] == sd)


def stop_pct(coin):
    return 3.0 if coin in ("BTC", "ETH") else 5.0


def size_mult(K, S):
    """N = base x (K-2) x S, normeret: K=3 og S=0,15 (3 gennemsnitlige hvaler) giver 1x."""
    return max(0.25, min(1.5, (K - 2) * S / 0.15))


def exit_step(pos, px, t=None):
    """Fælles exit for skygge og live. -> ('half'|'close'|None, grund)."""
    short = pos.get("side") == "short"
    e, sl = pos["entry_price"], pos["sl_used"]
    sign = -1 if short else 1
    g = sign * (px / e - 1) * 100
    pos["best"] = max(pos.get("best", 0.0), g)
    stop_g = pos.get("stop_g", -sl)
    if g <= stop_g:
        return "close", ("trailing-stop" if pos.get("trail_on") else "breakeven-stop" if pos.get("tp1_done") else f"stop -{sl:g} % = 1R")
    if not pos.get("tp1_done") and g >= sl:
        pos["tp1_done"] = True
        pos["stop_g"] = max(stop_g, 0.15)
        return "half", f"halvt salg ved +{g:.1f} % (1R)"
    if pos["best"] >= 0.6 * sl:
        trail = max(1.0, min(sl, pos["best"] * 0.35))
        if pos["best"] - trail > pos.get("stop_g", -sl):
            pos["stop_g"] = pos["best"] - trail
            pos["trail_on"] = True
    if (t or now()) - pos["opened"] > TIME_H * 3600:
        return "close", f"{TIME_H} timer gået"
    return None, ""


# ---------------------------------------------------------------- skygge
def _shadow_close(st, v, px, why):
    sh = box(st)["shadow"]
    sign = -1 if v["side"] == "short" else 1
    g = sign * (px / v["entry_price"] - 1) * 100
    pct = (0.5 * v["half_g"] + 0.5 * g if v.get("half_g") is not None else g) - 0.2
    r = pct / v["sl_used"]
    sh["n"] += 1
    sh["wins"] += 1 if r > 0 else 0
    sh["sumR"] = round(sh["sumR"] + r, 2)
    if r > 0:
        sh["gw"] = round(sh["gw"] + r, 3)
    else:
        sh["gl"] = round(sh["gl"] - r, 3)
    sh["last"] = (sh["last"] + [{"coin": v["coin"], "side": v["side"], "K": v["K"], "r": round(r, 2), "why": why,
                                  "ts": round(now())}])[-20:]


def pf(sh):
    return sh["gw"] / sh["gl"] if sh["gl"] > 0 else (99.0 if sh["gw"] > 0 else 0.0)


# ---------------------------------------------------------------- tick
def tick(st, acct, eq, budget, samlet_mod, entries_ok):
    b = box(st)
    opens, closes, used = [], [], 0.0
    try:
        refresh_whales(st)
        swarm(st)
        mids = {k: float(v) for k, v in _post({"type": "allMids"}).items() if not k.startswith("@")}
        b["errors"] = []
    except Exception as exc:  # noqa
        b["errors"] = [str(exc)[:120]]
        logger.event("HIVE", f"Hyperliquid: {str(exc)[:80]}")
        return opens, closes, used
    t = now()
    sh = b["shadow"]
    # skygge-exits
    keep = []
    for v in sh["open"]:
        px = mids.get(v["coin"])
        if not px:
            keep.append(v)
            continue
        kind, why = exit_step(v, px, t)
        if kind == "half":
            v["half_g"] = (-1 if v["side"] == "short" else 1) * (px / v["entry_price"] - 1) * 100
            keep.append(v)
            continue
        if not kind and still_holding(st, v["coin"], v["side"], v["addrs"]) * 2 <= len(v["addrs"]):
            kind, why = "close", "hvalerne lukker"
        if kind == "close":
            _shadow_close(st, v, px, why)
        else:
            keep.append(v)
    sh["open"] = keep
    # live-exits
    for p in [p for p in acct["positions"] if p.get("arm") == SID]:
        px = mids.get(p["token"])
        if not px:
            continue
        p["last_price"] = px
        p["max_price"] = max(p.get("max_price", px), px)
        p["min_price"] = min(p.get("min_price", px), px)
        kind, why = exit_step(p, px, t)
        if kind == "half":
            _half(acct, p, px, why)
            continue
        if not kind and still_holding(st, p["token"], p.get("orig_side") or p.get("side", "long"), p.get("addrs") or []) * 2 <= len(p.get("addrs") or [1]):
            kind, why = "close", "hvalerne lukker"
        if kind == "close":
            pnl, pct = MJ._close(st, acct, p, px, why, samlet_mod)
            closes.append({"sym": p["symbol"], "strat": SID, "pnl": round(pnl, 2), "pct": round(pct, 2), "why": why})
    # gå live / tilbage i skyggen
    was = b.get("live")
    b["live"] = sh["n"] >= LIVE_N and sh["sumR"] > 0 and pf(sh) >= LIVE_PF
    if was is not None and was != b["live"]:
        logger.event("HIVE", f"{'går LIVE' if b['live'] else 'tilbage i skyggen'}: {sh['n']} skyggehandler, {sh['sumR']:+.1f}R")
    # nye signaler
    for sig in consensus(st):
        coin, side = sig["coin"], sig["side"]
        if coin not in mids:
            continue
        b.setdefault("used", {})[f"{coin}|{side}"] = round(t)      # samme åbninger bruges kun én gang
        b["signals"] = (b["signals"] + [{**sig, "ts": round(t), "px": mids[coin]}])[-30:]
        sl = stop_pct(coin)
        if len(sh["open"]) < 6 and not any(v["coin"] == coin for v in sh["open"]):
            sh["open"].append({"coin": coin, "side": side, "K": sig["K"], "S": sig["S"], "addrs": sig["addrs"],
                               "entry_price": mids[coin], "sl_used": sl, "opened": t})
        if not (b["live"] and entries_ok):
            continue
        mine = [p for p in acct["positions"] if p.get("arm") == SID]
        if len(mine) >= MAX_OPEN or any(p["token"] == coin for p in mine):
            continue
        usd = min(eq * 0.01 / (sl / 100) * size_mult(sig["K"], sig["S"]), eq * 0.15, budget - used, acct["cash"] - 5)
        if usd < 10 or len(acct["positions"]) >= getattr(samlet_mod, "MAX_OPEN", 10):
            continue
        reason = (f"[{LABEL}] {sig['K']} af de {len(b['whales'])} bedste Hyperliquid-wallets åbnede {side} {coin} inden for "
                  f"{WINDOW_S // 60} min (styrke S {sig['S']:.2f}). Stop -{sl:g} % = 1R, halvt ved +1R, trailing, "
                  f"ud når halvdelen af hvalerne lukker, højst {TIME_H} t.")
        pos = MJ._open(acct, coin, mids[coin], usd, SID, reason, risk=sl, side=side, st=st, target_pct=2 * sl,
                       feat={"px": mids[coin]})
        if not pos:
            continue
        pos["chain"] = "hl"
        pos["addrs"] = sig["addrs"]
        pos["url"] = f"https://app.hyperliquid.xyz/trade/{coin}"
        used += pos["cost"]
        opens.append({"sym": coin, "strat": SID, "size": pos["cost"], "why": reason, "side": side})
    return opens, closes, used


def _half(acct, pos, px, why):
    q = pos["qty"] * 0.5
    if pos.get("side") == "short":
        buy = px * (1 + MJ.SLIP / 100)
        gross = max(0.0, q * (2 * pos["entry_price"] - buy))
    else:
        gross = q * px * (1 - MJ.SLIP / 100)
    fee = q * px * MJ.FEE / 100
    acct["cash"] += gross - fee
    acct["fees_paid"] += fee
    pos["proceeds"] += gross - fee
    pos["qty"] -= q
    pos["cost_open"] = pos.get("cost_open", pos["cost"]) * 0.5
    logger.event("SAMLET", f"DELSALG {pos['symbol']} [{LABEL}] 50 % ved {px:g} | {why}")


def view(st):
    b = box(st)
    sh = b["shadow"]
    return {"whales": len(b["whales"]), "live": b.get("live", False), "errors": b.get("errors") or [],
            "shadow": {"n": sh["n"], "wins": sh["wins"], "sumR": sh["sumR"], "pf": round(pf(sh), 2) if sh["n"] else None,
                       "open": [{k: v[k] for k in ("coin", "side", "K", "entry_price")} for v in sh["open"]],
                       "last": list(reversed(sh["last"][-6:]))},
            "signals": list(reversed(b["signals"][-6:])),
            "events": len([e for e in b["events"] if now() - e["ts"] < 3600]),
            "rule": f"live efter {LIVE_N} skyggehandler, plus i alt og PF {LIVE_PF:g}+"}
