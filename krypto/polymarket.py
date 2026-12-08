"""PAPER-ONLY Polymarket shadow account.

Public reads only (gamma-api for events, CLOB for the book). No keys, no wallet,
no orders. Fills are simulated at the best ask, with the published taker-fee
curve and any price paid above that ask when the book is walked.
"""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

from . import logger
from .config import DATA_DIR
from .engine import equity, new_account
from .state import fmt_ts, now

NAME = "polymarket"
GAMMA = "https://gamma-api.polymarket.com"
CLOB = "https://clob.polymarket.com"
ASSETS = ("btc", "eth", "sol", "xrp")
WINDOWS = (("15m", 900), ("1h", 3600))
LABEL = {"btc": "BTC", "eth": "ETH", "sol": "SOL", "xrp": "XRP"}

_s = requests.Session()
_s.headers["User-Agent"] = "krypto-paper-bot/1.0 (paper trading, read-only)"
_s.headers["Accept"] = "application/json"


def _get(url, timeout):
    r = _s.get(url, timeout=timeout)
    r.raise_for_status()
    return r.json()


def _loads(v, default):
    if isinstance(v, str):
        try:
            return json.loads(v)
        except ValueError:
            return default
    return v if v is not None else default


def _fee_usd(price, notional, schedule, enabled):
    """Taker fee from the market's feeSchedule. Rebate is for makers; we lift the ask."""
    if not enabled or not schedule or notional <= 0 or not (0 < price < 1):
        return 0.0
    rate = float(schedule.get("rate") or 0)
    exp = float(schedule.get("exponent") or 1)
    curve = (price * (1.0 - price)) ** exp
    return notional * rate * curve


