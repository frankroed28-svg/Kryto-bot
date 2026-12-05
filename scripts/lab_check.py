"""Lab: new ideas stay inside rug gates, losers can sit out, winners keep their cash."""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["KRYPTO_DATA_DIR"] = tempfile.mkdtemp(prefix="krypto-lab-")

from krypto import config, lab  # noqa: E402
from krypto.engine import new_account  # noqa: E402

cfg = config.load()


def main():
    st = {"round": {"status": "running", "n": 1}, "accounts": {}, "knowledge": []}
    for name in ["live", *cfg.arms, "polymarket"]:
        acct = new_account(name, cfg)
        st["accounts"][name] = acct
    st["accounts"]["sweetspot"]["results"] = [8, 6, 10, 4]
    st["accounts"]["sweetspot"]["cash"] = 1040
    st["accounts"]["vild"]["results"] = [-5, -4, -6, -3]
    st["accounts"]["vild"]["cash"] = 900
    top10 = cfg.arms["vild"].top10_max
    lp = cfg.arms["vild"].lp_locked_min
    auth = cfg.arms["vild"].require_no_authority
    notes = lab.sync(st, cfg)
    assert any("Laboratoriet" in n.get("text", "") for n in st["knowledge"])
    assert notes
    assert st["strategies"]["vild"] == "Dip-mellem"
    assert cfg.arms["vild"].signal == "pullback"
    assert cfg.arms["vild"].top10_max == top10
    assert cfg.arms["vild"].lp_locked_min == lp
    assert cfg.arms["vild"].require_no_authority is auth
    assert cfg.arms["vild"].max_pos_pct <= 3.5
    assert cfg.arms["sweetspot"].max_pos_pct >= 8
    assert "sweetspot" not in st["strategies"]
    # three losing experiment closes and the book sits out
    for pct in (-4, -5, -3):
        lab.record(st, "vild", pct, "dip-mellem")
    lab.sync(st, cfg)
    assert lab.sitting_out(st, "vild")
    assert cfg.arms["vild"].max_open == 0
    assert cfg.arms["vild"].top10_max == top10
    # a winner of the same idea is allowed to grow
    st["accounts"]["trend"]["results"] = [-2, -2, -2, -2]
    lab.sync(st, cfg)
    for pct in (4, 5, 3):
        lab.record(st, "trend", pct, "dip-mellem")
    lab.sync(st, cfg)
    assert not lab.sitting_out(st, "trend")
    assert st["lab"]["runs"]["trend:dip-mellem"]["status"] == "promoted"
    assert cfg.arms["trend"].max_pos_pct > 3.5
    pm = lab.pm_overlay(st)
    assert pm.get("late") is True and pm["ask_max"] <= 0.76
    # balances were not rebuilt
    assert st["accounts"]["vild"]["cash"] == 900
    assert lab.summary(st)["tried"]
    print("lab check passed")
    print("strategies", st["strategies"])


if __name__ == "__main__":
    main()
