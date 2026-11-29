"""Why does Strategy E underperform? Compare shocks the sibling buckets confirmed vs did not confirm.

For each shock (weather dataset, neg-risk events) at detection:
    conf0 = -sum(sibling moves since shock start) / signed shock size
Then track (a) how much of the shock the shocked bucket retraces and (b) the confirmation ratio
over the next hours. Writes results/weather_e_mechanism.csv.

    python scripts/e_mechanism.py --dataset weather
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd  # noqa: E402

from fading.config import RESULTS, paths  # noqa: E402
from scripts.run_backtest import load_windows  # noqa: E402

HORIZONS = (0, 5, 15, 30, 60, 120, 180, 360)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", default="weather")
    ap.add_argument("--threshold", type=float, default=0.5)
    args = ap.parse_args()
    P = paths(args.dataset)
    sh = pd.read_parquet(P["shocks"])
    sh = sh[sh["n_sib"] > 0]
    W = load_windows(sh, P["windows"])
    rows = []
    for s in sh.to_dict("records"):
        w, d, mag = W[s["shock_id"]], s["direction"], s["magnitude"]
        conf0 = -w.sib_sum[0] / (d * mag)
        grp = "unconfirmed" if conf0 < args.threshold else "confirmed"
        for h in HORIZONS:
            if h <= w.last:
                rows.append(dict(shock_id=s["shock_id"], event_id=s["event_id"], group=grp, minutes=h,
                                 own_retrace=-d * (w.p[h] - w.p[0]) / mag, conf=-w.sib_sum[h] / (d * mag)))
    df = pd.DataFrame(rows)
    out = RESULTS / f"{args.dataset}_e_mechanism.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(out, index=False)
    print("shocks:", df[df.minutes == 0].group.value_counts().to_dict())
    print("\nShocked bucket: mean fraction of shock retraced since detection")
    print(df.pivot_table(index="group", columns="minutes", values="own_retrace", aggfunc="mean").round(3).to_string())
    print("\nSibling confirmation ratio (median)")
    print(df.pivot_table(index="group", columns="minutes", values="conf", aggfunc="median").round(2).to_string())
    print(f"\nSaved {out}")


if __name__ == "__main__":
    main()
