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

`tick.yml` har cron `7,22,37,52 * * * *` (UTC, væk fra minut 0) og `workflow_dispatch`.
Cron har aldrig kørt. Workflow-filen er kun blevet pushet af Cursor-agenten (en GitHub App) og derefter af `github-actions[bot]`. GitHub registrerer ikke tidsplaner for et repo, før en rigtig bruger selv committer til `main`. Indtil da er kæden det, der holder botten i gang.

1. **Paper tick** kører ca. 350 minutter (job-loft 360, GitHub stopper et job efter 6 timer): en tick hvert ~60. sekund, commit+push af `data/` og `docs/data.json` ca. hvert 5. minut. Hver tick er en ny Python-proces, og state-commit henter seneste `main` ind under `data/`, så ny kode og et nyere stop/start-flag bliver samlet op undervejs. En død datakilde logger fejlen og løkken fortsætter.
2. Til sidst dispatcher jobbet næste session. Hemmeligheden `BOT_PAT` bruges, hvis den findes. Ellers bruges `GITHUB_TOKEN`, som godt kan starte én kørsel, men den kørsel udløser ikke en ny `workflow_run` eller en ny dispatch bagefter, så kæden dør.
3. **Paper tick relay** er backup. Den venter 20 sekunder og dispatcher kun, hvis der ikke allerede ligger en session i kø. Concurrency-gruppen `krypto-paper-bot` (`cancel-in-progress: false`) sørger for, at to sessioner aldrig kører samtidig.

### BOT_PAT (ejeren skal gøre det én gang)
Uden den hemmelighed stopper kæden, næste gang en session startet af `GITHUB_TOKEN` slutter.

1. Åbn https://github.com/settings/personal-access-tokens/new (Fine-grained token).
2. Token name: `Kryto-bot actions`. Resource owner: din bruger. Expiration: 90 dage eller mere.
3. Repository access: **Only select repositories** → `Kryto-bot`.
4. Permissions → Repository permissions → **Actions: Read and write**. Metadata (read) er obligatorisk og slået til. Ingen andre rettigheder.
5. Generate token og kopiér værdien (`github_pat_...`). Den vises kun én gang.
6. Åbn https://github.com/frankroed28-svg/Kryto-bot/settings/secrets/actions → **New repository secret**.
7. Name: `BOT_PAT`. Secret: tokenet. **Add secret**.

Næste session, der slutter efter hemmeligheden er gemt, starter den følgende med din token. Forny tokenet før det udløber, og læg den nye værdi i samme secret.

### Hvis cron også skal virke
Lav et hvilket som helst commit til `main` fra din egen GitHub-bruger (ikke fra agenten og ikke fra Actions). Det mindste er at åbne https://github.com/frankroed28-svg/Kryto-bot/edit/main/README.md i browseren, tilføje et mellemrum, og committe. Derefter kan tidsplanen `7,22,37,52` begynde at registrere.

### Start / stop i GitHub-UI
1. Åbn https://github.com/frankroed28-svg/Kryto-bot/actions/workflows/control.yml
2. **Run workflow** → Branch: `main` → action: `start` eller `stop` → **Run workflow**.
`stop` sælger alle åbne papir-positioner til seneste kurs med grunden "manuel stop" og pauser nye køb.
`start` genoptager køb, hvis runden stadig kører. Er runden slut, starter `start` næste 24-timers runde: alle konti tilbage på $1.000, uden positioner, men med den gemte læring. Den lange session bliver ved med at ticke under pause. Control committer flaget med det samme. Næste tick henter det, hvis det er nyere end sessionens kopi, så et stop eller en nulstilling ikke bliver overskrevet.

### Runder
Hver runde varer 24 timer fra `round.start` til `round.end` i `data/state.json` (UTC). Uret følger state, ikke den enkelte Actions-proces. Ved slut sælges alt med grunden "runde slut", køb pauser, og et kort resumé gemmes i `data/rounds/round-N.json`. Dashboardet viser "Runde N", en nedtælling og — når den er slut — "Pause — runde slut" plus slutstillingen. Strategierne deler korte noter ("Agent-snak") og må kun flytte deres egne greb (stop, størrelse, holdetid). Rug-filtrene røres ikke.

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
Tick-workflowet sætter selv `contents: write` og `actions: write` (det sidste bruges til at starte næste session, når `BOT_PAT` ikke er sat).

## Agents
SCANNER → SIGNAL (per strategy) → RUGCHECK v2 (top10 excl. pools, insiders, dev %, holders, mint/freeze, LP locked,
liquidity-drain) → REGIME gate (SOL/ETH 24h + memecoin breadth) → LEARNER filter (LIVE only) → SIZER (assumes -45 %
stop fills; rug -100 % costs ≤ 8-12 % equity; ≤1-1.5 % of pool; ¼-Kelly; drawdown tiers) → EXECUTOR (simulated fills,
fee 0.5 %/side, slippage model, partial TP → breakeven → trailing, theta exit, time stop, LIKVIDITETSVAGT) → EQUITY/LOGGER.
LEARNER: features.jsonl per closed trade, feature-bucket table (v1 history weight 0.6) that blocks clearly losing buckets
for LIVE, and discounted Thompson sampling over the 5 shadow strategies (forsigtig, momentum, sweetspot, vild, trend)
The shadow books keep trading their own rules. LIVE does not copy them: it only
buys a dip inside an established uptrend (pullback), after the same rug checks,
with a tight stop and a trailing take-profit. Shadow arms: forsigtig, momentum,
sweetspot, vild, trend, scalper, majors, plus a separate Polymarket paper account.

## Config
Global: `data/config.json` (flat JSON). Strategy params: `data/arms.json` ({"vild": {"risk_pct": 3}}). Defaults in `krypto/config.py`.
v1: code in `v1-code/`, data in `data-v1/` (incl. `v1_features.json`). 
