"""FORUM: agenterne snakker sammen, og Chefen (ny agent) læser medierne efter trends og nyheder.

Kun papirpenge. Chefen kan ikke handle selv; han
  * henter nyheder (Cointelegraph, CoinDesk, Decrypt, Reddit) og måler stemningen i overskrifterne,
  * henter trending mønter (CoinGecko) og trending memecoin-puljer (GeckoTerminal),
  * sender de varme puljer videre til scanneren, så Memecoin-signal ser på dem med det samme,
  * skriver i forummet, og de andre agenter svarer med deres erfaringer.
Alle netværkskald er korte og fejler stille: et medie, der ikke svarer, springes bare over.
"""
import json
import os
import re
import time
import xml.etree.ElementTree as ET

import requests

from .config import DATA_DIR

NEWS_EVERY = 15 * 60          # Chefen læser medierne hvert 15. minut
TALK_EVERY = 60 * 60          # runde i forummet hver time
HOT_TTL = 2 * 3600            # varme puljer følges i 2 timer
MAX_POSTS = 250

# Reddit blokerer GitHub Actions (403); den prøves stadig, men fejler stille.
RSS = (("Cointelegraph", "https://cointelegraph.com/rss"),
       ("CoinDesk", "https://www.coindesk.com/arc/outboundfeeds/rss/"),
       ("Decrypt", "https://decrypt.co/feed"))
CG_TRENDING = "https://api.coingecko.com/api/v3/search/trending"
GT = "https://api.geckoterminal.com/api/v2/networks/{net}/trending_pools"
GT_NETS = {"solana": "solana", "base": "base", "bsc": "bsc", "eth": "ethereum"}

BULL = ("surge", "soar", "rally", "rallies", "jump", "gain", "record", "all-time high", "ath", "bull", "inflow",
        "approve", "approval", "adopt", "breakout", "rebound", "recover", "climb", "pump", "buy")
BEAR = ("crash", "plunge", "tumble", "slump", "drop", "fall", "sell-off", "selloff", "hack", "exploit", "lawsuit",
        "sue", "ban", "bear", "outflow", "liquidat", "fear", "collapse", "fraud", "scam", "dump", "warn")

AGENTS = {
    "chef": "👔 Chefen", "strateg": "🧪 Strategen", "dommer": "⚖️ Dommeren", "skeptiker": "🧐 Skeptikeren",
    "obduktion": "🔬 Obduktionen", "hive": "🐝 The Hive", "scanner": "🔭 Scanner", "signal": "📡 Memecoin-signal", "rug": "🛡️ Rug-tjek",
    "regime": "🌡️ Markedshumør", "risk": "⚖️ Risiko", "tuning": "🔧 Selvjustering", "pm": "🎯 Polymarket",
    "mellem": "🌊 Mellem-pool-trend", "dyk": "🤿 Dyk i optrend", "trend": "📈 Trend-følger", "grid": "🧱 Grid",
    "dca": "🪜 Smart DCA", "ema": "〰️ EMA/RSI-trend", "sentiment": "😨 Sentiment", "funding": "💱 Funding",
    "short": "📉 Short",
}

_s = requests.Session()
_s.headers.update({"User-Agent": "krypto-papirbot/1.0 (paper trading research)", "Accept": "*/*"})


def now():
    return time.time()


def box(st):
    b = st.setdefault("forum", {})
    b.setdefault("posts", [])
    b.setdefault("meta", {})
    b.setdefault("chef", {})
    return b


def post(st, agent, text, kind="info", reply_to=None):
    b = box(st)
    name = AGENTS.get(agent)
    if name is None:
        from . import strateg
        name = "🧪 " + strateg.LABELS.get(agent, agent)
    p = {"ts": round(now()), "agent": agent, "name": name, "text": str(text)[:400], "kind": kind}
    if reply_to:
        p["re"] = reply_to
    b["posts"].append(p)
    del b["posts"][:-MAX_POSTS]
    return p


# ---------------------------------------------------------------- medier
def _get(url, timeout=6, js=True):
    r = _s.get(url, timeout=timeout)
    r.raise_for_status()
    return r.json() if js else r.text


def _mood_of(title):
    t = title.lower()
    b = sum(1 for w in BULL if w in t)
    s = sum(1 for w in BEAR if w in t)
    return (b > s) - (s > b)


