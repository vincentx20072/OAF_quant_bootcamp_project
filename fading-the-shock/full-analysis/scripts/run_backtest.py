"""Step 4 (Stage 2): run Strategies A-D on detected shocks, train/test split, summary + paired tests.

    python scripts/run_backtest.py
    python scripts/run_backtest.py --hold 360 --c-mode flow --tag flow6h
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from fading.backtest import run_strategy  # noqa: E402
from fading.config import RESULTS, make_config, paths  # noqa: E402
from fading.metrics import paired_compare, reversal_profile, subset_compare, summarise  # noqa: E402
from fading.strategies import (ShockWindow, make_signal_D, make_signal_E, signal_A,  # noqa: E402
                               signal_B, signal_C)


def load_windows(shocks: pd.DataFrame, windows_dir: Path) -> dict:
    out = {}
    for cid in shocks["condition_id"].unique():
        df = pd.read_parquet(windows_dir / f"{cid}.parquet")
        df = df[df["rel"] >= 0]
        for sid, g in df.groupby("shock_id", sort=False):
            out[sid] = ShockWindow(g.sort_values("rel"))
    return out


def split_shocks(sh: pd.DataFrame, split_date: str) -> pd.Series:
    """train: events that ended before split_date. test: events ending after AND shock after split_date.
    Shocks from later-ending events that occurred before the split are dropped (embargo)."""
    cut = pd.Timestamp(split_date, tz="UTC")
    ev_end = pd.to_datetime(sh["event_end"], utc=True)
    lab = np.where(ev_end < cut, "train", np.where(sh["t0"] >= cut, "test", "embargo"))
    return pd.Series(lab, index=sh.index)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hold", type=int, default=None, help="max hold, minutes")
    ap.add_argument("--c-mode", default=None, choices=["absorption", "flow"])
    ap.add_argument("--split-date", default=None)
    ap.add_argument("--exclude-category", nargs="*", default=[])
    ap.add_argument("--tag", default="base")
    ap.add_argument("--dataset", default="broad")
    ap.add_argument("--max-spread", type=float, default=None, help="cap the spread estimate (cost sensitivity)")
    ap.add_argument("--min-spread", type=float, default=None, help="floor on the spread (cost stress test)")
    ap.add_argument("--group-by", default=None, help="extra breakdown column (default: phase if present, else category)")
    args = ap.parse_args()

    cfg = make_config(args.dataset)
    P = paths(args.dataset)
    if args.max_spread is not None:          # cost sensitivity (0 = trade at last price, i.e. gross)
        cfg.execution.max_spread = args.max_spread
        cfg.execution.min_spread = min(cfg.execution.min_spread, args.max_spread)
    if args.min_spread is not None:          # cost stress: charge at least this spread on every fill
        cfg.execution.min_spread = args.min_spread
        cfg.execution.max_spread = max(cfg.execution.max_spread, args.min_spread)
    if args.hold:
        cfg.exits.max_hold_min = args.hold
    if args.c_mode:
        cfg.strategy.c_mode = args.c_mode
    if args.split_date:
        cfg.split.split_date = args.split_date

    sh = pd.read_parquet(P["shocks"])
    if args.exclude_category:
        sh = sh[~sh["category"].isin(args.exclude_category)]
    if cfg.split.split_date == "auto":       # median event end date -> roughly half the shocks in each split
        cfg.split.split_date = str(pd.to_datetime(sh["event_end"], utc=True).median().date())
        print(f"auto split date: {cfg.split.split_date}")
    sh["split"] = split_shocks(sh, cfg.split.split_date)
    windows = load_windows(sh, P["windows"])
    print(f"{len(sh)} shocks: {sh['split'].value_counts().to_dict()}")
    grp0 = args.group_by or ("phase" if "phase" in sh else "category")
    rp = pd.concat([reversal_profile(sh, windows), reversal_profile(sh, windows, group=grp0)
                    .rename(columns={grp0: "group"})])
    print("\n=== Gross reversal after detection (fraction of shock retraced; last-trade prices, no costs) ===")
    print(rp.pivot_table(index="group", columns="minutes", values="mean").round(3).to_string())
    print("share of shocks reverting:")
    print(rp.pivot_table(index="group", columns="minutes", values="share_reverting").round(2).to_string())

    train = sh[sh.split == "train"]
    ri = train["rel_impact"].replace([np.inf, -np.inf], np.nan).dropna()
    d_thr = float(ri.quantile(cfg.strategy.d_impact_quantile)) if len(ri) else np.inf
    print(f"Strategy D threshold (q={cfg.strategy.d_impact_quantile} of train rel_impact): {d_thr:.3f}")

    strategies = {"A": signal_A, "B": signal_B, "C": signal_C, "D": make_signal_D(d_thr),
                  "E": make_signal_E(cfg.strategy.e_max_confirmation)}
    if "n_sib" not in sh:
        sh["n_sib"], sh["neg_risk"] = 0, False
    out_dir = RESULTS / f"{args.dataset}_{args.tag}"
    out_dir.mkdir(parents=True, exist_ok=True)
    rows, pairs, all_trades = [], [], []
    for part in ["train", "test", "all"]:
        sub = sh if part == "all" else sh[sh.split == part]
        if sub.empty:
            continue
        trades = pd.concat([run_strategy(k, f, sub, windows, cfg.strategy, cfg.execution, cfg.exits)
                            for k, f in strategies.items()], ignore_index=True)
        if trades.empty:
            continue
        extra = [c for c in ["phase", "city"] if c in sub]
        trades = trades.merge(sub[["shock_id", "event_id", "category", "direction", "magnitude", "rel_impact",
                                   "n_sib"] + extra],
                              on="shock_id")
        trades["split"] = part
        all_trades.append(trades)
        for k in strategies:
            rows.append({"split": part, "strategy": k, **summarise(trades[trades.strategy == k], len(sub))})
        for a, b in [("A", "B"), ("B", "C"), ("A", "C")]:
            pairs.append({"split": part, **paired_compare(trades, a, b)})
        # C vs D: D is C restricted to high-impact shocks, so a paired test is trivially 0.
        # Instead: among C's trades, do D-selected shocks beat D-rejected ones?
        c = trades[trades.strategy == "C"]
        sel = c["shock_id"].isin(trades.loc[trades.strategy == "D", "shock_id"])
        pairs.append({"split": part, **subset_compare(c, sel, "C: D-selected vs rejected")})
        # C vs E: among C trades on shocks that HAVE siblings, unconfirmed (E-selected) vs confirmed
        cs = c[c["n_sib"] > 0]
        sel_e = cs["shock_id"].isin(trades.loc[trades.strategy == "E", "shock_id"])
        pairs.append({"split": part, **subset_compare(cs, sel_e, "C: E-selected vs rejected")})

    summ, pair = pd.DataFrame(rows), pd.DataFrame(pairs)
    pd.concat(all_trades).to_parquet(out_dir / "trades.parquet", index=False)
    summ.to_csv(out_dir / "summary.csv", index=False)
    pair.to_csv(out_dir / "paired.csv", index=False)
    (out_dir / "config.json").write_text(json.dumps({**cfg.to_dict(), "d_threshold": d_thr}, indent=2, default=str))

    pd.set_option("display.width", 200)
    cols = ["split", "strategy", "trades", "events", "fill_rate", "win_rate", "mean_pp", "median_pp", "t_pp",
            "t_pp_cl", "sharpe_pp", "max_dd_100sh", "mean_ret", "median_ret", "avg_hold_h", "pct_resolution",
            "avg_spread_entry"]
    print("\n=== Summary  (pp = PnL per share in prob. points, net of spread/fees; ret = return on capital) ===")
    print(summ[[c for c in cols if c in summ]].round(3).to_string(index=False))
    print("\n=== Comparisons on PnL per share (paired = same shocks) ===")
    print(pair.round(4).to_string(index=False))

    at = pd.concat(all_trades)
    at = at[at.split == "all"]
    if grp0 in at:
        tab = at.groupby([grp0, "strategy"])["pnl_per_share"].agg(
            trades="size", mean_pp=lambda x: 100 * x.mean(),
            t=lambda x: x.mean() / x.std() * np.sqrt(len(x)) if len(x) > 1 and x.std() > 0 else np.nan)
        print(f"\n=== All shocks by {grp0}: mean PnL per share (pp) and t-stat ===")
        print(tab.round(2).unstack("strategy").to_string())
    print(f"\nSaved to {out_dir}")


if __name__ == "__main__":
    main()
