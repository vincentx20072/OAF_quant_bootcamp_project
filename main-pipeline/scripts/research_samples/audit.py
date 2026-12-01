"""Data-quality audit of the shocks: which ones are artefacts of the data (false jumps), sit
where the price is hypersensitive (near resolution / near 0 or 1), or where the spread is wide.

Training period only (same seal as run.py). For every shock it measures:

  ex ante (known at detection, so usable as an exclusion rule)
    n_tr_move, usd_move   trades / dollars on the shocked leg during the move [tau, t0]
    gap_pre_min           minutes since the leg's previous trade before tau (stale p_pre)
    leg_age_h             hours since the leg's first trade (opening price discovery)
    spread_pre            trade-based spread before tau: median gap between consecutive
                          opposite-side taker trades <= 5 min apart (buy ~ ask, sell ~ bid)
    p_lo / p_hi           lowest / highest of p_pre and p at t0
    event_max_p           highest leg mid in the event at tau - 1 (>= 0.9: event nearly decided)
    sum_dev               |sum of leg mids - 1| at tau - 1 (stale or missing legs)
    new_leg_nearby        another leg of the event first traded within 60 min of tau
    other_leg             the "Other" leg, or a generic placeholder name
    hours_to_sched_end    hours from t0 to the scheduled end
  ex post (diagnostics only; using them as filters would be look-ahead)
    next_retrace          share of the move undone by the first trade after t0
    instant_revert        next trade within 2 min undoes >= 75% of the move
    hours_to_leg_close    hours from t0 to the leg's actual close

    PYTHONPATH=main-pipeline python main-pipeline/scripts/research_samples/audit.py weather economy ...
    ... audit.py --clean boxoffice ...   # also re-run P3 + P4 on the shocks with no flag
"""
from __future__ import annotations

import copy
import json
import re
import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run import ds_cfg, work  # noqa: E402

from fts import io  # noqa: E402
from fts.signals.analysis import sealed  # noqa: E402

warnings.filterwarnings("ignore")
MIN = pd.Timedelta(minutes=1)
PLACEHOLDER = re.compile(r"^(other|placeholder\b.*|(person|company|movie|team|player|option|candidate) [a-z])$", re.I)

# Exclusion rules, all known at detection. Fixed from the mechanism; the dollar floor follows the
# niche research ($1,000 for politics and broad samples, $100 for thin niches such as weather).
ACTIVITY_USD = {"politics": 1000, "broad": 1000, "sample2024": 1000}   # every other sample: 100
RULES = {
    "thin_move":     "fewer than 5 trades or under the dollar floor on the leg in the 60 min up to detection",
    "stale_pre":     "no trade on the leg in the 60 min before the move",
    "new_leg":       "leg first traded under 24 h before the shock",
    "wide_spread":   "trade-based spread before the move above 5c (kept when not measurable)",
    "extreme_price": "shocked leg below 10% or above 90% before or after the move",
    "event_decided": "another leg of the event at 90% or more",
    "structure":     "'Other'/placeholder leg, or a new leg started trading within 60 min",
    "bad_onset":     "move measured from the onset is under 3pp or has the opposite sign",
}
# The same rules grouped by the problem they catch, in the order the waterfall removes them.
GROUPS = {
    "false jump (thin, stale or mis-measured move)": ["thin_move", "stale_pre", "bad_onset"],
    "near 0/1 or event already decided": ["extreme_price", "event_decided"],
    "new leg, 'Other'/placeholder leg, leg added": ["new_leg", "structure"],
    "wide spread": ["wide_spread"],
}
MIN_CLEAN = 30   # fewer clean shocks than this: no re-run, the sample is reported as too thin
# Normalised cost (the user's choice, 2026-12-01): a flat 2c bid-ask spread everywhere, i.e. buy
# 1c above the mid and sell 1c below, instead of the spread table from one live book snapshot.
# Actual taker fees still apply. P3 times entries and exits from mids only, so re-pricing a log
# as gross - spread - fees is exact (checked against a P3 run with the spread forced to 2c).
FLAT_SPREAD_PP = 2.0


def yes_side(tr: pd.DataFrame) -> pd.DataFrame:
    tr = tr.copy()
    yes = tr["outcome"].eq("YES")
    tr["yes_px"] = np.where(yes, tr["price"], 1 - tr["price"])
    buy = tr["side"].str.upper().eq("BUY")
    tr["push"] = np.where(yes == buy, 1, -1)            # taker buy YES / sell NO pushes YES up
    tr["usd"] = tr["size"] * tr["price"]
    return tr.sort_values("ts", kind="stable")


def pair_spread(ts: np.ndarray, px: np.ndarray, push: np.ndarray, max_gap_s: float = 300) -> float:
    """Median (up price - down price) over consecutive opposite-side trades <= max_gap_s apart."""
    if len(ts) < 2:
        return np.nan
    opp = push[1:] != push[:-1]
    close = (ts[1:] - ts[:-1]) / 1e9 <= max_gap_s
    k = np.flatnonzero(opp & close)
    if len(k) == 0:
        return np.nan
    a, b = k, k + 1
    diff = np.where(push[b] == 1, px[b] - px[a], px[a] - px[b])
    return float(np.median(diff))


def cfg_for(ds: str) -> dict:
    """The research samples, plus the earlier 2024 run (all categories incl. sports, 60 s delay;
    its shocks were built before the 48 h rule moved to the scheduled end)."""
    if ds != "sample2024":
        return ds_cfg(ds)
    cfg = io.load_config()
    cfg["data"].update(source="real", release="sample2024", out_dir="data/out_sample2024_delay60")
    cfg["execution"]["entry_delay_s"] = 60   # as in that run (and in run.py's ds_cfg)
    cfg["evaluation"]["train_end"] = "2024-12-31 23:59:00"
    return cfg


