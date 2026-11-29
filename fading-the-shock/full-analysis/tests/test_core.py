"""Sanity tests on synthetic data:  python -m pytest tests -q   (or: python tests/test_core.py)"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np
import pandas as pd

from fading.bars import make_bars
from fading.backtest import simulate_trade
from fading.config import Config
from fading.shocks import detect_shocks
from fading.strategies import ShockWindow, signal_A, signal_B, signal_C
from fading.trades import normalise

T0 = 1_700_000_000 // 60 * 60   # minute-aligned start


def _synthetic(path_fn, minutes, usd_fn=lambda k: 50.0):
    """One taker trade per minute alternating buy/sell around a path; returns normalised trades."""
    rows = []
    for k in range(minutes):
        p = path_fn(k)
        side_buy = k % 2 == 0
        px = p + (0.005 if side_buy else -0.005)
        rows.append(dict(timestamp=T0 + k * 60 + 30, side="BUY" if side_buy else "SELL", outcome_index=0,
                         price=px, size=usd_fn(k) / px, token_id="x", transaction_hash="h"))
    return normalise(pd.DataFrame(rows))


def test_normalise_outcome1_maps_to_yes_space():
    raw = pd.DataFrame([dict(timestamp=1, side="BUY", outcome_index=1, price=0.30, size=10, token_id="", transaction_hash=""),
                        dict(timestamp=2, side="SELL", outcome_index=1, price=0.30, size=10, token_id="", transaction_hash="")])
    tr = normalise(raw)
    assert np.allclose(tr["p"], 0.70)
    assert list(tr["dir"]) == [-1, 1]        # buying No pushes Yes down


def _shock_path(k, start=8 * 1440):
    if k < start:
        return 0.40
    if k < start + 10:                        # +15pp over 10 minutes
        return 0.40 + 0.015 * (k - start + 1)
    if k < start + 240:                       # then revert halfway over 4h
        return 0.55 - 0.075 * (k - start - 10) / 230
    return 0.475


def test_shock_detected_and_fade_profits():
    cfg = Config()
    n = 8 * 1440 + 2000
    tr = _synthetic(_shock_path, n, usd_fn=lambda k: 400.0 if 8 * 1440 <= k < 8 * 1440 + 40 else 50.0)
    bars = make_bars(tr, ex=cfg.execution)
    meta = dict(condition_id="0xabc", resolution_p0=0.0, end_minute=None)
    shocks, win = detect_shocks(bars, meta, cfg.shock)
    assert len(shocks) == 1
    s = shocks[0]
    assert s["direction"] == 1
    # first minute where p - rolling min >= 0.10 is the 7th step (0.40 + 7*0.015 = 0.505)
    assert s["t0_minute"] == bars.index[0] + 8 * 1440 + 6
    assert np.isfinite(s["base_usd_per_min"]) and np.isfinite(s["rel_impact"])

    w = ShockWindow(win[win.rel >= 0].sort_values("rel"))
    cfg.exits.max_hold_min = 600
    for sig_fn in (signal_A, signal_B):
        sig = sig_fn(w, s, cfg.strategy)
        t = simulate_trade(w, s, sig, cfg.execution, cfg.exits)
        assert t["side"] == -1
        assert t["exit_reason"] == "time"
    # A enters near the top (still rising for 3 more minutes) -> after 10h the price is 0.475
    tA = simulate_trade(w, s, signal_A(w, s, cfg.strategy), cfg.execution, cfg.exits)
    assert tA["pnl_per_share"] > 0


def test_no_lookahead_in_signal_C():
    """Changing prices *after* the C signal minute must not change the signal."""
    cfg = Config()
    n = 8 * 1440 + 2000
    usd = lambda k: 400.0 if 8 * 1440 <= k < 8 * 1440 + 60 else 50.0
    tr1 = _synthetic(_shock_path, n, usd)
    s1, w1 = detect_shocks(make_bars(tr1), dict(condition_id="a", resolution_p0=0.0), cfg.shock)
    W1 = ShockWindow(w1[w1.rel >= 0].sort_values("rel"))
    sig = signal_C(W1, s1[0], cfg.strategy)
    assert sig is not None
    cut = 8 * 1440 + 6 + sig                 # absolute minute index of the signal
    alt = lambda k: _shock_path(k) if k <= cut else 0.9
    tr2 = _synthetic(alt, n, usd)
    s2, w2 = detect_shocks(make_bars(tr2), dict(condition_id="a", resolution_p0=0.0), cfg.shock)
    W2 = ShockWindow(w2[w2.rel >= 0].sort_values("rel"))
    assert signal_C(W2, s2[0], cfg.strategy) == sig


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