def read_news():
    """[(kilde, overskrift, stemning -1/0/1)], fejl."""
    out, errs = [], []
    for name, url in RSS:
        try:
            root = ET.fromstring(_get(url, js=False).encode("utf-8", "ignore"))
            for it in root.iter("item"):
                title = (it.findtext("title") or "").strip()
                if title:
                    out.append((name, title, _mood_of(title)))
                if sum(1 for o in out if o[0] == name) >= 15:
                    break
        except Exception as e:  # noqa
            errs.append(f"{name}: {str(e)[:60]}")
    return out, errs


def read_trends():
    """CoinGecko trending mønter + GeckoTerminal trending puljer. -> (coins, pools, fejl)."""
    coins, pools, errs = [], [], []
    try:
        for c in (_get(CG_TRENDING).get("coins") or [])[:10]:
            it = c.get("item") or {}
            ch = (((it.get("data") or {}).get("price_change_percentage_24h") or {}).get("usd"))
            coins.append({"sym": (it.get("symbol") or "").upper(), "name": it.get("name") or "",
                          "rank": it.get("market_cap_rank"), "h24": round(float(ch), 1) if ch is not None else None})
    except Exception as e:  # noqa
        errs.append(f"CoinGecko: {str(e)[:60]}")
    for net, chain in GT_NETS.items():
        try:
            time.sleep(2.5)     # GeckoTerminal giver 429 ved hurtige kald i træk
            for p in (_get(GT.format(net=net)).get("data") or [])[:8]:
                a = p.get("attributes") or {}
                bt = ((((p.get("relationships") or {}).get("base_token") or {}).get("data") or {}).get("id") or "")
                addr = bt.split("_", 1)[1] if "_" in bt else ""
                if not addr:
                    continue
                pc = a.get("price_change_percentage") or {}
                pools.append({"chain": chain, "address": addr, "name": (a.get("name") or "")[:40],
                              "h1": _num(pc.get("h1")), "h24": _num(pc.get("h24")),
                              "liq": _num(a.get("reserve_in_usd"))})
        except Exception as e:  # noqa
            errs.append(f"GeckoTerminal {net}: {str(e)[:60]}")
    return coins, pools, errs


def _num(x):
    try:
        return round(float(x), 1)
    except Exception:  # noqa
        return None


def hot_tokens(st, chains):
    """Puljer Chefen har fundet varme: [(key, chain, addr)] til scanneren."""
    ch = box(st).get("chef") or {}
    t = now()
    return [(k, v["chain"], v["address"]) for k, v in (ch.get("hot") or {}).items()
            if t - v.get("ts", 0) < HOT_TTL and v["chain"] in chains]


def is_hot(st, key):
    v = ((box(st).get("chef") or {}).get("hot") or {}).get(key)
    return bool(v and now() - v.get("ts", 0) < HOT_TTL)


def _log_signal(row):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with open(DATA_DIR / "social_signals.jsonl", "a") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def _signal(source, token, signal, score, used="no"):
    row = {"ts": round(now()), "source": source, "token": token or "", "signal": str(signal)[:180],
           "score": round(float(score), 2), "used_by_strategy": used}
    _log_signal(row)
    return row


def scan_social(st, coins=None, pools=None, headlines=None):
    """Kun input. CoinGecko, GeckoTerminal, DexScreener og nyhedsoverskrifter. Ingen handler."""
    found = []
    for c in coins or []:
        if c.get("sym"):
            sc = 1.0 + (0.5 if (c.get("h24") or 0) > 0 else 0)
            found.append(_signal("coingecko", c["sym"], f"trending rank {c.get('rank')}", sc))
    for p in (pools or [])[:8]:
        sym = (p.get("name") or "").split(" / ")[0].strip()
        if sym:
            found.append(_signal("geckoterminal", sym, "trending pool", 1.0))
    try:
        boosts = _get("https://api.dexscreener.com/token-boosts/top/v1", timeout=5)
        if isinstance(boosts, dict):
            boosts = boosts.get("data") or boosts.get("boosts") or []
        for b in (boosts or [])[:6]:
            sym = (b.get("description") or b.get("tokenAddress") or "")[:24]
            found.append(_signal("dexscreener", sym, f"boost {b.get('chainId', '')}", 1.5))
    except Exception as exc:  # noqa
        found.append(_signal("dexscreener", "", f"boosts fejlede: {str(exc)[:60]}", 0))
    for src, title, mood in (headlines or [])[:6]:
        found.append(_signal("nyhed", "", f"{src}: {title[:110]}", float(mood)))
    ch = box(st).setdefault("chef", {})
    ch["social"] = [{"source": r["source"], "token": r["token"], "signal": r["signal"], "score": r["score"]}
                    for r in found[-8:]]
    scores = [r["score"] for r in found if r["score"]]
    ch["socialMood"] = round(sum(scores) / len(scores), 2) if scores else 0
    ch["socialSources"] = sorted({r["source"] for r in found})
    return found