def audit(ds: str) -> pd.DataFrame:
    cfg = cfg_for(ds)
    shocks = io.load("shocks", cfg)                     # saved by analysis.run: training period only
    tr = yes_side(sealed(io.load("trades", cfg, prefer_outputs=False), "ts", cfg))
    px = sealed(io.load("prices", cfg, prefer_outputs=False), "ts", cfg)
    ev = io.load("events", cfg, prefer_outputs=False)
    legs_of = ev.groupby("event_id")["leg_id"].apply(list).to_dict()
    leg_close = ev.set_index("leg_id")["end_time"].to_dict()
    leg_name = ev.set_index("leg_id")["leg_name"].fillna("").to_dict()
    is_other = ev.set_index("leg_id")["neg_risk_other"].fillna(False).to_dict()

    T = {leg: (g["ts"].to_numpy("datetime64[ns]").astype("int64"), g["yes_px"].to_numpy(float),
               g["push"].to_numpy(int), g["usd"].to_numpy(float)) for leg, g in tr.groupby("leg_id")}
    P = {leg: (g["ts"].to_numpy("datetime64[ns]").astype("int64"), g["mid"].to_numpy(float))
         for leg, g in px.sort_values("ts").groupby("leg_id")}
    first_trade = {leg: v[0][0] for leg, v in T.items() if len(v[0])}

    def ns(t):
        return pd.Timestamp(t).value

    rows = []
    for s in shocks.itertuples():
        leg, d = s.leg_id, int(s.direction)
        tau, t0 = ns(s.tau), ns(s.t0)
        ts, yp, push, usd = T.get(leg, (np.array([], "int64"),) + (np.array([]),) * 3)
        i_tau = np.searchsorted(ts, tau)                 # first trade at/after tau
        i_end = np.searchsorted(ts, t0 + MIN.value)      # first trade after the detection minute
        i_60 = np.searchsorted(ts, tau - 60 * MIN.value)
        p_t0 = s.p_pre + s.dp
        r = dict(shock_id=s.shock_id, event_id=s.event_id, leg_id=leg, t0=s.t0, direction=d,
                 p_pre=s.p_pre, p_t0=p_t0, dp=s.dp, dz=s.dz, duration_min=s.duration_min,
                 hours_to_sched_end=s.hours_to_resolution, cr_5=s.cr_5,
                 reverted_by_1=s.reverted_by_1, reverted_by_5=s.reverted_by_5)
        i_w0 = np.searchsorted(ts, t0 - 60 * MIN.value)  # the 60-min detection window
        r["n_tr_win"] = int(i_end - i_w0)
        r["usd_win"] = float(usd[i_w0:i_end].sum())
        r["n_tr_move"] = int(i_end - i_tau)
        r["usd_move"] = float(usd[i_tau:i_end].sum())
        r["gap_pre_min"] = (tau - ts[i_tau - 1]) / MIN.value if i_tau > 0 else np.nan
        r["n_tr_60_pre"] = int(i_tau - i_60)
        r["leg_age_h"] = (t0 - first_trade[leg]) / 3.6e12 if leg in first_trade else np.nan
        r["spread_pre"] = pair_spread(ts[i_60:i_tau], yp[i_60:i_tau], push[i_60:i_tau])
        i_post = np.searchsorted(ts, t0 + 61 * MIN.value)
        r["spread_post"] = pair_spread(ts[i_end:i_post], yp[i_end:i_post], push[i_end:i_post])
        if i_end < len(ts):
            r["next_gap_min"] = (ts[i_end] - t0) / MIN.value
            r["next_retrace"] = d * (p_t0 - yp[i_end]) / abs(s.dp)
        else:
            r["next_gap_min"], r["next_retrace"] = np.nan, np.nan
        # event state at tau - 1
        mids, new_leg = [], False
        for other in legs_of.get(s.event_id, []):
            pts, pm = P.get(other, (np.array([], "int64"), np.array([])))
            j = np.searchsorted(pts, tau - MIN.value, side="right")
            if j > 0:
                mids.append((other, pm[j - 1]))
            if other != leg and other in first_trade and abs(first_trade[other] - tau) <= 60 * MIN.value:
                new_leg = True
        others = [m for o, m in mids if o != leg]
        r["event_max_p"] = max(others) if others else np.nan
        r["sum_dev"] = abs(sum(m for _, m in mids) - 1) if mids else np.nan
        r["new_leg_nearby"] = new_leg
        r["other_leg"] = bool(is_other.get(leg)) or bool(PLACEHOLDER.match(leg_name.get(leg, "").strip()))
        close = leg_close.get(leg)
        r["hours_to_leg_close"] = (pd.Timestamp(close) - s.t0) / pd.Timedelta(hours=1) if pd.notna(close) else np.nan
        rows.append(r)
    a = pd.DataFrame(rows)
    a["p_lo"] = a[["p_pre", "p_t0"]].min(axis=1)
    a["p_hi"] = a[["p_pre", "p_t0"]].max(axis=1)
    a["instant_revert"] = (a["next_gap_min"] <= 2) & (a["next_retrace"] >= 0.75)
    a["thin_move"] = (a["n_tr_win"] < 5) | (a["usd_win"] < ACTIVITY_USD.get(ds, 100))
    a["stale_pre"] = a["gap_pre_min"].isna() | (a["gap_pre_min"] > 60)
    a["new_leg"] = a["leg_age_h"] < 24
    a["wide_spread"] = a["spread_pre"] > 0.05
    a["extreme_price"] = (a["p_lo"] < 0.10) | (a["p_hi"] > 0.90)
    a["event_decided"] = a["event_max_p"] >= 0.90
    a["structure"] = a["other_leg"] | a["new_leg_nearby"]
    a["bad_onset"] = (np.sign(a["dp"]) != a["direction"]) | (a["dp"].abs() < cfg["shock"]["min_abs_move"])
    a["clock"] = pd.to_datetime(a["t0"]).dt.strftime("%H:%M")
    a["any_flag"] = a[list(RULES)].any(axis=1)
    a.insert(0, "dataset", ds)

    log = io.load("trades_log", cfg)
    A = log[log["strategy"] == "A"].assign(gross=lambda x: x["pnl_pp"] + x["costs_pp"])
    a = a.merge(A[["shock_id", "gross", "costs_pp", "pnl_pp"]], on="shock_id", how="left")
    a.to_parquet(work(ds) / "audit_shocks.parquet", index=False)
    return a


