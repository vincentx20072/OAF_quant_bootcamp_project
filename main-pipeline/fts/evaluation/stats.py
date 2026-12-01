"""P4 — Evaluation. Owner: P4. Train/test protocol and statistics.

Done = main-pipeline/tests/acceptance/test_p4_evaluation.py passes on the fake trade logs.

Periods (E1). The three periods are disjoint:
- train:   ts <= train_end, hold-out category removed, and rows whose outcome is only
           known after train_end (exit_ts or t_end past the cut) purged, so no training
           label is computed from test-period prices.
- test:    ts > train_end, hold-out category removed. Sealed.
- holdout: every row of the hold-out category, any date. Sealed.

Sealed means: evaluation.params_locked is true, the git tag ``params-locked`` exists, and
the parameters passed in ``cfg`` are the same as config.yaml at that tag (so nobody can
re-tune after opening the test set).

Statistics (E3). Shocks in the same event are not independent, so every standard error
and interval is clustered by event_id. Units are percentage points per share (pp).
"""
from __future__ import annotations

import math
import subprocess
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from ..io import ROOT

LOCK_TAG = "params-locked"
# Columns that hold the time a row's outcome becomes known. A training row whose outcome
# is only known after train_end would leak test-period prices into training.
OUTCOME_TIME_COLS = ("exit_ts", "t_end")
# Config sections that are not parameters (where data lives), so may differ after the lock.
NON_PARAM_SECTIONS = ("data",)
DAYS_PER_YEAR = 365  # prediction markets trade every calendar day


class SealedError(PermissionError):
    """Raised on any attempt to read test-period rows before the parameters are locked."""


# --------------------------------------------------------------------------- E1: periods


def _git(args: list[str], root: Path) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)


def lock_tag_exists(root: Path = ROOT) -> bool:
    r = _git(["tag", "--list", LOCK_TAG], root)
    return r.returncode == 0 and r.stdout.strip() == LOCK_TAG


def locked_config(root: Path = ROOT) -> dict:
    """config.yaml as it was at the params-locked tag."""
    r = _git(["show", f"{LOCK_TAG}:config.yaml"], root)
    if r.returncode != 0:
        raise SealedError(f"cannot read config.yaml at tag {LOCK_TAG}: {r.stderr.strip()}")
    return yaml.safe_load(r.stdout)


def _params(cfg: dict) -> dict:
    return {k: v for k, v in cfg.items() if k not in NON_PARAM_SECTIONS}


def check_unsealed(cfg: dict, root: Path = ROOT) -> None:
    """Raise SealedError unless the test set may be opened with these parameters."""
    if not cfg["evaluation"].get("params_locked"):
        raise SealedError("test set is sealed: evaluation.params_locked is false (gate G3)")
    if not lock_tag_exists(root):
        raise SealedError(f"test set is sealed: git tag {LOCK_TAG!r} does not exist")
    at_lock = locked_config(root)
    if _params(cfg) != _params(at_lock):
        changed = sorted(k for k in set(_params(cfg)) | set(_params(at_lock))
                         if cfg.get(k) != at_lock.get(k))
        raise SealedError(f"parameters changed since tag {LOCK_TAG}: sections {changed}")


def _train_end(cfg: dict) -> pd.Timestamp:
    te = cfg["evaluation"].get("train_end")
    if te is None:
        raise ValueError("evaluation.train_end is not set (task E1)")
    return pd.Timestamp(te)


def split(df: pd.DataFrame, ts_col: str, cfg: dict, period: str) -> pd.DataFrame:
    """E1. period: "train" (ts <= evaluation.train_end, excluding the hold-out category),
    "test" (ts > train_end; only if evaluation.params_locked is true AND the git tag
    params-locked exists, otherwise raise SealedError), or "holdout" (the hold-out
    category, same seal as test)."""
    if period not in ("train", "test", "holdout"):
        raise ValueError(f"period must be train, test or holdout, got {period!r}")
    if period != "train":
        check_unsealed(cfg)  # before touching any rows
    train_end = _train_end(cfg)
    holdout = cfg["evaluation"].get("holdout_category")
    if holdout is not None and "category" not in df.columns:
        raise ValueError("a hold-out category is set but the table has no 'category' column")
    in_holdout = (df["category"] == holdout) if holdout is not None else pd.Series(False, index=df.index)

    if period == "holdout":
        if holdout is None:
            raise ValueError("evaluation.holdout_category is not set (task E1)")
        return df[in_holdout].copy()
    if period == "test":
        return df[(df[ts_col] > train_end) & ~in_holdout].copy()

    keep = (df[ts_col] <= train_end) & ~in_holdout
    for col in OUTCOME_TIME_COLS:
        if col in df.columns and col != ts_col:
            keep &= ~(df[col] > train_end)  # NaT (unknown) is kept
    return df[keep].copy()


# --------------------------------------------------------------------------- E3: inference


def _clean(values: pd.Series, clusters: pd.Series) -> tuple[np.ndarray, np.ndarray]:
    v = pd.Series(np.asarray(values, dtype=float))
    c = pd.Series(np.asarray(clusters))
    ok = v.notna().to_numpy() & c.notna().to_numpy()
    return v.to_numpy()[ok], c.to_numpy()[ok]


