"""Trade simulation with spread-crossing execution, fees, and resolution settlement.

Fading an up-shock = short outcome 0 = buy outcome 1 at (1 - bid0). In outcome-0
space that is "sell at the bid, buy back at the ask", so the code works in one
price space throughout.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .bars import execution_prices
from .config import ExecConfig, ExitConfig, StrategyConfig
from .strategies import ShockWindow


def _fee(price, ex: ExecConfig):
    """Polymarket taker fee per share: feeRate * p * (1 - p) (docs.polymarket.com/trading/fees). Makers pay none."""
    return ex.fee_rate * price * (1 - price)


def simulate_trade(w: ShockWindow, shock, sig, ex: ExecConfig, xc: ExitConfig) -> dict | None:
    e = sig + ex.latency_min
    if e > w.last:
        return None                                     # market stopped trading before we could fill
    side = -int(shock["direction"])                     # +1 long outcome 0, -1 short
    spread = np.clip(w.spread, ex.min_spread, ex.max_spread)   # re-applied here so cost sensitivity works in Stage 2
    ask, bid = execution_prices(w.p, w.last_dir, spread, ex)
    entry = ask[e] if side == 1 else bid[e]
    cost_basis = entry if side == 1 else 1 - entry
    if cost_basis <= 0.001:
        return None

    p_ref = w.p[e]
    gap = shock["p_pre"] - p_ref                         # distance back to the pre-shock level
    tp_target = p_ref + xc.take_profit_frac * gap if (xc.take_profit_frac and gap * side > 0) else None

    horizon = e + xc.max_hold_min
    x, reason = None, "time"
    for t in range(e + 1, min(horizon, w.last) + 1):
        if tp_target is not None and (w.p[t] - tp_target) * side >= 0:
            x, reason = t + ex.latency_min, "take_profit"
            break
        if xc.stop_loss_pp is not None and (w.p[t] - p_ref) * side <= -xc.stop_loss_pp:
            x, reason = t + ex.latency_min, "stop_loss"
            break
    if x is None:
        x = horizon

    settled = False
    if x > w.last:
        if shock["window_hits_close"] and np.isfinite(shock["resolution_p0"]):
            exit_px, settled, reason = float(shock["resolution_p0"]), True, "resolution"
            x = w.last
        else:                                            # window truncated (hold longer than keep_post_min)
            x = w.last
            exit_px = bid[x] if side == 1 else ask[x]
            reason = "window_end"
    else:
        exit_px = bid[x] if side == 1 else ask[x]

    pnl = side * (exit_px - entry) - _fee(entry, ex) - (0.0 if settled else _fee(exit_px, ex))
    ret = pnl / cost_basis
    t0 = shock["t0_minute"]
    return dict(
        shock_id=shock["shock_id"],
        side=side,
        signal_rel=sig,
        entry_rel=e,
        exit_rel=x,
        hold_min=x - e,
        entry_time=pd.Timestamp((t0 + e) * 60, unit="s", tz="UTC"),
        exit_time=pd.Timestamp((t0 + x) * 60, unit="s", tz="UTC"),
        p_entry_ref=float(p_ref),
        entry_px=float(entry),
        exit_px=float(exit_px),
        spread_at_entry=float(spread[e]),
        exit_reason=reason,
        pnl_per_share=float(pnl),
        ret=float(ret),
        pnl_usd=float(ret * ex.stake_usd),
    )


def run_strategy(name, signal_fn, shocks: pd.DataFrame, windows: dict, scfg: StrategyConfig,
                 ex: ExecConfig, xc: ExitConfig) -> pd.DataFrame:
    out = []
    for shock in shocks.to_dict("records"):
        w = windows[shock["shock_id"]]
        sig = signal_fn(w, shock, scfg)
        if sig is None:
            continue
        tr = simulate_trade(w, shock, sig, ex, xc)
        if tr is not None:
            tr["strategy"] = name
            out.append(tr)
    return pd.DataFrame(out)
