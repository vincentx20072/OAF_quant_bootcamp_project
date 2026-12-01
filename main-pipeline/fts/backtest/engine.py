"""P3 — Backtest. Owner: P3. Turns the shocks table into trade logs.

Done = main-pipeline/tests/acceptance/test_p3_backtest.py passes on synthetic prices + the
fake shocks table, then all strategies run on P2's real shocks (training period).
Rules are in CLAUDE.md; parameters in config.yaml.

Cost accounting (all in pp per share; 1 share pays $1):
  gross_pp = 100 * (token mid at exit - token mid at entry)
  costs_pp = cost_multiple * (half-spread paid at entry + at exit + fees both sides)
  pnl_pp   = gross_pp - costs_pp = 100 * (exit_px - entry_px) - fees
Entry and exit times depend on mids only, never on cost_multiple, so a log run at 1x
can be rescaled to m x as pnl_pp - (m - 1) * costs_pp (P4's cost_sensitivity relies on it).
"""
from __future__ import annotations

import subprocess

import numpy as np
import pandas as pd

from fts import schemas
from fts.io import ROOT

from .rules import RULES, LookAheadError, decide_entry  # noqa: F401  (LookAheadError is public)

PRICE_COLS = ["leg_id", "ts", "mid", "bid", "ask"]
LOG_COLS = list(schemas.SCHEMAS["trades_log"])
BOOK_TOLERANCE = pd.Timedelta(minutes=1)  # data grid is 1 minute: a book older than that is stale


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
    if strategy not in RULES:
        if strategy in schemas.STRATEGIES:
            raise NotImplementedError(f"strategy {strategy} is not built yet (optional/stretch)")
        raise ValueError(f"unknown strategy {strategy!r}; known: {sorted(schemas.STRATEGIES)}")
    if cost_multiple < 0:
        raise ValueError("cost_multiple must be >= 0")
    for df, name in ((shocks, "shocks"), (events, "events"), (fees, "fees"), (spreads, "spreads")):
        schemas.validate(df, name)
    missing = [c for c in PRICE_COLS if c not in prices.columns]
    if missing:
        raise schemas.SchemaError(f"prices: missing columns {missing}")

    seal = sealed_until(cfg)
    if seal is not None:
        shocks = shocks[shocks["t0"] <= seal]
    market = Market(prices, events, fees, spreads, cfg, books=books,
                    cost_multiple=cost_multiple, seal=seal,
                    events_needed=set(shocks["event_id"]))
    rows = []
    for _, shock in shocks.iterrows():
        entry = decide_entry(strategy, shock, cfg)
        if entry is None:
            continue
        trade = simulate_trade(shock, entry, market, cfg)
        if trade is not None:
            rows.append({**trade, "strategy": strategy})
    return _to_log(rows)


# --- test-period seal ----------------------------------------------------------------

def sealed_until(cfg: dict) -> pd.Timestamp | None:
    """Last timestamp the backtest may read, or None if nothing is sealed.

    Sealed (= returns train_end) unless params_locked is true AND the git tag
    params-locked exists. With no train_end set yet there is nothing to seal.
    """
    ev = cfg["evaluation"]
    if ev.get("train_end") is None:
        return None
    if ev.get("params_locked") and _lock_tag_exists():
        return None
    return pd.Timestamp(ev["train_end"])


def _lock_tag_exists() -> bool:
    r = subprocess.run(["git", "tag", "--list", "params-locked"], cwd=ROOT,
                       capture_output=True, text=True)
    return r.returncode == 0 and r.stdout.strip() == "params-locked"


# --- market data, fills and fees -----------------------------------------------------

