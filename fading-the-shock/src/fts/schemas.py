"""The shared data contract.

Every table passed between roles must pass ``validate(df, name)``.
SHARED FILE: change it only with all four people agreeing (see CLAUDE.md).

Conventions
- Timestamps are tz-naive UTC, one row per minute where a table is per-minute.
- Prices are YES prices in [0, 1]. A NO price is 1 - YES price.
- pnl_pp and costs are in percentage points per share (1 share pays $1).
- Missing values are allowed (NaN / NaT / <NA>) unless a column is in REQUIRED_NON_NULL.
"""
from __future__ import annotations

import pandas as pd

NUM, INT, STR, TS, BOOL = "numeric", "integer", "string", "datetime", "bool"

SCHEMAS: dict[str, dict[str, str]] = {
    # P1 outputs
    "events": {
        "event_id": STR, "leg_id": STR, "leg_name": STR, "neg_risk": BOOL,
        "category": STR, "end_time": TS,
    },
    "prices": {  # one row per leg per minute
        "leg_id": STR, "ts": TS, "mid": NUM, "bid": NUM, "ask": NUM,
        "source": STR,  # "book" | "vwap" | "synthetic"
    },
    "trades": {
        "leg_id": STR, "ts": TS, "outcome": STR,  # "YES" | "NO" token traded
        "side": STR,  # "BUY" | "SELL" of that token
        "price": NUM, "size": NUM, "wallet": STR, "tx_hash": STR, "block": INT,
    },
    "books": {  # top of book from our live recorder
        "leg_id": STR, "ts": TS, "best_bid": NUM, "best_ask": NUM,
        "bid_depth": NUM, "ask_depth": NUM,  # shares at the touch
    },
    "fees": {"valid_from": TS, "valid_to": TS, "category": STR, "fee_rate": NUM},
    "spreads": {"price_low": NUM, "price_high": NUM, "half_spread": NUM},
    # P2 output
    "shocks": {
        "shock_id": STR, "event_id": STR, "leg_id": STR, "category": STR,
        "t0": TS, "tau": TS, "duration_min": INT, "direction": INT,  # +1 up, -1 down
        "p_pre": NUM, "dz": NUM, "dp": NUM, "n_legs": INT, "spread_pre": NUM,
        "cr_1": NUM, "cr_5": NUM, "cr_15": NUM, "cr_60": NUM,
        "reverted_by_1": BOOL, "reverted_by_5": BOOL,
        "reverted_by_15": BOOL, "reverted_by_60": BOOL,
        "tail_move_5": NUM, "tail_move_60": NUM,
        "e_5": NUM, "e_60": NUM, "band_pre": NUM,
        "arb_share_5": NUM, "arb_share_60": NUM, "fc_5": NUM, "fc_60": NUM,
        "exhaustion_time": TS,
        "R": NUM, "t_pk": TS, "t_end": TS,
        "hours_to_resolution": NUM,
    },
    # P3 output
    "trades_log": {
        "shock_id": STR, "strategy": STR, "event_id": STR, "category": STR,
        "side": STR,  # "YES" | "NO": the token bought to fade the shock
        "entry_ts": TS, "entry_px": NUM, "exit_ts": TS, "exit_px": NUM,
        "exit_reason": STR, "size": NUM, "costs_pp": NUM, "pnl_pp": NUM,  # pnl_pp is net of costs
    },
}

REQUIRED_NON_NULL: dict[str, set[str]] = {
    "events": {"event_id", "leg_id", "neg_risk"},
    "prices": {"leg_id", "ts", "mid"},
    "trades": {"leg_id", "ts", "outcome", "side", "price", "size"},
    "shocks": {"shock_id", "event_id", "leg_id", "t0", "tau", "direction", "dp"},
    "trades_log": {"shock_id", "strategy", "event_id", "entry_ts", "entry_px", "exit_ts", "exit_px", "pnl_pp"},
}

EXIT_REASONS = {"horizon", "target", "stop", "confirm", "resolution"}
STRATEGIES = {"A", "A5", "B", "C", "D", "E", "F", "E_hedged"}

