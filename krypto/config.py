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
    "start_balance": 1000.0,             # per account (LIVE + every shadow arm)
    # --- universe / scanner ---
    "chains": ["solana", "base", "ethereum", "bsc", "arbitrum"],
    "watchlist_max": 150,
    "gecko_calls_per_tick": 4,
    "watchlist_ttl_h": 24,
    "watchlist_min_liq": 5000,
    "quote_symbols": ["SOL", "WSOL", "WETH", "ETH", "USDC", "USDT", "WBNB", "BNB", "DAI", "USD1"],
    "spread_flag_pct": 3.0,
    "max_security_checks_per_tick": 10,  # RugCheck/GoPlus lookups per tick (cached)
    "sec_cache_min": 20,
    "liqhist_len": 20,                   # ticks of liquidity history per token
    # --- costs (simulated) ---
    "fee_pct": 0.5,                      # per side
    "base_slippage_pct": 0.3,
    "slippage_jitter_pct": 0.3,
    "gap_model": True,                   # stop fills at the tick price (can gap far below the stop)
    "missing_exit_ticks": 3,
    # --- REGIME ---
    "regime_cache_min": 5,
    # --- LEARNER ---
    "learner_discount": 0.97,            # discounted Thompson sampling (per closed trade)
    "learner_min_trades": 3,             # arm needs this many closed trades before LIVE may follow it
    "learner_switch_min": 30,            # LIVE may change arm at most every N minutes
    "learner_default_arm": "forsigtig",
    "feature_min_samples": 6,            # bucket needs N samples before it can block LIVE entries
    "feature_block_expectancy": -8.0,    # block bucket if mean P/L% below this
    "v1_prior_weight": 0.6,              # weight of v1 trades in the feature table
    # --- LIVE risk overlay ---
    "dd_tiers": [[15, 0.75], [25, 0.5], [40, 0.25]],   # drawdown % from peak -> size multiplier
    "kelly_fraction": 0.25,
    "kill_switch_dd_pct": 60.0,          # LIVE stops new entries this far below start
    "http_timeout": 20,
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
    "top10_max": 35.0, "insiders_max": 0, "creator_pct_max": 5.0, "sol_score_max": 40,
    "lp_locked_min": 80.0, "evm_tax_max": 5.0, "holders_min": 150, "require_no_authority": True,
    "regime_min": 35,
    # sizing (rug-survivable)
    "risk_pct": 3.0,                     # equity % lost at the *assumed realised* stop loss
    "assumed_stop_loss_pct": 45.0,       # v1: stop fills averaged -49% -> assume ~45%
    "max_pos_pct": 10.0,                 # = max equity lost on a -100% rug
    "max_open": 3, "max_total_pct": 30.0, "max_pos_liq_pct": 1.2, "slip_cap": 2.5, "min_pos_usd": 10,
    # exits
    "sl_pct": 15.0, "tp1_pct": 20.0, "tp1_frac": 0.5, "be_after_tp1": True,
    "trail_act_pct": 20.0, "trail_pct": 12.0,
    "stale_min": 20, "stale_gain_pct": 5.0,       # theta exit: not +x% within N min -> out
    "time_stop_min": 90, "liq_drain_pct": 25.0, "liq_tick_drop_pct": 12.0,
    "cooldown_min": 120,
}

ARMS = {
    "forsigtig": {"label": "Forsigtig", "desc": "Store pools, 1-48 t, streng holder-check, små positioner",
                  "min_liq": 40000, "min_age_min": 60, "max_age_h": 48, "signal": "either",
                  "top10_max": 30, "risk_pct": 2.0, "max_pos_pct": 8, "tp1_pct": 18, "regime_min": 40},
    "momentum": {"label": "Momentum", "desc": "Volumen-spike + købspres, delvis TP, trailing",
                 "min_liq": 25000, "min_age_min": 30, "max_age_h": 24, "signal": "both",
                 "vol_x_min": 3.0, "m5_min": 3, "m5_max": 18, "risk_pct": 3.0, "max_pos_pct": 10,
                 "tp1_pct": 25, "trail_act_pct": 25, "trail_pct": 12, "regime_min": 35},
    "sweetspot": {"label": "Sweet-spot", "desc": "v1's bedste bucket: 1-6 t gamle, $20-50k likviditet",
                  "min_liq": 20000, "max_liq": 60000, "min_age_min": 60, "max_age_h": 6, "signal": "either",
                  "m5_max": 15, "risk_pct": 2.5, "max_pos_pct": 8, "max_pos_liq_pct": 1.0,
                  "tp1_pct": 20, "regime_min": 30},
    "vild": {"label": "Vild", "desc": "v1-agtig aggressiv men med v2 rug-check og gap-sikker sizing",
             "min_liq": 12000, "min_age_min": 10, "max_age_h": 72, "min_fdv": 15000, "signal": "either",
             "m5_max": 25, "top10_max": 45, "holders_min": 80, "h1_txns_min": 40, "h1_sells_min": 8,
             "risk_pct": 4.0, "max_pos_pct": 12, "max_open": 3, "max_pos_liq_pct": 1.5, "slip_cap": 3.5,
             "tp1_pct": 30, "trail_act_pct": 30, "trail_pct": 15, "stale_min": 25, "regime_min": 0},
    "trend": {"label": "Trend", "desc": "Ældre tokens (6 t-14 d) med stabil optrend, langsommere exits",
              "min_liq": 60000, "min_age_min": 360, "max_age_h": 336, "signal": "trend",
              "m5_min": 0.5, "m5_max": 8, "top10_max": 35, "risk_pct": 2.5, "max_pos_pct": 10,
              "sl_pct": 12, "tp1_pct": 15, "trail_act_pct": 15, "trail_pct": 10, "stale_min": 45,
              "stale_gain_pct": 3, "time_stop_min": 240, "regime_min": 45},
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
    return SimpleNamespace(**cfg)