def _brief_coin(product):
    raw = _get(f"https://api.exchange.coinbase.com/products/{product}/candles?granularity=3600", timeout=5)
    rows = sorted(raw, key=lambda r: r[0])[-24:]
    if len(rows) < 3:
        return None
    last, prev = rows[-1][4], rows[-2][4]
    first = rows[0][4]
    hi, lo = max(r[2] for r in rows), min(r[3] for r in rows)
    return {"px": last, "h1": round((last / prev - 1) * 100, 2), "h24": round((last / first - 1) * 100, 2),
            "high": hi, "low": lo, "trend": "op" if last > prev and last > first else "ned" if last < prev and last < first else "flad"}


def market_brief(st, headlines):
    """Kort markedsoverblik. Fejl sluges. Gemmes i state, fil og forum."""
    brief = {"ts": round(now()), "headlines": [{"src": s, "title": t[:140], "mood": m} for s, t, m in (headlines or [])[:6]]}
    try:
        fng = _get("https://api.alternative.me/fng/?limit=1", timeout=5)
        brief["fearGreed"] = int(fng["data"][0]["value"])
    except Exception:
        brief["fearGreed"] = None
    try:
        g = _get("https://api.coingecko.com/api/v3/global", timeout=5)
        chg = ((g.get("data") or {}).get("market_cap_change_percentage_24h_usd"))
        brief["globalChg"] = round(float(chg), 2) if chg is not None else None
    except Exception:
        brief["globalChg"] = None
    coins = {}
    for sym, prod in (("BTC", "BTC-USD"), ("ETH", "ETH-USD"), ("SOL", "SOL-USD")):
        try:
            row = _brief_coin(prod)
            if row:
                coins[sym] = row
        except Exception:
            continue
    brief["coins"] = coins
    mood = 0
    if headlines:
        mood = sum(x[2] for x in headlines) / len(headlines)
    bits = []
    if brief.get("fearGreed") is not None:
        bits.append(f"F&G {brief['fearGreed']}")
    if brief.get("globalChg") is not None:
        bits.append(f"globalt 24t {brief['globalChg']:+.1f}%")
    for sym, c in coins.items():
        bits.append(f"{sym} {c['px']:.0f} 1t {c['h1']:+.1f}% 24t {c['h24']:+.1f}% {c['trend']} ({c['low']:.0f}-{c['high']:.0f})")
    bits.append(f"overskrifter {'positive' if mood > 0.08 else 'negative' if mood < -0.08 else 'blandede'}")
    brief["line"] = " · ".join(bits)[:320]
    ch = box(st).setdefault("chef", {})
    ch["brief"] = brief
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        (DATA_DIR / "market_brief.json").write_text(json.dumps(brief, ensure_ascii=False) + "\n")
        with open(DATA_DIR / "market_brief.jsonl", "a") as fh:
            fh.write(json.dumps(brief, ensure_ascii=False) + "\n")
    except OSError:
        pass
    if brief["line"]:
        post(st, "chef", "Markedsbrief: " + brief["line"], "nyhed")
    return brief


def hard_block(p):
    """Returnerer en afvisningsgrund, eller None hvis forslaget må sendes til Chefen."""
    if p.get("kind") == "strategi":
        return None
    if p.get("polymarket"):
        rr = float(p.get("rr") or 0)
        edge = float(p.get("edge") or 0)
        if rr < 1.9 and edge < 0.08:
            return "Polymarket uden ca. 2:1 eller en klar kant over prisen"
        return None
    stop = float(p.get("stop_pct") or 0)
    target = float(p.get("target_pct") or 0)
    cost = float(p.get("cost_pct") or 0)
    if stop <= 0 or target + 1e-6 < 2 * stop:
        return "mål skal være mindst dobbelt så stort som stoppet"
    if cost and target <= cost:
        return "målet dækker ikke omkostningerne"
    if p.get("pool"):
        if float(p.get("liq") or 0) < float(p.get("min_liq") or 40000):
            return "puljen er for tynd"
        age = p.get("age_min")
        if age is not None and float(age) < float(p.get("min_age") or 0):
            return "mønten er for ung"
    return None


