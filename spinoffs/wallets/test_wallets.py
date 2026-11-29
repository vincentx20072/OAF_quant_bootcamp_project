"""Run: pytest spinoffs/wallets/test_wallets.py -q"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wallets as W  # noqa: E402
from fading.trades import normalise as fa_normalise  # noqa: E402


def _raw():
    return pd.DataFrame({
        "timestamp": [100, 160, 220, 280], "side": ["BUY", "SELL", "BUY", "SELL"],
        "outcome_index": [0, 0, 1, 1], "price": [0.30, 0.31, 0.65, 0.60], "size": [10.0, 5.0, 8.0, 2.0],
        "token_id": ["a", "a", "b", "b"], "proxy_wallet": ["w1", "w2", "w3", "w4"],
        "transaction_hash": ["t1", "t2", "t3", "t4"]})


def test_normalise_matches_full_analysis():
    raw = _raw()
    ours, theirs = W.normalise(raw), fa_normalise(raw)
    for c in ("ts", "p", "dir", "shares", "usd"):
        np.testing.assert_allclose(ours[c].to_numpy(float), theirs[c].to_numpy(float))
    assert list(ours.wallet) == ["w1", "w2", "w3", "w4"]


def test_shock_side_window_has_no_look_ahead():
    # shock from minute 10 to detection minute 12 -> trades in [600, 780) seconds
    tr = pd.DataFrame({"ts": [599, 600, 700, 779, 780, 900], "dir": [1, 1, -1, 1, 1, 1],
                       "wallet": list("abcdef"), "usd": [1.0] * 6})
    s = dict(start_minute=10, t0_minute=12, direction=1)
    got = W.shock_side(tr, s)
    assert list(got.wallet) == ["b", "d"]          # before start, after t0's minute and wrong side excluded


def test_ols_diff_is_difference_in_means():
    rng = np.random.default_rng(0)
    y = rng.normal(size=200)
    d = np.arange(200) % 3 == 0
    g = np.arange(200) // 4
    b, t = W.ols_diff(y, d, g)
    assert np.isclose(b, y[d].mean() - y[~d].mean())
    assert np.isfinite(t)
