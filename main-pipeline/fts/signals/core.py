"""P2 — Signals. Owner: P2. Turns prices + trades into the shocks table.

Done = main-pipeline/tests/acceptance/test_p2_signals.py passes on the synthetic events,
then build_shock_table runs on real data and is saved with fts.io.save(df, "shocks").
Definitions are in CLAUDE.md and the plan's signal spec; parameters in config.yaml.

Conventions used here (all follow CLAUDE.md):
- Every event is put on a regular one-minute grid. A leg with no new price in a
  minute keeps its last mid (forward fill): no update means the price did not change.
- tau - 1 is the last pre-shock minute. dz, dp, p_pre, CR, E_h and R are all
  measured from it.
- Volumes are in shares (1 share pays $1), not dollars.
- YES-equivalent flow: buying YES or selling NO is +size; selling YES or buying NO
  is -size (a NO share is a short YES share).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from fts import schemas

MINUTE = pd.Timedelta(minutes=1)


# --------------------------------------------------------------------------------------
# Shared helpers
# --------------------------------------------------------------------------------------

@dataclass
class _Event:
    event_id: str
    legs: list[str]
    category: str | None
    end_time: pd.Timestamp
    sched_end: pd.Timestamp  # scheduled end, known in advance (end_time is the actual close, known only after)
    mid: pd.DataFrame   # index: minute grid, columns: leg_id
    bid: pd.DataFrame
    ask: pd.DataFrame


def _logit(p):
    p = np.clip(np.asarray(p, dtype=float), 1e-6, 1 - 1e-6)
    return np.log(p / (1 - p))


def _universe(events: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    """neg_risk events with at least universe.min_legs legs. All their legs are kept,
    including placeholder and "Other" legs, because event sums need every leg.
    (The volume filter, universe.min_volume_usd, is applied by P1 when building events.)"""
    ev = events[events["neg_risk"].astype(bool)]
    n = ev.groupby("event_id")["leg_id"].transform("nunique")
    return ev[n >= cfg["universe"]["min_legs"]]


def _event_frames(prices: pd.DataFrame, events: pd.DataFrame, cfg: dict) -> dict[str, _Event]:
    ev = _universe(events, cfg)
    px = prices[prices["leg_id"].isin(ev["leg_id"])].copy()
    px["ts"] = px["ts"].dt.floor("min")
    out: dict[str, _Event] = {}
    for eid, legs_df in ev.groupby("event_id", sort=False):
        legs = list(legs_df["leg_id"])
        sub = px[px["leg_id"].isin(legs)]
        end_time = legs_df["end_time"].max() if "end_time" in legs_df else pd.NaT
        # The 48 h rule must use what a trader knew at the time: the scheduled end. The actual
        # close (end_time) is often days earlier when news settles an event, and filtering on it
        # drops exactly the news shocks before an early resolution. Fall back on end_time only
        # when the events table carries no scheduled_end (e.g. synthetic data).
        sched = legs_df["scheduled_end"].max() if "scheduled_end" in legs_df else pd.NaT
        sched_end = sched if pd.notna(sched) else end_time
        if sub.empty:
            continue
        grid = pd.date_range(sub["ts"].min(), sub["ts"].max(), freq="min")

        def wide(col: str) -> pd.DataFrame:
            w = sub.pivot_table(index="ts", columns="leg_id", values=col, aggfunc="last")
            return w.reindex(index=grid, columns=legs).ffill()

        out[eid] = _Event(
            event_id=eid, legs=legs,
            category=legs_df["category"].iloc[0] if "category" in legs_df else None,
            end_time=end_time,
            sched_end=sched_end,
            mid=wide("mid"), bid=wide("bid"), ask=wide("ask"),
        )
    return out


def _at(frame: pd.DataFrame | pd.Series, ts: pd.Timestamp):
    """Row (or value) at minute ts, or NaN if ts is outside the data."""
    if ts < frame.index[0] or ts > frame.index[-1]:
        if isinstance(frame, pd.DataFrame):
            return pd.Series(np.nan, index=frame.columns)
        return np.nan
    return frame.loc[ts]


# --------------------------------------------------------------------------------------
# S2. Shock detection and onset
# --------------------------------------------------------------------------------------

def _detect(frames: dict[str, _Event], cfg: dict) -> pd.DataFrame:
    sc = cfg["shock"]
    w, k = int(sc["window_min"]), float(sc["k_logodds"])
    floor, pmin, pmax = float(sc["min_abs_move"]), float(sc["price_min"]), float(sc["price_max"])
    cooldown = pd.Timedelta(hours=sc["cooldown_hours"])
    late = pd.Timedelta(hours=sc["exclude_last_hours"])

    rows = []
    for e in frames.values():
        grid = e.mid.index
        not_late = (np.ones(len(grid), bool) if pd.isna(e.sched_end)
                    else np.asarray(grid <= e.sched_end - late))
        for leg in e.legs:
            p = e.mid[leg].to_numpy(dtype=float)
            if np.isnan(p).all() or len(p) <= w:
                continue
            z = _logit(p)
            z[np.isnan(p)] = np.nan
            p_lag = np.full_like(p, np.nan)
            p_lag[w:] = p[:-w]
            z_lag = np.full_like(z, np.nan)
            z_lag[w:] = z[:-w]
            dz_w, dp_w = z - z_lag, p - p_lag
            inside = (p >= pmin) & (p <= pmax) & (p_lag >= pmin) & (p_lag <= pmax)
            with np.errstate(invalid="ignore"):
                cond = (np.abs(dz_w) > k) & (np.abs(dp_w) >= floor) & inside & not_late
            dz1 = np.abs(np.diff(z, prepend=np.nan))  # dz1[i] = |z[i] - z[i-1]|

            next_ok = grid[0]
            for i0 in np.flatnonzero(cond):
                t0 = grid[i0]
                if t0 < next_ok:
                    continue
                lo = max(i0 - w, 1)
                seg = dz1[lo:i0 + 1]
                if np.isnan(seg).all():
                    continue
                itau = lo + int(np.nanargmax(seg))
                ipre = itau - 1
                if np.isnan(p[ipre]):
                    continue
                rows.append(dict(
                    event_id=e.event_id, leg_id=leg, category=e.category,
                    t0=t0, tau=grid[itau], direction=int(np.sign(dp_w[i0])),
                    p_pre=float(p[ipre]),
                    dz=float(z[i0] - z[ipre]), dp=float(p[i0] - p[ipre]),
                    duration_min=int(i0 - itau),
                    n_legs=len(e.legs),
                    hours_to_resolution=(float((e.sched_end - t0) / pd.Timedelta(hours=1))
                                         if not pd.isna(e.sched_end) else np.nan),
                ))
                next_ok = t0 + cooldown
    cols = ["event_id", "leg_id", "category", "t0", "tau", "direction", "p_pre", "dz", "dp",
            "duration_min", "n_legs", "hours_to_resolution"]
    df = pd.DataFrame(rows, columns=cols)
    if not df.empty:
        df["slow"] = df["duration_min"] > sc["slow_shock_min"]
    return df.sort_values(["t0", "event_id", "leg_id"], kind="stable").reset_index(drop=True)


def detect_shocks(prices: pd.DataFrame, events: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    """S2. One row per shock: event_id, leg_id, t0, tau, direction, p_pre, dz, dp, duration_min.
    Shock: |dz over shock.window_min| > k AND |dp| >= min_abs_move, price inside
    [price_min, price_max], not in the last exclude_last_hours, one per leg per cooldown.
    tau = minute of the largest one-minute |dz| in [t0 - window, t0].

    Uses only prices up to t0, so nothing from after detection can leak in.
    Also returns category, n_legs, hours_to_resolution and slow (duration > slow_shock_min)."""
    return _detect(_event_frames(prices, events, cfg), cfg)


# --------------------------------------------------------------------------------------
# S3. Coherence, event sum, band, restoration
# --------------------------------------------------------------------------------------

def _coherence(e: _Event, s: pd.Series, cfg: dict) -> dict:
    co = cfg["coherence"]
    i, tau, d = s["leg_id"], s["tau"], s["direction"]
    pre = _at(e.mid, tau - MINUTE)
    others = [j for j in e.legs if j != i and pre[j] >= co["min_leg_price"]]
    tail = [j for j in e.legs if j != i and not (pre[j] >= co["min_leg_price"])]
    out = {}
    for h in co["horizons_min"]:
        now = _at(e.mid, tau + h * MINUTE)
        den = now[i] - pre[i]
        num = -(now[others] - pre[others]).sum(min_count=1) if others else 0.0
        if np.isnan(den):
            out[f"cr_{h}"], out[f"reverted_by_{h}"] = np.nan, pd.NA
        elif d * den < co["reverted_tol"]:  # back within 1pp of the start (or past it)
            out[f"cr_{h}"], out[f"reverted_by_{h}"] = np.nan, True
        else:
            out[f"cr_{h}"], out[f"reverted_by_{h}"] = float(num / den), False
        out[f"tail_move_{h}"] = float((now[tail] - pre[tail]).sum()) if tail else 0.0
    return out


def _band(e: _Event, s: pd.Series, cfg: dict) -> dict:
    tau = s["tau"]
    S = e.mid.sum(axis=1, min_count=len(e.legs))
    W = e.ask.sum(axis=1, min_count=len(e.legs)) - e.bid.sum(axis=1, min_count=len(e.legs))
    s_pre, w_pre = _at(S, tau - MINUTE), _at(W, tau - MINUTE)
    out = {"band_pre": float(w_pre)}
    for h in cfg["coherence"]["horizons_min"]:
        dS = _at(S, tau + h * MINUTE) - s_pre
        out[f"e_{h}"] = float(dS / (w_pre / 2)) if w_pre and w_pre > 0 else np.nan
    leg_spread = _at(e.ask[s["leg_id"]], tau - MINUTE) - _at(e.bid[s["leg_id"]], tau - MINUTE)
    out["spread_pre"] = float(leg_spread)
    return out


def _restoration(e: _Event, s: pd.Series, cfg: dict) -> dict:
    """Ex post label. D(t) = S(t) - S(tau-1); peak in [tau, tau+15]; end = first minute
    after the peak with |D| < 25% of the peak, capped at tau + 6 h.
    R = change in p_i / change in D from peak to end. Missing if |D| never exceeds 1pp."""
    rc = cfg["restoration"]
    nan = {"R": np.nan, "t_pk": pd.NaT, "t_end": pd.NaT}
    tau, i = s["tau"], s["leg_id"]
    S = e.mid.sum(axis=1, min_count=len(e.legs))
    D = S - _at(S, tau - MINUTE)
    win = D.loc[tau: tau + rc["peak_search_min"] * MINUTE].dropna()
    if win.empty:
        return nan
    t_pk = win.abs().idxmax()
    peak = D.loc[t_pk]
    if abs(peak) < rc["min_peak_dev"]:
        return nan
    cap = tau + pd.Timedelta(hours=rc["max_hours"])
    after = D.loc[t_pk + MINUTE: cap].dropna()
    if after.empty:
        return nan
    hit = after[after.abs() < rc["end_fraction"] * abs(peak)]
    t_end = hit.index[0] if len(hit) else after.index[-1]
    dD = D.loc[t_end] - peak
    dpi = e.mid.at[t_end, i] - e.mid.at[t_pk, i]
    R = float(dpi / dD) if abs(dD) > 0 else np.nan
    return {"R": R, "t_pk": t_pk, "t_end": t_end}


# --------------------------------------------------------------------------------------
# S4. Arbitrage bundles, arb share, flow coherence
# --------------------------------------------------------------------------------------

def _with_events(trades: pd.DataFrame, events: pd.DataFrame) -> pd.DataFrame:
    t = trades.merge(events[["leg_id", "event_id"]], on="leg_id", how="inner")
    yes_buy = (t["outcome"] == "YES") == (t["side"] == "BUY")
    t["yes_flow"] = np.where(yes_buy, 1.0, -1.0) * t["size"]
    return t


def _find_bundles(t: pd.DataFrame, events: pd.DataFrame, cfg: dict):
    """Return (bundles table, index labels of trades that belong to a bundle)."""
    ac = cfg["arbitrage"]
    n_legs = events.groupby("event_id")["leg_id"].nunique()
    buys = t[(t["side"] == "BUY") & t["wallet"].notna()]
    if buys.empty:
        return pd.DataFrame(columns=["event_id", "wallet", "tx_hash", "ts", "n_legs", "volume"]), set()
    # Only (event, wallet, token) groups that ever touch enough legs can hold a bundle.
    need = (n_legs.reindex(buys["event_id"]).to_numpy() * ac["min_leg_share"])
    reach = buys.groupby(["event_id", "wallet", "outcome"])["leg_id"].transform("nunique")
    cand = buys[reach.to_numpy() >= need]

    rows, members = [], set()
    for (eid, wallet, _tok), g in cand.groupby(["event_id", "wallet", "outcome"], sort=False):
        g = g.sort_values(["block", "ts"])
        blocks = g["block"].to_numpy()
        start = 0
        for j in range(1, len(g) + 1):
            # close the group when the next trade is more than max_block_gap blocks
            # after the group's first block (one tx always shares a block)
            if j == len(g) or blocks[j] - blocks[start] > ac["max_block_gap"]:
                grp = g.iloc[start:j]
                if grp["leg_id"].nunique() >= ac["min_leg_share"] * n_legs[eid]:
                    rows.append(dict(event_id=eid, wallet=wallet, tx_hash=grp["tx_hash"].iloc[0],
                                     ts=grp["ts"].iloc[0], n_legs=int(grp["leg_id"].nunique()),
                                     volume=float(grp["size"].sum())))
                    members.update(grp.index)
                start = j
    return pd.DataFrame(rows, columns=["event_id", "wallet", "tx_hash", "ts", "n_legs", "volume"]), members


def arb_bundles(trades: pd.DataFrame, events: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    """S4. Rows: event_id, wallet, tx_hash (or first tx of a 2-block group), ts, n_legs, volume.
    A bundle = one wallet buying the same token (all YES or all NO) on >= min_leg_share
    of an event's legs within one tx or max_block_gap blocks.
    (Neg Risk Adapter conversion calls are not in the trades table yet: add them once
    P1's on-chain pull includes them.)"""
    return _find_bundles(_with_events(trades, events), events, cfg)[0]


def _arb_wallets(bundles: pd.DataFrame, cfg: dict) -> set[str]:
    """Wallets with min_bundles_for_arb_wallet+ bundles, counted in the training period only."""
    b = bundles
    train_end = cfg["evaluation"].get("train_end")
    if train_end is not None:
        b = b[b["ts"] <= pd.Timestamp(train_end)]
    counts = b["wallet"].value_counts()
    return set(counts[counts >= cfg["arbitrage"]["min_bundles_for_arb_wallet"]].index)


def _flow(t_ev: pd.DataFrame, s: pd.Series, e: _Event, is_arb: pd.Series, cfg: dict) -> dict:
    co = cfg["coherence"]
    i, tau = s["leg_id"], s["tau"]
    pre = _at(e.mid, tau - MINUTE)
    others = [j for j in e.legs if j != i and pre[j] >= co["min_leg_price"]]
    out = {}
    for h in co["horizons_min"]:
        m = (t_ev["ts"] >= tau) & (t_ev["ts"] <= tau + h * MINUTE)
        win, arb = t_ev[m], is_arb[m]
        tot = win["size"].sum()
        out[f"arb_share_{h}"] = float(win.loc[arb, "size"].sum() / tot) if tot > 0 else np.nan
        flow = win[~arb].groupby("leg_id")["yes_flow"].sum()
        f_i = flow.get(i, 0.0)
        f_o = flow.reindex(others).fillna(0.0).sum()
        out[f"fc_{h}"] = float(-f_o / f_i) if f_i * s["direction"] > 0 else np.nan
    return out


# --------------------------------------------------------------------------------------
# S5. Exhaustion
# --------------------------------------------------------------------------------------

def _exhaustion(e: _Event, t_leg: pd.DataFrame, s: pd.Series, cfg: dict):
    """First 10-min window after t0 whose shocked-leg volume is at least the median
    10-min volume of the shock window [t0 - 60, t0) and whose |change in z| is below
    0.1 k. Returns the window's END (the first moment the signal is known), else NaT."""
    xc, sc = cfg["exhaustion"], cfg["shock"]
    L, t0, i = int(xc["window_min"]), s["t0"], s["leg_id"]
    w = int(sc["window_min"])
    vol = (t_leg.set_index("ts")["size"].resample("min").sum()
           .reindex(e.mid.index, fill_value=0.0))
    starts = [t0 - (w - m * L) * MINUTE for m in range(w // L)]
    med = float(np.median([vol.loc[a: a + (L - 1) * MINUTE].sum() for a in starts]))
    z = pd.Series(_logit(e.mid[i].to_numpy()), index=e.mid.index)
    max_dz = xc["max_dz_frac_of_k"] * sc["k_logodds"]
    roll = vol.rolling(L).sum()  # volume of the L minutes ending at each minute (inclusive)
    last = min(t0 + pd.Timedelta(hours=xc["max_wait_hours"]), e.mid.index[-1])
    for end in pd.date_range(t0 + L * MINUTE, last, freq="min"):
        v = roll.loc[end - MINUTE]          # minutes [end - L, end)
        if v > 0 and v >= med and abs(z.loc[end] - z.loc[end - L * MINUTE]) < max_dz:
            return end
    return pd.NaT


# --------------------------------------------------------------------------------------
# Assemble
# --------------------------------------------------------------------------------------

def build_shock_table(prices: pd.DataFrame, trades: pd.DataFrame, events: pd.DataFrame,
                      cfg: dict) -> pd.DataFrame:
    """S2-S5. Full shocks table (shocks schema): CR at every horizon, reverted flags,
    tail moves, event sum band and E_h, arb_share and flow coherence, exhaustion time,
    and the ex-post restoration share R with t_pk, t_end."""
    frames = _event_frames(prices, events, cfg)
    shocks = _detect(frames, cfg)
    t = _with_events(trades, events)
    bundles, members = _find_bundles(t, events, cfg)
    arb_w = _arb_wallets(bundles, cfg)
    is_arb_all = pd.Series(t.index.isin(list(members)), index=t.index) | t["wallet"].isin(arb_w)
    t_by_event = {eid: g for eid, g in t.groupby("event_id", sort=False)}

    rows = []
    for _, s in shocks.iterrows():
        e = frames[s["event_id"]]
        t_ev = t_by_event.get(s["event_id"], t.iloc[:0])
        row = s.to_dict()
        row["shock_id"] = f"{s['leg_id']}-{s['t0']:%Y%m%d%H%M}"
        row.update(_coherence(e, s, cfg))
        row.update(_band(e, s, cfg))
        row.update(_flow(t_ev, s, e, is_arb_all.loc[t_ev.index], cfg))
        row["exhaustion_time"] = _exhaustion(e, t_ev[t_ev["leg_id"] == s["leg_id"]], s, cfg)
        row.update(_restoration(e, s, cfg))
        rows.append(row)

    cols = list(schemas.SCHEMAS["shocks"])
    extra = ["slow", "cr_15", "tail_move_1", "tail_move_15", "e_1", "e_15",
             "arb_share_1", "arb_share_15", "fc_1", "fc_15"]
    df = pd.DataFrame(rows)
    if df.empty:
        df = pd.DataFrame(columns=cols)
    for c in cols:
        if c not in df.columns:
            df[c] = np.nan
    df = df[cols + [c for c in extra if c in df.columns and c not in cols]]
    for c in ("t0", "tau", "exhaustion_time", "t_pk", "t_end"):
        df[c] = pd.to_datetime(df[c])
    for c in ("duration_min", "direction", "n_legs"):
        df[c] = df[c].astype("int64")
    for c in [c for c in df.columns if c.startswith("reverted_by_")]:
        df[c] = df[c].astype("boolean")
    for c in ("shock_id", "event_id", "leg_id", "category"):
        df[c] = df[c].astype(object)
    return df.sort_values("t0", kind="stable").reset_index(drop=True)