def _ctx(st):
    score = float((st.get("regime") or {}).get("score") or ((st.get("samlet") or {}).get("now") or {}).get("score") or 50)
    ch = (st.get("forum") or {}).get("chef") or {}
    mood = float(ch.get("mood") or 0)
    social = float(ch.get("socialMood") or 0)
    brief = ((ch.get("brief") or {}).get("line") or "")[:140]
    dd = float((st.get("samlet") or {}).get("ddNow") or 0)
    return score, mood, social, brief, dd


TRACK_H = 6        # 7/12: kun de seneste 6 timers handler tæller, så en strategi kan komme tilbage
TRACK_N = 6


def _track(st, agent):
    """Snit-R for agentens seneste (højst 6) lukkede handler inden for de sidste 6 timer. None = for få."""
    cut = now() - TRACK_H * 3600
    rs = [float(r.get("r") or 0) for r in ((st.get("samlet") or {}).get("log") or [])
          if r.get("kind") == "luk" and r.get("strat") == agent and r.get("ts", 0) >= cut][-TRACK_N:]
    if len(rs) < 3:
        return None
    return sum(rs) / len(rs)


def chef_vote(st, proposal):
    """Godkend/afvis og et risikoforslag. Standard er 1 %. Større kun i et stærkt marked."""
    score, mood, social, brief, _dd = _ctx(st)
    side = proposal.get("side") or "long"
    agent = proposal.get("agent") or "?"
    mean = _track(st, agent)
    ask = float(proposal.get("risk_ask") or 1.0)
    ok, why = True, []
    if mean is not None and mean < -0.5:
        ok = False
        why.append(f"snit {mean:+.2f}R de seneste {TRACK_H} t")
    if side == "long" and score < 35:
        ok = False
        why.append(f"humør {score:.0f} for koldt til long")
    if side == "short" and score >= 70:
        ok = False
        why.append(f"humør {score:.0f} for stærkt til short")
    risk = 1.0
    # Negative nyheder stopper kun long, når markedet ikke selv er stærkt; ellers halv risiko.
    if side == "long" and mood < -0.2:
        if score < 60:
            ok = False
            why.append(f"nyheder {mood:+.2f}")
        else:
            risk = 0.5
            why.append(f"nyheder {mood:+.2f}, men markedet er stærkt: halv risiko")
    if side == "short" and mood > 0.25:
        ok = False
        why.append(f"nyheder {mood:+.2f}")
    if ok and risk >= 1 and score >= 60 and mood >= 0 and ask > 1:
        risk = ask
        why.append(f"større risiko {risk:g} % fordi humøret er stærkt")
    if ok and not why:
        why.append(f"humør {score:.0f}, standard 1 %")
    if brief:
        why.append(brief)
    return {"ok": ok, "risk_pct": risk, "reason": "; ".join(why)}


def strateg_vote(st, proposal):
    """Skyggetesterens stemme. Større størrelse kun hvis denne rundes egne tal er gode."""
    agent = proposal.get("agent") or "?"
    mean = _track(st, agent)
    ask = float(proposal.get("risk_ask") or 1.0)
    score, _mood, _social, brief, _dd = _ctx(st)
    ok, risk, why = True, 1.0, []
    if mean is not None and mean < -0.5:
        ok = False
        why.append(f"egne handler {mean:+.2f}R de seneste {TRACK_H} t")
    elif mean is not None and mean < 0:
        risk = 0.5
        why.append(f"egne handler {mean:+.2f}R: ja, men halv risiko")
    elif mean is not None and mean > 0.3 and ask > 1:
        risk = ask
        why.append(f"egne handler {mean:+.2f}R, enig i {risk:g} %")
    else:
        why.append(f"ingen dårlig historik de seneste {TRACK_H} t, 1 %")
    if score < 30 and (proposal.get("side") or "long") == "long":
        ok = False
        why.append(f"humør {score:.0f}")
    if brief:
        why.append(brief)
    return {"ok": ok, "risk_pct": risk, "reason": "; ".join(why)}


