"""Shock filters: chosen on TRAIN only, then checked once on TEST.

Each filter is a pre-declared, economically motivated rule applied on top of a strategy's trades.
We report train and test results for every filter, so the number of things tried is visible
(with ~13 filters, one or two will look good in train by luck alone).

    python scripts/filter_scan.py --results weather_x3 --dataset weather --strategy A
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from fading.config import RESULTS, paths  # noqa: E402
from fading.metrics import cluster_t  # noqa: E402


def filters(tr: pd.DataFrame, train: pd.DataFrame) -> dict:
    """Thresholds that depend on the data (medians) are computed on TRAIN trades only."""
    usd_med = train["shock_usd"].median()
    return {
        "all trades": pd.Series(True, index=tr.index),
        "spread <= 2c": tr["spread_at_entry"] <= 0.02 + 1e-9,
        "spread <= 3c": tr["spread_at_entry"] <= 0.03 + 1e-9,
        "shock >= 15pp": tr["magnitude"] >= 0.15,
        "shock >= 20pp": tr["magnitude"] >= 0.20,
        "fast spike (<= 15 min)": tr["duration_min"] <= 15,
        "slow move (>= 30 min)": tr["duration_min"] >= 30,
        "one-sided flow (>= 80%)": tr["flow_align"] >= 0.8,
        "mid-range price (0.2-0.8)": tr["p0"].between(0.2, 0.8),
        "extreme price (<0.2 or >0.8)": ~tr["p0"].between(0.2, 0.8),
        "up-shocks only": tr["direction"] == 1,
        "down-shocks only": tr["direction"] == -1,
        "low-volume shock (< train median $)": tr["shock_usd"] < usd_med,
        "high-volume shock (>= train median $)": tr["shock_usd"] >= usd_med,
    }


def stats(x: pd.DataFrame) -> dict:
    pp = x["pnl_per_share"].to_numpy()
    if len(pp) < 5:
        return {"n": len(pp)}
    return {"n": len(pp), "mean_pp": 100 * pp.mean(), "win": (pp > 0).mean(),
            "t_cl": cluster_t(pp, x["event_id"].to_numpy())}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", required=True, help="folder under results/, e.g. weather_x3")
    ap.add_argument("--dataset", required=True)
    ap.add_argument("--strategy", default="A")
    args = ap.parse_args()

    tr = pd.read_parquet(RESULTS / args.results / "trades.parquet")
    tr = tr[(tr.strategy == args.strategy) & tr.split.isin(["train", "test"])]
    sh = pd.read_parquet(paths(args.dataset)["shocks"])
    feats = ["shock_id", "duration_min", "flow_align", "p0", "shock_usd"]
    tr = tr.drop(columns=[c for c in feats[1:] if c in tr]).merge(sh[feats], on="shock_id")
    train, test = tr[tr.split == "train"], tr[tr.split == "test"]
    rows = []
    for name, mask in filters(tr, train).items():
        a, b = stats(tr[mask & (tr.split == "train")]), stats(tr[mask & (tr.split == "test")])
        rows.append({"filter": name, **{f"train_{k}": v for k, v in a.items()},
                     **{f"test_{k}": v for k, v in b.items()}})
    out = pd.DataFrame(rows)
    out["picked_on_train"] = (out["train_mean_pp"] > 0) & (out["train_t_cl"] > 1.0)
    pd.set_option("display.width", 200)
    print(f"Strategy {args.strategy} on {args.results}: {len(train)} train / {len(test)} test trades; "
          f"{len(out) - 1} filters tried")
    print(out.round(2).to_string(index=False))
    out.to_csv(RESULTS / args.results / f"filter_scan_{args.strategy}.csv", index=False)


if __name__ == "__main__":
    main()
