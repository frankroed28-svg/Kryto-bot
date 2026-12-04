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
Relay (kæden): https://github.com/frankroed28-svg/Kryto-bot/actions/workflows/tick-relay.yml
Start/stop: https://github.com/frankroed28-svg/Kryto-bot/actions/workflows/control.yml

`tick.yml` har cron `7,22,37,52 * * * *` (væk fra minut 0 og de travle 5-minutters-mærker) og `workflow_dispatch`.
GitHub kan stadig springe cron over. Derfor kæder sessionerne sig selv:

1. **Paper tick** kører ca. 55 minutter: en tick hvert ~60. sekund, og commit+push af `data/` og `docs/data.json` ca. hvert 5. minut (og igen til sidst). En død datakilde logger fejlen og løkken fortsætter.
2. Når den session er **success**, starter **Paper tick relay** (`workflow_run`). Den kalder `workflow_dispatch` på Paper tick (GITHUB_TOKEN må godt det, og det er en ny rod, så GitHubs loft på tre `workflow_run`-led ikke stopper kæden).
3. Paper tick lytter også på relayets `workflow_run`, så næste session starter selv hvis dispatch skulle fejle inden for de tre led.

Concurrency-gruppen `krypto-paper-bot` har `cancel-in-progress: false`. Én session kører. En ekstra trigger venter. En tredje erstatter den der venter, så der ikke hober sig køer op, og den kørende session bliver ikke slået ihjel.

### Start / stop i GitHub-UI
1. Åbn https://github.com/frankroed28-svg/Kryto-bot/actions/workflows/control.yml
2. **Run workflow** → Branch: `main` → action: `start` eller `stop` → **Run workflow**.
`stop` sælger alle åbne papir-positioner (LIVE og skygge) til seneste kurs med grunden "manuel stop" og pauser nye køb.
`start` genoptager køb fra næste tick. Den lange session bliver ved med at ticke under pause (exits og overvågning). Control kører ved siden af sessionen og committer flaget med det samme. Næste tick (inden for ca. et minut) henter flaget fra `main`. Er det nyere end sessionens egen kopi, overtager sessionen den tilstand, så et stop ikke bliver overskrevet af næste state-push.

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
Statisk side i `docs/` via GitHub Pages, branch `main`, mappe `/docs`.
Siden henter `data.json` fra samme site og fra
`https://raw.githubusercontent.com/frankroed28-svg/Kryto-bot/main/data/canvas-data.json?t=...`
og bruger den nyeste. Den genindlæser ikke siden; den henter JSON igen hvert 45. sekund.
"Sidst opdateret" er eksport-tiden i Europe/Copenhagen. Er filen eller seneste tick ældre end 15 minutter, vises en advarsel.

### Hvis Actions ikke kan pushe state
Settings → Actions → General → Workflow permissions → **Read and write permissions** → Save.
Tick-workflowet sætter selv `contents: write` og `actions: write` (det sidste bruges af relayet til at starte næste session).

## Agents
SCANNER → SIGNAL (per strategy) → RUGCHECK v2 (top10 excl. pools, insiders, dev %, holders, mint/freeze, LP locked,
liquidity-drain) → REGIME gate (SOL/ETH 24h + memecoin breadth) → LEARNER filter (LIVE only) → SIZER (assumes -45 %
stop fills; rug -100 % costs ≤ 8-12 % equity; ≤1-1.5 % of pool; ¼-Kelly; drawdown tiers) → EXECUTOR (simulated fills,
fee 0.5 %/side, slippage model, partial TP → breakeven → trailing, theta exit, time stop, LIKVIDITETSVAGT) → EQUITY/LOGGER.
LEARNER: features.jsonl per closed trade, feature-bucket table (v1 history weight 0.6) that blocks clearly losing buckets
for LIVE, and discounted Thompson sampling over the 5 shadow strategies (forsigtig, momentum, sweetspot, vild, trend)
to choose which one LIVE follows (shrinkage prior, eligible after 1 closed shadow trade,
switch at most every 8 min). If LIVE has not bought for 12 minutes it follows the most
active shadow that is not losing. Shadow arms: forsigtig, momentum, sweetspot, vild, trend,
scalper (liquid 5m bursts, out within 25 min), majors (SOL/ETH/BTC DEX pairs).

## Config
Global: `data/config.json` (flat JSON). Strategy params: `data/arms.json` ({"vild": {"risk_pct": 3}}). Defaults in `krypto/config.py`.
v1: code in `v1-code/`, data in `data-v1/` (incl. `v1_features.json`).
