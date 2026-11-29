"""All tunable parameters in one place.

Defaults are *starting points*, not tuned values. Anything marked TUNE is meant
to be selected on the training split only.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
RAW_TRADES = DATA / "trades"          # one parquet per market (conditionId), shared by all datasets
RESULTS = ROOT / "results"
MAX_DATA_GB = 4.0                     # hard cap on data/ size; downloads stop before exceeding it

# Per-dataset files. "broad" = non-sports cross-section (data/), "weather" = daily temperature (data/weather/)
DATASETS = {
    "broad": DATA,
    "weather": DATA / "weather",
}


def paths(dataset: str = "broad") -> dict:
    base = DATASETS.get(dataset, DATA / dataset)     # any other name = a niche dataset under data/<name>/
    return {"markets": base / "markets.parquet", "shocks": base / "shocks.parquet",
            "windows": base / "windows", "base": base}


MARKETS_FILE = paths("broad")["markets"]
SHOCKS_FILE = paths("broad")["shocks"]
WINDOWS = paths("broad")["windows"]


@dataclass
class UniverseConfig:
    end_date_min: str = "2024-01-01"
    end_date_max: str = "2026-11-01"
    volume_min: float = 250_000          # USD lifetime volume (Gamma volumeNum)
    min_life_days: float = 2.0           # drops most intraday/game-day markets
    # Short-dated crypto "Up or Down" markets move with the underlying near expiry,
    # so a 10pp/hour move is routine there, not a shock. Excluded by slug.
    exclude_slug_substrings: tuple = ("updown", "up-or-down")


@dataclass
class FetchConfig:
    page_limit: int = 1000               # max allowed by /v2/trades
    max_pages: int = 3000                # ~3M trades; newest-first so truncation drops early history
    sleep_s: float = 0.0                 # politeness delay between pages


@dataclass
class ShockConfig:
    threshold: float = 0.10              # 10 percentage points (proposal)
    window_min: int = 60                 # within one hour (proposal)
    min_shock_usd: float = 1_000.0       # min USD traded during the shock (kills single-trade blips)
    min_shock_trades: int = 5
    p_lo: float = 0.05                   # post-shock price must leave room to revert
    p_hi: float = 0.95
    cooldown_min: int = 360              # one shock episode per market per 6h
    min_hours_to_end: float = 24.0       # skip shocks this close to the *scheduled* end date (ex-ante known)
    baseline_days: float = 7.0           # pre-shock window for "normal" volume / price impact
    baseline_min_minutes: int = 1440     # need at least this much pre-shock history for baseline stats
    # Bars kept around each shock so Stage 2 (strategies/backtest) never re-reads raw trades.
    keep_pre_min: int = 120
    keep_post_min: int = 3 * 24 * 60     # supports holds up to ~3 days minus max wait


@dataclass
class StrategyConfig:
    delay_b_min: int = 30                # Strategy B fixed delay (proposal)
    # Strategy C: exhaustion = high volume + no further extension in shock direction
    c_mode: str = "absorption"           # "absorption" (proposal's example) or "flow" (net taker flow flips)
    c_window_min: int = 10               # TUNE
    c_vol_mult: float = 2.0              # TUNE: window volume >= mult x baseline volume for that window
    c_max_extension: float = 0.01        # TUNE: price may extend at most this much (pp) in shock direction
    c_max_wait_min: int = 180            # TUNE: give up if no exhaustion within this many minutes
    # Strategy D: Strategy C restricted to high relative price impact shocks
    d_impact_quantile: float = 0.67      # TUNE: threshold = this quantile of rel_impact on TRAIN shocks
    # Strategy E: Strategy C restricted to shocks NOT confirmed by sibling markets in the same event
    e_max_confirmation: float = 0.5      # TUNE: trade only if sibling confirmation ratio < this at entry


@dataclass
class ExecConfig:
    latency_min: int = 1                 # signal at end of minute t -> fill at minute t+latency
    default_spread: float = 0.02         # used when no spread estimate is available yet
    min_spread: float = 0.01             # one tick on most markets
    max_spread: float = 0.10
    quote_fresh_min: int = 2             # bid/ask proxies older than this are ignored for spread estimation
    spread_lookback_min: int = 60
    slippage: float = 0.0                # extra pp per side on top of crossing the spread
    fee_rate: float = 0.0                # Polymarket taker fee per share per side: fee_rate * p * (1-p)
                                         # (weather/economics/culture 0.01; finance/tech/other 0.05; geopolitics 0)
    stake_usd: float = 100.0             # capital committed per trade


@dataclass
class ExitConfig:
    max_hold_min: int = 6 * 60           # fixed ex ante: 6h primary, 24h robustness (same for all strategies)
    take_profit_frac: float | None = None  # exit once price closes this fraction of gap to pre-shock level
    stop_loss_pp: float | None = None    # exit if price moves this many pp against the position


@dataclass
class SplitConfig:
    split_date: str = "2025-10-01"       # events ending on/after this date (and shocks after it) are TEST


@dataclass
class Config:
    universe: UniverseConfig = field(default_factory=UniverseConfig)
    fetch: FetchConfig = field(default_factory=FetchConfig)
    shock: ShockConfig = field(default_factory=ShockConfig)
    strategy: StrategyConfig = field(default_factory=StrategyConfig)
    execution: ExecConfig = field(default_factory=ExecConfig)
    exits: ExitConfig = field(default_factory=ExitConfig)
    split: SplitConfig = field(default_factory=SplitConfig)

    def to_dict(self) -> dict:
        return asdict(self)


def make_config(dataset: str = "broad") -> Config:
    """Dataset-specific defaults. Weather markets live ~2 days and trade ~$5k per bucket."""
    cfg = Config()
    if dataset == "weather":
        cfg.shock.min_shock_usd = 100.0        # buckets are thin; still require >= 5 trades
        cfg.shock.min_hours_to_end = 0.0       # replaced by the forecast / measurement-day phase split
        cfg.shock.baseline_min_minutes = 360   # markets open ~55h before the end; 6h of history is enough
        cfg.split.split_date = "2026-04-01"
        cfg.execution.fee_rate = 0.01          # weather taker fee (90% of sampled markets had fees enabled)
    elif dataset not in ("broad", "holdout", "holdout_politics"):  # niche datasets: thin event-bucket markets
        cfg.shock.min_shock_usd = 100.0
        cfg.shock.baseline_min_minutes = 360
        cfg.split.split_date = "auto"          # median event end date of the shocks -> ~50/50 train/test
    return cfg
