"""P4's own tests, beyond the acceptance file: protocol, inference, H1-H4 table, report."""
import subprocess

import numpy as np
import pandas as pd
import pytest
import yaml

from fts.evaluation import hypotheses as h
from fts.evaluation import protocol, report
from fts.evaluation import stats as p4


@pytest.fixture
def ecfg(cfg):
    cfg["evaluation"]["train_end"] = "2026-06-30 23:59"
    cfg["evaluation"]["holdout_category"] = "crypto"
    cfg["evaluation"]["bootstrap_reps"] = 500
    return cfg


def _log(rows):
    """Minimal trades_log from (strategy, event_id, pnl) tuples."""
    t = pd.Timestamp("2026-01-01")
    return pd.DataFrame([dict(shock_id=f"{e}-S1", strategy=s, event_id=e, category="politics",
                              entry_ts=t + pd.Timedelta(hours=i), exit_ts=t + pd.Timedelta(hours=i + 1),
                              pnl_pp=float(x), costs_pp=1.0)
                         for i, (s, e, x) in enumerate(rows)])


# ----------------------------------------------------------------- inference


def test_clustered_se_equals_naive_se_when_every_trade_is_its_own_event():
    x = pd.Series(np.random.default_rng(1).normal(size=50))
    naive = x.std(ddof=1) / np.sqrt(len(x))
    assert p4.clustered_se(x, pd.Series(range(50))) == pytest.approx(naive)


def test_clustered_se_by_hand():
    v = pd.Series([1.0, 3.0, 2.0, 6.0])
    c = pd.Series(["a", "a", "b", "b"])
    # mean 3; cluster residual sums -2 (a) and +2 (b); CR0 var = 8 / 16; CR1 x 2/1 = 1
    assert p4.clustered_se(v, c) == pytest.approx(1.0)


def test_bootstrap_is_reproducible_and_needs_clusters(ds):
    log = ds["trades_log"]
    a = p4.block_bootstrap_ci(log["pnl_pp"], log["event_id"], 300, 7)
    b = p4.block_bootstrap_ci(log["pnl_pp"], log["event_id"], 300, 7)
    assert a == b
    assert np.isnan(p4.clustered_se(pd.Series([1.0, 2.0]), pd.Series(["x", "x"])))


def test_max_drawdown_and_daily_sharpe():
    assert p4.max_drawdown(pd.Series([1.0, -3.0, 1.0, -1.0, 5.0])) == pytest.approx(3.0)
    assert p4.max_drawdown(pd.Series([-2.0, 1.0])) == pytest.approx(2.0)  # from the 0 start
    ts = pd.Series(pd.to_datetime(["2026-01-01", "2026-01-03"]))
    # days 1, 2 (no trade, counts as 0), 3
    d = pd.Series([1.0, 0.0, 1.0])
    expected = d.mean() / d.std(ddof=1) * np.sqrt(365)
    assert p4.daily_sharpe(pd.Series([1.0, 1.0]), ts) == pytest.approx(expected)


# ----------------------------------------------------------------- periods and the seal


def test_train_purges_trades_that_exit_in_the_test_period(ecfg):
    log = _log([("A", "e1", 1.0), ("A", "e2", 2.0)])
    log.loc[0, ["entry_ts", "exit_ts"]] = [pd.Timestamp("2026-06-30 22:00"), pd.Timestamp("2026-07-01 03:00")]
    tr = p4.split(log, "entry_ts", ecfg, "train")
    assert list(tr["event_id"]) == ["e2"]


def test_locked_flag_without_tag_is_still_sealed(tmp_path, ecfg):
    ecfg["evaluation"]["params_locked"] = True
    with pytest.raises(p4.SealedError, match="tag"):
        p4.check_unsealed(ecfg, root=tmp_path)  # not a git repo, so no tag


def _git_repo_with_tag(tmp_path, cfg):
    def git(*a):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=tmp_path,
                       check=True, capture_output=True)
    git("init", "-q")
    (tmp_path / "config.yaml").write_text(yaml.safe_dump(cfg))
    git("add", "config.yaml")
    git("commit", "-q", "-m", "lock")
    git("tag", "-a", p4.LOCK_TAG, "-m", "locked")


def test_unsealed_only_with_flag_tag_and_unchanged_parameters(tmp_path, ecfg):
    ecfg["evaluation"]["params_locked"] = True
    _git_repo_with_tag(tmp_path, ecfg)
    p4.check_unsealed(ecfg, root=tmp_path)  # passes
    moved = {**ecfg, "data": {**ecfg["data"], "source": "real"}}
    p4.check_unsealed(moved, root=tmp_path)  # where data lives may change
    tuned = {**ecfg, "coherence": {**ecfg["coherence"], "threshold": 0.2}}
    with pytest.raises(p4.SealedError, match="coherence"):
        p4.check_unsealed(tuned, root=tmp_path)


