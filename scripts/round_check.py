"""Offline checks for the 24h round: fresh books, shared notes, rug gates, next round."""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["KRYPTO_DATA_DIR"] = tempfile.mkdtemp(prefix="krypto-round-")

from krypto import config, rounds, state  # noqa: E402
from krypto.engine import equity  # noqa: E402

cfg = config.load()


def main():
    st = state.new_state(cfg)
    st["accounts"]["live"]["cash"] = 867
    st["accounts"]["live"]["wins"] = 4
    st["learner"] = {"changes": [{"ts": 1, "msg": "gammel"}], "blocked": {"x": 1}}
    rounds.begin_round(st, cfg, keep_learning=False)
    assert st["round"]["n"] == 1
    assert st["round"]["end"] - st["round"]["start"] == 24 * 3600
    for name, acct in st["accounts"].items():
        assert acct["cash"] == 1000, name
        assert acct["positions"] == []
        assert acct["wins"] == 0 and acct["losses"] == 0
        assert equity(acct) == 1000
    assert st["learner"]["changes"] == []
    assert st["knowledge"] == []

    # rug knobs are not tunable, even if a note tries to store them
    st["learned"] = {"forsigtig": {"lp_locked_min": 0, "top10_max": 90, "require_no_authority": False, "sl_pct": 5}}
    before_lp = cfg.arms["forsigtig"].lp_locked_min
    before_top = cfg.arms["forsigtig"].top10_max
    before_auth = cfg.arms["forsigtig"].require_no_authority
    rounds.apply_learned(cfg, st)
    assert cfg.arms["forsigtig"].lp_locked_min == before_lp == 80
    assert cfg.arms["forsigtig"].top10_max == before_top
    assert cfg.arms["forsigtig"].require_no_authority is before_auth is True
    assert "lp_locked_min" not in st["learned"]["forsigtig"]
    assert st["learned"]["forsigtig"]["sl_pct"] == 5

    # a loser speaks, moves toward the leader, and cannot loosen the rug gates
    st["accounts"]["sweetspot"]["cash"] = 1120
    st["accounts"]["momentum"]["cash"] = 900
    st["accounts"]["momentum"]["results"] = [-8, -6, -9]
    st["accounts"]["momentum"]["wins"] = 0
    st["accounts"]["momentum"]["losses"] = 3
    st["learned"]["majors"] = {"time_stop_min": 20, "max_pos_pct": 14}
    rounds.apply_learned(cfg, st)
    rounds.apply_structural(cfg)
    assert cfg.arms["majors"].time_stop_min >= 75
    assert cfg.arms["majors"].max_open <= 2
    assert cfg.arms["majors"].lp_locked_min == 0 or cfg.arms["majors"].rug_mode == "major"
    notes = rounds.share(st, cfg)
    mom = [n for n in notes if n.startswith("Momentum:")]
    assert mom and ("størrelse" in mom[0] or "reparation" in mom[0]), notes
    assert cfg.arms["momentum"].lp_locked_min == 80
    assert cfg.arms["momentum"].max_pos_pct <= 8
    again = rounds.share(st, cfg)
    assert again == [] or all("Momentum:" not in n for n in again)
    # three fresh losses call the council before the half hour is up
    st["accounts"]["scalper"]["cash"] = 940
    st["accounts"]["scalper"]["results"] = [-2, -2, -3]
    st["accounts"]["scalper"]["wins"] = 0
    st["accounts"]["scalper"]["losses"] = 3
    streak = rounds.council(st, cfg)
    assert any(n.startswith("Scalping:") for n in streak), streak
    # deep loser is in repair and only takes a clean setup
    st["accounts"]["majors"]["cash"] = 780
    st["round"]["councilTs"] = 0
    rounds.council(st, cfg)
    assert "majors" in st.get("repair", {})
    assert rounds.repair_blocks(st, "majors", {"ch_m5": -0.4}, cfg.arms["majors"])
    assert not rounds.repair_blocks(st, "majors", {"ch_m5": -2.0}, cfg.arms["majors"])
    limits = rounds.pm_limits({"repair": {"polymarket": {"n": 0}}})
    assert limits["ask_min"] >= 0.66 and limits["max_open"] <= 2
    from krypto.polymarket import _settle
    from krypto.state import now as ts
    book = {"name": "polymarket", "cash": 100.0, "positions": [], "wins": 0, "losses": 0,
            "realized_pnl": 0.0, "results": [], "trades_closed": 0, "fees_paid": 0.0, "next_id": 2}
    pos = {"id": 1, "qty": 10, "cost": 6.6, "entry_price": 0.66, "opened": ts(), "symbol": "BTC 15m Up",
           "entry_slip": 0, "url": ""}
    book["positions"] = [pos]
    won = _settle(book, pos, True, "test")
    assert abs(won - 3.4) < 0.05, won
    pos2 = {"id": 2, "qty": 10, "cost": 6.6, "entry_price": 0.66, "opened": ts(), "symbol": "BTC 15m Down",
            "entry_slip": 0, "url": ""}
    book["positions"] = [pos2]
    lost = _settle(book, pos2, False, "test")
    assert abs(lost + 6.6) < 0.05, lost

    # clock done -> pause, summary on disk, books NOT wiped (that is the score)
    st["round"]["end"] = 1
    assert rounds.prepare(st, cfg) == "end"
    st["accounts"]["vild"]["cash"] = 1100
    summary = rounds.finish(st, cfg)
    assert st["control"]["paused"] is True
    assert st["control"]["reason"] == "runde slut"
    assert st["round"]["status"] == "finished"
    path = Path(os.environ["KRYPTO_DATA_DIR"]) / "rounds" / "round-1.json"
    assert path.exists()
    assert summary["accounts"]["vild"]["equity"] == 1100
    assert rounds.prepare(st, cfg) == "idle"

    # start keeps the learning and opens round 2 at $1000
    learned = dict(st["learned"]["momentum"])
    rounds.begin_round(st, cfg, keep_learning=True)
    assert st["round"]["n"] == 2
    assert st["round"]["status"] == "running"
    assert st["accounts"]["vild"]["cash"] == 1000
    assert st["learned"]["momentum"] == learned
    assert learned, "council should have stored a momentum tweak"
    assert st["prevRound"]["n"] == 1
    assert st["prevRound"]["leaderboard"]
    print("round check passed")
    print("round 1 would run", rounds.cph(st["round"]["start"] - 24 * 3600), "->", rounds.cph(st["round"]["end"] - 24 * 3600))


if __name__ == "__main__":
    main()
