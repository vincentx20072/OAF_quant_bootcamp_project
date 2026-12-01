"""Maker fade: rest a limit order to fade a shock instead of crossing the spread.

Design and pre-registered primary variant: README.md (written before results).

    python spinoffs/maker_fade/maker_fade.py fees   # Gamma feeSchedule per market -> cache/fees.parquet
    python spinoffs/maker_fade/maker_fade.py run    # simulate the grid, write results/, print tables

Prices are in outcome-0 ("Yes") space throughout, as in niche-research/fading/trades.py:
dir = +1 means the taker pushed Yes up (bought Yes at the ask). Fading an up-shock = side -1
(sell Yes / buy No); fading a down-shock = side +1 (buy Yes).
"""
from __future__ import annotations

import dataclasses
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "niche-research"))

from fading.api import GAMMA, get_json  # noqa: E402
from fading.backtest import simulate_trade  # noqa: E402
from fading.bars import execution_prices, make_bars  # noqa: E402
from fading.config import ExecConfig, ExitConfig  # noqa: E402
from fading.metrics import cluster_t  # noqa: E402
from fading.strategies import ShockWindow  # noqa: E402

NEWS = REPO / "spinoffs" / "news_link" / "cache"
CACHE = HERE / "cache"
RESULTS = HERE / "results"

LATENCY_MIN = 1                 # same as ExecConfig.latency_min, so maker and taker react equally fast
HOLD_MIN = 6 * 60               # ExitConfig.max_hold_min
STAKE_USD = 100.0
OFFSETS = (0.0, 0.01, 0.02, 0.03)
TTLS = (30, 60, 120)
RULES = ("through", "touch")
PRIMARY = dict(offset=0.01, ttl=60, rule="through")
MARKOUTS = (60, 360)
EPS = 1e-9


# --- fees ----------------------------------------------------------------------------

def stage_fees() -> pd.DataFrame:
    """Each market's current feeSchedule.rate (0 where fees are off). Probed: GET /markets/{id}."""
    shocks = pd.read_parquet(NEWS / "shocks.parquet")
    rows = []
    for mid in sorted(shocks["market_id"].unique()):
        m = get_json(f"{GAMMA}/markets/{mid}")
        sched = m.get("feeSchedule") or {}
        on = bool(m.get("feesEnabled"))
        rows.append(dict(market_id=str(mid), condition_id=m.get("conditionId"), fees_enabled=on,
                         fee_type=m.get("feeType") or "", fee_rate=float(sched.get("rate") or 0.0) if on else 0.0,
                         rebate_rate=float(sched.get("rebateRate") or 0.0), taker_only=sched.get("takerOnly")))
    df = pd.DataFrame(rows)
    CACHE.mkdir(parents=True, exist_ok=True)
    df.to_parquet(CACHE / "fees.parquet", index=False)
    print(df.groupby(["fee_type", "fee_rate"]).size().rename("markets").to_string())
    return df


def fee(price, rate):
    return rate * price * (1 - price)


# --- maker simulation ------------------------------------------------------------------

def maker_fill(tr: pd.DataFrame, live_from_s: int, ttl_min: int, side: int, limit: float,
               rule: str, shares: float) -> tuple[int, float] | None:
    """(fill ts, fill price) for a resting order, or None. Only trades from live_from_s on are seen."""
    lo, hi = np.searchsorted(tr["ts"].to_numpy(), [live_from_s, live_from_s + ttl_min * 60])
    w = tr.iloc[lo:hi]
    fillers = w[w["dir"].to_numpy() == -side]          # takers trading against our resting side
    gap = (fillers["p"].to_numpy() - limit) * side      # <= 0: at or through our level
    # A print strictly through L means nothing was left resting at L, so our whole order filled
    # (price-time priority), whatever our queue position. Certain fill.
    through = np.flatnonzero(gap < -EPS)
    if rule == "through":
        return (int(fillers["ts"].iloc[through[0]]), limit) if len(through) else None
    # touch: additionally fill once taker volume at or through L covers our size (front of queue).
    cum = np.cumsum(np.where(gap <= EPS, fillers["shares"].to_numpy(), 0.0))
    enough = np.flatnonzero(cum >= shares - EPS)
    hits = [h[0] for h in (through, enough) if len(h)]
    return (int(fillers["ts"].iloc[min(hits)]), limit) if hits else None


def exit_price(bars: pd.DataFrame, minute: int, side: int, shock: dict, ex: ExecConfig) -> tuple[float, bool, int]:
    """Taker exit at the estimated bid/ask, or resolution if trading stopped first. (price, settled, minute)."""
    last = int(bars.index[-1])
    if minute > last:
        if np.isfinite(shock["resolution_p0"]):
            return float(shock["resolution_p0"]), True, last
        minute = last
    row = bars.loc[minute]
    ask, bid = execution_prices(np.array([row["p"]]), np.array([row["last_dir"]]), np.array([row["spread"]]), ex)
    return float(bid[0] if side == 1 else ask[0]), False, minute