def near_close(a: pd.DataFrame) -> pd.DataFrame:
    """Ex-post diagnostic: shocks shortly before the leg actually closed, and how many of them
    an ex-ante rule (extreme price or event decided) would have caught anyway."""
    rows = []
    for h in (6, 24, 48, 168):
        g = a[a["hours_to_leg_close"] <= h]
        caught = g["extreme_price"] | g["event_decided"]
        rows.append(dict(dataset=a["dataset"].iloc[0], within_h=h, shocks=len(g), share=len(g) / len(a),
                         caught_ex_ante=caught.mean() if len(g) else np.nan,
                         A_gross=g["gross"].mean(), A_net=g["pnl_pp"].mean()))
    return pd.DataFrame(rows)


def clustered_t(x: pd.Series, groups: pd.Series) -> float:
    """t-stat of the mean with event-clustered (CR0) standard errors."""
    x = x.astype(float)
    if len(x) < 2:
        return np.nan
    s = (x - x.mean()).groupby(groups.to_numpy()).sum()
    se = np.sqrt((s ** 2).sum()) / len(x)
    return float(x.mean() / se) if se > 0 else np.nan


def issues(a: pd.DataFrame) -> dict:
    """One row per sample: how thin the typical shock is and the share caught by each rule."""
    r = dict(dataset=a["dataset"].iloc[0], shocks=len(a), events=a["event_id"].nunique(),
             one_trade_move=(a["n_tr_move"] <= 1).mean(), median_trades_60m=a["n_tr_win"].median(),
             median_usd_60m=a["usd_win"].median(), instant_revert=a["instant_revert"].mean())
    r |= {f: a[f].mean() for f in [*RULES, "any_flag"]}
    r["clean_shocks"] = int((~a["any_flag"]).sum())
    r["clean_events"] = a.loc[~a["any_flag"], "event_id"].nunique()
    return r


def taker_fee_pp(log: pd.DataFrame, fees: pd.DataFrame) -> np.ndarray:
    """P3's taker fee, rate * p * (1 - p) per side in pp, at the logged fill prices, with the rate
    in force for the trade's category at entry and at exit (zero outside every fee period)."""
    f = fees.assign(valid_from=pd.to_datetime(fees["valid_from"]).astype("datetime64[ns]"),
                    valid_to=pd.to_datetime(fees["valid_to"]).astype("datetime64[ns]")).sort_values("valid_from")

    def rate(ts: pd.Series) -> np.ndarray:
        q = pd.DataFrame({"ts": pd.to_datetime(ts).astype("datetime64[ns]").to_numpy(),
                          "category": log["category"].to_numpy(), "i": np.arange(len(log))}).sort_values("ts")
        m = pd.merge_asof(q, f[["category", "valid_from", "valid_to", "fee_rate"]], left_on="ts",
                          right_on="valid_from", by="category", direction="backward")
        r = m["fee_rate"].where(m["ts"] < m["valid_to"], 0.0).fillna(0.0).to_numpy()
        out = np.empty(len(log))
        out[m["i"].to_numpy()] = r
        return out
    p_in, p_out = log["entry_px"].to_numpy(float), log["exit_px"].to_numpy(float)
    return 100 * (rate(log["entry_ts"]) * p_in * (1 - p_in) + rate(log["exit_ts"]) * p_out * (1 - p_out))


def flat_cost(log: pd.DataFrame, fees: pd.DataFrame) -> pd.DataFrame:
    """The trades re-priced at the flat spread: costs = FLAT_SPREAD_PP + fees, pnl = gross - costs."""
    gross = log["pnl_pp"] + log["costs_pp"]
    fee = taker_fee_pp(log, fees)
    return log.assign(costs_pp=FLAT_SPREAD_PP + fee, pnl_pp=gross - FLAT_SPREAD_PP - fee)


def waterfall(a: pd.DataFrame, net: str = "pnl_pp") -> pd.DataFrame:
    """Strategy A (baseline trades) as each group of problem shocks is removed in turn."""
    rows, keep = [], pd.Series(True, index=a.index)

    def row(stage):
        g = a[keep & a[net].notna()]
        return dict(dataset=a["dataset"].iloc[0], stage=stage, shocks=int(keep.sum()), share=keep.mean(),
                    A_trades=len(g), A_events=g["event_id"].nunique(), A_gross=g["gross"].mean(),
                    A_cost=(g["gross"] - g[net]).mean(), A_net=g[net].mean(),
                    A_net_t=clustered_t(g[net], g["event_id"]))
    rows.append(row("all shocks"))
    for name, flags in GROUPS.items():
        keep = keep & ~a[flags].any(axis=1)
        rows.append(row(f"minus {name}"))
    return pd.DataFrame(rows)


