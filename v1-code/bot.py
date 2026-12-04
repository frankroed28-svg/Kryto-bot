#!/usr/bin/env python3
"""Krypto PAPER-trading bot. Paper money only - no keys, no wallets, no real orders.

  python bot.py tick        run one cycle (scan -> rug check -> size -> execute -> log -> equity)
  python bot.py status      dashboard-like text summary
  python bot.py dashboard   regenerate dashboard.png
  python bot.py trades [N]  last N trade records
  python bot.py reset       archive current data/ and start over with a fresh $1000
  python bot.py check       verify the public data endpoints work
  python bot.py canvas-data export snapshot for the Canvas Page (see CANVAS.md)
  python bot.py canvas-mark-published  record that the exported snapshot is now in the Page
  python bot.py profile aggressive|conservative   switch profile (keeps paper account)
"""
import json
import shutil
import sys
import time

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
from krypto import config, data as D, equity as EQ, executor, logger, rugcheck, scanner, sizer, state  # noqa
from krypto.state import fmt_ts, now

cfg = config.load()
DATA = config.DATA_DIR


def tick():
    with state.lock():
        st = state.load(cfg)
        t0 = now()
        st["ticks"] += 1
        today = time.strftime("%Y-%m-%d")
        if st["day"]["date"] != today:
            st["day"] = {"date": today, "equity": EQ.compute(st)[0]}
        ag = st["agents"]
        prof = getattr(cfg, "profile", "conservative")
        if st.get("profile") != prof:
            eq0, _ = EQ.compute(st)
            logger.event("CONFIG", f"profile -> {prof} (PAPIRPENGE, konto bevaret, equity ${eq0:,.2f})")
            st["profile"] = prof
        logger.event("SCANNER", f"tick #{st['ticks']} start")

        # ---- SCANNER: refresh quotes (watchlist + open positions) ----
        extra = [(p["key"], p["chain"], p["token"]) for p in st["positions"]]
        markets, ss = scanner.refresh(st, cfg, extra)
        for e in ss["errors"]:
            logger.event("SCANNER", f"data error: {e}", level="warn")
        cands, spreads = scanner.scan(markets, cfg)
        ag["scanner"] = {"watching": len(markets), "new": ss["new"], "flagged": len(cands),
                         "spreads": len(spreads), "errors": len(ss["errors"])}
        logger.event("SCANNER", f"watching {len(markets)} markets, {ss['new']} new, "
                                f"{len(cands)} signals, {len(spreads)} spread flags")
        for k, m in spreads:
            logger.event("SCANNER", f"spread flag {m['symbol']} ({m['chain']}) {m['spread_pct']:.1f}% {m['spread_note']} (flag only)")
        if ss["errors"] and not markets:
            logger.event("SCANNER", "no market data - skipping trading this tick", level="warn")
            EQ.update(st, "tick-nodata")
            state.save(st)
            return

        # ---- EXECUTOR: manage open positions first ----
        closed = 0
        for pos in list(st["positions"]):
            m = markets.get(pos["key"])
            reason = executor.check_exit(pos, m, cfg)
            if reason:
                pnl = executor.close_position(st, pos, m, reason, cfg)
                closed += 1
                EQ.update(st, f"close {pos['symbol']} {pnl:+.2f}")
        ag["executor"] = {"open": len(st["positions"]), "closed_this_tick": closed}

        # ---- RUG CHECK + SIZER + EXECUTOR: new entries ----
        equity, _ = EQ.compute(st)
        halted = None
        daily = getattr(cfg, "daily_loss_limit_pct", 0) or 0
        if 0 < daily < 99 and equity < st["day"]["equity"] * (1 - daily / 100):
            halted = f"daily loss limit {daily}% hit"
        floor = getattr(cfg, "min_equity_usd", 0) or 0
        if floor and equity < floor:
            halted = f"equity floor ${floor:.0f} — no new entries"
        elif not floor:
            ks = getattr(cfg, "kill_switch_dd_pct", 0) or 0
            if 0 < ks < 99 and equity < st["start_balance"] * (1 - ks / 100):
                halted = f"kill switch: equity down {ks}% from start"
        rc_pass = rc_fail = opened = 0
        if halted:
            logger.event("SIZER", f"entries halted: {halted}")
        else:
            held = {p["key"] for p in st["positions"]}
            for k, m in cands[: cfg.max_candidates_rugcheck]:
                if opened >= cfg.max_new_per_tick:
                    break
                if k in held:
                    continue
                if st["cooldowns"].get(k, 0) > now():
                    logger.event("SCANNER", f"{m['symbol']}: signal ignored (re-entry cooldown)")
                    continue
                ok, fails, notes = rugcheck.check(k, m, st, cfg)
                if not ok:
                    rc_fail += 1
                    logger.event("RUGCHECK", f"{m['symbol']} ({m['chain']}) FAIL: " + "; ".join(fails), token=m["token"])
                    continue
                rc_pass += 1
                logger.event("RUGCHECK", f"{m['symbol']} ({m['chain']}) PASS: " + ", ".join(notes), token=m["token"])
                equity, _ = EQ.compute(st)
                sz, why = sizer.size(equity, st["cash"], st["positions"], m, cfg)
                if sz <= 0:
                    logger.event("SIZER", f"{m['symbol']}: no entry - {why}")
                    continue
                logger.event("SIZER", f"{m['symbol']}: ${sz:.2f} = {why}")
                reason = " + ".join([f for f in m["flags"] if not f.startswith("boosted")] + notes)
                pos = executor.open_position(st, m, sz, reason, cfg)
                if pos:
                    opened += 1
        ag["rugcheck"] = {"passed": rc_pass, "failed": rc_fail}
        ag["sizer"] = {"halted": halted, "opened": opened}
        ag["logger"] = {"events": sum(1 for _ in open(DATA / "events.jsonl")) if (DATA / "events.jsonl").exists() else 0}
        eq = EQ.update(st, "tick")
        ag["equity"] = {"equity": eq}
        st["last_tick"] = now()
        state.save(st)
        logger.event("EQUITY", f"equity ${eq:,.2f} | cash ${st['cash']:,.2f} | open {len(st['positions'])} | "
                               f"W/L {st['wins']}/{st['losses']} | tick took {now()-t0:.1f}s")
        print(f"tick #{st['ticks']}: watching {len(markets)}, signals {len(cands)}, "
              f"rug pass/fail {rc_pass}/{rc_fail}, opened {opened}, closed {closed}, equity ${eq:,.2f}")