class Market:
    """Per-leg price paths plus the cost model. Prices are YES prices."""

    def __init__(self, prices, events, fees, spreads, cfg, books=None, cost_multiple=1.0,
                 seal=None, events_needed=None):
        self.m = float(cost_multiple)
        self.cfg = cfg
        if cfg["execution"]["fee_formula"] != "p_one_minus_p":
            raise ValueError(f"unknown fee_formula {cfg['execution']['fee_formula']!r}")
        ev = events if events_needed is None else events[events["event_id"].isin(events_needed)]
        self.event_legs = ev.groupby("event_id")["leg_id"].apply(list).to_dict()
        self.leg_end = ev.set_index("leg_id")["end_time"].to_dict()
        self.leg_category = ev.set_index("leg_id")["category"].to_dict()
        px = prices[prices["leg_id"].isin(set(ev["leg_id"]))]
        if seal is not None:
            px = px[px["ts"] <= seal]
        self.seal = seal
        self.paths = {leg: self._prepare(g, spreads) for leg, g in px.groupby("leg_id")}
        self.fees = fees.sort_values("valid_from")
        self.books = None
        if books is not None and len(books):
            bk = books[books["leg_id"].isin(set(ev["leg_id"]))]
            if seal is not None:
                bk = bk[bk["ts"] <= seal]
            self.books = {leg: g.set_index("ts").sort_index() for leg, g in bk.groupby("leg_id")}

    @staticmethod
    def _prepare(g: pd.DataFrame, spreads: pd.DataFrame) -> pd.DataFrame:
        """Index by ts; distance from mid to ask (up) and to bid (dn).

        Where the book is missing, both sides fall back on the half-spread for the
        leg's price bucket (the spreads table from our recordings).
        """
        g = g.set_index("ts").sort_index()[["mid", "bid", "ask"]].astype(float)
        fallback = half_spread_lookup(g["mid"].to_numpy(), spreads)
        g["up"] = (g["ask"] - g["mid"]).fillna(pd.Series(fallback, index=g.index))
        g["dn"] = (g["mid"] - g["bid"]).fillna(pd.Series(fallback, index=g.index))
        return g

    def path(self, leg: str) -> pd.DataFrame | None:
        return self.paths.get(leg)

    def buy_px(self, bar: pd.Series, token: str) -> float:
        """Pay the ask of the token: YES ask, or NO ask = 1 - YES bid."""
        if token == "YES":
            return float(np.clip(bar["mid"] + self.m * bar["up"], 0, 1))
        return float(np.clip(1 - (bar["mid"] - self.m * bar["dn"]), 0, 1))

    def sell_px(self, bar: pd.Series, token: str) -> float:
        """Hit the bid of the token: YES bid, or NO bid = 1 - YES ask."""
        if token == "YES":
            return float(np.clip(bar["mid"] - self.m * bar["dn"], 0, 1))
        return float(np.clip(1 - (bar["mid"] + self.m * bar["up"]), 0, 1))

    def fee_pp(self, px: float, ts: pd.Timestamp, category: str) -> float:
        """Taker fee in pp per share: fee_rate * p * (1 - p), times the cost multiple."""
        f = self.fees
        hit = f[(f["category"] == category) & (f["valid_from"] <= ts) & (ts < f["valid_to"])]
        if hit.empty:
            raise ValueError(f"no fee rate for category {category!r} at {ts}; P1's fees table "
                             "must cover every category and date traded")
        return self.m * 100.0 * float(hit["fee_rate"].iloc[-1]) * px * (1 - px)

    def size(self, leg: str, ts: pd.Timestamp, token: str) -> float:
        """depth_cap x visible depth at the touch we take; NaN without book data.

        Buying YES lifts the YES ask; buying NO is selling YES into the YES bid.
        """
        if self.books is None or leg not in self.books:
            return float("nan")
        bk = self.books[leg].loc[ts - BOOK_TOLERANCE: ts]
        if bk.empty:
            return float("nan")
        depth = bk["ask_depth" if token == "YES" else "bid_depth"].iloc[-1]
        return float(self.cfg["execution"]["depth_cap"] * depth)


def half_spread_lookup(mid: np.ndarray, spreads: pd.DataFrame) -> np.ndarray:
    """Half-spread by price bucket [price_low, price_high); the top bucket includes 1."""
    sp = spreads.sort_values("price_low")
    lo, hi, hs = (sp[c].to_numpy(float) for c in ("price_low", "price_high", "half_spread"))
    out = np.full(len(mid), np.nan)
    for i in range(len(sp)):
        upper = mid <= hi[i] if i == len(sp) - 1 else mid < hi[i]
        out[(mid >= lo[i]) & upper & np.isnan(out)] = hs[i]
    return out


# --- one trade -----------------------------------------------------------------------