def dommer_vote(st, proposal, chef, strateg):
    """Kun ved uenighed. Ser på likviditet, risiko og drawdown. Foreslår aldrig selv en handel."""
    _score, _mood, _social, brief, dd = _ctx(st)
    liq = float(proposal.get("liq") or 0)
    need = float(proposal.get("min_liq") or 40000)
    deep = (not proposal.get("pool")) or liq >= need * 2
    want = [v for v in (chef, strateg) if v["ok"]]
    why = [f"uenighed. drawdown {dd:.1f} %", f"pulje {'dyb' if deep else 'lige over gulvet'}"]
    if dd >= 7:
        ok, risk = False, 1.0
        why.append("for tæt på -10 % stop")
    elif not want:
        ok, risk = False, 1.0
        why.append("ingen af dem ville ind")
    elif dd >= 4 or not deep:
        ok, risk = True, 1.0
        why.append("kun standard 1 %")
    else:
        ok = True
        risk = min(v["risk_pct"] for v in want) if len(want) == 1 else min(chef["risk_pct"], strateg["risk_pct"])
        why.append(f"risiko {risk:g} %")
    if brief:
        why.append(brief)
    return {"ok": ok, "risk_pct": risk, "reason": "; ".join(why)}


def _log_decision(row):
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        with open(DATA_DIR / "decisions.jsonl", "a") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        pass


def approve_trade(st, proposal):
    """Hårde regler først. Chefen og Strategen stemmer. Dommeren kun ved uenighed.

    Returnerer {"risk_pct", "reason"} eller None.
    """
    blocked = hard_block(proposal)
    if blocked:
        return None
    # Skeptikeren først: godkendt / udfordret (vent på bekræftelse) / afvist
    from . import skeptiker
    sv, swhy = skeptiker.review(st, proposal)
    if sv != "godkendt":
        side0 = proposal.get("side") or "long"
        k0 = f"skep|{proposal.get('agent')}|{proposal.get('symbol')}|{sv}"
        seen0 = box(st).setdefault("chef", {}).setdefault("decisionKeys", [])
        if k0 not in seen0:
            seen0.append(k0)
            del seen0[:-80]
            post(st, "skeptiker", f"{'Udfordret' if sv == 'udfordret' else 'Afvist'}: {side0} {proposal.get('symbol')} "
                                  f"({proposal.get('agent')}). {swhy}", "skeptiker")
        _log_decision({"ts": round(now()), "agent": proposal.get("agent"), "proposal": (proposal.get("summary") or "")[:180],
                       "side": side0, "skeptiker": sv, "reason": swhy, "decision": "afvist" if sv == "afvist" else "udfordret",
                       "feat": proposal.get("feat")})
        return None
    chef = chef_vote(st, proposal)
    strateg = strateg_vote(st, proposal)
    same = chef["ok"] == strateg["ok"] and abs(chef["risk_pct"] - strateg["risk_pct"]) < 0.2
    judge = None
    if same:
        final = chef
        who = "enig"
    else:
        judge = dommer_vote(st, proposal, chef, strateg)
        final = judge
        who = "dommer"
    side = proposal.get("side") or "long"
    text = (f"{side} {proposal.get('symbol') or ''} · Skeptikeren ja ({swhy}) · Chefen {'ja' if chef['ok'] else 'nej'} {chef['risk_pct']:g}% ({chef['reason']}) · "
            f"Strategen {'ja' if strateg['ok'] else 'nej'} {strateg['risk_pct']:g}% ({strateg['reason']})")
    if judge:
        text += f" · Dommeren {'ja' if judge['ok'] else 'nej'} {judge['risk_pct']:g}% ({judge['reason']})"
    row = {"ts": round(now()), "agent": proposal.get("agent"), "proposal": (proposal.get("summary") or "")[:180],
           "side": side, "chef": chef, "strateg": strateg, "dommer": judge,
           "decision": "godkendt" if final["ok"] else "afvist", "risk_pct": final["risk_pct"], "reason": text, "by": who}
    ch = box(st).setdefault("chef", {})
    key = f"{row['agent']}|{proposal.get('symbol')}|{side}|{row['decision']}|{final['risk_pct']}"
    seen = ch.setdefault("decisionKeys", [])
    fresh = key not in seen
    seen.append(key)
    del seen[:-80]
    ch.setdefault("decisions", []).append({k: row[k] for k in ("ts", "agent", "side", "decision", "risk_pct", "reason", "by")})
    del ch["decisions"][:-40]
    _log_decision(row)
    if fresh:
        post(st, "dommer" if judge else "chef",
             f"{'Godkendt' if final['ok'] else 'Afvist'} {side} {proposal.get('symbol')} · {final['risk_pct']:g}% risiko. {text[:300]}",
             "beslutning")
    if not final["ok"]:
        return None
    return {"risk_pct": final["risk_pct"], "reason": text}