def status_text():
    st = state.load(cfg)
    eq, open_val = EQ.compute(st)
    sb = st["start_balance"]
    ag = st["agents"]
    n = st["wins"] + st["losses"]
    wr = f"{st['wins']/n*100:.0f}%" if n else "-"
    dd = (st["peak_equity"] - eq) / st["peak_equity"] * 100
    L = []
    L.append("=" * 74)
    L.append(" KRYPTO PAPER BOT  [PAPIRPENGE - ingen rigtige penge]")
    L.append("=" * 74)
    L.append(f" Seneste tick: {fmt_ts(st['last_tick']) if st['last_tick'] else '-'}   ticks: {st['ticks']}")
    L.append(f" Equity: ${eq:,.2f}  ({(eq/sb-1)*100:+.2f}% fra ${sb:,.0f})   Cash: ${st['cash']:,.2f}   Åbent: ${open_val:,.2f}")
    L.append(f" Realiseret P/L: ${st['realized_pnl']:+,.2f}   Fees: ${st['fees_paid']:,.2f}   Drawdown: {dd:.1f}%")
    L.append(f" Handler lukket: {st['trades_closed']}   Win/Loss: {st['wins']}/{st['losses']}   Win-rate: {wr}")
    L.append("-" * 74)
    sc, rc, sz, ex = ag.get("scanner", {}), ag.get("rugcheck", {}), ag.get("sizer", {}), ag.get("executor", {})
    L.append(f" SCANNER   ● watching {sc.get('watching', 0)} markets | {sc.get('flagged', 0)} signals | "
             f"{sc.get('new', 0)} new | {sc.get('spreads', 0)} spread flags (flags only)")
    L.append(f" RUGCHECK  ● last tick: {rc.get('passed', 0)} pass / {rc.get('failed', 0)} fail")
    L.append(f" SIZER     ● max {cfg.max_position_pct}% eq/pos, {cfg.max_total_exposure_pct}% total, risk {cfg.risk_per_trade_pct}%/trade"
             + (f"  HALTED: {sz['halted']}" if sz.get("halted") else ""))
    L.append(f" EXECUTOR  ● {len(st['positions'])} open | slippage cap {cfg.max_slippage_pct}% | fee {cfg.fee_pct}%/side")
    L.append(f" LOGGER    ● {ag.get('logger', {}).get('events', 0)} events | data/log.txt, trades.jsonl")
    L.append(f" EQUITY    ● ${eq:,.2f} | peak ${st['peak_equity']:,.2f}")
    L.append("-" * 74)
    L.append(" ÅBNE POSITIONER")
    if not st["positions"]:
        L.append("   (ingen)")
    for p in st["positions"]:
        pnl = (p["last_price"] / p["entry_price"] - 1) * 100
        age = (now() - p["opened"]) / 60
        L.append(f"   #{p['id']:<3}{p['symbol'][:10]:<11}{p['chain']:<8}${p['size_usd']:>7.2f}  "
                 f"entry {p['entry_price']:.6g} now {p['last_price']:.6g} ({pnl:+.1f}%)  {age:.0f}m")
        L.append(f"        SL {p['sl']:.6g}  TP {p['tp']:.6g} | {p['entry_reason']}")
    L.append("-" * 74)
    L.append(" SENESTE HANDLER")
    tr = read_trades(8)
    if not tr:
        L.append("   (ingen)")
    for r in tr:
        if r["type"] == "open":
            L.append(f"   {r['time'][5:16]} OPEN  {r['symbol']:<10} ${r['size_usd']:.2f}  {r['reason'][:48]}")
        else:
            L.append(f"   {r['time'][5:16]} CLOSE {r['symbol']:<10} {r['pnl_usd']:+.2f} ({r['pnl_r']:+.2f}R)  {r['reason'][:40]}")
    L.append("=" * 74)
    return "\n".join(L)


