"""P4 acceptance tests, run on the fake trade logs (so they don't wait for P3)."""
import numpy as np
import pandas as pd
import pytest

from fts.evaluation import stats as p4


@pytest.fixture
def ecfg(cfg):
    cfg["evaluation"]["train_end"] = "2026-06-30 23:59"
    cfg["evaluation"]["holdout_category"] = "crypto"
    cfg["evaluation"]["params_locked"] = False
    return cfg


def test_test_period_is_sealed_before_the_lock(ds, ecfg, call):
    with pytest.raises(p4.SealedError):
        call(p4.split, ds["trades_log"], "entry_ts", ecfg, "test")
    with pytest.raises(p4.SealedError):
        call(p4.split, ds["trades_log"], "entry_ts", ecfg, "holdout")


def test_train_split_stops_at_train_end_and_drops_holdout(ds, ecfg, call):
    tr = call(p4.split, ds["trades_log"], "entry_ts", ecfg, "train")
    assert tr["entry_ts"].max() <= pd.Timestamp("2026-06-30 23:59")
    assert "crypto" not in set(tr["category"])
    assert len(tr) > 0


def test_clustered_se_exceeds_naive_se_with_event_effects(ds, call):
    log = ds["trades_log"]
    se_c = call(p4.clustered_se, log["pnl_pp"], log["event_id"])
    se_naive = log["pnl_pp"].std(ddof=1) / np.sqrt(len(log))
    assert se_c > se_naive


def test_bootstrap_ci_contains_the_mean(ds, call):
    log = ds["trades_log"]
    lo, hi = call(p4.block_bootstrap_ci, log["pnl_pp"], log["event_id"], 500, 0)
    assert lo < log["pnl_pp"].mean() < hi


def test_summary_has_a_row_per_strategy(ds, ecfg, call):
    s = call(p4.summarize, ds["trades_log"], ecfg)
    assert set(s.index if s.index.name == "strategy" else s["strategy"]) == {"A", "A5", "B", "C", "E", "F"}
    for col in ("n_trades", "mean_pnl_pp", "se_clustered", "t_stat", "hit_rate",
                "max_drawdown_pp", "sharpe_daily"):
        assert col in s.columns, col