def clean(ds: str, a: pd.DataFrame) -> pd.DataFrame | None:
    """Re-run P3 (all strategies) and P4 (training period) on the shocks with no flag.
    Same release and parameters; only the shock table changes. Outputs go to <out_dir>_clean."""
    from fts.backtest.run import run_all
    from fts.evaluation.report import build_report
    keep = set(a.loc[~a["any_flag"], "shock_id"])
    if len(keep) < MIN_CLEAN:
        print(f"{ds}: only {len(keep)} clean shocks; no re-run")
        return None
    cfg = cfg_for(ds)
    shocks = io.load("shocks", cfg)
    ccfg = copy.deepcopy(cfg)
    ccfg["data"]["out_dir"] = cfg["data"]["out_dir"] + "_clean"
    io.save(shocks[shocks["shock_id"].isin(keep)].reset_index(drop=True), "shocks", ccfg)
    log = run_all(ccfg)
    io.save(log, "trades_log", ccfg)
    tables = build_report(ccfg, "train", n_variants=2)   # baseline + clean
    dest = io.ROOT / "main-pipeline/results/research_samples" / f"{ds}_clean"
    dest.mkdir(parents=True, exist_ok=True)
    for name, t in tables.items():
        t.to_csv(dest / f"{name}.csv")
    (dest / "facts.json").write_text(json.dumps(dict(
        train_end=ccfg["evaluation"]["train_end"], shocks=len(keep), rules=RULES,
        activity_floor_usd=ACTIVITY_USD.get(ds, 100)), indent=2, default=str))
    return tables["summary"]


def reprice(ds: str) -> dict:
    """Every strategy at the flat 2c spread (plus actual fees), for all shocks and for the clean
    ones, with P4's training-period report for each. The clean trades are the baseline trades of
    the clean shocks (P3 trades each shock on its own; the clean P3 re-runs match)."""
    from fts.evaluation.report import build_report
    cfg = cfg_for(ds)
    log = flat_cost(io.load("trades_log", cfg), io.load("fees", cfg, prefer_outputs=False))
    shocks = io.load("shocks", cfg)
    a = pd.read_parquet(work(ds) / "audit_shocks.parquet")
    A = log[log["strategy"] == "A"][["shock_id", "pnl_pp"]].rename(columns={"pnl_pp": "net_2c"})
    a = a.drop(columns="net_2c", errors="ignore").merge(A, on="shock_id", how="left")
    a.to_parquet(work(ds) / "audit_shocks.parquet", index=False)
    w = waterfall(a, net="net_2c")
    w.to_csv(work(ds) / "waterfall_2c.csv", index=False)
    clean_ids = set(a.loc[~a["any_flag"], "shock_id"])
    out = {"waterfall": w}
    for variant, keep in (("all", None), ("clean", clean_ids)):
        if keep is not None and len(keep) < MIN_CLEAN:
            continue
        c = copy.deepcopy(cfg)
        c["data"]["out_dir"] = cfg["data"]["out_dir"] + ("_2c" if keep is None else "_clean_2c")
        io.save((shocks if keep is None else shocks[shocks["shock_id"].isin(keep)]).reset_index(drop=True), "shocks", c)
        io.save((log if keep is None else log[log["shock_id"].isin(keep)]).reset_index(drop=True), "trades_log", c)
        tables = build_report(c, "train", n_variants=2)
        dest = io.ROOT / "main-pipeline/results/research_samples" / (f"{ds}_2c" if keep is None else f"{ds}_clean_2c")
        dest.mkdir(parents=True, exist_ok=True)
        for name, t in tables.items():
            t.to_csv(dest / f"{name}.csv")
        out[variant] = tables["costs"]
    return out


HORIZONS_MIN = (5, 30, 60, 360)
EXIT_REASONS = ("target", "stop", "confirm", "horizon", "resolution")


def reversion(ds: str) -> pd.DataFrame:
    """The basic mean-reversion question, before any costs: after a shock, does the leg's price
    move back? Measured from the mid at detection (t0) to the last mid at t0 + h, signed so that
    a move back towards the pre-shock price is positive. Also strategy A's own exits (6 h hold,
    50% retrace target, stop at a further 0.5x). One row each for all shocks and clean shocks."""
    cfg = cfg_for(ds)
    a = pd.read_parquet(work(ds) / "audit_shocks.parquet")
    px = sealed(io.load("prices", cfg, prefer_outputs=False), "ts", cfg)
    px = px[px["leg_id"].isin(a["leg_id"])].sort_values("ts")
    P = {leg: (g["ts"].to_numpy("datetime64[ns]").astype("int64"), g["mid"].to_numpy(float))
         for leg, g in px.groupby("leg_id")}

    def mid_at(leg, t_ns):
        ts, m = P.get(leg, (np.array([], "int64"), np.array([])))
        j = np.searchsorted(ts, t_ns, side="right") - 1
        return m[j] if j >= 0 else np.nan
    t0 = pd.to_datetime(a["t0"]).astype("datetime64[ns]").astype("int64").to_numpy()
    p0 = np.array([mid_at(leg, t) for leg, t in zip(a["leg_id"], t0)])
    for h in HORIZONS_MIN:
        ph = np.array([mid_at(leg, t + h * MIN.value) for leg, t in zip(a["leg_id"], t0)])
        a[f"rev_{h}m"] = 100 * -a["direction"].to_numpy() * (ph - p0)       # cents back towards p_pre
        a[f"undone_{h}m"] = a[f"rev_{h}m"] / (100 * a["dp"].abs())       # share of the shock undone
    log = io.load("trades_log", cfg)
    A = log[log["strategy"] == "A"].assign(
        hold_min=lambda x: (pd.to_datetime(x["exit_ts"]) - pd.to_datetime(x["entry_ts"])) / MIN)
    a = a.drop(columns=["exit_reason", "hold_min"], errors="ignore").merge(
        A[["shock_id", "exit_reason", "hold_min"]], on="shock_id", how="left")

    rows = []
    for subset, g in (("all", a), ("clean", a[~a["any_flag"]])):
        r = dict(dataset=ds, subset=subset, shocks=len(g), events=g["event_id"].nunique())
        if len(g):
            for h in HORIZONS_MIN:
                x = g[f"rev_{h}m"]
                r[f"reverted_{h}m"] = (x > 0).mean()        # price back towards where it was
                r[f"continued_{h}m"] = (x < 0).mean()       # moved further the shock's way
                r[f"mean_rev_{h}m_c"] = x.mean()
                r[f"median_undone_{h}m"] = g[f"undone_{h}m"].median()
            r["rev_360m_t"] = clustered_t(g["rev_360m"].dropna(), g.loc[g["rev_360m"].notna(), "event_id"])
            t = g[g["gross"].notna()]
            r |= dict(A_trades=len(t), A_hit_gross=(t["gross"] > 0).mean(), A_gross_c=t["gross"].mean(),
                      A_gross_t=clustered_t(t["gross"], t["event_id"]), A_hold_median_min=t["hold_min"].median())
            r |= {f"A_exit_{e}": (t["exit_reason"] == e).mean() for e in EXIT_REASONS}
        rows.append(r)
    out = pd.DataFrame(rows)
    out.to_csv(work(ds) / "reversion.csv", index=False)
    return out


