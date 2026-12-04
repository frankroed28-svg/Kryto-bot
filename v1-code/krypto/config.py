"""Configuration. Defaults below; override any key in data/config.json (flat JSON object)."""
import json
import os
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("KRYPTO_DATA_DIR", ROOT / "data"))

DEFAULTS = {
    # --- account ---
    "start_balance": 1000.0,
    # --- universe / scanner ---
    "chains": ["solana", "base", "ethereum", "bsc", "arbitrum"],
    "watchlist_max": 150,            # max tokens tracked ("markets watched")
    "gecko_calls_per_tick": 4,       # GeckoTerminal free tier is tightly rate limited; rotate
    "watchlist_ttl_h": 24,           # drop tokens not seen in profiles/boosts for this long
    "watchlist_min_liq": 5000,       # drop tokens whose liquidity falls below this
    "quote_symbols": ["SOL", "WSOL", "WETH", "ETH", "USDC", "USDT", "WBNB", "BNB", "DAI", "USD1"],
    "vol_spike_min_ratio": 3.0,      # 5m volume vs avg 5m volume over the previous 55 minutes
    "vol_spike_min_m5_usd": 1500.0,
    "entry_m5_change_min": 1.0,      # % price change over 5m must be within [min, max]
    "entry_m5_change_max": 20.0,
    "entry_min_m5_txns": 10,
    "entry_min_m5_buy_sell": 1.2,
    "spread_flag_pct": 3.0,          # cross-pool price spread that gets flagged (flag only)
    "max_candidates_rugcheck": 8,
    # --- rug check ---
    "rc_min_liq_usd": 25000.0,
    "rc_min_age_min": 60,
    "rc_max_age_h": 24 * 30,
    "rc_min_vol_liq_24h": 0.3,       # 24h volume / liquidity sanity band
    "rc_max_vol_liq_24h": 40.0,
    "rc_min_fdv": 50000.0,
    "rc_max_fdv": 50_000_000.0,
    "rc_max_fdv_liq": 80.0,          # FDV / liquidity (rug-pull-ability proxy)
    "rc_min_h1_txns": 50,
    "rc_min_h1_sells": 10,
    "rc_h1_buy_sell_min": 0.7,       # honeypot-ish: nobody can sell, or total dump
    "rc_h1_buy_sell_max": 4.0,
    "rc_max_h24_change": 500.0,      # % - already parabolic
    "rc_min_h1_change": -30.0,       # % - already dumping
    "rc_sol_max_score_norm": 40,     # rugcheck.xyz normalised score (0 good .. 100 bad)
    "rc_sol_min_lp_locked": 80.0,    # % of LP locked/burned
    "rc_evm_max_tax": 5.0,           # % buy/sell tax (GoPlus)
    "rc_cache_pass_min": 30,
    "rc_cache_fail_min": 120,
    # --- sizer ---
    "risk_per_trade_pct": 0.5,       # % of equity risked if stop-loss hits
    "max_position_pct": 5.0,         # cap per position, % of equity (screenshot used 47% - far too much)
    "max_total_exposure_pct": 25.0,  # cap on all open positions
    "max_open_positions": 5,
    "max_pos_liq_pct": 1.0,          # position <= 1% of pool liquidity
    "min_position_usd": 10.0,
    "max_new_per_tick": 2,
    "daily_loss_limit_pct": 5.0,     # no new entries if equity is down this much vs start of day
    "kill_switch_dd_pct": 30.0,      # no new entries if equity is this far below start balance
    "reentry_cooldown_h": 6,
    # --- executor ---
    "fee_pct": 0.5,                  # per side (swap fee + gas/priority estimate)
    "base_slippage_pct": 0.3,
    "slippage_jitter_pct": 0.3,
    "max_slippage_pct": 2.0,         # hard cap: skip entry if modelled slippage is higher
    "stop_loss_pct": 15.0,           # = 1R
    "take_profit_r": 2.0,            # take profit at 2R (= +30%)
    "time_stop_min": 180,
    "liq_drop_exit_pct": 40.0,       # emergency exit if liquidity falls this much vs entry
    "missing_exit_ticks": 3,         # price not found N ticks in a row -> exit at 0 (worst case)
    # --- http ---
    "signal_require_both": True,     # True: volume spike AND momentum; False: either
    "target_position_pct": 0.0,      # if >0, size toward this % of equity (else risk-based)
    "take_profit_pct": 0.0,          # if >0, TP at this % (else stop_loss * take_profit_r)
    "trail_activate_pct": 0.0,       # start trailing after this unrealized gain % (0=off)
    "trail_pct": 0.0,                # trail this % below the post-activation peak
    "min_equity_usd": 0.0,           # no new entries below this equity (0=off)
    "rc_evm_min_lp_locked": 50.0,
    "rc_evm_require_verified": True,
    "profile": "conservative",
    "http_timeout": 20,
}


def load():
    cfg = dict(DEFAULTS)
    p = DATA_DIR / "config.json"
    if p.exists():
        cfg.update(json.loads(p.read_text()))
    return SimpleNamespace(**cfg)
