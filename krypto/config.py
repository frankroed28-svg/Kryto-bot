"""Configuration v2. Global defaults + strategy ARMS (parallel paper portfolios).
Override global keys in data/config.json (flat JSON) and arm params in data/arms.json
({"arm_name": {"param": value}}). PAPER MONEY ONLY."""
import json
import os
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("KRYPTO_DATA_DIR", ROOT / "data"))

DEFAULTS = {
    "version": 2,
    "mode": "samlet",             # skiftes til "v1" når v1 er backtestet
    "next_round": 5,                     # runde 4 blev sprunget over; næste friske start er runde 5
    "round_hours": 0,                    # 0 = ingen tidsgrænse (runden kører til den stoppes)                    # nye runder: ÉN samlet bot (krypto/samlet.py). "multi" = de gamle 9 konti
    "start_balance": 1000.0,             # per account (LIVE + every shadow arm)
    # --- universe / scanner ---
    "chains": ["solana", "base", "ethereum", "bsc", "arbitrum"],
    "watchlist_max": 350,
    "gecko_calls_per_tick": 3,           # GeckoTerminal gav 429 ved 4; nu 3 med nye Solana-pools først
    "watchlist_ttl_h": 24,
    "watchlist_min_liq": 5000,
    "quote_symbols": ["SOL", "WSOL", "WETH", "ETH", "USDC", "USDT", "WBNB", "BNB", "DAI", "USD1"],
    "spread_flag_pct": 3.0,
    "max_security_checks_per_tick": 16,  # RugCheck/GoPlus lookups per tick (cached)
    "max_opens_per_tick": 1,             # new entries per account per tick
    "sec_cache_min": 20,
    "liqhist_len": 20,                   # ticks of liquidity history per token
    # --- costs (simulated) ---
    "fee_pct": 0.5,                      # per side
    "base_slippage_pct": 0.3,
    "short_min_liq": 50000.0,            # SHORT kun på majors eller pools med mindst så meget likviditet
    "short_borrow_pct_h": 0.05,          # lånegebyr pr. time for en short (papir)
    "team_size_mult": 1.0,               # sættes af holdets afstemning (krypto/vote.py)
    "team_sl_mult": 1.0,
    "team_short_bias": 1.0,
    "slippage_jitter_pct": 0.3,
    "gap_model": True,                   # stop fills at the tick price (can gap far below the stop)
    "missing_exit_ticks": 3,
    # --- REGIME ---
    "regime_cache_min": 5,
    # --- LEARNER ---
    "learner_discount": 0.97,            # discounted Thompson sampling (per closed trade)
    "learner_min_trades": 1,             # one closed shadow trade is enough to be eligible
    "learner_switch_min": 8,             # LIVE may change arm at most every N minutes
    "learner_default_arm": "forsigtig",
    "learner_prior": 4.0,                # Beta(prior, prior) shrinkage toward 50/50
    "live_idle_min": 12,                 # no LIVE entry for this long → follow an active winner
    "feature_min_samples": 6,            # weighted n before a bucket can block LIVE
    "feature_min_v2": 4,                 # v1 history alone cannot block; need this many v2 trades
    "feature_block_expectancy": -12.0,   # block bucket if v2-backed mean P/L% is below this
    "v1_prior_weight": 0.6,              # weight of v1 trades in the feature table
    # --- LIVE risk overlay ---
    "dd_tiers": [[15, 0.75], [25, 0.5], [40, 0.25]],   # drawdown % from peak -> size multiplier
    "kelly_fraction": 0.25,
    "kill_switch_dd_pct": 60.0,          # LIVE stops new entries this far below start
    "http_timeout": 20,
    # Large-cap bases quoted in USDC/USDT/ETH/SOL. Fetched every tick for the Majors arm.
    "major_tokens": [
        ["ethereum", "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2"],   # WETH
        ["ethereum", "0x2260FAC5E5542a773Aa44fBCfeDf7C193bc2C599"],   # WBTC
        ["base", "0x4200000000000000000000000000000000000006"],       # WETH
        ["arbitrum", "0x82aF49447D8a07e3bd95BD0d56f35241523fBab1"],   # WETH
        ["bsc", "0xbb4CdB9CBd36B01bD1cBaEBF2De08d9173bc095c"],         # WBNB
        ["bsc", "0x7130d2A12B9BCbFAe4f2634d864A1Ee1Ce3Ead9c"],         # BTCB
        ["solana", "So11111111111111111111111111111111111111112"],    # wSOL
        ["solana", "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN"],    # JUP
    ],
}

