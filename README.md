# Krypto paper-bot v2 — PAPIRPENGE ONLY
No exchange API keys, no wallets, no real orders. Free keyless data only (DexScreener, GeckoTerminal,
RugCheck.xyz, GoPlus, CoinGecko).

## Commands (from the repo root)
    python bot.py tick                   # one pipeline pass for all 6 paper accounts
    python bot.py status                 # KØRER/STOPPET + balances per account
    python bot.py stop                   # sell ALL open paper positions now ("manuel stop"), pause new entries
    python bot.py start                  # resume trading from the next tick
    python bot.py trades 20              # last LIVE trade records
    python bot.py dashboard              # data/dashboard.png
    python bot.py canvas-data            # data/canvas-data.json + docs/data.json (see CANVAS.md)
    python bot.py canvas-mark-published
    python bot.py reset                  # archive data/ and start fresh
Local loop: `./run-loop.sh` (tick every 60 s). Hosted loop: GitHub Actions, below.
Stop/start persist in `data/state.json` ("control"); ticks keep running (exits/monitoring) but buys nothing while stopped.

## Kørsel på GitHub (døgnet rundt, papirpenge)

Dashboard: https://frankroed28-svg.github.io/Kryto-bot/
Tick-workflow: https://github.com/frankroed28-svg/Kryto-bot/actions/workflows/tick.yml
Start/stop: https://github.com/frankroed28-svg/Kryto-bot/actions/workflows/control.yml

`tick.yml` kører på cron `*/5 * * * *` og ved manuel `workflow_dispatch`. GitHub må gerne starte cron sent.
Hver kørsel tager en tick ca. hvert 60. sekund i ~5 minutter, bygger dashboard-JSON og committer `data/` plus `docs/data.json` til `main`.
En fejlende datakilde må ikke vælte jobbet: den enkelte tick logges, og løkken fortsætter.
Tick og Control deler concurrency-gruppen `krypto-paper-bot` (`cancel-in-progress: false`), så de aldrig overlapper.
Stop kan derfor vente på den igangværende tick-session (op til ca. 6 minutter) før den sælger og committer.

### Start / stop i GitHub-UI
1. Åbn https://github.com/frankroed28-svg/Kryto-bot/actions/workflows/control.yml
2. **Run workflow** → Branch: `main` → action: `start` eller `stop` → **Run workflow**.
`stop` sælger alle åbne papir-positioner (LIVE og skygge) til seneste kurs med grunden "manuel stop" og pauser nye køb.
`start` genoptager køb fra næste tick. Ticks kører videre under pause, så exits og overvågning stadig sker.

### Start / stop via API
Token skal have `actions:write` (en klassisk PAT eller fine-grained token med Actions: Read and write).

```bash
# stop
curl -X POST \
  -H "Accept: application/vnd.github+json" \
  -H "Authorization: Bearer $GITHUB_TOKEN" \
  https://api.github.com/repos/frankroed28-svg/Kryto-bot/actions/workflows/control.yml/dispatches \
  -d '{"ref":"main","inputs":{"action":"stop"}}'

# start
curl -X POST \
  -H "Accept: application/vnd.github+json" \
  -H "Authorization: Bearer $GITHUB_TOKEN" \
  -d '{"ref":"main","inputs":{"action":"start"}}' \
  https://api.github.com/repos/frankroed28-svg/Kryto-bot/actions/workflows/control.yml/dispatches

# én tick-session med det samme (uden at vente på cron)
curl -X POST \
  -H "Accept: application/vnd.github+json" \
  -H "Authorization: Bearer $GITHUB_TOKEN" \
  -d '{"ref":"main"}' \
  https://api.github.com/repos/frankroed28-svg/Kryto-bot/actions/workflows/tick.yml/dispatches
```

### Dashboard
Statisk side i `docs/`. Workflowet **Pages** lægger den på GitHub Pages, når `docs/index.html` eller selve workflowet ændres (ikke ved hvert state-commit).
Siden henter `data.json` fra samme site og fra
`https://raw.githubusercontent.com/frankroed28-svg/Kryto-bot/main/data/canvas-data.json?t=...`
og bruger den nyeste. Den genindlæser ikke siden; den henter JSON igen hvert 45. sekund.
"Sidst opdateret" er eksport-tiden i Europe/Copenhagen. Er filen eller seneste tick ældre end 15 minutter, vises en advarsel.
Pages-workflow: https://github.com/frankroed28-svg/Kryto-bot/actions/workflows/pages.yml

### Hvis Actions ikke kan pushe state
Settings → Actions → General → Workflow permissions → **Read and write permissions** → Save.
Workflow-filerne sætter selv `contents: write`.

### Hvis Pages ikke bliver offentlig
1. Åbn https://github.com/frankroed28-svg/Kryto-bot/actions/workflows/pages.yml og kør **Run workflow** på `main` (kræver at Actions må skrive).
2. Hvis jobbet beder om godkendelse: https://github.com/frankroed28-svg/Kryto-bot/settings/environments → `github-pages` → ventende deployment → **Approve**.
3. Hvis det stadig fejler: https://github.com/frankroed28-svg/Kryto-bot/settings/pages → Build and deployment → Source: **Deploy from a branch** → Branch: `main`, folder: `/docs` → Save.
Siden er https://frankroed28-svg.github.io/Kryto-bot/

## Agents
SCANNER → SIGNAL (per strategy) → RUGCHECK v2 (top10 excl. pools, insiders, dev %, holders, mint/freeze, LP locked,
liquidity-drain) → REGIME gate (SOL/ETH 24h + memecoin breadth) → LEARNER filter (LIVE only) → SIZER (assumes -45 %
stop fills; rug -100 % costs ≤ 8-12 % equity; ≤1-1.5 % of pool; ¼-Kelly; drawdown tiers) → EXECUTOR (simulated fills,
fee 0.5 %/side, slippage model, partial TP → breakeven → trailing, theta exit, time stop, LIKVIDITETSVAGT) → EQUITY/LOGGER.
LEARNER: features.jsonl per closed trade, feature-bucket table (v1 history weight 0.6) that blocks clearly losing buckets
for LIVE, and discounted Thompson sampling over the 5 shadow strategies (forsigtig, momentum, sweetspot, vild, trend)
to choose which one LIVE follows (min 3 trades, switch at most every 30 min).

## Config
Global: `data/config.json` (flat JSON). Strategy params: `data/arms.json` ({"vild": {"risk_pct": 3}}). Defaults in `krypto/config.py`.
v1: code in `v1-code/`, data in `data-v1/` (incl. `v1_features.json`).
