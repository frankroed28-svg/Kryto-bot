"""Free, keyless public market-data clients (read-only GET requests only)."""
import time
import requests

DEX = "https://api.dexscreener.com"
RUGCHECK = "https://api.rugcheck.xyz/v1"
GOPLUS = "https://api.gopluslabs.io/api/v1/token_security"
GOPLUS_CHAIN = {"ethereum": "1", "bsc": "56", "base": "8453", "arbitrum": "42161", "polygon": "137"}

_s = requests.Session()
_s.headers["User-Agent"] = "krypto-paper-bot/1.0 (paper trading, read-only)"


def get_json(url, timeout=20, retries=2, params=None):
    last = None
    for i in range(retries + 1):
        try:
            r = _s.get(url, timeout=timeout, params=params)
            if r.status_code == 429:
                time.sleep(2 + 3 * i)
                last = RuntimeError("429 rate limited")
                continue
            r.raise_for_status()
            return r.json()
        except Exception as e:  # noqa
            last = e
            time.sleep(1 + i)
    raise last


def dex_discovery(timeout=20):
    """Latest token profiles + latest boosts + top boosts -> {key: info}."""
    out = {}
    for name, path in (("profile", "/token-profiles/latest/v1"),
                       ("boost", "/token-boosts/latest/v1"),
                       ("topboost", "/token-boosts/top/v1"),
                       ("takeover", "/community-takeovers/latest/v1"),
                       ("ad", "/ads/latest/v1")):
        try:
            for it in get_json(DEX + path, timeout):
                if not it.get("tokenAddress") or not it.get("chainId"):
                    continue
                k = f"{it['chainId']}:{it['tokenAddress']}"
                d = out.setdefault(k, {"chain": it["chainId"], "address": it["tokenAddress"], "src": set()})
                d["src"].add(name)
        except Exception as e:  # noqa
            out.setdefault("_errors", []).append(f"{name}: {e}")
    return out


PUMP = "https://frontend-api-v3.pump.fun"
SEARCH_TERMS = ("pumpswap", "pump", "raydium", "meteora")


def dex_search(chains, min_liq=20000, timeout=20):
    """DexScreener-søgning: aktive memecoin-puljer (bl.a. pump.fun-mønter på PumpSwap) -> {key: info}."""
    out = {}
    for term in SEARCH_TERMS:
        try:
            pairs = (get_json(f"{DEX}/latest/dex/search", timeout, params={"q": term}) or {}).get("pairs") or []
        except Exception as e:  # noqa
            out.setdefault("_errors", []).append(f"search {term}: {e}")
            continue
        for p in pairs:
            chain = p.get("chainId")
            base = (p.get("baseToken") or {}).get("address")
            liq = float((p.get("liquidity") or {}).get("usd") or 0)
            if chain not in chains or not base or liq < min_liq:
                continue
            src = "pumpfun" if str(p.get("dexId", "")).startswith("pump") or base.endswith("pump") else "search"
            d = out.setdefault(f"{chain}:{base}", {"chain": chain, "address": base, "src": set()})
            d["src"].add(src)
    return out


def pumpfun_discovery(timeout=20):
    """pump.fun: mønter, der har forladt bonding-kurven (complete) og kan handles i en pulje på Solana.
    Mønter, der stadig er på bonding-kurven, springes over: de har ingen pulje at måle likviditet i."""
    out = {}
    for sort in ("last_trade_timestamp", "market_cap"):
        try:
            coins = get_json(f"{PUMP}/coins", timeout, params={
                "offset": 0, "limit": 50, "sort": sort, "order": "DESC", "includeNsfw": "false", "complete": "true"})
        except Exception as e:  # noqa
            out.setdefault("_errors", []).append(f"pump.fun {sort}: {e}")
            continue
        for c in coins or []:
            mint = c.get("mint")
            if not mint or not c.get("complete"):
                continue
            d = out.setdefault(f"solana:{mint}", {"chain": "solana", "address": mint, "src": set()})
            d["src"].add("pumpfun")
    return out


GT = "https://api.geckoterminal.com/api/v2"
GT_NET = {"solana": "solana", "base": "base", "ethereum": "eth", "bsc": "bsc", "arbitrum": "arbitrum"}


def gecko_combos(chains):
    return [(c, kind) for c in chains if c in GT_NET for kind in ("trending_pools", "new_pools")]


def gecko_discovery(combos, timeout=20):
    """GeckoTerminal (CoinGecko on-chain) trending/new pools -> {key: info}.
    Free tier is tightly rate limited, so the caller passes a small rotating subset of combos."""
    out = {}
    for chain, path in combos:
        name = "trending" if path.startswith("trending") else "newpool"
        try:
            r = _s.get(f"{GT}/networks/{GT_NET[chain]}/{path}", timeout=min(timeout, 10))
            if r.status_code == 429:
                out.setdefault("_errors", []).append(f"gecko {chain}/{name}: 429 (rate limit, skipped rest)")
                break
            r.raise_for_status()
            data = r.json()["data"]
        except Exception as e:  # noqa
            out.setdefault("_errors", []).append(f"gecko {chain}/{name}: {e}")
            continue
        for it in data:
            tid = (((it.get("relationships") or {}).get("base_token") or {}).get("data") or {}).get("id", "")
            addr = tid.split("_", 1)[1] if "_" in tid else None
            if not addr:
                continue
            k = f"{chain}:{addr}"
            d = out.setdefault(k, {"chain": chain, "address": addr, "src": set()})
            d["src"].add(name)
        time.sleep(2.0)
    return out


def dex_tokens(chain, addresses, timeout=20):
    """Batch (<=30) token lookup -> list of pair dicts."""
    res = []
    for i in range(0, len(addresses), 30):
        chunk = addresses[i:i + 30]
        data = get_json(f"{DEX}/tokens/v1/{chain}/{','.join(chunk)}", timeout)
        if isinstance(data, list):
            res.extend(data)
    return res


def rugcheck_summary(mint, timeout=20):
    return get_json(f"{RUGCHECK}/tokens/{mint}/report/summary", timeout)


def goplus(chain, address, timeout=20):
    cid = GOPLUS_CHAIN.get(chain)
    if not cid:
        return None
    d = get_json(f"{GOPLUS}/{cid}?contract_addresses={address}", timeout)
    if d.get("code") != 1:
        raise RuntimeError(f"goplus code {d.get('code')}: {d.get('message')}")
    return (d.get("result") or {}).get(address.lower())


def coingecko_ping(timeout=15):
    return get_json("https://api.coingecko.com/api/v3/ping", timeout)


def rugcheck_report(mint, timeout=20):
    """Full RugCheck report (holders, insiders, creator, LP, authorities)."""
    return get_json(f"{RUGCHECK}/tokens/{mint}/report", timeout)


def coingecko_prices(ids=("solana", "ethereum", "binancecoin"), timeout=15):
    return get_json("https://api.coingecko.com/api/v3/simple/price?ids=" + ",".join(ids)
                    + "&vs_currencies=usd&include_24hr_change=true", timeout)