# Base arm params; every arm overrides some.
ARM_BASE = {
    "label": "", "desc": "",
    # entry / market rules
    "min_liq": 25000, "max_liq": 5_000_000, "min_age_min": 60, "max_age_h": 48,
    "min_fdv": 50000, "max_fdv": 20_000_000, "max_fdv_liq": 40,
    "vol24_liq_min": 0.3, "vol24_liq_max": 40,
    "h1_txns_min": 60, "h1_sells_min": 15, "h1_bs_min": 0.8, "h1_bs_max": 3.5,
    "h24_max": 400, "h1_min": -25,
    "signal": "either",                  # "both" | "either" | "momentum" | "trend"
    "vol_x_min": 3.0, "vol_m5_min": 1500, "m5_min": 2.0, "m5_max": 15.0, "m5_txns_min": 12, "m5_bs_min": 1.2,
    "liq_trend_min": 0.88,               # liq now / max(liq last ~10 ticks) must be >= this
    # security
    "top10_max": 40.0, "insiders_max": 2, "creator_pct_max": 8.0, "sol_score_max": 55,
    "lp_locked_min": 80.0, "evm_tax_max": 5.0, "holders_min": 80, "require_no_authority": True,
    "regime_min": 20,
    "majors_only": False, "skip_fdv": False, "skip_liq_floor": False, "rug_mode": "full",
    # sizing: 5-12% of equity, several positions. assumed stop ≈ the stop we actually place.
    "risk_pct": 1.2,
    "assumed_stop_loss_pct": 12.0,
    "max_pos_pct": 10.0,
    "max_open": 6, "max_total_pct": 55.0, "max_pos_liq_pct": 1.0, "slip_cap": 2.5, "min_pos_usd": 10,
    # exits — quicker partials, flat trades don't sit
    "sl_pct": 8.0, "sl_cap": 14.0, "sl_vol_k": 1.15,
    "tp1_pct": 8.0, "tp1_frac": 0.5, "be_after_tp1": True,
    "trail_act_pct": 8.0, "trail_pct": 5.0,
    "stale_min": 15, "stale_gain_pct": 2.5,
    "time_stop_min": 45, "liq_drain_pct": 25.0, "liq_tick_drop_pct": 12.0,
    "cooldown_min": 45,
}