def chef_due(st):
    """Skal Chefen læse medierne (og GeckoTerminal) i dette tick?"""
    return now() - box(st)["meta"].get("news_ts", 0) >= NEWS_EVERY


def chef_tick(st, cfg):
    """Hvert 15. minut: læs medierne, opdatér Chefens billede og skriv i forummet."""
    b = box(st)
    meta = b["meta"]
    if now() - meta.get("news_ts", 0) < NEWS_EVERY:
        return
    meta["news_ts"] = now()
    news, e1 = read_news()
    coins, pools, e2 = read_trends()
    ch = b.setdefault("chef", {})
    ch["errors"] = (e1 + e2)[:6]
    if news:
        score = sum(x[2] for x in news) / len(news)
        ch["mood"] = round(score, 2)
        ch["moodLabel"] = "positiv" if score > 0.08 else "negativ" if score < -0.08 else "blandet"
        seen = set(meta.get("seen_titles") or [])
        fresh = [x for x in news if x[1] not in seen]
        meta["seen_titles"] = [x[1] for x in news][:120]
        ch["headlines"] = [{"src": s_, "title": t_[:140], "mood": m_} for s_, t_, m_ in news[:12]]
        ch["sources"] = sorted({x[0] for x in news})
    else:
        fresh = []
    if coins:
        ch["coins"] = coins
    hot = ch.setdefault("hot", {})
    for k in [k for k, v in hot.items() if now() - v.get("ts", 0) > HOT_TTL]:
        del hot[k]
    new_hot = []
    for p in pools:
        if p["chain"] not in cfg.chains:
            continue
        key = f"{p['chain']}:{p['address']}"
        if key not in hot:
            new_hot.append(p)
        hot[key] = {**p, "ts": round(now())}
    ch["ts"] = round(now())
    # ---- Chefens indlæg
    if news or coins or pools:
        parts = []
        if news:
            parts.append(f"Nyhedsstemningen er {ch['moodLabel']} ({len(news)} overskrifter fra {', '.join(ch['sources'])})")
        if coins:
            parts.append("trending på CoinGecko: " + ", ".join(c["sym"] for c in coins[:6]))
        if new_hot:
            parts.append(f"{len(new_hot)} nye varme memecoin-puljer sendt til scanneren: "
                         + ", ".join(p["name"].split(" / ")[0] for p in new_hot[:5]))
        post(st, "chef", ". ".join(parts) + ".", "nyhed")
        big = [x for x in fresh if x[2] != 0][:2]
        for s_, t_, m_ in big:
            post(st, "chef", f"{'📈' if m_ > 0 else '📉'} {s_}: “{t_[:120]}”", "nyhed")
        mood = ch.get("mood") or 0
        if news and mood < -0.15:
            post(st, "chef", "Medierne er negative. Short og forsigtige memecoin-køb, hold stop stramme.", "ordre")
        elif news and mood > 0.15:
            post(st, "chef", "Medierne er positive. Long-strategierne må gerne være aktive; Memecoin-signal: kig på de varme puljer.", "ordre")
    elif ch["errors"]:
        post(st, "chef", "Kunne ikke nå medierne denne gang: " + "; ".join(ch["errors"][:2]), "fejl")
    scan_social(st, coins, pools, news)
    try:
        market_brief(st, news)
    except Exception:
        pass


