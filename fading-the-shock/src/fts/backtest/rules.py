"""P3 — Entry rules. Owner: P3.

Each strategy is two small pure functions:
  timing(s, cfg)    -> when it would enter (NaT = never)
  condition(s, cfg) -> whether it enters at that time

Both receive a ShockView, not the raw row. The view refuses any shocks column that
is not yet known at the moment the function runs (fts.schemas.available_columns),
so a rule cannot read cr_15, cr_60 or R by accident. Timing runs at detection t0;
condition runs at the entry time timing returned.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

import pandas as pd

from fts import schemas


class LookAheadError(RuntimeError):
    """Raised when an entry rule reads a shocks column not yet known at its entry time.
    Use fts.schemas.available_columns(minutes_after_tau) to decide."""


def minutes_after(ts: pd.Timestamp, tau: pd.Timestamp) -> float:
    return (ts - tau) / pd.Timedelta(minutes=1)


class ShockView:
    """Read-only access to one shock row, limited to columns known `minutes_after_tau`."""

    def __init__(self, row: pd.Series, minutes_after_tau: float, strategy: str):
        self._row = row
        self._m = minutes_after_tau
        self._strategy = strategy
        self._allowed = schemas.available_columns(minutes_after_tau)

    def __getitem__(self, col: str) -> Any:
        if col not in self._row.index:
            raise LookAheadError(f"strategy {self._strategy} needs column {col!r}, "
                                 "which the shocks table does not have")
        if col not in self._allowed:
            when = schemas.AVAILABLE_AFTER_TAU_MIN.get(col)
            known = "never (it is an ex-post label)" if when is None else f"{when} min after tau"
            raise LookAheadError(f"strategy {self._strategy} reads {col!r} at {self._m:.1f} min "
                                 f"after tau, but it is only known {known}")
        return self._row[col]


# --- timing: when would the strategy enter? ------------------------------------------

def _onset_delay(cfg: dict) -> pd.Timedelta:
    # A5 and E share this delay so the H3 comparison (E vs A5) isolates coherence.
    return pd.Timedelta(minutes=cfg["strategies"]["delay_A5_min"])


def at_detection(s: ShockView, cfg: dict) -> pd.Timestamp:
    return s["t0"]


def after_onset(s: ShockView, cfg: dict) -> pd.Timestamp:
    return max(s["t0"], s["tau"] + _onset_delay(cfg))


def fixed_delay(s: ShockView, cfg: dict) -> pd.Timestamp:
    return s["t0"] + pd.Timedelta(minutes=cfg["strategies"]["delay_B_min"])


def at_exhaustion(s: ShockView, cfg: dict) -> pd.Timestamp:
    return s["exhaustion_time"]  # NaT when no exhaustion window within the wait limit


def at_exhaustion_after_onset(s: ShockView, cfg: dict) -> pd.Timestamp:
    ex = s["exhaustion_time"]
    if pd.isna(ex):
        return pd.NaT
    return max(ex, s["tau"] + _onset_delay(cfg))  # CR_5 must be known before acting on it


# --- condition: does it enter? -------------------------------------------------------

def always(s: ShockView, cfg: dict) -> bool:
    return True


def incoherent(s: ShockView, cfg: dict) -> bool:
    """CR_5 below threshold. Missing CR_5 (shocked leg already back) means no trade."""
    cr = s["cr_5"]
    return bool(pd.notna(cr) and cr < cfg["coherence"]["threshold"])


@dataclass(frozen=True)
class Rule:
    timing: Callable[[ShockView, dict], pd.Timestamp]
    condition: Callable[[ShockView, dict], bool]


RULES: dict[str, Rule] = {
    "A": Rule(at_detection, always),
    "A5": Rule(after_onset, always),
    "B": Rule(fixed_delay, always),
    "C": Rule(at_exhaustion, always),
    "E": Rule(after_onset, incoherent),
    "F": Rule(at_exhaustion_after_onset, incoherent),
}


def decide_entry(strategy: str, row: pd.Series, cfg: dict,
                 rule: Rule | None = None) -> pd.Timestamp | None:
    """Entry time for one shock, or None if the strategy does not trade it."""
    rule = rule or RULES[strategy]
    tau, t0 = row["tau"], row["t0"]
    ts = rule.timing(ShockView(row, minutes_after(t0, tau), strategy), cfg)
    if pd.isna(ts):
        return None
    if ts < t0:
        raise LookAheadError(f"strategy {strategy} enters at {ts}, before detection t0 = {t0}")
    if not rule.condition(ShockView(row, minutes_after(ts, tau), strategy), cfg):
        return None
    return pd.Timestamp(ts)