SIZE_EDGES = [0, 100, 1_000, 10_000, np.inf]      # largest single shock-side trade in the move, $
SIZE_LABELS = ["under $100", "$100-1k", "$1k-10k", "$10k+"]
NON_SIZE_FLAGS = [f for f in RULES if f != "thin_move"]   # every problem except the size of the move


def shock_level(ds: str) -> pd.DataFrame:
    """Per shock: how big the trade that moved the price was, who traded, and whether the price
    came back. Reversion is measured two ways, before costs:
      rev_<h>m       from the price at detection to the price h minutes later (as in reversion)
      rev_same_<h>m  shock-side trades only (an up-shock is buys at the ask, compared with later
                     buys at the ask), which removes the fake reversion of bid-ask bounce
    Saved to data/research_work/<ds>/shock_level.parquet."""
    cfg = cfg_for(ds)
    a = pd.read_parquet(work(ds) / "audit_shocks.parquet")
    tau = io.load("shocks", cfg).set_index("shock_id")["tau"]
    tr = yes_side(sealed(io.load("trades", cfg, prefer_outputs=False), "ts", cfg))
    tr = tr[tr["leg_id"].isin(a["leg_id"])]
    px = sealed(io.load("prices", cfg, prefer_outputs=False), "ts", cfg)
    px = px[px["leg_id"].isin(a["leg_id"])].sort_values("ts")
    P = {leg: (g["ts"].to_numpy("datetime64[ns]").astype("int64"), g["mid"].to_numpy(float))
         for leg, g in px.groupby("leg_id")}
    T = {}
    for leg, g in tr.groupby("leg_id"):
        ts, yp, push = (g["ts"].to_numpy("datetime64[ns]").astype("int64"), g["yes_px"].to_numpy(float),
                        g["push"].to_numpy(int))
        T[leg] = dict(ts=ts, push=push, usd=g["usd"].to_numpy(float), wallet=g["wallet"].astype(str).to_numpy(),
                      side={s: (ts[push == s], yp[push == s]) for s in (1, -1)})

    def before(ts, v, t):   # last value strictly before t
        j = np.searchsorted(ts, t, side="left") - 1
        return v[j] if j >= 0 else np.nan

    log = io.load("trades_log", cfg)
    exits = log[log["strategy"] == "A"].set_index("shock_id")["exit_reason"]
    rows = []
    for s in a.itertuples():
        d, t0, leg = int(s.direction), pd.Timestamp(s.t0).value, s.leg_id
        r = dict(shock_id=s.shock_id, exit_reason=exits.get(s.shock_id))
        pts, pm = P.get(leg, (np.array([], "int64"), np.array([])))
        p0 = before(pts, pm, t0 + MIN.value)
        for h in (60, 360):
            r[f"rev_{h}m"] = 100 * -d * (before(pts, pm, t0 + (h + 1) * MIN.value) - p0)
        x = T.get(leg)
        if x is not None:
            i0 = np.searchsorted(x["ts"], pd.Timestamp(tau[s.shock_id]).value)
            i1 = np.searchsorted(x["ts"], t0 + MIN.value)
            on = x["push"][i0:i1] == d
            usd, wal = x["usd"][i0:i1][on], x["wallet"][i0:i1][on]
            r["max_trade_usd"] = float(usd.max()) if len(usd) else 0.0
            r["move_usd_side"] = float(usd.sum())
            r["n_wallets"] = len(set(wal))
            if usd.sum() > 0:
                r["top_wallet_share"] = float(pd.Series(usd).groupby(wal).sum().max() / usd.sum())
            sts, spx = x["side"][d]
            q0 = before(sts, spx, t0 + MIN.value)
            for h in (60, 360):
                r[f"rev_same_{h}m"] = 100 * -d * (before(sts, spx, t0 + (h + 1) * MIN.value) - q0)
        rows.append(r)
    out = a.merge(pd.DataFrame(rows), on="shock_id", how="left")
    out["max_trade_usd"] = out["max_trade_usd"].fillna(0.0)
    out.to_parquet(work(ds) / "shock_level.parquet", index=False)
    return out


def _stats(g: pd.DataFrame) -> pd.Series:
    t = g[g["gross"].notna()]
    def ct(col, df=g):
        v = df[df[col].notna()]
        return clustered_t(v[col], v["event_id"])
    return pd.Series(dict(
        shocks=len(g), events=g["event_id"].nunique(),
        reverted_1h=(g["rev_60m"] > 0).mean(), continued_1h=(g["rev_60m"] < 0).mean(),
        reverted_6h=(g["rev_360m"] > 0).mean(), continued_6h=(g["rev_360m"] < 0).mean(),
        rev_6h_c=g["rev_360m"].mean(), rev_6h_t=ct("rev_360m"),
        same_side_reverted_6h=(g["rev_same_360m"] > 0).mean(),
        same_side_continued_6h=(g["rev_same_360m"] < 0).mean(),
        same_side_rev_6h_c=g["rev_same_360m"].mean(), same_side_rev_6h_t=ct("rev_same_360m"),
        A_trades=len(t), A_hit=(t["gross"] > 0).mean(), A_gross_c=t["gross"].mean(), A_gross_t=ct("gross", t),
        A_target_first=(t["exit_reason"] == "target").mean(), A_stop_first=(t["exit_reason"] == "stop").mean()))


