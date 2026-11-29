"""Trades -> one-minute bars in outcome-0 probability space.

Columns (index = epoch minute):
    p         last trade price in the minute, forward-filled
    last_dir  direction of that last trade (+1 = taker bought Yes / hit ask, -1 = hit bid), forward-filled
    usd       USD traded in the minute
    buy_usd   USD of taker trades pushing p up
    sell_usd  USD of taker trades pushing p down
    n         number of trades
    spread    rolling estimate of the quoted bid-ask spread (see estimate_spread)

There is no historical order book on Polymarket's public APIs, so the spread
is inferred from trades: a taker buy prints at the ask, a taker sell at the
bid, so (last buy price - last sell price) while both are fresh approximates
the spread. Fast moves inflate this, which makes the estimate conservative
exactly when it matters (during shocks).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .config import ExecConfig


def _last_per_minute(idx: np.ndarray, vals: np.ndarray, n: int) -> np.ndarray:
    """Value of the last observation in each minute (idx must be sorted); NaN where none."""
    out = np.full(n, np.nan)
    if len(idx) == 0:
        return out
    last = np.r_[idx[1:] != idx[:-1], True]
    out[idx[last]] = vals[last]
    return out


def _ffill_with_age(x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Forward-fill NaNs; also return minutes since the last real observation (inf before the first)."""
    n = len(x)
    has = ~np.isnan(x)
    pos = np.where(has, np.arange(n), -1)
    pos = np.maximum.accumulate(pos)
    filled = np.where(pos >= 0, x[np.clip(pos, 0, None)], np.nan)
    age = np.where(pos >= 0, np.arange(n) - pos, np.inf)
    return filled, age


def make_bars(tr: pd.DataFrame, end_minute: int | None = None,
              ex: ExecConfig | None = None) -> pd.DataFrame:
    ex = ex or ExecConfig()
    m = (tr["ts"].to_numpy() // 60).astype(np.int64)
    m0 = int(m.min())
    m1 = int(max(m.max(), end_minute if end_minute is not None else m.max()))
    n = m1 - m0 + 1
    idx = m - m0
    p = tr["p"].to_numpy(dtype=float)
    d = tr["dir"].to_numpy()
    usd = tr["usd"].to_numpy(dtype=float)

    bars = pd.DataFrame(index=pd.RangeIndex(m0, m1 + 1, name="minute"))
    bars["usd"] = np.bincount(idx, weights=usd, minlength=n)
    bars["buy_usd"] = np.bincount(idx, weights=usd * (d == 1), minlength=n)
    bars["sell_usd"] = np.bincount(idx, weights=usd * (d == -1), minlength=n)
    bars["n"] = np.bincount(idx, minlength=n)

    bars["p"], _ = _ffill_with_age(_last_per_minute(idx, p, n))
    bars["last_dir"], _ = _ffill_with_age(_last_per_minute(idx, d.astype(float), n))

    up = d == 1
    ask, ask_age = _ffill_with_age(_last_per_minute(idx[up], p[up], n))
    bid, bid_age = _ffill_with_age(_last_per_minute(idx[~up], p[~up], n))
    bars["spread"] = estimate_spread(ask, ask_age, bid, bid_age, ex)
    return bars


def estimate_spread(ask, ask_age, bid, bid_age, ex: ExecConfig) -> np.ndarray:
    fresh = (ask_age <= ex.quote_fresh_min) & (bid_age <= ex.quote_fresh_min)
    obs = np.where(fresh, ask - bid, np.nan)
    obs = np.where(obs > 0, obs, np.nan)           # crossed = price moved through; uninformative
    s = (pd.Series(obs).rolling(ex.spread_lookback_min, min_periods=1).median()
         .ffill().fillna(ex.default_spread).to_numpy())
    return np.clip(s, ex.min_spread, ex.max_spread)


def execution_prices(p, last_dir, spread, ex: ExecConfig) -> tuple[np.ndarray, np.ndarray]:
    """(ask, bid) we could trade at. The last print sits on one side of the book; the other side is one spread away."""
    ask = p + spread * (last_dir == -1) + ex.slippage
    bid = p - spread * (last_dir == 1) - ex.slippage
    return np.clip(ask, 0.001, 0.999), np.clip(bid, 0.001, 0.999)
