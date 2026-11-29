"""P4 — Evaluation. Owner: P4. Train/test protocol and statistics.

Done = tests/acceptance/test_p4_evaluation.py passes on the fake trade logs.
"""
from __future__ import annotations

import pandas as pd


class SealedError(PermissionError):
    """Raised on any attempt to read test-period rows before the parameters are locked."""


def split(df: pd.DataFrame, ts_col: str, cfg: dict, period: str) -> pd.DataFrame:
    """E1. period: "train" (ts <= evaluation.train_end, excluding the hold-out category),
    "test" (ts > train_end; only if evaluation.params_locked is true AND the git tag
    params-locked exists, otherwise raise SealedError), or "holdout" (the hold-out
    category, same seal as test)."""
    raise NotImplementedError


def clustered_se(values: pd.Series, clusters: pd.Series) -> float:
    """E3. Standard error of the mean, clustered by event (CR0 sandwich is fine)."""
    raise NotImplementedError


def block_bootstrap_ci(values: pd.Series, clusters: pd.Series, reps: int, seed: int,
                       level: float = 0.95) -> tuple[float, float]:
    """E3. CI for the mean, resampling whole clusters (events) with replacement."""
    raise NotImplementedError


def summarize(trades_log: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    """E3. One row per strategy with columns: n_trades, mean_pnl_pp, se_clustered, t_stat,
    ci_low, ci_high, hit_rate, max_drawdown_pp, sharpe_daily."""
    raise NotImplementedError
