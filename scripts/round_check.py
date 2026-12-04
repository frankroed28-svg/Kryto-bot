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

    # two losing young trades -> a Danish note and a tighter stop, still inside the technique
    sl_before = cfg.arms["momentum"].sl_pct
    st["round"]["closes"] = [
        {"acct": "momentum", "symbol": "AAA", "pct": -12, "held": 8,
         "x": {"age_h": 0.4, "liq_k": 30, "chain": "solana"}, "ts": 1},
        {"acct": "momentum", "symbol": "BBB", "pct": -9, "held": 11,
         "x": {"age_h": 0.5, "liq_k": 28, "chain": "solana"}, "ts": 2},
    ]
    notes = rounds.share(st, cfg)
    assert notes, "expected a shared note"
    assert notes[0].startswith("Momentum:")
    assert "tab ved" in notes[0]
    assert cfg.arms["momentum"].sl_pct < sl_before
    assert cfg.arms["momentum"].lp_locked_min == 80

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
    assert st["learned"]["momentum"]["sl_pct"] == learned["sl_pct"]
    assert st["prevRound"]["n"] == 1
    assert st["prevRound"]["leaderboard"]
    print("round check passed")
    print("round 1 would run", rounds.cph(st["round"]["start"] - 24 * 3600), "->", rounds.cph(st["round"]["end"] - 24 * 3600))


if __name__ == "__main__":
    main()
