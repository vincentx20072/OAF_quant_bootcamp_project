"""P2 — Signals. Owner: P2. Turns prices + trades into the shocks table.

Done = tests/acceptance/test_p2_signals.py passes on the synthetic events,
then build_shock_table runs on real data and is saved with fts.io.save(df, "shocks").
Definitions are in CLAUDE.md and the plan's signal spec; parameters in config.yaml.
"""
from __future__ import annotations

import pandas as pd


def detect_shocks(prices: pd.DataFrame, events: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    """S2. One row per shock: event_id, leg_id, t0, tau, direction, p_pre, dz, dp, duration_min.
    Shock: |dz over shock.window_min| > k AND |dp| >= min_abs_move, price inside
    [price_min, price_max], not in the last exclude_last_hours, one per leg per cooldown.
    tau = minute of the largest one-minute |dz| in [t0 - window, t0]."""
    raise NotImplementedError


def arb_bundles(trades: pd.DataFrame, events: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    """S4. Rows: event_id, wallet, tx_hash (or first tx of a 2-block group), ts, n_legs, volume.
    A bundle = one wallet buying the same token (all YES or all NO) on >= min_leg_share
    of an event's legs within one tx or max_block_gap blocks."""
    raise NotImplementedError


def build_shock_table(prices: pd.DataFrame, trades: pd.DataFrame, events: pd.DataFrame,
                      cfg: dict) -> pd.DataFrame:
    """S2-S5. Full shocks table (shocks schema): CR at every horizon, reverted flags,
    tail moves, event sum band and E_h, arb_share and flow coherence, exhaustion time,
    and the ex-post restoration share R with t_pk, t_end."""
    raise NotImplementedError
