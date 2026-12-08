import importlib.util
import json
import pathlib
import time

import pytest

spec = importlib.util.spec_from_file_location("v2bot", pathlib.Path(__file__).with_name("bot.py"))
B = importlib.util.module_from_spec(spec)
spec.loader.exec_module(B)
MINT = "M1nt"


def pair(price=1.0, liq=50000, vol5=7000, **kw):
    return {"chainId": "solana", "pairAddress": "P", "baseToken": {"address": MINT, "symbol": "A|<b>"},
            "quoteToken": {"symbol": "SOL"}, "priceUsd": str(price), "liquidity": {"usd": liq},
            "volume": {"m5": vol5, "h1": vol5 + 11000}, "priceChange": {"m5": 10}, "pairCreatedAt": (time.time() - 7200) * 1000,
            "txns": {"m5": {"buys": 30, "sells": 10}, "h1": {"buys": 200, "sells": 100}}, **kw}


def report(**kw):
    return {"token": {"supply": 1000}, "creatorBalance": 0, "score_normalised": 1, "risks": [],
            "topHolders": [{"owner": "pool", "pct": 60}, {"owner": "x", "pct": 5}],
            "markets": [{"pubkey": "P", "liquidityAAccount": {"owner": "pool"}, "lp": {"lpLockedPct": 100}}], **kw}


@pytest.fixture
def world(monkeypatch, tmp_path):
    w = {"pair": pair(), "report": report(), "boost": 10}

    def get(url, **kw):
        if "/tokens/v1/" in url:
            return [w["pair"]] if w["pair"] else []
        if "boosts" in url:
            return [{"chainId": "solana", "tokenAddress": MINT, "totalAmount": w["boost"]}]
        if url.endswith("/report"):
            if w["report"] is None:
                raise RuntimeError("nede")
            return w["report"]
        return {"data": [], "pairs": []} if "gecko" in url or "search" in url else []
    monkeypatch.setattr(B, "get", get)
    monkeypatch.setattr(B, "DATA", tmp_path)
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    w["bot"] = B.Bot(B.new_state("t"))
    return w


def spike(w):
    """Første runde lærer boost-niveauet, anden runde ser et nyt boost."""
    w["bot"].tick()
    assert not w["bot"].st["pos"]
    w["boost"] += 10
    w["bot"].last_disc = 0
    w["bot"].tick()


def test_attention_plus_volume_buys_then_second_attention_sells(world):
    spike(world)
    st = world["bot"].st
    assert st["pos"][MINT]["setup"] == "kol" and st["pos"][MINT]["cost"] == pytest.approx(66)
    world["pair"], world["boost"] = pair(price=1.2), world["boost"] + 10
    world["bot"].last_disc = 0
    world["bot"].tick()
    assert st["closed"][0]["pnl"] > 0 and "omtale" in st["closed"][0]["why"]
    assert st["cash"] == pytest.approx(120 + st["closed"][0]["pnl"], abs=0.01)


def test_flat_round_trip_costs_money(world):
    spike(world)
    world["bot"].finish()
    assert world["bot"].st["closed"][0]["pnl"] < -1.5


def test_stop_fills_at_real_price_not_at_minus_12(world):
    spike(world)
    world["pair"] = pair(price=0.5)
    world["bot"].tick()
    assert world["bot"].st["closed"][0]["pnl"] < -30


def test_vanished_pool_is_total_loss(world):
    spike(world)
    world["pair"] = None
    world["bot"].st["pos"][MINT]["quote_ts"] -= 700
    world["bot"].tick()
    assert world["bot"].st["closed"][0]["pnl"] == pytest.approx(-66)


def test_partial_profit_then_trailing_stop(world):
    spike(world)
    world["bot"].st["attention"] = {}
    world["pair"] = pair(price=1.3)
    world["bot"].tick()
    assert world["bot"].st["pos"][MINT]["tp"]
    world["pair"] = pair(price=1.1)
    world["bot"].tick()
    assert world["bot"].st["closed"][0]["why"] == "trailing stop" and world["bot"].st["closed"][0]["pnl"] > 0


@pytest.mark.parametrize("bad", [None, report(mintAuthority="x"), report(creatorBalance=200), report(rugged=True),
                                 report(risks=[{"name": "Honeypot", "level": "danger"}]), report(topHolders=[]),
                                 report(markets=[{"pubkey": "P", "lp": {"lpLockedPct": 0}}])])
def test_unsafe_or_unknown_is_never_bought(world, bad):
    world["report"] = bad
    spike(world)
    assert not world["bot"].st["pos"] and world["bot"].st["cash"] == 120


def test_trades_parsing_big_buyers_and_dip():
    t = time.time()

    def tr(i, price, usd, who, buy=True, ago=3000):
        stamp = B.datetime.fromtimestamp(t - ago + i, B.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        a = {"block_timestamp": stamp, "tx_from_address": who, "volume_in_usd": str(usd)}
        a.update({"to_token_address": MINT, "price_to_in_usd": price} if buy else
                 {"from_token_address": MINT, "price_from_in_usd": price})
        return {"attributes": a}
    rows = [tr(i, 1.0, 50, "a") for i in range(10)] + [tr(20 + i, 0.5, 50, "b", False) for i in range(25)]
    rows += [tr(i, 0.7, 600, f"w{i}", ago=60) for i in range(4)] + [tr(9, 0.7, 600, "w3", False, ago=60)]
    trades = B.parse_trades({"data": rows}, MINT)
    assert len(trades) == 40 and B.big_buyers(trades, t) == 3
    assert B.dip_reclaim(trades, 0.8) and not B.dip_reclaim(trades, 0.45)


def test_run_survives_restart_and_files_are_clean(world, monkeypatch, tmp_path):
    monkeypatch.setenv("GITHUB_RUN_ID", "7")
    monkeypatch.setitem(B.CFG, "tick_sec", 0.05)
    B.run(0.3, False, False)
    first = json.loads((tmp_path / "state.json").read_text())
    B.run(0.3, True, False)
    second = json.loads((tmp_path / "state.json").read_text())
    assert second["start"] == first["start"] and second["ticks"] > first["ticks"] and second["status"] == "slut"
    assert len((tmp_path / "nights.jsonl").read_text().splitlines()) == 1
    assert "<b>" not in (tmp_path / "STATUS.md").read_text() + (tmp_path / "dashboard.json").read_text()
