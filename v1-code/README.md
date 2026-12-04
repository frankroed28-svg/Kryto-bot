# Krypto PAPER bot  (papirpenge - ingen rigtige penge)

HARD RULE: no exchange API keys, no wallets, no signing, no real orders. Only read-only GET requests to
free public APIs. All fills are simulated.

    .venv/bin/python bot.py tick        # one cycle (call every 5-15 min from a scheduler)
    .venv/bin/python bot.py status      # text dashboard
    .venv/bin/python bot.py dashboard   # regenerate dashboard.png (tick also does this)
    .venv/bin/python bot.py trades 10   # last trade records (jsonl)
    .venv/bin/python bot.py check       # test the public endpoints
    .venv/bin/python bot.py canvas-data # snapshot JSON + TS to the Canvas Page (see CANVAS.md)
    .venv/bin/python bot.py reset       # archive data/ -> data-archive-<ts>/, restart with $1000
    .venv/bin/python bot.py profile aggressive|conservative  # switch profile, keep paper account

Tuning: put overrides in data/config.json (keys = krypto/config.py DEFAULTS).
Separate sandbox: KRYPTO_DATA_DIR=/path python bot.py tick  (data-test/ is a relaxed live-test run).

Files: data/state.json (state), data/trades.jsonl (open/close, reason required), data/events.jsonl +
data/log.txt (all agent events), data/equity.csv (curve, appended each tick + each close).

Agents (krypto/): scanner.py, rugcheck.py, sizer.py, executor.py, logger.py, equity.py
Sources: DexScreener (profiles, boosts, token pairs), GeckoTerminal (trending/new pools),
RugCheck.xyz (Solana), GoPlus (EVM). CoinGecko only pinged.

Rug check (all must pass, fail-closed): liq >= $25k; pair age 60m..30d; vol24/liq 0.3..40; FDV $50k..$50M and FDV/liq <= 80;
h1 txns >= 50 and h1 sells >= 10; h1 buy/sell 0.7..4; h24 change <= +500%; h1 change >= -30%; quote asset is a major.
Solana: rugcheck.xyz no 'danger' risks, score_norm <= 40, LP locked >= 80%.
EVM: GoPlus no honeypot/hidden owner/pausable/blacklist, verified source, tax <= 5%, LP locked/burned >= 50%.
Signal: 5m volume >= 3x prior avg 5m volume (and >= $1.5k) AND 5m price +1..+20% AND 5m buys/sells >= 1.2 (>=10 txns).
Sizer: risk 0.5% eq/trade, SL 15% => ~3.3% eq; caps: 5% eq/position, 25% total, 5 open, 1% of pool liquidity,
modelled slippage <= 2%; halt on -5% day or -30% from start.
Exits: SL -15% (1R), TP +30% (2R), time-stop 180m, liquidity -40% vs entry, quote missing 3 ticks (exit at 0).
Costs: fee 0.5%/side, slippage = 0.3% + trade/(liq/2) + 0..0.3% jitter.

The live dashboard Page and how an agent refreshes it are documented in CANVAS.md.

## Profiler
Aktiv config er `data/config.json`. Gemte profiler ligger i `profiles/`.
Skift tilbage til den konservative uden at nulstille kontoen:
    .venv/bin/python bot.py profile conservative
og genstart `./run-loop.sh` (hvert tick er en ny proces, så næste tick læser den nye fil).
Aggressiv: `.venv/bin/python bot.py profile aggressive`.