ARMS = {
    "forsigtig": {"label": "Forsigtig", "desc": "Etablerede pools, 30m+, hårdt rug-tjek, små positioner",
                  "min_liq": 25000, "min_age_min": 30, "max_age_h": 24 * 14, "signal": "either",
                  "h1_txns_min": 25, "h1_sells_min": 6, "holders_min": 60, "top10_max": 40,
                  "m5_min": 1.0, "m5_max": 20, "m5_txns_min": 6, "vol_x_min": 2.0, "vol_m5_min": 800,
                  "risk_pct": 1.0, "assumed_stop_loss_pct": 10, "max_pos_pct": 8,
                  "sl_pct": 7, "sl_cap": 12, "tp1_pct": 7, "regime_min": 15},
    "momentum": {"label": "Momentum", "desc": "5m-købspres, delvis TP, trailing",
                 "min_liq": 25000, "min_age_min": 20, "max_age_h": 24 * 14, "signal": "momentum",
                 "h1_txns_min": 20, "h1_sells_min": 5, "m5_min": 1.2, "m5_max": 18, "m5_txns_min": 6,
                 "vol_x_min": 2.0, "risk_pct": 1.2, "assumed_stop_loss_pct": 12, "max_pos_pct": 10,
                 "tp1_pct": 9, "trail_act_pct": 9, "trail_pct": 5, "regime_min": 15},
    "sweetspot": {"label": "Mellem-pool", "desc": "v1's bedste bucket: 1-6 t gamle, $20-50k likviditet",
                  "min_liq": 20000, "max_liq": 80000, "min_age_min": 45, "max_age_h": 8, "signal": "either",
                  "m5_max": 18, "risk_pct": 1.0, "assumed_stop_loss_pct": 14, "max_pos_pct": 8,
                  "max_pos_liq_pct": 1.0, "tp1_pct": 10, "regime_min": 15},
    "vild": {"label": "Tidlig", "desc": "Tidlige mønter, stadig med rug-check og lille størrelse",
             "min_liq": 15000, "min_age_min": 20, "max_age_h": 24 * 14, "min_fdv": 15000, "signal": "either",
             "m5_min": 1.0, "m5_max": 25, "m5_txns_min": 6, "vol_x_min": 1.8, "vol_m5_min": 600,
             "top10_max": 45, "holders_min": 40, "insiders_max": 3, "h1_txns_min": 15, "h1_sells_min": 4,
             "risk_pct": 1.5, "assumed_stop_loss_pct": 25, "max_pos_pct": 10, "max_open": 6,
             "max_pos_liq_pct": 1.2, "slip_cap": 3.5, "sl_pct": 10, "sl_cap": 16,
             "tp1_pct": 12, "trail_act_pct": 12, "trail_pct": 7, "stale_min": 20, "time_stop_min": 50,
             "regime_min": 0},
    "trend": {"label": "Trend", "desc": "Ældre tokens (6 t-14 d) med stabil optrend",
              "min_liq": 50000, "min_age_min": 360, "max_age_h": 336, "signal": "trend",
              "m5_min": 0.3, "m5_max": 8, "top10_max": 40, "risk_pct": 1.0, "assumed_stop_loss_pct": 12,
              "max_pos_pct": 10, "sl_pct": 8, "tp1_pct": 8, "trail_act_pct": 8, "trail_pct": 4,
              "stale_min": 30, "stale_gain_pct": 2, "time_stop_min": 120, "regime_min": 25},
    "scalper": {"label": "Scalping", "desc": "Likviditet over $100k, kort 5m-udbrud, ude igen inden 25 min",
                "min_liq": 80000, "max_liq": 50_000_000, "min_age_min": 120, "max_age_h": 24 * 30,
                "min_fdv": 20000, "max_fdv": 500_000_000, "signal": "momentum",
                "h1_txns_min": 40, "h1_sells_min": 8, "holders_min": 150, "top10_max": 40,
                "m5_min": 0.4, "m5_max": 9, "m5_txns_min": 6, "m5_bs_min": 1.0,
                "vol_x_min": 1.4, "vol_m5_min": 2000,
                "risk_pct": 0.7, "assumed_stop_loss_pct": 6, "max_pos_pct": 8, "max_open": 8,
                "sl_pct": 4.5, "sl_cap": 7, "sl_vol_k": 1.1,
                "tp1_pct": 5.5, "tp1_frac": 0.6, "trail_act_pct": 5.5, "trail_pct": 2.5,
                "stale_min": 10, "stale_gain_pct": 1.2, "time_stop_min": 25, "cooldown_min": 20,
                "regime_min": 0},
    "majors": {"label": "Store mønter", "desc": "SOL, ETH, BTC på dybe DEX-par — små 5m-sving, stramt stop",
               "majors_only": True, "skip_fdv": True, "rug_mode": "major", "signal": "reversion",
               "min_liq": 400000, "max_liq": 1_000_000_000, "min_age_min": 0, "max_age_h": 24 * 365 * 5,
               "h1_txns_min": 20, "h1_sells_min": 5, "holders_min": 0, "top10_max": 100,
               "lp_locked_min": 0, "require_no_authority": False, "insiders_max": 10_000,
               "vol24_liq_min": 0, "vol24_liq_max": 500, "h24_max": 5000, "h1_min": -20,
               "m5_min": -4, "m5_max": 3, "m5_txns_min": 4, "m5_bs_min": 0.5, "vol_x_min": 0, "vol_m5_min": 0,
               "risk_pct": 0.35, "assumed_stop_loss_pct": 3.2, "max_pos_pct": 6, "max_open": 2,
               "max_pos_liq_pct": 0.3, "slip_cap": 1.2,
               "sl_pct": 2.2, "sl_cap": 4.5, "sl_vol_k": 1.35,
               "tp1_pct": 2.8, "tp1_frac": 0.5, "trail_act_pct": 2.8, "trail_pct": 1.4,
               "stale_min": 75, "stale_gain_pct": 2.4, "time_stop_min": 90, "cooldown_min": 45,
               "regime_min": 0},
}


def load():
    cfg = dict(DEFAULTS)
    p = DATA_DIR / "config.json"
    if p.exists():
        cfg.update(json.loads(p.read_text()))
    arms = {}
    over = {}
    ap = DATA_DIR / "arms.json"
    if ap.exists():
        over = json.loads(ap.read_text())
    for name, a in ARMS.items():
        d = dict(ARM_BASE)
        d.update(a)
        d.update(over.get(name, {}))
        d["name"] = name
        arms[name] = SimpleNamespace(**d)
    cfg["arms"] = arms
    live = dict(ARM_BASE)
    live.update({
        "label": "Dip-køb",
        "desc": "LIVE alene: køb et dip i en etableret optrend, stramt stop, trailing-gevinst",
        "signal": "pullback",
        "min_liq": 40000, "max_liq": 8_000_000, "min_age_min": 180, "max_age_h": 24 * 14,
        "min_fdv": 80000, "max_fdv": 80_000_000,
        "h1_txns_min": 40, "h1_sells_min": 10, "holders_min": 120, "top10_max": 35,
        "insiders_max": 2, "m5_txns_min": 8, "vol_m5_min": 1500,
        "risk_pct": 0.9, "assumed_stop_loss_pct": 7, "max_pos_pct": 8, "max_open": 4,
        "max_total_pct": 32, "max_pos_liq_pct": 0.8,
        "sl_pct": 5.5, "sl_cap": 8, "sl_vol_k": 0.85,
        "tp1_pct": 6.5, "tp1_frac": 0.5, "trail_act_pct": 6, "trail_pct": 3.5,
        "stale_min": 18, "stale_gain_pct": 1.5, "time_stop_min": 50, "cooldown_min": 40,
        "regime_min": 25,
    })
    live["name"] = "live"
    cfg["live_strategy"] = SimpleNamespace(**live)
    return SimpleNamespace(**cfg)