def simulate_trade(shock: pd.Series, entry: pd.Timestamp, market: Market, cfg: dict) -> dict | None:
    """Fill, walk forward minute by minute, exit on the first trigger. None = no trade."""
    leg, d = shock["leg_id"], int(shock["direction"])
    token = "NO" if d == 1 else "YES"
    path = market.path(leg)
    if path is None:
        return None

    # Fill on the first bar at or after the decision time plus the execution delay.
    fill_from = entry + pd.Timedelta(seconds=cfg["execution"]["entry_delay_s"])
    i0 = path.index.searchsorted(fill_from, side="left")
    if i0 >= len(path):
        return None
    t_in = path.index[i0]
    horizon_end = t_in + pd.Timedelta(hours=cfg["exits"]["horizon_hours"])
    end_time = market.leg_end.get(leg, pd.NaT)
    resolves = pd.notna(end_time) and end_time <= horizon_end
    window_end = end_time if resolves else horizon_end
    if t_in >= window_end:
        return None

    size = market.size(leg, t_in, token)
    if size == 0:
        return None  # nothing visible at the touch: cannot fill

    after = path.loc[t_in:window_end].iloc[1:]
    reason, t_out = _first_exit(shock, path.loc[t_in], after, t_in, market, cfg)
    if reason is None:
        if market.seal is not None and window_end > market.seal:
            return None  # its natural exit lies in the sealed test period
        if after.empty:
            return None
        reason, t_out = ("resolution" if resolves else "horizon"), after.index[-1]

    bar_in, bar_out = path.loc[t_in], path.loc[t_out]
    category = shock["category"] if pd.notna(shock["category"]) else market.leg_category.get(leg)
    entry_px, exit_px = market.buy_px(bar_in, token), market.sell_px(bar_out, token)
    fees = market.fee_pp(entry_px, t_in, category) + market.fee_pp(exit_px, t_out, category)

    def token_mid(bar):
        return bar["mid"] if token == "YES" else 1 - bar["mid"]

    gross = 100.0 * (token_mid(bar_out) - token_mid(bar_in))
    pnl = 100.0 * (exit_px - entry_px) - fees
    return dict(shock_id=shock["shock_id"], event_id=shock["event_id"], category=category,
                side=token, entry_ts=t_in, entry_px=entry_px, exit_ts=t_out, exit_px=exit_px,
                exit_reason=reason, size=size, costs_pp=gross - pnl, pnl_pp=pnl)


def _first_exit(shock, bar_in, after, t_in, market, cfg):
    """First (reason, ts) among stop, target and confirm after entry; (None, None) if none.

    Levels are on the shocked leg's YES mid, relative to the shock itself:
      target = p_pre + d * dp * (1 - retrace_target)   (half the shock given back)
      stop   = p_pre + d * dp * (1 + stop_extension)   (shock extends a further half)
    Confirm: the other legs (priced >= coherence.min_leg_price at entry) move
    confirm_move in total the way real news would push them, i.e. against the shocked
    leg, since entry. In a coherent event that is what "moving in the shock's
    direction" means. Same-minute ties go stop > target > confirm (conservative).
    """
    if after.empty:
        return None, None
    d, dp, p_pre = int(shock["direction"]), abs(float(shock["dp"])), float(shock["p_pre"])
    ex = cfg["exits"]
    target = p_pre + d * dp * (1 - ex["retrace_target"])
    stop = p_pre + d * dp * (1 + ex["stop_extension"])
    mid = after["mid"].to_numpy()
    hit = {
        "stop": d * (mid - stop) >= 0,
        "target": d * (mid - target) <= 0,
        "confirm": _confirm_hits(shock, t_in, after.index, market, cfg) >= ex["confirm_move"],
    }
    first = {r: int(np.argmax(h)) for r, h in hit.items() if h.any()}
    if not first:
        return None, None
    reason = min(first, key=lambda r: (first[r], ["stop", "target", "confirm"].index(r)))
    return reason, after.index[first[reason]]


def _confirm_hits(shock, t_in, index, market, cfg) -> np.ndarray:
    """-d x (summed change of the other legs since entry), on the shocked leg's bars."""
    d, leg = int(shock["direction"]), shock["leg_id"]
    floor = cfg["coherence"]["min_leg_price"]
    total = np.zeros(len(index))
    for other in market.event_legs.get(shock["event_id"], []):
        if other == leg or market.path(other) is None:
            continue
        mids = market.path(other)["mid"]
        start = mids.loc[:t_in]
        if start.empty or start.iloc[-1] < floor:
            continue
        aligned = mids.reindex(mids.index.union(index)).ffill().reindex(index)
        total += (aligned - start.iloc[-1]).fillna(0.0).to_numpy()
    return -d * total


def _to_log(rows: list[dict]) -> pd.DataFrame:
    log = pd.DataFrame(rows, columns=LOG_COLS)
    for c in ("entry_ts", "exit_ts"):
        log[c] = pd.to_datetime(log[c])
    for c in ("entry_px", "exit_px", "size", "costs_pp", "pnl_pp"):
        log[c] = log[c].astype(float)
    for c in ("shock_id", "strategy", "event_id", "category", "side", "exit_reason"):
        log[c] = log[c].astype(object)
    return log.sort_values(["entry_ts", "shock_id"], kind="stable").reset_index(drop=True)
