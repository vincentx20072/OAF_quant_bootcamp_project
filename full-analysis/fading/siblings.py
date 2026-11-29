"""Cross-market (sibling) information for Strategy E.

Siblings = other markets in the same Polymarket event (e.g. other candidates in an
election, other strike levels of a price ladder). For each shock window row we store
how much the siblings have moved since the shock *started*:

    sib_sum     sum_j  (p_j(t) - p_j(start))
    sib_maxabs  max_j |p_j(t) - p_j(start)|

Strategy E turns these into a confirmation ratio at its entry time:
    neg-risk events (mutually exclusive outcomes, probabilities sum to ~1):
        conf = -sib_sum / (signed shock size)    ~1 = others repriced to offset it (news), ~0 = only this book moved
    other events:
        conf = sib_maxabs / shock size           any related market repricing comparably = confirmation
"""
from __future__ import annotations

import numpy as np
import pandas as pd


class PriceSeries:
    """Compact forward-filled minute price series for one market."""

    def __init__(self, bars: pd.DataFrame):
        self.m0 = int(bars.index[0])
        self.p = bars["p"].to_numpy(dtype=np.float32)

    def at(self, minutes: np.ndarray) -> np.ndarray:
        i = minutes - self.m0
        out = self.p[np.clip(i, 0, len(self.p) - 1)].astype(float)
        out[i < 0] = np.nan                    # sibling not trading yet
        return out                             # after its last bar: final price held


def add_sibling_columns(shocks: list[dict], win: pd.DataFrame, siblings: dict[str, PriceSeries]) -> pd.DataFrame:
    """Mutates shocks (adds n_sib) and returns win with sib_sum / sib_maxabs columns."""
    win = win.copy()
    win["sib_sum"] = np.float32(0.0)
    win["sib_maxabs"] = np.float32(0.0)
    if not siblings:
        for s in shocks:
            s["n_sib"] = 0
        return win
    sid_col = win["shock_id"].to_numpy()
    for s in shocks:
        rows = np.flatnonzero(sid_col == s["shock_id"])
        abs_min = s["t0_minute"] + win["rel"].to_numpy()[rows]
        tot = np.zeros(len(rows))
        mx = np.zeros(len(rows))
        n = 0
        for ps in siblings.values():
            ref = ps.at(np.array([s["start_minute"]]))[0]
            if np.isnan(ref):
                continue
            d = np.nan_to_num(ps.at(abs_min) - ref)
            tot += d
            mx = np.maximum(mx, np.abs(d))
            n += 1
        s["n_sib"] = n
        win.iloc[rows, win.columns.get_loc("sib_sum")] = tot.astype(np.float32)
        win.iloc[rows, win.columns.get_loc("sib_maxabs")] = mx.astype(np.float32)
    return win


def confirmation(shock, sib_sum: float, sib_maxabs: float) -> float:
    mag = shock["magnitude"]
    if shock.get("neg_risk"):
        return float(-sib_sum / (shock["direction"] * mag))
    return float(sib_maxabs / mag)