def simulate_maker(tr, bars, shock, offset, ttl, rule, rate, ex) -> dict:
    side = -int(shock["direction"])
    t0 = int(shock["t0_minute"])
    p_ref = float(bars.loc[t0, "p"])                    # last trade as of the decision (close of t0)
    limit = float(np.clip(p_ref - side * offset, 0.01, 0.99))   # sell above / buy below the last price
    basis = limit if side == 1 else 1 - limit
    shares = STAKE_USD / basis
    live_from = (t0 + 1 + LATENCY_MIN) * 60
    out = dict(shock_id=shock["shock_id"], offset=offset, ttl=ttl, rule=rule, side=side,
               p_ref=p_ref, limit=limit, filled=False)
    f = maker_fill(tr, live_from, ttl, side, limit, rule, shares)
    if f is None:
        return out
    fill_ts, px = f
    fm = fill_ts // 60
    exit_px, settled, xm = exit_price(bars, fm + HOLD_MIN, side, shock, ex)
    pnl = side * (exit_px - px) - (0.0 if settled else fee(exit_px, rate))
    out.update(filled=True, wait_min=(fill_ts - live_from) / 60, fill_minute=int(fm), exit_minute=xm,
               exit_px=exit_px, settled=settled, pnl_per_share=pnl, ret=pnl / basis)
    p = bars["p"]
    for h in MARKOUTS:                                  # signed move of the last price from our fill price
        out[f"markout_{h}"] = side * (p.get(fm + h, p.iloc[-1]) - px)
    return out


# --- run -------------------------------------------------------------------------------

def load_inputs():
    shocks = pd.read_parquet(NEWS / "shocks.parquet")
    fees = pd.read_parquet(CACHE / "fees.parquet").set_index("market_id")["fee_rate"]
    shocks["fee_rate"] = shocks["market_id"].astype(str).map(fees)
    if shocks["fee_rate"].isna().any():
        raise SystemExit("fees missing for some markets: run the `fees` stage")
    return shocks


def summary(df: pd.DataFrame, col: str, n_shocks: int) -> dict:
    d = df.dropna(subset=[col])
    if len(d) == 0:
        return dict(n=0, fill_rate=0.0)
    x = d[col].to_numpy() * 100
    return dict(n=len(d), fill_rate=len(d) / n_shocks, mean_c=x.mean(), median_c=float(np.median(x)),
                win=float((x > 0).mean()), t_clustered=cluster_t(x, d["event_id"].to_numpy()),
                events=d["event_id"].nunique())


def stage_run() -> None:
    shocks = load_inputs()
    ex, xc = ExecConfig(), ExitConfig()
    taker, maker = [], []
    for cid, grp in shocks.groupby("condition_id"):
        tr = pd.read_parquet(NEWS / "trades" / f"{cid}.parquet").sort_values("ts", kind="stable").reset_index(drop=True)
        bars = make_bars(tr, ex=ex)
        for s in grp.to_dict("records"):
            rate = float(s["fee_rate"])
            exr = dataclasses.replace(ex, fee_rate=rate)
            w = ShockWindow(bars.loc[s["t0_minute"]:])
            a = simulate_trade(w, s, 0, exr, xc)        # Strategy A, the full analysis's own code
            if a is not None:
                taker.append(dict(a, event_id=s["event_id"]))
            for off in OFFSETS:
                for ttl in TTLS:
                    for rule in RULES:
                        maker.append(dict(simulate_maker(tr, bars, s, off, ttl, rule, rate, ex),
                                          event_id=s["event_id"]))
    taker, maker = pd.DataFrame(taker), pd.DataFrame(maker)
    n = len(shocks)
    RESULTS.mkdir(parents=True, exist_ok=True)
    taker.to_csv(RESULTS / "taker_A.csv", index=False)
    maker.to_csv(RESULTS / "maker_trades.csv", index=False)

    a_pnl = taker.set_index("shock_id")["pnl_per_share"]
    a_gross = taker.set_index("shock_id").eval("side * (exit_px - entry_px)")

    rows = []
    for (off, ttl, rule), g in maker.groupby(["offset", "ttl", "rule"]):
        filled = g[g["filled"]]
        r = dict(offset_c=round(off * 100), ttl=ttl, rule=rule, **summary(filled, "pnl_per_share", n))
        a_f, a_u = a_pnl.reindex(filled["shock_id"]), a_pnl.reindex(g.loc[~g["filled"], "shock_id"])
        r.update(A_on_filled_c=a_f.mean() * 100, A_on_unfilled_c=a_u.mean() * 100,
                 markout_60_c=filled["markout_60"].mean() * 100 if len(filled) else np.nan,
                 markout_360_c=filled["markout_360"].mean() * 100 if len(filled) else np.nan)
        rows.append(r)
    grid = pd.DataFrame(rows)
    grid.to_csv(RESULTS / "grid.csv", index=False)

    a_all = summary(taker.assign(event_id=taker["event_id"]), "pnl_per_share", n)
    print(f"{n} shocks on {shocks.condition_id.nunique()} legs in {shocks.event_id.nunique()} events; "
          f"fee rates: {shocks.fee_rate.value_counts().to_dict()}")
    mid_bounce = taker.eval("side * (exit_px - p_entry_ref)").mean() * 100
    print(f"\nStrategy A (taker): n={a_all['n']}  net {a_all['mean_c']:+.2f}c/share "
          f"(t {a_all['t_clustered']:.2f})  |  after spread, before fees {a_gross.mean() * 100:+.2f}c  |  "
          f"entry-at-last-price to exit-bid/ask {mid_bounce:+.2f}c  |  mean spread at entry "
          f"{taker['spread_at_entry'].mean() * 100:.2f}c")
    p = grid[(grid.offset_c == round(PRIMARY["offset"] * 100)) & (grid.ttl == PRIMARY["ttl"])
             & (grid.rule == PRIMARY["rule"])].iloc[0]
    print(f"\nPRIMARY maker (offset {PRIMARY['offset'] * 100:.0f}c, TTL {PRIMARY['ttl']}m, {PRIMARY['rule']}):")
    print(p.to_string())
    pd.set_option("display.width", 200)
    print("\nFull grid (cents per share; t clustered by event):")
    print(grid.round(3).to_string(index=False))


if __name__ == "__main__":
    {"fees": stage_fees, "run": stage_run}[sys.argv[1]]()