def big_trades(names: list[str]) -> dict:
    """Do prices come back after a big trade moves them? Research samples pooled (a shock that
    appears in two samples counts once), every size bucket reported. 'other problems removed'
    drops every flagged shock except for the size/activity flag, which the buckets replace."""
    frames = [pd.read_parquet(work(ds) / "shock_level.parquet").assign(dataset=ds)
              for ds in names if (work(ds) / "shock_level.parquet").exists()]
    a = pd.concat(frames).drop_duplicates("shock_id")
    thr = io.load_config()["coherence"]["threshold"]
    a["size"] = pd.cut(a["max_trade_usd"], SIZE_EDGES, right=False, labels=SIZE_LABELS)
    a["one_wallet"] = a["top_wallet_share"] >= 0.9
    a["coherence"] = np.select([a["cr_5"].isna(), a["cr_5"] < thr], ["no CR_5", "incoherent"], "coherent")
    ok = a[~a[NON_SIZE_FLAGS].any(axis=1)]
    out = {
        "size_all": a.groupby("size", observed=True).apply(_stats),
        "size_ok": ok.groupby("size", observed=True).apply(_stats),
        "size_ok_by_sample": ok.assign(big=np.where(ok["max_trade_usd"] >= 1_000, "$1k+", "under $1k"))
                               .groupby(["dataset", "big"]).apply(_stats),
        "coherence_ok": ok.groupby("coherence").apply(_stats),
        "coherence_ok_big": ok[ok["max_trade_usd"] >= 1_000].groupby("coherence").apply(_stats),
        "one_wallet_ok_big": ok[ok["max_trade_usd"] >= 1_000].groupby("one_wallet").apply(_stats),
    }
    dest = io.ROOT / "main-pipeline/results/research_samples"
    for k, v in out.items():
        v.to_csv(dest / f"big_trades_{k}_{'_'.join(names)}.csv")
    return out


def _pooled(names: list[str], strategy: str = "A") -> pd.DataFrame:
    """shock_level tables of several samples with that strategy's trades (gross, exit reason);
    a shock that appears in two samples counts once."""
    thr = io.load_config()["coherence"]["threshold"]
    frames = []
    for ds in names:
        s = pd.read_parquet(work(ds) / "shock_level.parquet")
        log = io.load("trades_log", cfg_for(ds))
        t = log[log["strategy"] == strategy].assign(gross=lambda x: x["pnl_pp"] + x["costs_pp"])
        frames.append(s.drop(columns=["gross", "exit_reason"]).merge(
            t[["shock_id", "gross", "exit_reason"]], on="shock_id", how="left").assign(dataset=ds))
    a = pd.concat(frames).drop_duplicates("shock_id")
    a["coherence"] = np.select([a["cr_5"].isna(), a["cr_5"] < thr], ["no CR_5", "incoherent"], "coherent")
    return a


def inefficiency_groups(names: list[str]) -> pd.DataFrame:
    """Do the shocks the audit calls problems (thin moves, rebalancing after a leg is added, ...)
    hold the inefficiency? Each group against the rest, both reversion measures, strategy A."""
    a = _pooled(names, "A")
    groups = {"thin move": a["thin_move"], "single-trade move": a["n_tr_move"] <= 1,
              "leg just added in the event": a["new_leg_nearby"], "'Other'/placeholder leg": a["other_leg"],
              "market under 24 h old": a["new_leg"], "stale price before": a["stale_pre"]}
    rows = []
    for name, m in groups.items():
        for val in (True, False):
            rows.append(_stats(a[m == val]).rename(f"{name}: {'yes' if val else 'no'}"))
    out = pd.DataFrame(rows)
    out.to_csv(io.ROOT / "main-pipeline/results/research_samples" / f"inefficiency_groups_{'_'.join(names)}.csv")
    return out


def coherence_entry(names: list[str]) -> pd.DataFrame:
    """Incoherent vs coherent with entry only once CR_5 is known (strategy A5; on incoherent shocks
    it is strategy E), so the comparison uses nothing from after the entry."""
    a = _pooled(names, "A5")
    ok = a[~a[NON_SIZE_FLAGS].any(axis=1)]

    def st(g):
        return pd.Series(dict(trades=len(g), events=g["event_id"].nunique(), hit=(g["gross"] > 0).mean(),
                              gross_c=g["gross"].mean(), t=clustered_t(g["gross"], g["event_id"]),
                              target_first=(g["exit_reason"] == "target").mean(),
                              stop_first=(g["exit_reason"] == "stop").mean()))
    rows = {}
    for name, df in [("other problems removed", ok), ("... and largest trade $1k+", ok[ok["max_trade_usd"] >= 1000]),
                     ("all shocks", a)]:
        for c in ("incoherent", "coherent"):
            rows[f"{name}: {c}"] = st(df[(df["coherence"] == c) & df["gross"].notna()])
    for ds, g in ok.groupby("dataset"):
        for c in ("incoherent", "coherent"):
            rows[f"{ds} (other problems removed): {c}"] = st(g[(g["coherence"] == c) & g["gross"].notna()])
    out = pd.DataFrame(rows).T
    out.to_csv(io.ROOT / "main-pipeline/results/research_samples" / f"coherence_A5_entry_{'_'.join(names)}.csv")
    return out


DISCOVERY = ["weather", "boxoffice", "economy", "ai"]
HOLDOUT = ["politics", "tweets", "broad"]