def test_periods_are_disjoint_and_cover_everything(tmp_path, ds, ecfg, monkeypatch):
    log = ds["trades_log"]
    te = pd.Timestamp(ecfg["evaluation"]["train_end"])
    log = log[(log["exit_ts"] <= te) | (log["entry_ts"] > te)]  # drop the purged trades
    monkeypatch.setattr(p4, "check_unsealed", lambda cfg: None)
    parts = [p4.split(log, "entry_ts", ecfg, p) for p in ("train", "test", "holdout")]
    assert sum(len(x) for x in parts) == len(log)
    assert set().union(*[set(x.index) for x in parts]) == set(log.index)


# ----------------------------------------------------------------- H1-H4


def test_hypothesis_table_on_fake_logs(ds, ecfg):
    t = h.hypothesis_table(ds["trades_log"], ecfg, n_variants=4)
    assert list(t["comparison"]) == ["A vs 0", "C vs B", "E vs A5", "E vs A", "F vs C", "F vs E"]
    h4 = t[t["hypothesis"] == "H4"]
    assert h4["p_value"].nunique() == 1 and h4["supported"].nunique() == 1
    assert (t["p_adjusted"] >= t["p_value"]).all() and (t["p_adjusted"] <= 1).all()
    e_a5 = t.set_index("comparison").loc["E vs A5"]
    assert e_a5["ci_low"] < e_a5["diff_pp"] < e_a5["ci_high"]


def test_joint_bootstrap_uses_the_shared_event_effect(ecfg):
    rng = np.random.default_rng(3)
    rows = []
    for k in range(80):
        effect = rng.normal(0, 3)
        rows += [("E", f"e{k}", 0.5 + effect + rng.normal(0, 0.5)),
                 ("A5", f"e{k}", effect + rng.normal(0, 0.5))]
    log = _log(rows)
    r = h.compare(log[log.strategy == "E"], log[log.strategy == "A5"], ecfg)
    independent = np.hypot(p4.clustered_se(log[log.strategy == "E"]["pnl_pp"], log[log.strategy == "E"]["event_id"]),
                           p4.clustered_se(log[log.strategy == "A5"]["pnl_pp"], log[log.strategy == "A5"]["event_id"]))
    assert r["se"] < independent / 3
    assert r["p_value"] < 0.001


def test_coherence_contrast_within_a5(ecfg):
    log = _log([("A5", f"e{k}", 2.0 + 0.1 * k if k < 10 else -1.0 + 0.1 * (k - 10)) for k in range(20)])
    shocks = pd.DataFrame({"shock_id": [f"e{k}-S1" for k in range(20)],
                           "cr_5": [0.0] * 10 + [0.9] * 9 + [np.nan]})
    r = h.coherence_contrast(log, shocks, ecfg)
    assert (r["n_a"], r["n_b"]) == (10, 9)
    assert r["diff_pp"] == pytest.approx(2.45 - (-0.6))


def test_cost_sensitivity_scales_costs(ds, ecfg):
    log = ds["trades_log"]
    c = h.cost_sensitivity(log, ecfg)
    a = log[log.strategy == "A"]
    assert c.loc["A", "net_1x_pp"] == pytest.approx(a["pnl_pp"].mean())
    assert c.loc["A", "net_3x_pp"] == pytest.approx(a["pnl_pp"].mean() - 2 * a["costs_pp"].mean())
    assert c.loc["A", "gross_pp"] == pytest.approx(c.loc["A", "breakeven_multiple"] * c.loc["A", "mean_cost_pp"])


# ----------------------------------------------------------------- protocol and report


def test_propose_split(ds):
    log = ds["trades_log"]
    shocks = (log.drop_duplicates("shock_id")
                 .rename(columns={"entry_ts": "t0"})[["shock_id", "event_id", "category", "t0"]]
                 .assign(cr_5=0.1))
    s = protocol.propose_split(shocks, train_frac=0.7)
    assert pd.Timestamp(s["train_end"]).strftime("%H:%M") == "23:59"
    assert s["n_shocks_train"] + s["n_shocks_test"] == len(shocks)
    assert 0.6 < s["n_shocks_train"] / len(shocks) < 0.8
    assert s["categories"]["share"].sum() == pytest.approx(1.0)


def test_report_on_synthetic_train(tmp_path, ecfg):
    tables = report.build_report(ecfg, "train", n_variants=3, out_dir=tmp_path)
    assert {"summary", "hypotheses", "costs"} == set(tables)
    for f in ("summary.csv", "hypotheses.csv", "costs.csv", "results.md", "strategies.png"):
        assert (tmp_path / f).stat().st_size > 0, f
    assert "SYNTHETIC" in (tmp_path / "results.md").read_text()
