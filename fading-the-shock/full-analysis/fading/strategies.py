"""Entry rules for Strategies A-D.

Each rule sees one shock and its minute window (rel = minutes since detection,
rel=0 is the detection minute) and returns the rel minute at whose *close* the
entry signal fires, or None for no trade. The backtester adds execution latency.
All rules only look at data at or before the signal minute.
"""
from __future__ import annotations

import numpy as np

from .config import StrategyConfig
from .siblings import confirmation


class ShockWindow:
    """Numpy views of one shock's bars, indexed so that arr[k] is rel minute k (k >= 0)."""

    def __init__(self, df_post):
        self.p = df_post["p"].to_numpy(dtype=float)
        self.last_dir = df_post["last_dir"].to_numpy(dtype=float)
        self.usd = df_post["usd"].to_numpy(dtype=float)
        self.buy = df_post["buy_usd"].to_numpy(dtype=float)
        self.sell = df_post["sell_usd"].to_numpy(dtype=float)
        self.spread = df_post["spread"].to_numpy(dtype=float)
        n = len(self.p)
        self.sib_sum = df_post["sib_sum"].to_numpy(dtype=float) if "sib_sum" in df_post else np.zeros(n)
        self.sib_maxabs = df_post["sib_maxabs"].to_numpy(dtype=float) if "sib_maxabs" in df_post else np.zeros(n)
        self.last = n - 1


def signal_A(w: ShockWindow, shock, cfg: StrategyConfig):
    return 0


def signal_B(w: ShockWindow, shock, cfg: StrategyConfig):
    return cfg.delay_b_min if cfg.delay_b_min <= w.last else None


def signal_C(w: ShockWindow, shock, cfg: StrategyConfig):
    """First minute t (>= window) where the trailing window shows exhaustion.

    absorption: volume over the window >= c_vol_mult x normal volume for that window length,
                and price never extended more than c_max_extension beyond its level at the
                window start in the shock direction.
    flow:       same volume condition, and net taker flow over the window is no longer in the
                shock direction (<= 0).
    """
    base = shock["base_usd_per_min"]
    if not np.isfinite(base) or base <= 0:
        return None
    d = shock["direction"]
    W = cfg.c_window_min
    hi = min(cfg.c_max_wait_min, w.last)
    if hi < W:
        return None
    cu = np.r_[0.0, np.cumsum(w.usd)]
    need = cfg.c_vol_mult * base * W
    if cfg.c_mode == "flow":
        cf = np.r_[0.0, np.cumsum((w.buy - w.sell) * d)]
    for t in range(W, hi + 1):
        vol = cu[t + 1] - cu[t + 1 - W]
        if vol < need:
            continue
        if cfg.c_mode == "absorption":
            seg = w.p[t - W:t + 1] * d
            if seg.max() - seg[0] <= cfg.c_max_extension:
                return t
        elif cfg.c_mode == "flow":
            if cf[t + 1] - cf[t + 1 - W] <= 0:
                return t
        else:
            raise ValueError(cfg.c_mode)
    return None


def make_signal_E(max_confirmation: float):
    """Strategy C, only if sibling markets have NOT confirmed the move by C's signal minute."""
    def signal_E(w: ShockWindow, shock, cfg: StrategyConfig):
        if not shock.get("n_sib"):
            return None
        t = signal_C(w, shock, cfg)
        if t is None:
            return None
        conf = confirmation(shock, w.sib_sum[t], w.sib_maxabs[t])
        return t if conf < max_confirmation else None
    return signal_E


def make_signal_D(impact_threshold: float):
    def signal_D(w: ShockWindow, shock, cfg: StrategyConfig):
        ri = shock["rel_impact"]
        if not np.isfinite(ri) or ri < impact_threshold:
            return None
        return signal_C(w, shock, cfg)
    return signal_D
