"""Holdout test, step 1: write the pre-registration, then draw a never-touched sample.

The rule below was fixed on 2026-11-27 from the descriptive analysis of the six earlier datasets,
BEFORE any holdout data was downloaded. It must not be changed after seeing holdout results.

    python scripts/make_holdout.py
Writes results/holdout_preregistration.json, data/holdout/markets.parquet, data/holdout/sample_markets.csv
"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd  # noqa: E402

from fading.config import MARKETS_FILE, RESULTS, paths  # noqa: E402
from fading.trades import trades_path  # noqa: E402

PREREG = {
    "sample": ("Politics + general-interest ('other') markets from the non-sports universe (resolved binary, "
               "volume >= $250k, ending 2024-01..2026-11). Whole events only, drawn at random (seed 11), "
               "excluding every event with ANY market already downloaded in this project. "
               "Largest market in event <= $20M, <= 25 markets per event, ~1,500 markets."),
    "shock_definition": ("Broad-study settings: >= 10pp move vs 60-min extreme, >= $1,000 and >= 5 trades during "
                         "the move, post-shock price in [0.05, 0.95], one shock per market per 6h, "
                         "no shocks < 24h before scheduled end."),
    "strategy": "A: fade the shock, signal at detection minute, fill at the next minute, exit after 6 hours.",
    "costs": ("Cross the estimated spread on entry and exit (trade-based estimate clipped to 1-10c) plus Polymarket "
              "taker fee feeRate*p*(1-p) per side, feeRate = takerBaseFee/1e5 where feesEnabled, else 0."),
    "filters": ["estimated spread at the DETECTION minute <= 2c",
                "shock duration <= 15 minutes (fast spike)",
                "more than 7 days (168h) to the scheduled end date"],
    "primary_metric": "mean net PnL per contract (pp) over all trades passing all three filters",
    "success_criterion": "mean > 0 AND event-clustered t-stat > 1.65 (one-sided 5%)",
    "secondary": ["win rate", "annualised Sharpe (100 contracts per trade)",
                  "ablations: drop each filter in turn; unfiltered A; politics vs other separately"],
    "commitment": "No changes to the rule, costs or sample after holdout data is downloaded.",
}


def main():
    out = RESULTS / "holdout_preregistration.json"
    if out.exists():
        print(f"pre-registration already exists ({out}); not overwriting")
    else:
        RESULTS.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps({"registered_at_utc": datetime.now(timezone.utc).isoformat(), **PREREG}, indent=2))
        print(f"pre-registration written: {out}")

    u = pd.read_parquet(MARKETS_FILE)
    u = u[u["category_guess"].isin(["politics", "other"])]
    touched = {e for e, c in zip(u["event_id"], u["condition_id"]) if trades_path(c).exists()}
    full = pd.read_parquet(MARKETS_FILE)
    touched |= set(full.loc[[trades_path(c).exists() for c in full["condition_id"]], "event_id"])
    ev = u.groupby("event_id").agg(n=("condition_id", "size"), maxvol=("volume_usd", "max"))
    ev = ev[(ev.maxvol <= 2e7) & (ev.n <= 25) & ~ev.index.isin(touched)]
    ev = ev.sample(frac=1.0, random_state=11)
    chosen = ev.index[ev["n"].cumsum() <= 1500]
    s = u[u["event_id"].isin(chosen)]
    P = paths("holdout")
    P["base"].mkdir(parents=True, exist_ok=True)
    s.to_parquet(P["markets"], index=False)
    s[["condition_id", "event_id", "category_guess", "volume_usd", "end_date", "question"]].to_csv(
        P["base"] / "sample_markets.csv", index=False)
    print(f"excluded {len(touched)} already-touched events; sampled {len(chosen)} events / {len(s)} markets")
    print(s.groupby([s.end_date.dt.year, "category_guess"]).size().unstack(fill_value=0).to_string())
    print("fees enabled:", s["fees_enabled"].fillna(False).astype(bool).mean().round(2))


if __name__ == "__main__":
    main()
