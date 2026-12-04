# Canvas-side: Krypto paper-bot v2 (papirpenge)

## Public live dashboard (GitHub Pages)

The public page is a static "Grok Bot Terminal" on GitHub Pages. It does not use this Cursor canvas.
`python bot.py canvas-data` writes both `data/canvas-data.json` and `docs/data.json` (same snapshot).
GitHub Actions runs that after each tick session and commits the JSON. The page fetches it every 45 s
(same site `data.json`, and `raw.githubusercontent.com` with a cache-busting query, whichever is newer).
Times are Europe/Copenhagen. A banner appears when the file or the last tick is older than 15 minutes.

Start/stop for the hosted bot is the **Control** workflow (`bot.py start` / `bot.py stop`), not the chat commands below.
Those chat commands still apply to a local loop and to this Cursor canvas.



- **Page:** Krypto paper-bot v2 · PAPIRPENGE — canvas_id `3e8cdb2d-2c96-422d-a6ac-266f34c81021`
- **URL:** https://cursor.com/canvas/store-eba4bfa2-7802-4b25-826a-72777cf08133/3e8cdb2d-2c96-422d-a6ac-266f34c81021

## Why it is not fetched live
A Page cannot fetch anything at runtime (no fetch/network in the canvas sandbox; its live-source feature only
reads connectors and is not available on this host). The box also cannot publish anywhere public: GitHub is
not logged in, the GitHub connector cannot create/update files, and outbound tunnels (Cloudflare 7844/ssh)
are blocked by the box's egress policy. So the Page is refreshed by *rewriting its embedded data line*.

## Pipeline
1. `run-loop.sh` ticks every 60 s (tick only). Since v2 it does NOT run `canvas-data`: only the refresh
   routine does, so `canvas-new.txt` cannot change between the routine's EditCanvas and `canvas-mark-published`.
2. `canvas-data` writes `data/canvas-new.txt` = the ONE line `const SNAPSHOT: Snapshot = {...};` for the Page,
   and prints `UPDATE` (new tick/data), `NOOP` (nothing new since the last published copy) or `NO_OLD`.
   `data/canvas-old.txt` = the line currently in the Page.
3. A scheduled agent run applies it (cheap, no data passes through the model): EditCanvas on the same
   canvas_id with `old_string="$file:/workspace/krypto-bot/data/canvas-old.txt"` and
   `new_string="$file:/workspace/krypto-bot/data/canvas-new.txt"` (call it through CallDynamicTool,
   namespace `cursor.studio`, tool `EditCanvas`; `$file:` works there), then run
   `cd /workspace/krypto-bot && .venv/bin/python bot.py canvas-mark-published`.

## Refresh procedure (manual or routine) — always the same Page, never a new one
    cd /workspace/krypto-bot && .venv/bin/python bot.py canvas-data      # prints UPDATE / NOOP / NO_OLD
    # if NOOP: stop (nothing new).
    # if UPDATE: EditCanvas as above, then:
    .venv/bin/python bot.py canvas-mark-published

If EditCanvas reports no_match (the Page and canvas-old.txt drifted apart): ReadCanvas the Page, copy the
exact `const SNAPSHOT: Snapshot = ...;` line as old_string, and use `$file:.../canvas-new.txt` as new_string,
then mark published. If the Page layout itself must change: WriteCanvas with the same canvas_id (full source;
keep the single `const SNAPSHOT: Snapshot = ...;` line), then mark published.

The Page shows "Sidst opdateret" (export time) and "Seneste tick", both Europe/Copenhagen, and computes a
"Data kan være forsinket" warning in the viewer's browser when the data is older than 45 min.

## v2 notes

- Terminal redesign (Dec 2026): the Page is a cream "Grok Bot Terminal" window (traffic-light title bar, agent
  column with live badges, LIVE FLOW, market tiles, pipeline, open-trade cards, `tail -f` log, RESULT bar, LOG
  table). SNAPSHOT gained fields (`createdTs`, `running`, `headline`, `active`, `flow`, `live`, `watching`,
  `tail`, `logRows`, `logLine`, richer `agents` with badge/detail/tone/active). The line format, file names and
  refresh commands are unchanged, so the existing routine prompt keeps working. Agent badges come from the last
  tick (`data/state.json` `flow` + stats), written during `bot.py tick`.

- The SNAPSHOT shape changed in v2 (accounts, curve.series, regime, learner, running/controlSince ...), but the
  line format, file names and commands are identical, so the existing routine prompt keeps working unchanged.
- Page sections: Overblik, Start og stop (Kører/Stoppet), equity curves LIVE vs shadow strategies, strategy table,
  agent pipeline Diagram + per-agent rows, REGIME, trades with reasons, LEARNER changes, win/loss per feature,
  v1 lessons, research sources, log.
- Start/stop is done on the box (`bot.py stop` / `bot.py start`); the Page only shows status and the chat text
  to send. The next refresh shows the new status.