def clustered_se(values: pd.Series, clusters: pd.Series) -> float:
    """E3. Standard error of the mean, clustered by event.

    CR1: the CR0 sandwich sum_g (sum of residuals in g)^2 / n^2, times G / (G - 1) so a
    handful of events does not understate the error. NaN with fewer than 2 clusters.
    """
    v, c = _clean(values, clusters)
    n = v.size
    if n == 0:
        return float("nan")
    resid = pd.Series(v - v.mean())
    by_cluster = resid.groupby(c).sum().to_numpy()
    g = by_cluster.size
    if g < 2:
        return float("nan")
    var = (by_cluster ** 2).sum() / n ** 2 * g / (g - 1)
    return float(math.sqrt(var))


def _cluster_draws(groups: list[tuple[np.ndarray, np.ndarray]], all_clusters: np.ndarray,
                   reps: int, seed: int) -> list[np.ndarray]:
    """Resample whole clusters (shared across groups, so comparisons keep their correlation).

    groups: (values, clusters) pairs. Returns, per group, ``reps`` bootstrap means.
    """
    rng = np.random.default_rng(seed)
    g = all_clusters.size
    idx = rng.integers(0, g, size=(reps, g))
    counts = np.zeros((reps, g))
    np.add.at(counts, (np.repeat(np.arange(reps), g), idx.ravel()), 1.0)  # times each cluster drawn
    pos = {k: i for i, k in enumerate(all_clusters)}
    out = []
    for v, c in groups:
        sums, ns = np.zeros(g), np.zeros(g)
        np.add.at(sums, [pos[k] for k in c], v)
        np.add.at(ns, [pos[k] for k in c], 1.0)
        with np.errstate(invalid="ignore", divide="ignore"):
            out.append((counts @ sums) / (counts @ ns))  # NaN if a draw has no trades in the group
    return out


def block_bootstrap_ci(values: pd.Series, clusters: pd.Series, reps: int, seed: int,
                       level: float = 0.95) -> tuple[float, float]:
    """E3. CI for the mean, resampling whole clusters (events) with replacement (percentile)."""
    v, c = _clean(values, clusters)
    if v.size == 0:
        return float("nan"), float("nan")
    (means,) = _cluster_draws([(v, c)], np.unique(c), reps, seed)
    a = (1 - level) / 2
    lo, hi = np.nanquantile(means, [a, 1 - a])
    return float(lo), float(hi)


def max_drawdown(pnl: pd.Series) -> float:
    """Largest fall of cumulative P&L from its running peak (the peak includes the 0 start). >= 0."""
    cum = pnl.cumsum().to_numpy()
    if cum.size == 0:
        return float("nan")
    peak = np.maximum.accumulate(np.concatenate([[0.0], cum]))[1:]
    return float((peak - cum).max())


def daily_sharpe(pnl: pd.Series, ts: pd.Series) -> float:
    """Annualised Sharpe of daily P&L (booked on exit day), counting days with no trade as 0."""
    daily = pd.Series(np.asarray(pnl, dtype=float), index=pd.DatetimeIndex(ts).normalize())
    daily = daily.groupby(level=0).sum()
    if daily.empty:
        return float("nan")
    daily = daily.reindex(pd.date_range(daily.index.min(), daily.index.max(), freq="D"), fill_value=0.0)
    sd = daily.std(ddof=1)
    if daily.size < 2 or not sd > 0:
        return float("nan")
    return float(daily.mean() / sd * math.sqrt(DAYS_PER_YEAR))


def _norm_p_two_sided(t: float) -> float:
    return float(math.erfc(abs(t) / math.sqrt(2))) if np.isfinite(t) else float("nan")


SUMMARY_COLUMNS = ["n_trades", "n_events", "mean_pnl_pp", "se_clustered", "t_stat", "p_value",
                   "ci_low", "ci_high", "hit_rate", "total_pnl_pp", "max_drawdown_pp", "sharpe_daily"]


def summarize_one(log: pd.DataFrame, cfg: dict) -> dict:
    """Summary statistics for one set of trades (one strategy)."""
    ev = cfg["evaluation"]
    log = log.sort_values("exit_ts", kind="stable")
    pnl = log["pnl_pp"].astype(float)
    mean = float(pnl.mean()) if len(pnl) else float("nan")
    se = clustered_se(pnl, log["event_id"])
    t = mean / se if se and np.isfinite(se) and se > 0 else float("nan")
    lo, hi = block_bootstrap_ci(pnl, log["event_id"], ev["bootstrap_reps"], ev["seed"])
    return dict(
        n_trades=int(len(log)), n_events=int(log["event_id"].nunique()),
        mean_pnl_pp=mean, se_clustered=se, t_stat=t, p_value=_norm_p_two_sided(t),
        ci_low=lo, ci_high=hi,
        hit_rate=float((pnl > 0).mean()) if len(pnl) else float("nan"),
        total_pnl_pp=float(pnl.sum()),
        max_drawdown_pp=max_drawdown(pnl),
        sharpe_daily=daily_sharpe(pnl, log["exit_ts"]),
    )


def summarize(trades_log: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    """E3. One row per strategy with columns: n_trades, mean_pnl_pp, se_clustered, t_stat,
    ci_low, ci_high, hit_rate, max_drawdown_pp, sharpe_daily (plus n_events, p_value,
    total_pnl_pp). Index: strategy. Split the log first; this function does not."""
    rows = {s: summarize_one(g, cfg) for s, g in trades_log.groupby("strategy", sort=True)}
    out = pd.DataFrame.from_dict(rows, orient="index", columns=SUMMARY_COLUMNS)
    out.index.name = "strategy"
    return out
