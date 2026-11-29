"""Draw the study sample: whole events (so Strategy E has sibling markets), non-sports.

    python scripts/make_sample.py --target 1500 --seed 7
Writes data/sample_markets.csv (condition_id, event_id, ...).
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd  # noqa: E402

from fading.config import DATA, MARKETS_FILE  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", type=int, default=1500, help="approx. number of markets")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--max-event-volume", type=float, default=2e7, help="skip events whose largest market exceeds this")
    ap.add_argument("--max-event-markets", type=int, default=25)
    args = ap.parse_args()

    u = pd.read_parquet(MARKETS_FILE)
    u = u[u["category_guess"] != "sports"]
    ev = u.groupby("event_id").agg(n=("condition_id", "size"), maxvol=("volume_usd", "max"))
    ev = ev[(ev.maxvol <= args.max_event_volume) & (ev.n <= args.max_event_markets)]
    ev = ev.sample(frac=1.0, random_state=args.seed)
    chosen = ev.index[ev["n"].cumsum() <= args.target]
    s = u[u["event_id"].isin(chosen)]
    out = DATA / "sample_markets.csv"
    s[["condition_id", "event_id", "category_guess", "volume_usd", "end_date", "neg_risk", "question"]].to_csv(out, index=False)
    print(f"{len(chosen)} events, {len(s)} markets -> {out}")
    print(s.groupby([s.end_date.dt.year, "category_guess"]).size().unstack(fill_value=0).to_string())


if __name__ == "__main__":
    main()
