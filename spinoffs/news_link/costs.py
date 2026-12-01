"""After-cost check of news_link's quiet-day vs news-day split (exploratory, written after
the split had been looked at; see README.md).

    python spinoffs/news_link/costs.py      # prints tables, writes results/costs.csv

Joins news.parquet with Strategy A run by maker_fade on the same 298 shocks
(maker_fade/results/taker_A.csv: enter t0 + 1 crossing the estimated spread, 6 h hold,
each market's own fee rate). No new data is downloaded.

Look-ahead: the pipeline's `news_day` counts articles dated on the shock's Pacific day
AND the day after, so it is not known at detection. `prior_news` is the no-look-ahead
version: leg-naming articles dated on the 2 Pacific days before the shock's day,
>= SPIKE_MIN articles and >= SPIKE_RATIO x the daily rate of the BASE_DAYS before those.
Article times are date-only for anything older than ~a week, so same-day news before
the shock can't be separated from news after it.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from pipeline import BASE_DAYS, CACHE, NEWS, SPIKE_MIN, SPIKE_RATIO, clustered_mean, pacific_day  # noqa: E402

TAKER_A = HERE.parent / "maker_fade" / "results" / "taker_A.csv"
RESULTS = HERE / "results"
PRIOR_DAYS = 2


def prior_news(arts: pd.DataFrame, start: pd.Timestamp) -> dict:
    """Spike in leg-naming articles dated on the PRIOR_DAYS days before the shock's day."""
    a = arts[arts.names_leg] if len(arts) else arts
    if not len(a):
        return dict(n_prior=0, prior_ratio=0.0, prior_news=False)
    days = (a.ts.map(pacific_day) - pacific_day(start)).dt.days
    n = int(days.between(-PRIOR_DAYS, -1).sum())
    base = float(days.between(-BASE_DAYS, -PRIOR_DAYS - 1).sum()) / (BASE_DAYS - PRIOR_DAYS)
    ratio = (n / PRIOR_DAYS) / max(base, 0.5)
    return dict(n_prior=n, prior_ratio=ratio, prior_news=bool(n >= SPIKE_MIN and ratio >= SPIKE_RATIO))


def row(name: str, g: pd.DataFrame) -> dict:
    out = dict(group=name, shocks=len(g), events=g.event_id.nunique())
    for col, lab in (("rev_360", "rev_6h_pp"), ("gross_c", "gross_c"), ("net_c", "net_c")):
        m, se, _ = clustered_mean(g[col], g.event_id)
        out[lab] = round(m, 2)
        out[f"t_{lab}"] = round(m / se, 2) if se and np.isfinite(se) and se > 0 else np.nan
    out["spread_c"] = round(g.spread_c.mean(), 2)
    return out


def main() -> None:
    sh = pd.read_parquet(CACHE / "shocks.parquet")
    df = sh.merge(pd.read_parquet(CACHE / "news.parquet"), on="shock_id")
    a = pd.read_csv(TAKER_A)
    a = a.assign(net_c=a.pnl_per_share * 100,
                 gross_c=a.side * (a.exit_px - a.p_entry_ref) * 100,
                 spread_c=a.spread_at_entry * 100)[["shock_id", "net_c", "gross_c", "spread_c"]]
    df = df.merge(a, on="shock_id", how="inner")
    df = df[df.covered].copy()
    pr = [prior_news(pd.read_parquet(NEWS / f"{s}.parquet"), st) for s, st in zip(df.shock_id, df.start)]
    df = pd.concat([df.reset_index(drop=True), pd.DataFrame(pr)], axis=1)

    pol = df.category == "politics"
    rows = [
        row("all", df),
        row("news day (uses next-day news)", df[df.news_day]),
        row("quiet day (uses next-day news)", df[~df.news_day]),
        row("prior news (no look-ahead)", df[df.prior_news]),
        row("no prior news (no look-ahead)", df[~df.prior_news]),
        row("politics, all", df[pol]),
        row("politics, quiet day", df[pol & ~df.news_day]),
        row("politics, no prior news", df[pol & ~df.prior_news]),
    ]
    out = pd.DataFrame(rows)
    pd.set_option("display.width", 200)
    print("Strategy A on the news_link shocks, by news group (event-clustered t)")
    print("rev_6h_pp: pp given back 6 h after detection (mid); gross_c / net_c: Strategy A, cents per share\n")
    print(out.to_string(index=False))
    print(f"\nprior-news shocks: {df.prior_news.sum()} of {len(df)}; "
          f"overlap with news_day: {(df.prior_news & df.news_day).sum()}")
    RESULTS.mkdir(exist_ok=True)
    out.to_csv(RESULTS / "costs.csv", index=False)


if __name__ == "__main__":
    main()
