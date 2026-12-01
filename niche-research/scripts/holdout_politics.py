"""Second pre-registered holdout: politics only, spread filter only.

Motivated by holdout #1 (results/holdout_preregistration.json), which FAILED overall: there the fast-spike and
>7-day filters made results worse, the spread filter was the only one that helped, and politics showed the
largest reversal. This rule was fixed on 2026-11-27 AFTER holdout #1 and BEFORE any of this sample was downloaded.

    python scripts/holdout_politics.py make      # write pre-registration (once) + sample
    python scripts/fetch_trades.py --dataset holdout_politics --ids-file data/holdout_politics/sample_markets.csv
    python scripts/build_shocks.py --dataset holdout_politics --sample-file data/holdout_politics/sample_markets.csv
    python scripts/holdout_politics.py eval      # run the test once
"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from fading.config import MARKETS_FILE, RESULTS, make_config, paths  # noqa: E402
from fading.trades import trades_path  # noqa: E402
from scripts.holdout_test import run_with_fees, stats  # noqa: E402
from scripts.run_backtest import load_windows  # noqa: E402

DATASET = "holdout_politics"
PREREG_FILE = RESULTS / "holdout_politics_preregistration.json"
PREREG = {
    "test_number": 2,
    "prior_tests": "Holdout #1 (politics + other, three filters) FAILED: -0.67pp, clustered t -0.49, n=168.",
    "sample": ("ALL politics events (category_guess == 'politics', resolved binary, volume >= $250k, ending "
               "2024-01..2026-11) with largest market <= $20M and <= 25 markets, excluding every event with ANY "
               "market already downloaded in this project (broad sample, holdout #1, niches)."),
    "shock_definition": "Identical to the broad study and holdout #1.",
    "strategy": "A: fade the shock, signal at detection minute, fill at the next minute, exit after 6 hours.",
    "costs": "Identical to holdout #1: estimated spread crossed both ways + taker fee where feesEnabled.",
    "filters": ["estimated spread at the DETECTION minute <= 2c"],
    "primary_metric": "mean net PnL per contract (pp) over all trades passing the filter",
    "success_criterion": ("mean > 0 AND event-clustered t-stat > 1.96 (one-sided 2.5% = 5% Bonferroni-split over "
                          "the two holdout tests). Also reported: whether t > 1.65."),
    "secondary": ["win rate", "annualised Sharpe (100 contracts per trade)", "unfiltered A (net)",
                  "gross A (zero cost)", "filter result by end-date year"],
    "commitment": "No changes to the rule, costs or sample after this sample is downloaded.",
}


def make():
    if PREREG_FILE.exists():
        print(f"pre-registration already exists ({PREREG_FILE}); not overwriting")
    else:
        PREREG_FILE.write_text(json.dumps({"registered_at_utc": datetime.now(timezone.utc).isoformat(), **PREREG},
                                          indent=2))
        print(f"pre-registration written: {PREREG_FILE}")
    u = pd.read_parquet(MARKETS_FILE)
    touched = set(u.loc[[trades_path(c).exists() for c in u["condition_id"]], "event_id"])
    pol = u[(u["category_guess"] == "politics") & ~u["event_id"].isin(touched)]
    ev = pol.groupby("event_id").agg(n=("condition_id", "size"), maxvol=("volume_usd", "max"))
    chosen = ev.index[(ev.maxvol <= 2e7) & (ev.n <= 25)]
    s = pol[pol["event_id"].isin(chosen)]
    P = paths(DATASET)
    P["base"].mkdir(parents=True, exist_ok=True)
    s.to_parquet(P["markets"], index=False)
    s[["condition_id", "event_id", "category_guess", "volume_usd", "end_date", "question"]].to_csv(
        P["base"] / "sample_markets.csv", index=False)
    print(f"excluded {len(touched)} touched events; sample {len(chosen)} events / {len(s)} markets, "
          f"vol ${s.volume_usd.sum() / 1e9:.2f}B")
    print(s.end_date.dt.year.value_counts().sort_index().to_dict())


def evaluate():
    prereg = json.loads(PREREG_FILE.read_text())
    cfg = make_config(DATASET)
    P = paths(DATASET)
    sh = pd.read_parquet(P["shocks"])
    sh = sh[sh["category"] == "politics"]
    windows = load_windows(sh, P["windows"])
    tr = run_with_fees(sh, windows, cfg, pd.read_parquet(P["markets"]))
    det = {sid: float(np.clip(w.spread[0], cfg.execution.min_spread, cfg.execution.max_spread))
           for sid, w in windows.items()}
    tr = tr.merge(sh[["shock_id", "event_id", "category", "event_end"]], on="shock_id")
    tr["spread_det"] = tr["shock_id"].map(det)
    rule = tr["spread_det"] <= 0.02 + 1e-9

    gcfg = make_config(DATASET)
    gcfg.execution.min_spread = gcfg.execution.max_spread = 0.0
    from fading.backtest import run_strategy
    from fading.strategies import signal_A
    gross = run_strategy("A", signal_A, sh, windows, gcfg.strategy, gcfg.execution, gcfg.exits)
    gross = gross.merge(sh[["shock_id", "event_id"]], on="shock_id")

    rows = {"PRIMARY: spread <= 2c at detection": tr[rule], "unfiltered A (net)": tr, "gross A (zero cost)": gross}
    year = pd.to_datetime(tr["event_end"], utc=True).dt.year
    for y in sorted(year.unique()):
        rows[f"  rule, events ending {y}"] = tr[rule & (year == y)]
    res = pd.DataFrame({k: stats(x) for k, x in rows.items()}).T
    prim = res.loc["PRIMARY: spread <= 2c at detection"]
    passed = bool(prim["mean_pp"] > 0 and prim["t_cl"] > 1.96)
    pd.set_option("display.width", 200)
    print(f"Holdout #2 (politics). shocks: {len(sh)}  pre-registered at {prereg['registered_at_utc']}")
    print(f"Success criterion: {prereg['success_criterion']}")
    print(res.round(2).to_string())
    print(f"\nRESULT: {'PASS' if passed else 'FAIL'} at t>1.96   (t>1.65: {prim['mean_pp'] > 0 and prim['t_cl'] > 1.65})"
          f"   mean {prim['mean_pp']:.2f}pp, clustered t {prim['t_cl']:.2f}, n={int(prim['n'])}")
    out = RESULTS / "holdout_politics_test"
    out.mkdir(parents=True, exist_ok=True)
    tr.to_parquet(out / "trades.parquet", index=False)
    res.to_csv(out / "results.csv")
    (out / "verdict.json").write_text(json.dumps({"passed": passed, **{k: float(v) for k, v in prim.items()}},
                                                 indent=2))


if __name__ == "__main__":
    {"make": make, "eval": evaluate}[sys.argv[1]]()
