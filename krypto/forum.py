"""FORUM: agenterne snakker sammen, og Chefen (ny agent) læser medierne efter trends og nyheder.

Kun papirpenge. Chefen kan ikke handle selv; han
  * henter nyheder (Cointelegraph, CoinDesk, Decrypt, Reddit) og måler stemningen i overskrifterne,
  * henter trending mønter (CoinGecko) og trending memecoin-puljer (GeckoTerminal),
  * sender de varme puljer videre til scanneren, så Memecoin-signal ser på dem med det samme,
  * skriver i forummet, og de andre agenter svarer med deres erfaringer.
Alle netværkskald er korte og fejler stille: et medie, der ikke svarer, springes bare over.
"""
import re
import time
import xml.etree.ElementTree as ET

import requests

NEWS_EVERY = 15 * 60          # Chefen læser medierne hvert 15. minut
TALK_EVERY = 60 * 60          # runde i forummet hver time
HOT_TTL = 2 * 3600            # varme puljer følges i 2 timer
MAX_POSTS = 250

# Reddit blokerer GitHub Actions (403); den prøves stadig, men fejler stille.
RSS = (("Cointelegraph", "https://cointelegraph.com/rss"),
       ("CoinDesk", "https://www.coindesk.com/arc/outboundfeeds/rss/"),
       ("Decrypt", "https://decrypt.co/feed"))
REDDIT = "https://www.reddit.com/r/CryptoCurrency/hot.json?limit=25"
CG_TRENDING = "https://api.coingecko.com/api/v3/search/trending"
GT = "https://api.geckoterminal.com/api/v2/networks/{net}/trending_pools"
GT_NETS = {"solana": "solana", "base": "base", "bsc": "bsc", "eth": "ethereum"}

BULL = ("surge", "soar", "rally", "rallies", "jump", "gain", "record", "all-time high", "ath", "bull", "inflow",
        "approve", "approval", "adopt", "breakout", "rebound", "recover", "climb", "pump", "buy")
BEAR = ("crash", "plunge", "tumble", "slump", "drop", "fall", "sell-off", "selloff", "hack", "exploit", "lawsuit",
        "sue", "ban", "bear", "outflow", "liquidat", "fear", "collapse", "fraud", "scam", "dump", "warn")

AGENTS = {
    "chef": "👔 Chefen", "strateg": "🧪 Strategen", "optimist": "🚀 Optimisten", "scanner": "🔭 Scanner", "signal": "📡 Memecoin-signal", "rug": "🛡️ Rug-tjek",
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
    return st.setdefault("forum", {"posts": [], "meta": {}, "chef": {}})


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
    try:
        for ch in (_get(REDDIT).get("data") or {}).get("children") or []:
            d = ch.get("data") or {}
            if d.get("stickied"):
                continue
            title = (d.get("title") or "").strip()
            if title:
                out.append(("Reddit", title, _mood_of(title)))
    except Exception as e:  # noqa
        errs.append(f"Reddit: {str(e)[:60]}")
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
