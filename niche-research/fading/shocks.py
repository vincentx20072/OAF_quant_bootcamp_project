"""Shock detection and per-shock features.

A shock is detected at the first minute t where the last-trade price is at
least `threshold` away from its extreme over the previous `window_min` minutes
(i.e. it moved >10pp within an hour), subject to volume / price-range filters.
Detection only uses data up to the end of minute t.

Per-shock features used later:
    direction      +1 up-shock, -1 down-shock
    p_pre, p0      price at shock start and at detection
    magnitude      |p0 - p_pre|
    shock_usd      USD traded during the move
    flow_align     share of taker volume during the move in the shock direction
    base_usd_per_min  normal trading activity over the `baseline_days` before the shock
    base_impact    normal price impact: sum |hourly dp| / sum hourly USD over the baseline
    rel_impact     (magnitude / shock_usd) / base_impact   -> Strategy D's liquidity signal
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .config import ShockConfig

WINDOW_COLS = ["p", "last_dir", "usd", "buy_usd", "sell_usd", "spread"]


def detect_shocks(bars: pd.DataFrame, meta: dict, cfg: ShockConfig) -> tuple[list[dict], pd.DataFrame]:
    p = bars["p"].to_numpy()
    usd = bars["usd"].to_numpy()
    n_tr = bars["n"].to_numpy()
    buy = bars["buy_usd"].to_numpy()
    sell = bars["sell_usd"].to_numpy()
    minutes = bars.index.to_numpy()
    N = len(p)
    W = cfg.window_min

    s = pd.Series(p)
    rmin = s.rolling(W + 1, min_periods=1).min().to_numpy()
    rmax = s.rolling(W + 1, min_periods=1).max().to_numpy()
    up, dn = p - rmin, rmax - p
    cand = np.flatnonzero((up >= cfg.threshold - 1e-12) | (dn >= cfg.threshold - 1e-12))
    if len(cand) == 0:
        return [], pd.DataFrame()

    cum_usd = np.r_[0.0, np.cumsum(usd)]       # cum_usd[i] = usd in minutes [0, i)
    cum_n = np.r_[0, np.cumsum(n_tr)]
    cum_buy = np.r_[0.0, np.cumsum(buy)]
    cum_sell = np.r_[0.0, np.cumsum(sell)]
    end_minute = meta.get("end_minute")          # scheduled end, known ex ante
    last_minute = int(minutes[-1])

    shocks, windows, next_allowed = [], [], -1
    for t in cand:
        if t < next_allowed:
            continue
        direction = 1 if up[t] >= dn[t] else -1
        lo = max(0, t - W)
        seg = p[lo:t + 1] * direction
        # shock start = last time the price sat at its pre-move extreme
        st = lo + (len(seg) - 1 - int(np.argmin(seg[::-1])))
        mag = abs(p[t] - p[st])
        shock_usd = cum_usd[t + 1] - cum_usd[st + 1]
        shock_n = int(cum_n[t + 1] - cum_n[st + 1])
        if shock_usd < cfg.min_shock_usd or shock_n < cfg.min_shock_trades:
            continue
        if not (cfg.p_lo <= p[t] <= cfg.p_hi):
            continue
        hours_to_end = (end_minute - minutes[t]) / 60 if end_minute is not None else np.nan
        if cfg.min_hours_to_end and np.isfinite(hours_to_end) and hours_to_end < cfg.min_hours_to_end:
            continue

        # ---- baseline (strictly before the shock started) ----
        b0 = max(0, st - int(cfg.baseline_days * 1440))
        base_min = st - b0
        if base_min >= cfg.baseline_min_minutes:
            base_usd_per_min = (cum_usd[st] - cum_usd[b0]) / base_min
            grid = np.arange(st, b0 - 1, -60)[::-1]          # hourly points ending at shock start
            dp = np.abs(np.diff(p[grid]))
            hu = np.diff(cum_usd[grid + 1])
            # floor total movement at one tick so a perfectly flat baseline doesn't give 0 impact
            base_impact = max(dp.sum(), 0.01) / hu.sum() if hu.sum() > 0 else np.nan
        else:
            base_usd_per_min, base_impact = np.nan, np.nan
        shock_impact = mag / shock_usd
        rel_impact = shock_impact / base_impact if base_impact and base_impact > 0 else np.nan
        bs = cum_buy[t + 1] - cum_buy[st + 1]
        ss = cum_sell[t + 1] - cum_sell[st + 1]
        flow_align = (bs if direction == 1 else ss) / (bs + ss) if (bs + ss) > 0 else np.nan

        sid = f"{meta['condition_id']}_{int(minutes[t])}"
        w_lo, w_hi = max(0, t - cfg.keep_pre_min), min(N - 1, t + cfg.keep_post_min)
        shocks.append(dict(
            shock_id=sid,
            condition_id=meta["condition_id"],
            market_id=meta.get("market_id"),
            event_id=meta.get("event_id"),
            category=meta.get("category_guess"),
            question=meta.get("question"),
            t0_minute=int(minutes[t]),
            t0=pd.Timestamp(int(minutes[t]) * 60, unit="s", tz="UTC"),
            start_minute=int(minutes[st]),
            duration_min=int(t - st),
            direction=direction,
            p_pre=float(p[st]),
            p0=float(p[t]),
            magnitude=float(mag),
            shock_usd=float(shock_usd),
            shock_trades=shock_n,
            flow_align=float(flow_align),
            base_usd_per_min=float(base_usd_per_min),
            base_impact=float(base_impact),
            shock_impact=float(shock_impact),
            rel_impact=float(rel_impact),
            hours_to_end=float(hours_to_end),
            last_rel=int(w_hi - t),                       # last minute available after t0
            window_hits_close=bool(minutes[w_hi] == last_minute),
            resolution_p0=meta.get("resolution_p0"),
            event_end=meta.get("event_end"),
        ))
        win = bars.iloc[w_lo:w_hi + 1][WINDOW_COLS].astype("float32").copy()
        win.insert(0, "rel", (np.arange(w_lo, w_hi + 1) - t).astype(np.int32))
        win.insert(0, "shock_id", sid)
        windows.append(win)
        next_allowed = t + cfg.cooldown_min

    return shocks, (pd.concat(windows, ignore_index=True) if windows else pd.DataFrame())