# When each shocks column becomes known, in minutes after the onset tau.
# None = known only after the fact: a label, never usable by an entry rule.
# Columns not listed are known at detection time t0.
AVAILABLE_AFTER_TAU_MIN: dict[str, int | None] = {
    "cr_1": 1, "reverted_by_1": 1,
    "cr_5": 5, "reverted_by_5": 5, "tail_move_5": 5, "e_5": 5, "arb_share_5": 5, "fc_5": 5,
    "cr_15": 15, "reverted_by_15": 15,
    "cr_60": 60, "reverted_by_60": 60, "tail_move_60": 60, "e_60": 60,
    "arb_share_60": 60, "fc_60": 60,
    "R": None, "t_pk": None, "t_end": None,
    # exhaustion_time is known at its own value, so rules check it row by row
}


def available_columns(minutes_after_tau: float) -> set[str]:
    """Shock columns an entry rule may read when entering this many minutes after tau.

    Assumes entry is at or after detection t0. exhaustion_time is included:
    rules must still only act on it once the clock has reached it.
    """
    cols = set(SCHEMAS["shocks"])
    for col, avail in AVAILABLE_AFTER_TAU_MIN.items():
        if avail is None or avail > minutes_after_tau:
            cols.discard(col)
    return cols


class SchemaError(ValueError):
    pass


def _kind_ok(series: pd.Series, kind: str) -> bool:
    s = series.dropna()
    if kind == NUM:
        return pd.api.types.is_numeric_dtype(series) and not pd.api.types.is_bool_dtype(series)
    if kind == INT:
        return pd.api.types.is_integer_dtype(series) or (
            pd.api.types.is_float_dtype(series) and (s % 1 == 0).all()
        )
    if kind == TS:
        return pd.api.types.is_datetime64_any_dtype(series) and getattr(series.dt, "tz", None) is None
    if kind == BOOL:
        return pd.api.types.is_bool_dtype(series) or s.map(lambda v: isinstance(v, bool)).all()
    if kind == STR:
        return s.map(lambda v: isinstance(v, str)).all()
    raise ValueError(kind)


def validate(df: pd.DataFrame, name: str) -> pd.DataFrame:
    """Raise SchemaError listing every problem; return df unchanged if it passes."""
    if name not in SCHEMAS:
        raise SchemaError(f"unknown table {name!r}; known: {sorted(SCHEMAS)}")
    problems: list[str] = []
    for col, kind in SCHEMAS[name].items():
        if col not in df.columns:
            problems.append(f"missing column {col!r} ({kind})")
        elif not _kind_ok(df[col], kind):
            problems.append(f"column {col!r} should be {kind}, got {df[col].dtype}")
    for col in REQUIRED_NON_NULL.get(name, set()):
        if col in df.columns and df[col].isna().any():
            problems.append(f"column {col!r} has missing values")
    if not problems:
        problems += _row_checks(df, name)
    if problems:
        raise SchemaError(f"{name}: " + "; ".join(problems))
    return df


def _row_checks(df: pd.DataFrame, name: str) -> list[str]:
    p: list[str] = []
    if name == "prices":
        q = df[["bid", "mid", "ask"]].dropna()
        if ((q["bid"] > q["mid"] + 1e-9) | (q["mid"] > q["ask"] + 1e-9)).any():
            p.append("need bid <= mid <= ask")
        if ((df["mid"] < 0) | (df["mid"] > 1)).any():
            p.append("mid outside [0, 1]")
        if df.duplicated(["leg_id", "ts"]).any():
            p.append("duplicate (leg_id, ts) rows")
    if name == "trades":
        if not df["outcome"].isin(["YES", "NO"]).all():
            p.append("outcome must be YES or NO")
        if not df["side"].isin(["BUY", "SELL"]).all():
            p.append("side must be BUY or SELL")
    if name == "shocks":
        if not df["direction"].isin([1, -1]).all():
            p.append("direction must be +1 or -1")
        if df["shock_id"].duplicated().any():
            p.append("duplicate shock_id")
    if name == "trades_log":
        if not df["side"].isin(["YES", "NO"]).all():
            p.append("side must be YES or NO")
        if not df["exit_reason"].isin(EXIT_REASONS).all():
            p.append(f"exit_reason must be one of {sorted(EXIT_REASONS)}")
        if not df["strategy"].isin(STRATEGIES).all():
            p.append(f"strategy must be one of {sorted(STRATEGIES)}")
        if (df["exit_ts"] < df["entry_ts"]).any():
            p.append("exit before entry")
    return p