def discover(cfg):
    """Current 15m and 1h Up/Down events. Failures are skipped, never raised."""
    timeout = min(8, int(getattr(cfg, "http_timeout", 12)))
    t = now()
    slugs = []
    for asset in ASSETS:
        for kind, step in WINDOWS:
            start = int(t // step) * step
            slugs.append((asset, kind, step, f"{asset}-updown-{kind}-{start}"))
            # the window that just ended, so we can settle fills from the last tick
            slugs.append((asset, kind, step, f"{asset}-updown-{kind}-{start - step}"))
    found, errors = {}, []

    def one(item):
        asset, kind, step, slug = item
        evs = _get(f"{GAMMA}/events?slug={slug}", timeout)
        if not evs:
            return None
        ev = evs[0]
        mk = (ev.get("markets") or [None])[0]
        if not mk:
            return None
        return slug, _market(ev, mk, asset, kind)

    pool = ThreadPoolExecutor(max_workers=4)
    try:
        futs = [pool.submit(one, s) for s in slugs]
        try:
            for fut in as_completed(futs, timeout=timeout + 4):
                try:
                    row = fut.result()
                except Exception as exc:  # noqa
                    errors.append(str(exc)[:80])
                    continue
                if row:
                    found[row[0]] = row[1]
        except TimeoutError:
            errors.append("gamma timeout")
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return found, errors[:3]


def _market(ev, mk, asset, kind):
    outcomes = _loads(mk.get("outcomes"), ["Up", "Down"])
    prices = [float(x) for x in _loads(mk.get("outcomePrices"), [])]
    tokens = [str(x) for x in _loads(mk.get("clobTokenIds"), [])]
    sides = []
    for i, name in enumerate(outcomes):
        sides.append({
            "name": name,
            "token": tokens[i] if i < len(tokens) else "",
            "gamma": prices[i] if i < len(prices) else None,
        })
    return {
        "slug": ev.get("slug"),
        "title": ev.get("title") or mk.get("question") or "",
        "asset": asset, "kind": kind,
        "condition": mk.get("conditionId"),
        "end": mk.get("endDate") or ev.get("endDate"),
        "closed": bool(mk.get("closed") or ev.get("closed")),
        "accepting": bool(mk.get("acceptingOrders")),
        "resolved": str(mk.get("resolutionStatus") or "").lower() == "resolved",
        "fees_on": bool(mk.get("feesEnabled")),
        "fee": mk.get("feeSchedule") or {},
        "url": f"https://polymarket.com/event/{ev.get('slug')}",
        "sides": sides,
    }


def _end_ts(m):
    raw = m.get("end") or ""
    try:
        from datetime import datetime
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def _book(token, timeout):
    book = _get(f"{CLOB}/book?token_id={token}", timeout)
    asks = sorted(((float(a["price"]), float(a["size"])) for a in (book.get("asks") or []) if float(a.get("price") or 0) > 0))
    bids = sorted(((float(b["price"]), float(b["size"])) for b in (book.get("bids") or [])), reverse=True)
    return {
        "bid": bids[0][0] if bids else None,
        "ask": asks[0][0] if asks else None,
        "ask_size": asks[0][1] if asks else 0.0,
        "asks": asks[:6],
        "bids": bids[:6],
        "min_size": float(book.get("min_order_size") or 0),
    }


def _tradable(book, gamma):
    """Ignore penny asks that sit far through the public price. Fill the book at that price."""
    if not book or book.get("error"):
        return None
    asks = book.get("asks") or []
    if gamma is not None:
        asks = [a for a in asks if a[0] >= float(gamma) - 0.03]
    if not asks:
        return None
    q = dict(book)
    q["asks"] = asks
    q["ask"] = asks[0][0]
    q["ask_size"] = asks[0][1]
    q["gamma"] = gamma
    return q


def _walk(asks, usd):
    """Buy `usd` of the book. Returns vwap, shares, spent, slip_pct vs best ask."""
    if not asks or usd <= 0:
        return None
    best = asks[0][0]
    left, spent, shares = usd, 0.0, 0.0
    for price, size in asks:
        if not (0 < price < 1) or size <= 0:
            continue
        room = price * size
        take = min(left, room)
        shares += take / price
        spent += take
        left -= take
        if left <= 0.01:
            break
    if shares <= 0 or spent <= 0:
        return None
    vwap = spent / shares
    slip = (vwap / best - 1.0) * 100.0 if best else 0.0
    return vwap, shares, spent, slip, best


def _winner(m):
    """Index of the side that paid $1, once the market has actually resolved."""
    if not m.get("closed"):
        return None
    gammas = [s.get("gamma") for s in m["sides"]]
    if len(gammas) < 2 or any(g is None for g in gammas):
        return None
    if max(gammas) >= 0.99 and min(gammas) <= 0.02:
        return gammas.index(max(gammas))
    return None


def _pos_side(acct, condition, side):
    key = f"pm:{condition}:{side}"
    for p in acct["positions"]:
        if p.get("key") == key:
            return p
    return None


def _log_trade(acct, kind, reason, **data):
    ts = now()
    rec = {"ts": ts, "time": fmt_ts(ts), "acct": acct.get("name") or NAME, "arm": NAME,
           "type": kind, "reason": reason, **data}
    if acct.get("name") == "samlet":
        # Den samlede bots logbog får også Polymarket-handlerne.
        acct.setdefault("_samlet_log", []).append({
            "ts": round(ts), "kind": "køb" if kind == "open" else "luk", "sym": data.get("symbol"), "strat": NAME,
            "size": data.get("size_usd"), "usd": data.get("pnl_usd"), "pct": data.get("pnl_pct"), "why": str(reason)[:300]})
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with open(DATA_DIR / "shadow_trades.jsonl", "a") as fh:
        fh.write(json.dumps(rec, default=str) + "\n")
    sym = data.get("symbol", "?")
    if kind == "open":
        logger.event("POLYMARKET", f"KØB {sym} ${data.get('size_usd', 0):.2f} @ {data.get('entry_price', 0):.3f} "
                                    f"slip {data.get('slippage_pct', 0):.2f}% | {reason}")
    else:
        logger.event("POLYMARKET", f"LUK {sym} ${data.get('pnl_usd', 0):+.2f} ({data.get('pnl_pct', 0):+.1f}%) | {reason}")


TP_BID = 0.95          # sælg, når andelen næsten er sikker (byd >= 0,95)
TP_GAIN = 0.30         # eller når budet er mindst 30 % over købsprisen


def _sell_early(acct, pos, quote, m, reason):
    """Tag gevinst før afgørelsen: sælg andelene til de bedste bud i ordrebogen (papir)."""
    left, got = pos["qty"], 0.0
    for price, size in quote.get("bids") or []:
        if left <= 0:
            break
        take = min(left, size)
        got += take * price
        left -= take
    if left > 0.01 or got <= 0:
        return None          # for lidt dybde i budene: vent
    fee = _fee_usd(got / pos["qty"], got, m.get("fee") or {}, m.get("fees_on"))
    acct["fees_paid"] += fee
    return _settle(acct, pos, None, reason, payout=got - fee, exit_price=got / pos["qty"])


def _settle(acct, pos, won, reason, payout=None, exit_price=None):
    """Paper payout: $1 per winning share, $0 per losing share (eller et salg før afgørelsen)."""
    if payout is None:
        payout = pos["qty"] * (1.0 if won else 0.0)
        exit_price = 1.0 if won else 0.0
    acct["cash"] += payout
    cost = pos["cost"]
    pnl = payout - cost
    pct = pnl / cost * 100.0 if cost else 0.0
    acct["realized_pnl"] += pnl
    acct["trades_closed"] += 1
    acct["wins" if pnl > 0 else "losses"] += 1
    acct["results"].append(round(pct, 2))
    del acct["results"][:-200]
    acct.setdefault("_round_closes", []).append({
        "acct": NAME, "symbol": pos.get("symbol") or "?", "pct": round(pct, 2),
        "held": round((now() - pos["opened"]) / 60, 1),
        "x": {}, "ts": now(),
    })
    acct.setdefault("_lab_rows", []).append({"pct": round(pct, 2), "lab": pos.get("lab")})
    acct["positions"] = [p for p in acct["positions"] if p["id"] != pos["id"]]
    _log_trade(acct, "close", reason, id=pos["id"], symbol=pos["symbol"], size_usd=round(cost, 2),
               entry_price=pos["entry_price"], exit_price=exit_price,
               pnl_usd=round(pnl, 2), pnl_pct=round(pct, 2), slippage_pct=pos.get("entry_slip") or 0,
               held_min=round((now() - pos["opened"]) / 60, 1), url=pos.get("url"))
    return pnl


def _mark(pos, quote):
    if not quote:
        return
    bid, ask = quote.get("bid"), quote.get("ask")
    if bid is not None and ask is not None:
        pos["last_price"] = (bid + ask) / 2.0
    elif bid is not None:
        pos["last_price"] = bid
    elif quote.get("gamma") is not None:
        pos["last_price"] = quote["gamma"]


def _fill(acct, m, side, quote, usd, reason):
    walked = _walk(quote["asks"], usd)
    if not walked:
        return None
    vwap, shares, spent, slip, best = walked
    if shares < max(1.0, quote.get("min_size") or 0):
        return None
    fee = _fee_usd(vwap, spent, m.get("fee") or {}, m.get("fees_on"))
    # Pay the fee in cash on top of the shares, so a paired book still needs cost < $1/share.
    total = spent + fee
    if total > acct["cash"]:
        return None
    acct["cash"] -= total
    acct["fees_paid"] += fee
    acct["slip_cost"] += spent * max(slip, 0) / 100.0
    acct["last_entry_ts"] = now()
    key = f"pm:{m['condition']}:{side['name']}"
    pos = _pos_side(acct, m["condition"], side["name"])
    if pos is None:
        pid = acct["next_id"]
        acct["next_id"] += 1
        pos = {
            "id": pid, "key": key, "chain": "polymarket", "token": side["token"],
            "symbol": f"{LABEL[m['asset']]} {m['kind']} {side['name']}",
            "url": m["url"], "dex": "polymarket", "opened": now(), "arm": NAME,
            "entry_price": vwap, "signal_price": best, "qty": shares,
            "cost": total, "cost_open": total, "proceeds": 0.0,
            "entry_liq": quote.get("ask_size") or 0, "prev_liq": 0,
            "sl": 0, "tp1_done": False, "trailing": False,
            "last_price": quote.get("bid") or vwap, "max_price": vwap, "min_price": vwap,
            "missing": 0, "entry_reason": reason, "features": {}, "partials": [],
            "entry_slip": round(slip, 3), "slug": m["slug"], "condition": m["condition"],
            "outcome": side["name"], "fills": 1, "last_fill_ts": now(), "last_fill_px": vwap,
            "avg_px": vwap,
        }
        acct["positions"].append(pos)
    else:
        prev_qty = pos["qty"]
        prev_avg = pos.get("avg_px") or pos["entry_price"]
        pos["qty"] = prev_qty + shares
        pos["avg_px"] = (prev_avg * prev_qty + vwap * shares) / pos["qty"]
        pos["entry_price"] = pos["avg_px"]
        pos["cost"] += total
        pos["cost_open"] += total
        pos["fills"] = pos.get("fills", 1) + 1
        pos["last_fill_ts"] = now()
        pos["last_fill_px"] = vwap
        pos["entry_slip"] = round(slip, 3)
        pos["avg_px"] = pos.get("avg_px") or vwap
    pos["lab"] = acct.get("_lab_id")
    _log_trade(acct, "open", reason, id=pos["id"], symbol=pos["symbol"], chain="polymarket",
               token=side["token"], size_usd=round(total, 2), entry_price=round(vwap, 4),
               slippage_pct=round(slip, 3), fee_usd=round(fee, 4), url=m["url"],
               shares=round(shares, 2), best_ask=best)
    return pos


def _exposure(acct, condition):
    return sum(p["cost_open"] for p in acct["positions"] if p.get("condition") == condition)


# Inde i den samlede bot: højst 5 % af kontoen i Polymarket, $4 pr. køb, 3 åbne.
MODEL_LIMITS = {"model": True, "clip": 4.0, "max_open": 3, "book_cap": 0.05, "ask_min": 0.15, "ask_max": 0.90,
                # SKYGGE (6/12 00:50): modellen sagde 85-96 %, men ramte 5 af 20 på 15 min (-$42).
                # Ingen penge, før skyggen har vist, at forudsigelserne holder.
                "shadow": True}
SHADOW_MIN_N = 30          # forudsigelser før vi tør bruge penge igen
SHADOW_MIN_HIT = 0.75      # og de skal ramme mindst så ofte (når modellen siger >= 80 %)


def _model_buy(acct, m, books, limits, st=None):
    """Samlet bot: køb kun når modellens vinderchance er mindst pmodel.EDGE over prisen.

    Runde 1 vandt 57 % af væddemålene, men købte omkring 0,66-0,74 og tabte derfor penge.
    Her købes kun, hvor sandsynligheden (fra Coinbase-kursen siden vinduet åbnede) slår prisen.
    """
    from . import pmodel
    eq = equity(acct)
    mine = [p for p in acct["positions"] if p.get("chain") == "polymarket"]
    if len(mine) >= limits["max_open"]:
        return 0
    from .samlet import MAX_OPEN
    if len(acct["positions"]) >= MAX_OPEN:
        return 0
    if sum(p.get("cost_open") or 0 for p in mine) >= eq * limits["book_cap"]:
        return 0
    end = _end_ts(m)
    span = 900 if m["kind"] == "15m" else 3600
    start = end - span
    left = end - now()
    if m["kind"] == "15m" and not (90 < left < 12 * 60):
        return 0
    if m["kind"] == "1h" and not (5 * 60 < left < 50 * 60):
        return 0
    if _exposure(acct, m["condition"]) > 0:
        return 0
    # 7/12: Hale-modellen (empiriske vinduer med samme energi + GPD-haler) erstatter normalfordelingen
    from . import pm_evt
    raw, info = pm_evt.prob_up(m["asset"], start, end)
    if raw is None:
        return 0
    p_up = raw
    seen = acct.setdefault("_pm_seen", [])
    asks = {}
    for sd in m["sides"]:
        qq = _tradable(books.get(sd["token"]), sd.get("gamma")) or {}
        asks[sd["name"]] = qq.get("ask")
    seen.append({"m": f"{LABEL.get(m['asset'], m['asset'])} {m['kind']}", "pUp": round(p_up, 3), "raw": round(raw, 3),
                 "askUp": asks.get("Up"), "askDown": asks.get("Down"), "min": int(left // 60)})
    del seen[:-12]
    for side in m["sides"]:
        q = _tradable(books.get(side["token"]), side.get("gamma"))
        if not q or not q.get("ask") or not q.get("asks"):
            continue
        ask, bid = q["ask"], q.get("bid")
        # Automatisk afvisning: spread på 3 cent eller mere
        if bid is None or ask - bid >= 0.03:
            continue
        if not (limits["ask_min"] <= ask <= limits["ask_max"]):
            continue
        p = p_up if str(side["name"]).lower().startswith("up") else 1 - p_up
        fee_ps = _fee_usd(ask, 1.0, m.get("fee") or {}, m.get("fees_on"))
        # Kun ind, hvis fair værdi >= købspris + 2,5 cent (efter gebyr)
        if p < 0.5 or p - ask - fee_ps < 0.025:
            continue
        # 1/4 Kelly, højst 2 % af kassen
        usd = min(eq * 0.25 * pm_evt.kelly(p, ask + fee_ps), eq * 0.02, acct["cash"])
        # Tynd ordrebog: der skal ligge mindst 3x indsatsen inden for 2 cent af den bedste pris
        depth = sum(pr * sz for pr, sz in (q.get("asks") or []) if pr <= ask + 0.02)
        if usd < 1 or depth < 3 * usd:
            continue
        if limits.get("shadow"):
            sh = acct.setdefault("_pm_shadow", [])
            if not any(x["slug"] == m["slug"] and x["side"] == side["name"] for x in sh):
                sh.append({"slug": m["slug"], "side": side["name"], "p": round(p, 3), "ask": ask, "usd": round(usd, 2),
                           "m": f"{LABEL.get(m['asset'], m['asset'])} {m['kind']}", "ts": round(now()), "min": int(left // 60),
                           "model": "hale", "how": info.get("how")})
                del sh[:-40]
            return 0
        reason = (f"papir (Hale-modellen): {LABEL.get(m['asset'], m['asset'])} {m['kind']} {side['name']} til {ask:.3f}. "
                  f"Fair værdi {p:.3f} ({info.get('n')} vinduer, {info.get('how')}, {info.get('tail')}; "
                  f"kursen {info.get('x'):+.2f} % siden start, {int(left // 60)} min tilbage), "
                  f"kant {(p - ask - fee_ps) * 100:.1f} cent efter gebyr. 1/4 Kelly: ${usd:.2f}. "
                  f"Sælges når bogen indhenter fair værdi, eller når modellen skifter side.")
        if st is not None:
            from . import forum
            if not forum.approve_trade(st, {
            "agent": "polymarket", "kind": "handel", "symbol": f"{LABEL.get(m['asset'], m['asset'])} {m['kind']} {side['name']}",
            "side": "short" if str(side["name"]).lower().startswith("down") else "long",
            "polymarket": True, "rr": (1 - ask) / ask if ask else 0, "edge": p - ask,
            "summary": reason[:180],
            }):
                continue
        from . import flip
        if flip.applies("polymarket"):
            oside = next((s_ for s_ in m["sides"] if s_ is not side), None)
            oq = _tradable(books.get(oside["token"]), oside.get("gamma")) if oside else None
            if not oq or not oq.get("ask") or oq["ask"] >= 0.97:
                continue
            reason = f"{flip.TAG} (modellen sagde {side['name']}, vi køber {oside['name']} til {oq['ask']:.3f}) " + reason
            if _fill(acct, m, oside, oq, usd, reason):
                for pp in acct["positions"]:
                    if pp.get("chain") == "polymarket" and pp.get("token") == oside["token"]:
                        pp["flipped"] = True
                return 1
            continue
        if _fill(acct, m, side, q, usd, reason):
            return 1
    return 0


def _maybe_buy(acct, m, books, cfg, clip_pct=0.02, limits=None, st=None):
    """One modest clip: either the moderate favourite, or the other side to lock a pair.

    A win pays $1 and a loss pays $0, so the win rate has to beat the price paid.
    Cheap contracts lost money even with a winning record, because each loss
    costs the whole stake and each win only pays the leftover to $1.
    """
    if (limits or {}).get("model"):
        return _model_buy(acct, m, books, limits, st)
    eq = equity(acct)
    if eq <= 0 or acct["cash"] < 5:
        return 0
    limits = limits or {}
    ask_min = float(limits.get("ask_min", 0.66))
    ask_max = float(limits.get("ask_max", 0.74))
    max_open = int(limits.get("max_open", 4))
    book_cap = float(limits.get("book_cap", 0.12))
    clip_cap = float(limits.get("clip_cap", 0.012))
    clip = max(5.0, min(eq * clip_pct, eq * clip_cap, 15.0))
    cap = eq * min(0.06, book_cap)
    held_n = len(acct["positions"])
    spent = sum(p.get("cost_open") or 0 for p in acct["positions"])
    if _exposure(acct, m["condition"]) >= cap - 1:
        return 0
    if limits.get("sit"):
        return 0
    left = _end_ts(m) - now()
    if limits.get("late"):
        # Only when the window is almost done and the price is already a strong favourite.
        if m["kind"] == "15m" and not (45 < left < 6 * 60):
            return 0
        if m["kind"] == "1h" and not (3 * 60 < left < 18 * 60):
            return 0
    else:
        if m["kind"] == "15m" and not (90 < left < 14 * 60):
            return 0
        if m["kind"] == "1h" and not (8 * 60 < left < 55 * 60):
            return 0
    # Pair first: if Up avg + Down ask < 0.97, buy the short side toward a match.
    held = {s["name"]: _pos_side(acct, m["condition"], s["name"]) for s in m["sides"]}
    for side in m["sides"]:
        other = next((s for s in m["sides"] if s["name"] != side["name"]), None)
        mine = held.get(side["name"])
        if not mine or not other or not other.get("token"):
            continue
        oq = _tradable(books.get(other["token"]), other.get("gamma"))
        if not oq or not oq.get("asks"):
            continue
        theirs = held.get(other["name"])
        avg = mine.get("avg_px") or mine["entry_price"]
        gap = mine["qty"] - (theirs["qty"] if theirs else 0)
        if avg + oq["ask"] < 0.97 and gap > 1 and oq["ask"] <= 0.80:
            want = min(clip, gap * oq["ask"], cap - _exposure(acct, m["condition"]))
            if want >= 5 and _fill(acct, m, other, oq, want,
                                   (f"papir: køb {other['name']} mod {side['name']} — gns. {avg:.3f} + ask {oq['ask']:.3f} "
                                    f"= {avg + oq['ask']:.3f} < 1, så de matchede andele låser en gevinst når markedet afgøres")):
                return 1
    # New directional bets only inside the band where the payout can beat a ~60% hit rate.
    # No second clip on a side we already hold — that is how losers got bigger than winners.
    if held_n >= max_open or spent >= eq * book_cap - 1:
        return 0
    for side in m["sides"]:
        q = _tradable(books.get(side["token"]), side.get("gamma"))
        if not q or not q.get("ask") or not q.get("asks"):
            continue
        ask, bid = q["ask"], q.get("bid")
        if bid is not None and ask - bid > 0.06:
            continue
        if not (ask_min <= ask <= ask_max):
            continue
        edge = 1.0 - ask
        if edge < 0.26:
            continue
        if held.get(side["name"]):
            continue
        mins = max(0, int(left // 60))
        gap = ""
        g = side.get("gamma")
        if g is not None and abs(g - ask) >= 0.08:
            gap = f" Gamma viste {g:.2f}, ordrebogen {ask:.2f}."
        reason = (f"papir: {LABEL[m['asset']]} {m['kind']} {side['name']} til {ask:.3f} "
                  f"(opside {edge * 100:.0f}%, {mins} min). Kun dette bånd — et tab koster hele indsatsen.{gap}")
        if _fill(acct, m, side, q, min(clip, cap - _exposure(acct, m["condition"])), reason):
            return 1
    return 0


def tick(st, cfg):
    """One pass. Any API failure is logged and swallowed."""
    try:
        _tick(st, cfg)
    except Exception as exc:  # noqa
        logger.event("POLYMARKET", f"tick sprunget over: {str(exc)[:140]}")


def _tick(st, cfg):
    # Den samlede bot handler Polymarket fra sin egen, eneste konto.
    acct = st["accounts"].get("samlet") if st.get("mode") == "samlet" else st["accounts"].get(NAME)
    if acct is None:
        acct = st["accounts"][NAME] = new_account(NAME, cfg)
    timeout = min(8, int(getattr(cfg, "http_timeout", 12)))
    markets, errors = discover(cfg)
    for err in errors:
        logger.event("POLYMARKET", f"datakilde-fejl: {err}")
    # quotes only for markets we hold or might still enter
    want = {}
    for m in markets.values():
        left = _end_ts(m) - now()
        if m["closed"] or _winner(m) is not None or left > 0:
            for side in m["sides"]:
                if side.get("token"):
                    want[side["token"]] = m
    def _rank(m):
        left = _end_ts(m) - now()
        if m["kind"] == "15m" and 90 < left < 14 * 60:
            return 0
        if m["kind"] == "1h" and 8 * 60 < left < 55 * 60:
            return 1
        if not m["closed"]:
            return 2
        return 3

    books = {}
    tokens = []
    for m in sorted(markets.values(), key=_rank):
        if _rank(m) >= 2 and len(tokens) >= 4:
            continue
        if m["closed"] and _winner(m) is not None:
            continue
        for side in m["sides"]:
            if side.get("token") in want and side["token"] not in tokens:
                tokens.append(side["token"])
        if len(tokens) >= 8:
            break

    def one_book(tok):
        try:
            return tok, _book(tok, timeout)
        except Exception as exc:  # noqa
            return tok, {"error": str(exc)[:80]}

    if tokens:
        pool = ThreadPoolExecutor(max_workers=4)
        try:
            futs = [pool.submit(one_book, t) for t in tokens]
            try:
                for fut in as_completed(futs, timeout=timeout + 4):
                    try:
                        tok, book = fut.result()
                    except Exception as exc:  # noqa
                        logger.event("POLYMARKET", f"orderbog sprunget over: {str(exc)[:80]}")
                        continue
                    if book.get("error"):
                        logger.event("POLYMARKET", f"orderbog sprunget over: {book['error']}")
                        continue
                    books[tok] = book
            except TimeoutError:
                logger.event("POLYMARKET", "orderbog timeout — ingen nye køb denne tick")
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
    # mark + settle
    by_slug = {m["slug"]: m for m in markets.values()}
    for pos in list(acct["positions"]):
        m = by_slug.get(pos.get("slug"))
        side_gamma = None
        if m:
            for s in m["sides"]:
                if s["name"] == pos.get("outcome"):
                    side_gamma = s.get("gamma")
                    q = books.get(s["token"]) or {}
                    if side_gamma is not None and "gamma" not in q:
                        q = dict(q)
                        q["gamma"] = side_gamma
                    _mark(pos, q)
            win = _winner(m)
            if win is not None:
                won = m["sides"][win]["name"] == pos.get("outcome")
                side = m["sides"][win]["name"]
                _settle(acct, pos, won, f"afgjort {side}: papir-udbetaling $1 pr. vindende andel, $0 pr. tabende")
            elif st.get("mode") == "samlet" and not m.get("closed"):
                # Tag gevinst i stedet for at vente på afgørelsen.
                tok = next((s["token"] for s in m["sides"] if s["name"] == pos.get("outcome")), None)
                q = books.get(tok) or {}
                bid, avg = q.get("bid"), pos.get("avg_px") or pos["entry_price"]
                why = None
                if bid and (bid >= TP_BID or bid >= avg * (1 + TP_GAIN)):
                    why = (f"tog gevinst før afgørelsen: bud {bid:.2f} mod købt {avg:.2f} "
                           f"({(bid / avg - 1) * 100:+.0f} %), {int((_end_ts(m) - now()) // 60)} min tilbage")
                elif bid and not pos.get("flipped"):
                    # Hale-modellen: sælg når bogen har indhentet fair værdi, eller når modellen skifter side
                    from . import pm_evt
                    end = _end_ts(m)
                    pu, _i = pm_evt.prob_up(m["asset"], end - (900 if m["kind"] == "15m" else 3600), end)
                    if pu is not None:
                        fair = pu if str(pos.get("outcome")).lower().startswith("up") else 1 - pu
                        if bid >= fair and bid > avg:
                            why = f"bogen har indhentet modellen: bud {bid:.2f} >= fair {fair:.2f} (købt {avg:.2f})"
                        elif fair < 0.5:
                            why = f"modellen skiftede side: fair {fair:.2f} - sælger til bud {bid:.2f} (købt {avg:.2f})"
                if why:
                    _sell_early(acct, pos, q, m, why)
    # Skygge-forudsigelser: blev de til noget? (Kun registrering, ingen penge.)
    sh = acct.get("_pm_shadow") or []
    if sh:
        box = st.setdefault("samlet", {}).setdefault("pmShadow", {"n": 0, "hits": 0, "pnl": 0.0, "last": []})
        if box.get("model") != "hale":      # ny model (7/12): skyggen starter forfra
            box.clear()
            box.update({"n": 0, "hits": 0, "pnl": 0.0, "last": [], "model": "hale"})
        keep = []
        for x in sh:
            m = by_slug.get(x["slug"])
            win = _winner(m) if m else None
            if win is None:
                if now() - x["ts"] < 3 * 3600:
                    keep.append(x)
                continue
            if x.get("model") != "hale":
                continue
            hit = m["sides"][win]["name"] == x["side"]
            box["n"] += 1
            box["hits"] += 1 if hit else 0
            stake = float(x.get("usd") or 4.0)
            box["pnl"] = round(box["pnl"] + ((1 - x["ask"]) / x["ask"] if hit else -1.0) * stake, 2)  # som om indsatsen var sat
            box["last"] = (box.get("last") or [])[-19:] + [{**x, "hit": hit}]
        acct["_pm_shadow"] = keep
    # entries, at most two clips, and never while the operator has paused buying
    if st.get("control", {}).get("paused") or st.get("_no_buy"):
        return
    from . import lab, rounds
    stake = rounds.clip_pct(st)
    if st.get("mode") == "samlet":
        from . import tuning
        limits = dict(MODEL_LIMITS)
        limits["shadow"] = not tuning.pm_live(st)   # agentens egen beslutning
    else:
        limits = rounds.pm_limits(st)
        limits.update(lab.pm_overlay(st))
    n = 0
    ordered = sorted(markets.values(), key=lambda m: (0 if m["kind"] == "15m" else 1, _end_ts(m)))
    for m in ordered:
        if n >= 2 or m["closed"] or _winner(m) is not None:
            continue
        got = _maybe_buy(acct, m, books, cfg, stake, limits, st)
        n += got
    st.setdefault("polymarket_note", {})
    st["polymarket_note"] = {
        "markets": len(markets),
        "open": len(acct["positions"]),
        "errors": len(errors),
    }