def read_trades(n=10):
    p = DATA / "trades.jsonl"
    if not p.exists():
        return []
    rows = [json.loads(x) for x in p.read_text().splitlines() if x.strip()]
    return rows[-n:]


def check():
    ok = True
    for name, fn in (("DexScreener profiles/boosts", lambda: len(D.dex_discovery())),
                     ("DexScreener tokens", lambda: len(D.dex_tokens("solana", ["So11111111111111111111111111111111111111112"]))),
                     ("RugCheck.xyz (Solana)", lambda: D.rugcheck_summary("So11111111111111111111111111111111111111112").get("score_normalised")),
                     ("GoPlus (EVM)", lambda: bool(D.goplus("base", "0x4200000000000000000000000000000000000006"))),
                     ("CoinGecko ping", lambda: D.coingecko_ping())):
        try:
            print(f"OK   {name}: {fn()}")
        except Exception as e:  # noqa
            ok = False
            print(f"FAIL {name}: {e}")
    return ok


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "tick":
        tick()
        try:
            from krypto import dashboard
            dashboard.render(cfg)
        except Exception as e:  # noqa
            print("dashboard skipped:", e)
    elif cmd == "status":
        print(status_text())
    elif cmd == "dashboard":
        from krypto import dashboard
        print(dashboard.render(cfg))
    elif cmd == "trades":
        for r in read_trades(int(sys.argv[2]) if len(sys.argv) > 2 else 10):
            print(json.dumps(r))
    elif cmd == "reset":
        if DATA.exists():
            dst = DATA.parent / f"{DATA.name}-archive-{time.strftime('%Y%m%d-%H%M%S')}"
            shutil.move(str(DATA), str(dst))
            print("archived to", dst)
        print("fresh state: $%.0f paper" % cfg.start_balance)
    elif cmd == "check":
        sys.exit(0 if check() else 1)
    elif cmd == "canvas-data":
        from krypto import canvasdata
        data, status = canvasdata.write(cfg)
        print(f"{status} lastTick={data['lastTick']} -> {DATA / 'canvas-new.txt'} (published copy: {DATA / 'canvas-old.txt'})")
    elif cmd == "canvas-mark-published":
        from krypto import canvasdata
        canvasdata.mark_published()
        print("marked published")
    elif cmd == "profile":
        name = (sys.argv[2] if len(sys.argv) > 2 else "").strip()
        src = config.ROOT / "profiles" / f"{name}.json"
        if name not in ("aggressive", "conservative") or not src.exists():
            sys.exit("usage: python bot.py profile aggressive|conservative")
        DATA.mkdir(parents=True, exist_ok=True)
        dest = DATA / "config.json"
        dest.write_text(src.read_text())
        logger.event("CONFIG", f"profile -> {name} (PAPIRPENGE, konto bevaret — intet reset)")
        print(f"active profile: {name} (wrote {dest}; paper account kept)")
        print("restart run-loop.sh so the next tick loads it, or wait if the loop starts a new process each tick.")
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
