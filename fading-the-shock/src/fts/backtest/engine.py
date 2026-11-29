"""P3 — Backtest. Owner: P3. Turns the shocks table into trade logs.

Done = tests/acceptance/test_p3_backtest.py passes on synthetic prices + the
fake shocks table, then all strategies run on P2's real shocks (training period).
Rules are in CLAUDE.md; parameters in config.yaml.
"""
from __future__ import annotations

import pandas as pd


class LookAheadError(RuntimeError):
    """Raised when an entry rule reads a shocks column not yet known at its entry time.
    Use fts.schemas.available_columns(minutes_after_tau) to decide."""


def run_strategy(strategy: str, shocks: pd.DataFrame, prices: pd.DataFrame,
                 events: pd.DataFrame, fees: pd.DataFrame, spreads: pd.DataFrame,
                 cfg: dict, books: pd.DataFrame | None = None,
                 cost_multiple: float = 1.0) -> pd.DataFrame:
    """B1-B4. Simulate one strategy over all shocks; return a trades_log table.

    Fade an up-shock by buying NO (pay 1 - YES bid), a down-shock by buying YES
    (pay the YES ask); exit by selling at the bid of the token held.
    Entry times: A at t0; A5 at max(t0, tau + 5 min); B at t0 + 30 min;
    C at exhaustion_time; E at max(t0, tau + 5 min) if cr_5 < threshold;
    F at exhaustion_time if cr_5 < threshold. No trade if the time is missing.
    Exits, first to hit: horizon, target (retrace_target of dp), stop
    (stop_extension of dp further), confirm (linked legs move confirm_move in
    total in the shock's direction after entry), resolution.
    """
    raise NotImplementedError
