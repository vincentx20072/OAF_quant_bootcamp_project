"""Robustness checks on the primary fresh-driver result (written after the primary test ran;
these are checks, not new tests). Reads results/shocks_with_drivers.csv from `wallets.py run`.

    python spinoffs/wallets/robustness.py    # prints, writes results/robustness.csv
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from wallets import FRESH_N, NEWS, RESULTS, cluster_t, ols_diff  # noqa: E402


def row(name: str, d: pd.DataFrame, fresh: np.ndarray, y: str = "net_c") -> dict:
    a, r = d[fresh], d[~fresh]
    b, t = ols_diff(d[y].to_numpy(float), fresh, d.event_id.to_numpy()) if 0 < fresh.sum() < len(d) else (np.nan, np.nan)
    ct = cluster_t(a[y].to_numpy(float), a.event_id.to_numpy()) if a.event_id.nunique() > 1 else np.nan
    return dict(check=name, n_fresh=len(a), events_fresh=a.event_id.nunique(), fresh_mean=a[y].mean(),
                fresh_t=ct, fresh_median=a[y].median(), fresh_win=(a[y] > 0).mean(),
                rest_mean=r[y].mean(), diff=b, diff_t=t)


def main() -> None:
    d = pd.read_csv(RESULTS / "shocks_with_drivers.csv", parse_dates=["t0"])
    cat = pd.read_parquet(NEWS / "shocks.parquet")[["shock_id", "category"]]
    d = d.merge(cat, on="shock_id", how="left")
    f = lambda x: (x.prior_n < FRESH_N).to_numpy()  # noqa: E731
    rows = [row("primary", d, f(d))]
    for k in (25, 50, 200, 500):
        rows.append(row(f"threshold prior_n < {k}", d, (d.prior_n < k).to_numpy()))
    for c in ("politics", "other"):
        x = d[d.category == c]; rows.append(row(f"category {c}", x, f(x)))
    cut = pd.Timestamp("2026-06-01", tz="UTC")
    for name, m in (("t0 before 2026-06", d.t0 < cut), ("t0 from 2026-06", d.t0 >= cut),
                    ("up-shocks (buy No)", d.direction == 1), ("down-shocks (buy Yes)", d.direction == -1)):
        x = d[m]; rows.append(row(name, x, f(x)))
    lo, hi = d.net_c.quantile([0.05, 0.95])
    rows.append(row("net winsorised 5/95", d.assign(net_c=d.net_c.clip(lo, hi)), f(d)))
    fe = d[f(d)]
    best = fe.groupby("event_id").net_c.sum().sort_values(ascending=False).index[:3]
    x = d[~d.event_id.isin(best)]
    rows.append(row("drop the 3 best fresh events", x, f(x)))
    out = pd.DataFrame(rows)
    loo = [fe[fe.event_id != e].net_c.mean() for e in fe.event_id.unique()]

    pd.set_option("display.width", 200)
    print(out.round(2).to_string(index=False))
    print(f"\nleave one event out, fresh net mean: {min(loo):+.2f} to {max(loo):+.2f}")
    print(f"fresh vs rest: spread {fe.spread_c.mean():.2f} vs {d[~f(d)].spread_c.mean():.2f}c; "
          f"size {100 * fe.magnitude.mean():.1f} vs {100 * d[~f(d)].magnitude.mean():.1f}pp; "
          f"top_share median {fe.top_share.median():.2f} vs {d[~f(d)].top_share.median():.2f}; "
          f"fresh with prior_n == 0: {(fe.prior_n == 0).sum()}; fresh and capped: {int(fe.capped.sum())}")
    out.to_csv(RESULTS / "robustness.csv", index=False)


if __name__ == "__main__":
    main()