def preregistered_check(holdout: list[str] = HOLDOUT) -> pd.DataFrame:
    """The check in PREREGISTERED_big_incoherent.md: strategy A5 on the hold-out samples, shocks
    already in the discovery samples dropped, non-size problems removed."""
    seen = set(pd.concat([pd.read_parquet(work(d) / "shock_level.parquet")["shock_id"] for d in DISCOVERY]))
    names = [ds for ds in holdout if (work(ds) / "shock_level.parquet").exists()]
    a = _pooled(names, "A5")
    a = a[~a["shock_id"].isin(seen) & ~a[NON_SIZE_FLAGS].any(axis=1) & a["gross"].notna()]
    big = a[a["max_trade_usd"] >= 1000]

    def st(g):
        return dict(trades=len(g), events=g["event_id"].nunique(), hit=(g["gross"] > 0).mean(),
                    gross_c=g["gross"].mean(), t=clustered_t(g["gross"], g["event_id"]),
                    target_first=(g["exit_reason"] == "target").mean(), stop_first=(g["exit_reason"] == "stop").mean())

    def diff_t(g):
        """Incoherent minus coherent: OLS on an incoherent dummy, event-clustered (CR0) errors."""
        g = g[g["coherence"].isin(["incoherent", "coherent"])]
        y, x = g["gross"].to_numpy(float), (g["coherence"] == "incoherent").to_numpy(float)
        X = np.column_stack([np.ones_like(x), x])
        beta = np.linalg.lstsq(X, y, rcond=None)[0]
        u = y - X @ beta
        bread = np.linalg.inv(X.T @ X)
        meat = sum(np.outer(X[i].T @ u[i], X[i].T @ u[i])
                   for i in g.groupby("event_id").indices.values())
        se = np.sqrt((bread @ meat @ bread)[1, 1])
        return beta[1], beta[1] / se

    rows = {"1. big incoherent": st(big[big["coherence"] == "incoherent"]),
            "   big coherent": st(big[big["coherence"] == "coherent"]),
            "3. all sizes incoherent": st(a[a["coherence"] == "incoherent"]),
            "   all sizes coherent": st(a[a["coherence"] == "coherent"])}
    d_big, t_big = diff_t(big)
    d_all, t_all = diff_t(a)
    rows["2. big: incoherent minus coherent"] = dict(gross_c=d_big, t=t_big)
    rows["3. all sizes: incoherent minus coherent"] = dict(gross_c=d_all, t=t_all)
    out = pd.DataFrame(rows).T
    out.attrs["samples"] = names
    out.to_csv(io.ROOT / "main-pipeline/results/research_samples" / f"preregistered_check_{'_'.join(names)}.csv")
    return out


def markets(names: list[str]) -> pd.DataFrame:
    """One row per market: the main pipeline's own trade, strategy E (fade only incoherent shocks,
    entering once CR_5 is known), before costs, on three shock sets: all shocks, problem shocks
    removed except thin moves, and clean (every problem removed). Plus the price reversion of
    clean shocks, measured from the detection price and buys-vs-buys (no bid-ask bounce)."""
    rows = []
    for ds in names:
        p = work(ds) / "shock_level.parquet"
        if not p.exists():
            continue
        s = pd.read_parquet(p)
        log = io.load("trades_log", cfg_for(ds))
        E = log[log["strategy"] == "E"].assign(gross=lambda x: x["pnl_pp"] + x["costs_pp"])
        E = E.merge(s[["shock_id", "any_flag", *NON_SIZE_FLAGS]], on="shock_id")
        E2c = flat_cost(log[log["strategy"] == "E"], io.load("fees", cfg_for(ds), prefer_outputs=False))
        E = E.merge(E2c[["shock_id", "pnl_pp"]].rename(columns={"pnl_pp": "net_2c"}), on="shock_id")
        c = s[~s["any_flag"]]
        r = dict(market=ds, shocks=len(s), events=s["event_id"].nunique(), clean_shocks=len(c),
                 clean_events=c["event_id"].nunique(),
                 clean_back_6h=(c["rev_360m"] > 0).mean(), clean_further_6h=(c["rev_360m"] < 0).mean(),
                 clean_rev_6h_c=c["rev_360m"].mean(),
                 clean_rev_6h_t=clustered_t(c["rev_360m"].dropna(), c.loc[c["rev_360m"].notna(), "event_id"]),
                 clean_buys_vs_buys_6h_c=c["rev_same_360m"].mean(),
                 clean_buys_vs_buys_6h_t=clustered_t(c["rev_same_360m"].dropna(),
                                                     c.loc[c["rev_same_360m"].notna(), "event_id"]))
        for name, g in (("E_all", E), ("E_ok", E[~E[NON_SIZE_FLAGS].any(axis=1)]), ("E_clean", E[~E["any_flag"]])):
            r |= {f"{name}_trades": len(g), f"{name}_events": g["event_id"].nunique(),
                  f"{name}_hit": (g["gross"] > 0).mean() if len(g) else np.nan,
                  f"{name}_gross_c": g["gross"].mean() if len(g) else np.nan,
                  f"{name}_t": clustered_t(g["gross"], g["event_id"]) if len(g) > 1 else np.nan,
                  f"{name}_net_2c": g["net_2c"].mean() if len(g) else np.nan}
        rows.append(r)
    out = pd.DataFrame(rows).set_index("market")
    out.to_csv(io.ROOT / "main-pipeline/results/research_samples/markets_compared.csv")
    return out


