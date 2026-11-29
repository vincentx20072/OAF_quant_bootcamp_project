"""Holdout test, step 3: apply the pre-registered rule (results/holdout_preregistration.json) exactly once.

    python scripts/build_shocks.py --dataset holdout --sample-file data/holdout/sample_markets.csv
    python scripts/holdout_test.py --dataset holdout

--dataset broad runs the same code on the (in-sample) broad data, as a code check.
"""
import argparse
import dataclasses
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from fading.backtest import run_strategy  # noqa: E402
from fading.config import RESULTS, make_config, paths  # noqa: E402
from fading.metrics import cluster_t, summarise  # noqa: E402
from fading.strategies import signal_A  # noqa: E402
from scripts.run_backtest import load_windows  # noqa: E402


def run_with_fees(sh, windows, cfg, markets):
    """Strategy A with each market's own taker fee rate (takerBaseFee / 1e5 where fees are enabled)."""
    fee = (markets.set_index("condition_id")
           .apply(lambda m: (m["taker_base_fee"] or 0) / 1e5 if bool(m["fees_enabled"]) else 0.0, axis=1))
    sh = sh.assign(fee_rate=sh["condition_id"].map(fee).fillna(0.0))
    out = []
    for rate, grp in sh.groupby("fee_rate"):
        ex = dataclasses.replace(cfg.execution, fee_rate=float(rate))
        out.append(run_strategy("A", signal_A, grp, windows, cfg.strategy, ex, cfg.exits))
    return pd.concat(out, ignore_index=True)


def stats(x: pd.DataFrame) -> dict:
    if len(x) < 3:
        return {"n": len(x)}
    s = summarise(x)
    return {"n": len(x), "events": int(x.event_id.nunique()), "mean_pp": s["mean_pp"], "median_pp": s["median_pp"],
            "win_rate": s["win_rate"], "t_cl": cluster_t(x.pnl_per_share.values, x.event_id.values),
            "sharpe_100sh": s["sharpe_pp"], "avg_spread_c": 100 * x.spread_at_entry.mean()}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", default="holdout")
    args = ap.parse_args()
    prereg = json.loads((RESULTS / "holdout_preregistration.json").read_text())
    cfg = make_config(args.dataset)
    P = paths(args.dataset)
    sh = pd.read_parquet(P["shocks"])
    markets = pd.read_parquet(P["markets"])
    windows = load_windows(sh, P["windows"])

    tr = run_with_fees(sh, windows, cfg, markets)
    det_spread = {sid: float(np.clip(w.spread[0], cfg.execution.min_spread, cfg.execution.max_spread))
                  for sid, w in windows.items()}
    tr = tr.merge(sh[["shock_id", "event_id", "category", "duration_min", "hours_to_end"]], on="shock_id")
    tr["spread_det"] = tr["shock_id"].map(det_spread)
    f_spread = tr["spread_det"] <= 0.02 + 1e-9
    f_fast = tr["duration_min"] <= 15
    f_far = tr["hours_to_end"] > 168
    rule = f_spread & f_fast & f_far

    rows = {
        "PRIMARY: all three filters": rule,
        "  without spread filter": f_fast & f_far,
        "  without fast-spike filter": f_spread & f_far,
        "  without >7-days filter": f_spread & f_fast,
        "unfiltered Strategy A": pd.Series(True, index=tr.index),
        "rule, politics only": rule & (tr.category == "politics"),
        "rule, other only": rule & (tr.category == "other"),
    }
    res = pd.DataFrame({k: stats(tr[m]) for k, m in rows.items()}).T
    prim = res.loc["PRIMARY: all three filters"]
    passed = bool(prim.get("mean_pp", np.nan) > 0 and prim.get("t_cl", np.nan) > 1.65)
    pd.set_option("display.width", 200)
    print(f"Dataset: {args.dataset}   shocks: {len(sh)}   pre-registered at {prereg['registered_at_utc']}")
    print(f"Success criterion: {prereg['success_criterion']}")
    print(res.round(2).to_string())
    print(f"\nRESULT: {'PASS' if passed else 'FAIL'}  (mean {prim.get('mean_pp', np.nan):.2f}pp, "
          f"clustered t {prim.get('t_cl', np.nan):.2f}, n={int(prim.get('n', 0))})")
    out = RESULTS / f"{args.dataset}_holdout_test"
    out.mkdir(parents=True, exist_ok=True)
    tr.to_parquet(out / "trades.parquet", index=False)
    res.to_csv(out / "results.csv")
    (out / "verdict.json").write_text(json.dumps({"passed": passed, **{k: (None if pd.isna(v) else float(v))
                                                  for k, v in prim.items()}}, indent=2))


if __name__ == "__main__":
    main()
