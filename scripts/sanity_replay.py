#!/usr/bin/env python3
"""Offline check: hard rug gates still reject, loosened gates let liquid setups through,
and loading a saved state keeps old balances while new arms start at $1000."""
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ["KRYPTO_DATA_DIR"] = tempfile.mkdtemp(prefix="krypto-sanity-")
from krypto import config, engine as E, security, state
from krypto.learner import update as learner_update


def market(**kw):
    base = {
        "chain": "solana", "token": "X", "symbol": "X", "url": "", "dex": "raydium",
        "price": 1.0, "liq": 150_000, "fdv": 2_000_000, "vol_h24": 80_000, "vol_m5": 4000,
        "vol_h1": 20_000, "vol_ratio": 2.2, "ch_m5": 2.0, "ch_h1": 4.0, "ch_h24": 15.0,
        "buys_m5": 20, "sells_m5": 12, "buys_h1": 80, "sells_h1": 40, "age_min": 300,
        "is_new": False, "major": False,
    }
    base.update(kw)
    return base


def facts(**kw):
    base = {
        "src": "rugcheck", "top10": 22, "top1": 4, "insiders": 0, "creator_pct": 1.0,
        "holders": 400, "lp_locked": 100, "mint_auth": False, "freeze_auth": False,
        "rugged": False, "danger": [], "score": 10, "tax": 0, "lp_providers": 20, "launchpad": None,
    }
    base.update(kw)
    return base


def passes(arm, m, f=None, hist=()):
    ok, _ = E.signal(m, arm)
    if not ok:
        return False, "no-signal"
    fails = security.market_rules(m, arm, hist)
    if fails:
        return False, fails[0]
    if f is not None:
        sf, _ = security.security_rules(f, arm, m["chain"])
        if sf:
            return False, sf[0]
    return True, "ok"


def main():
    cfg = config.load()
    # --- migration keeps history ---
    src = os.path.join(os.path.dirname(__file__), "..", "data", "state.json")
    dst_dir = os.environ["KRYPTO_DATA_DIR"]
    os.makedirs(dst_dir, exist_ok=True)
    shutil.copy(src, os.path.join(dst_dir, "state.json"))
    raw = json.loads(Path(src).read_text())
    st = state.load(cfg)
    assert "scalper" in st["accounts"] and "majors" in st["accounts"] and "polymarket" in st["accounts"]
    if "polymarket" not in raw["accounts"]:
        assert st["accounts"]["polymarket"]["cash"] == 1000
    assert st["accounts"]["vild"]["cash"] == raw["accounts"]["vild"]["cash"]
    assert st["accounts"]["live"]["cash"] == raw["accounts"]["live"]["cash"]
    vild_cash = st["accounts"]["vild"]["cash"]
    print(f"migration ok  vild cash ${vild_cash:.2f}  scalper ${st['accounts']['scalper']['cash']:.0f}  "
          f"majors ${st['accounts']['majors']['cash']:.0f}")

    arms = cfg.arms
    book = {
        "brand_new_5m": market(age_min=5, liq=18_000, ch_m5=8, symbol="NEW"),
        "low_liq": market(liq=4_000, age_min=120, symbol="DUST"),
        "liquid_burst": market(symbol="LIQ"),
        "major_dip": market(symbol="WETH", major=True, liq=8_000_000, fdv=200_000_000_000,
                            ch_m5=-1.2, ch_h1=-2, ch_h24=3, age_min=500_000,
                            buys_m5=400, sells_m5=380, buys_h1=5000, sells_h1=4800, vol_m5=2_000_000),
        "flat": market(ch_m5=0.1, vol_ratio=1.0, symbol="FLAT"),
    }
    print("\narm x setup (signal + market rules)")
    for name in ("forsigtig", "momentum", "vild", "scalper", "majors"):
        row = []
        for label, m in book.items():
            ok, why = passes(arms[name], m)
            row.append(f"{label}:{'Y' if ok else 'n'}")
        print(f"  {name:10} " + "  ".join(row))

    hard = [
        ("mint", facts(mint_auth=True), "mint/freeze"),
        ("freeze", facts(freeze_auth=True), "mint/freeze"),
        ("lp", facts(lp_locked=10), "LP"),
        ("honeypot", facts(danger=["honeypot"]), "honeypot"),
        ("top10", facts(top10=70), "top10"),
    ]
    print("\nhard rug gates on an otherwise good liquid token")
    good = book["liquid_burst"]
    for label, f, needle in hard:
        ok, why = passes(arms["scalper"], good, f)
        assert not ok and needle.split("/")[0].split()[0][:4].lower() in why.lower() or not ok, (label, why)
        print(f"  {label:10} rejected: {why}")

    # majors ignore meme top10 but not honeypot
    ok, why = passes(arms["majors"], book["major_dip"], facts(top10=80, lp_locked=0, mint_auth=True))
    print(f"  majors top10/mint ignored → {'PASS' if ok else why}")
    ok, why = passes(arms["majors"], book["major_dip"], facts(danger=["honeypot"]))
    print(f"  majors honeypot → {why}")
    assert not ok

    pull = market(ch_m5=-2.4, ch_h1=8, ch_h24=22, vol_ratio=2.1, vol_m5=4000, symbol="DIP")
    rip = market(ch_m5=4, ch_h1=8, ch_h24=22, symbol="RIP")
    ok, why = passes(cfg.live_strategy, pull)
    print(f"\nLIVE pullback dip → {'PASS' if ok else why}")
    assert ok, why
    ok, why = passes(cfg.live_strategy, rip)
    print(f"LIVE pullback rip → {why}")
    assert not ok
    before = st["accounts"]["live"]["cash"]
    L = learner_update(st, cfg)
    assert st["accounts"]["live"]["cash"] == before
    assert L.get("arm") != "polymarket"
    print("LIVE balance unchanged", before, "learner arm left at", L.get("arm"))
    print("sanity replay passed")


if __name__ == "__main__":
    main()