def collect(names: list[str]) -> None:
    """Combine the per-sample outputs into two tables in main-pipeline/results/research_samples/:
    data_issues.csv (share of shocks caught by each rule) and clean_vs_baseline.csv."""
    dest = io.ROOT / "main-pipeline/results/research_samples"
    iss, wf, rows = [], [], []
    for ds in names:
        if not (work(ds) / "waterfall.csv").exists():
            continue
        iss.append(pd.read_csv(work(ds) / "issues.csv"))
        w = pd.read_csv(work(ds) / "waterfall.csv")
        wf.append(w)
        base, last = w.iloc[0], w.iloc[-1]
        r = dict(dataset=ds, shocks=base["shocks"], flagged=1 - last["share"], clean_shocks=last["shocks"],
                 clean_events=int(iss[-1]["clean_events"].iloc[0]),
                 A_gross=base["A_gross"], A_net=base["A_net"], A_net_t=base["A_net_t"],
                 clean_A_gross=last["A_gross"], clean_A_net=last["A_net"], clean_A_net_t=last["A_net_t"])
        c = dest / f"{ds}_clean_2c" / "costs.csv"
        if c.exists():   # E = the coherence-filtered entry on the clean shocks (net = flat 2c spread + fees)
            e = pd.read_csv(c).set_index("strategy").loc["E"]
            r |= dict(clean_E_gross=e["gross_pp"], clean_E_net_2c=e["net_1x_pp"], clean_E_net_2c_t=e["t_1x"])
        rows.append(r)
    pd.concat(iss).to_csv(dest / "data_issues.csv", index=False)
    pd.concat(wf).to_csv(dest / "clean_waterfall.csv", index=False)
    out = pd.DataFrame(rows)
    out.to_csv(dest / "clean_vs_baseline.csv", index=False)
    print(pd.concat(iss).round(3).to_string(index=False))
    print(out.round(2).to_string(index=False))


def summarise(a: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for flag in [*RULES, "any_flag"]:
        for val, g in a.groupby(a[flag]):
            rows.append(dict(dataset=a["dataset"].iloc[0], flag=flag, flagged=bool(val), shocks=len(g),
                             share=len(g) / len(a), instant_revert=g["instant_revert"].mean(),
                             reverted_by_5=pd.to_numeric(g["reverted_by_5"].astype(object), errors="coerce").astype(float).mean(),
                             spread_pre_c=100 * g["spread_pre"].median(), spread_measured=g["spread_pre"].notna().mean(),
                             A_trades=int(g["gross"].notna().sum()),
                             A_cost=g["costs_pp"].mean(), A_gross=g["gross"].mean(), A_net=g["pnl_pp"].mean()))
    return pd.DataFrame(rows)


if __name__ == "__main__":
    if "--collect" in sys.argv:
        collect([x for x in sys.argv[1:] if x != "--collect"])
        raise SystemExit
    if "--discovery" in sys.argv:   # the tables behind the pre-registration, from the discovery samples
        pd.set_option("display.width", 250)
        big_trades(DISCOVERY)
        print(inefficiency_groups(DISCOVERY).round(3).to_string())
        print(coherence_entry(DISCOVERY).round(3).to_string())
        raise SystemExit
    if "--check" in sys.argv:       # the pre-registered check on the hold-out samples
        pd.set_option("display.width", 250)
        r = preregistered_check()
        print("samples:", r.attrs["samples"])
        print(r.round(3).to_string())
        raise SystemExit
    if "--markets" in sys.argv:
        pd.set_option("display.width", 250)
        print(markets([x for x in sys.argv[1:] if x != "--markets"]).round(3).T.to_string())
        raise SystemExit
    if "--bigtrades" in sys.argv:
        names = [x for x in sys.argv[1:] if x not in ("--bigtrades", "--pool-only")]
        if "--pool-only" not in sys.argv:
            for ds in names:
                shock_level(ds)
                print(f"{ds}: shock_level saved", flush=True)
        for k, v in big_trades(names).items():
            print(f"\n== {k}")
            print(v.round(3).T.to_string())
        raise SystemExit
    if "--reversion" in sys.argv:
        names = [x for x in sys.argv[1:] if x != "--reversion"]
        r = pd.concat([reversion(ds) for ds in names])
        r.to_csv(io.ROOT / "main-pipeline/results/research_samples" / f"reversion_{'_'.join(names)}.csv", index=False)
        print(r.round(3).T.to_string())
        raise SystemExit
    if "--reprice" in sys.argv:
        for ds in [x for x in sys.argv[1:] if x != "--reprice"]:
            r = reprice(ds)
            print(f"\n== {ds} at a flat {FLAT_SPREAD_PP:.0f}c spread + fees: waterfall (strategy A)")
            print(r["waterfall"].round(3).to_string(index=False))
            for v in ("all", "clean"):
                if v in r:
                    print(f"-- {ds} {v} shocks, P4 costs table (net_1x = flat spread + fees)")
                    print(r[v].round(3).to_string())
        raise SystemExit
    do_clean = "--clean" in sys.argv
    names = [x for x in sys.argv[1:] if x != "--clean"]
    out = []
    dest = io.ROOT / "main-pipeline/results/research_samples"
    dest.mkdir(parents=True, exist_ok=True)
    for ds in names:
        a = audit(ds)
        s = summarise(a)
        out.append(s)
        pd.DataFrame([issues(a)]).to_csv(work(ds) / "issues.csv", index=False)
        w = waterfall(a)
        w.to_csv(work(ds) / "waterfall.csv", index=False)
        print(f"\n== {ds} waterfall (strategy A, baseline trades, cents per trade)")
        print(w.round(3).to_string(index=False))
        if do_clean:
            cs = clean(ds, a)
            if cs is not None:
                print(f"\n== {ds} clean re-run, P4 summary (training period)")
                print(cs.round(3).to_string())
        print(f"\n== {ds}: {len(a)} training shocks; any flag {a['any_flag'].mean():.0%}; "
              f"instant reverts {a['instant_revert'].mean():.0%}")
        print(s.round(3).to_string(index=False))
        print("near actual close (ex post):")
        print(near_close(a).round(3).to_string(index=False))
        top = a["clock"].value_counts().head(5)
        print("busiest t0 clock times (UTC):", ", ".join(f"{k} x{v}" for k, v in top.items()),
              f"| distinct times: {a['clock'].nunique()} for {len(a)} shocks")
    if out:
        pd.concat(out).to_csv(dest / f"audit_summary_{'_'.join(names)}.csv", index=False)