# ---------------------------------------------------------------- agenternes snak
def _lesson(row):
    r = float(row.get("r") or 0)
    why = str(row.get("why") or "")
    if r >= 1:
        return f"Vandt {r:+.2f}R på {row.get('sym')} ({why[:70]}). Det der virkede: gå med trenden og lade vinderen løbe."
    if r > 0:
        return f"Lille gevinst {r:+.2f}R på {row.get('sym')} ({why[:70]})."
    if "theta" in why or "tid" in why or "timer gået" in why:
        return f"{row.get('sym')} gik ingen vegne ({r:+.2f}R, {why[:60]}). Lærdom: kræv mere fart i kursen før køb."
    if "stop" in why:
        return f"Stoppet ud på {row.get('sym')} ({r:+.2f}R). Lærdom: for tidligt ind, eller markedet vendte."
    return f"Lukkede {row.get('sym')} {r:+.2f}R ({why[:70]})."


def talk(st, fl, rg, labels):
    """Hvert tick: agenterne melder deres handler og justeringer. Hver time: en runde, hvor alle deler status."""
    b = box(st)
    meta = b["meta"]
    last = meta.get("log_ts", 0)
    rows = [r for r in ((st.get("samlet") or {}).get("log") or []) if r.get("ts", 0) > last]
    for r in rows[-8:]:
        sid = r.get("strat") or "risk"
        if r["kind"] == "køb":
            post(st, sid, f"Jeg købte {r.get('sym')}. {str(r.get('why') or '')[:160]}", "handel")
        elif r["kind"] == "luk":
            post(st, sid, _lesson(r), "erfaring")
        elif r["kind"] == "juster":
            post(st, "tuning", f"{labels.get(sid, sid)}: {r.get('why')}", "juster")
    if rows:
        meta["log_ts"] = max(r.get("ts", 0) for r in rows)
    # humørskifte
    band = ((st.get("samlet") or {}).get("now") or {}).get("band")
    if band and band != meta.get("band"):
        if meta.get("band"):
            post(st, "regime", f"Markedet skifter fra {meta['band']} til {band} ({float(rg.get('score') or 0):.0f}). "
                               f"Tilladt nu: {', '.join(labels.get(x, x) for x in ((st.get('samlet') or {}).get('now') or {}).get('allowed') or [])}.", "info")
        meta["band"] = band
    if now() - meta.get("talk_ts", 0) < TALK_EVERY:
        return
    meta["talk_ts"] = now()
    sb = st.get("samlet") or {}
    fun = sb.get("funnel") or {}
    if fun:
        post(st, "signal", f"Seneste tick: {fun.get('set', 0)} mønter set, {fun.get('signal', 0)} gav signal, "
                           f"{fun.get('filtre', 0)} klarede filtrene. "
                           + ("Chef, flere varme puljer hjælper mig." if fun.get("signal", 0) < 3 else "Der er liv i markedet."), "status")
    rej = ((st.get("agents") or {}).get("rugcheck") or {}).get("rejected_top") or []
    if rej:
        post(st, "rug", "Jeg afviste mest pga. " + ", ".join(f"{k} ({v})" for k, v in rej[:3]) + ". Det beskytter kassen.", "status")
    sh = sb.get("pmShadow") or {}
    if sh.get("n"):
        hit = 100.0 * sh.get("hits", 0) / max(sh["n"], 1)
        post(st, "pm", f"Skyggehandel: {sh['n']} forudsigelser, {hit:.0f} % rigtige, som-om {sh.get('pnl', 0):+.2f} $. "
                       + ("Jeg handler ikke for alvor endnu." if hit < 75 else "Tæt på at være klar til rigtige handler."), "status")
    res = sb.get("results") or {}
    best = sorted(((sid, sum(v[-20:]), len(v)) for sid, v in res.items() if v), key=lambda x: -x[1])
    if best:
        top, bad = best[0], best[-1]
        post(st, "risk", f"Bedst lige nu: {labels.get(top[0], top[0])} ({top[1]:+.1f}R på {top[2]})."
                         + (f" Svagest: {labels.get(bad[0], bad[0])} ({bad[1]:+.1f}R)." if bad[0] != top[0] else "")
                         + " Kapitalen flytter mod de bedste.", "status")
    ch = b.get("chef") or {}
    if ch.get("moodLabel"):
        post(st, "chef", f"Opsummering: nyhedsstemningen er {ch['moodLabel']}, markedet er {band}. "
                         + ("Fokus på trend og varme puljer." if band in ("stærkt", "neutralt") else "Pas på kassen, korte stop."), "ordre")
