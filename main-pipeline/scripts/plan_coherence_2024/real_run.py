"""Run the main-pipeline/fts pipeline (P1 -> P2 -> P3 -> P4) on a real Polymarket sample.

Nothing in the repo is edited. Every setting below is applied to an in-memory copy of
config.yaml, and outputs go to separate folders (all under the gitignored /data/):
    data/real/sample2024/          the release built from P1's pull functions
    data/out_sample2024/real/      shocks, trades_log, figures, results_train/

Seal: only events whose scheduled end is in 2024 are pulled, and train_end is set to
2024-12-31 23:59, so nothing from any plausible test period is loaded.

    PYTHONPATH=main-pipeline python main-pipeline/scripts/plan_coherence_2024/real_run.py events            # pull the 2024 event universe (Gamma)
    PYTHONPATH=main-pipeline python main-pipeline/scripts/plan_coherence_2024/real_run.py books             # one live order-book snapshot -> spreads
    PYTHONPATH=main-pipeline python main-pipeline/scripts/plan_coherence_2024/real_run.py select N SEED     # pick N events for the sample
    PYTHONPATH=main-pipeline python main-pipeline/scripts/plan_coherence_2024/real_run.py trades            # pull trades for the selected legs (resumable)
    PYTHONPATH=main-pipeline python main-pipeline/scripts/plan_coherence_2024/real_run.py release           # build + publish data/real/sample2024
    PYTHONPATH=main-pipeline python main-pipeline/scripts/plan_coherence_2024/real_run.py pipeline          # P2 signals, P3 backtest, P4 report
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from fts import io
from fts.data import pipeline as p1

RELEASE = "sample2024"
SCRATCH = io.ROOT / "data/sample2024_work"  # gitignored working files
SCRATCH.mkdir(parents=True, exist_ok=True)
UNIVERSE = SCRATCH / "universe_2024.parquet"
SELECTED = SCRATCH / "selected_events.parquet"
MAX_BOOK_SPREAD = 0.10  # books wider than this are treated as dead when estimating spreads


def run_cfg() -> dict:
    cfg = io.load_config()
    cfg["data"]["source"] = "real"
    cfg["data"]["release"] = RELEASE
    cfg["data"]["out_dir"] = "data/out_sample2024"
    cfg["data"]["end_date_min"] = "2024-01-01"
    cfg["data"]["end_date_max"] = "2024-12-31"
    cfg["evaluation"]["train_end"] = "2024-12-31 23:59:00"
    return cfg


def cmd_events() -> None:
    ev = p1.pull_events(run_cfg(), closed=True)
    ev.to_parquet(UNIVERSE, index=False)
    per = ev.groupby("event_id").agg(legs=("leg_id", "size"), cat=("category", "first"),
                                     vol=("volume_usd", "sum"))
    print(f"{per.shape[0]} events, {len(ev)} legs")
    print(per["cat"].value_counts().to_string())
    print(per["vol"].describe(percentiles=[.1, .25, .5, .75, .9, .99]).round(0).to_string())
    print(per["legs"].describe(percentiles=[.5, .9, .99]).to_string())


def cmd_books() -> None:
    out = p1.record_books(cfg=run_cfg(), n_snapshots=1)
    books = p1.load_recorded_books(run_cfg())
    print(f"{len(books)} book rows in {out}")
    print(p1.spreads_from_books(books, run_cfg()).to_string())


def cmd_select(n: int, seed: int, max_vol: float) -> None:
    ev = pd.read_parquet(UNIVERSE)
    per = ev.groupby("event_id").agg(vol=("volume_usd", "sum"), legs=("leg_id", "size"),
                                     cat=("category", "first"))
    # Keep the download tractable: skip the very largest events (millions of fills per leg).
    pool = per[per["vol"] <= max_vol]
    pick = pool.sample(n=min(n, len(pool)), random_state=seed).index
    sel = ev[ev["event_id"].isin(pick)]
    sel.to_parquet(SELECTED, index=False)
    print(f"selected {sel['event_id'].nunique()} events, {len(sel)} legs "
          f"(pool {len(pool)} of {len(per)} events with volume <= ${max_vol:,.0f})")
    print(per.loc[pick, "cat"].value_counts().to_string())


def cmd_trades() -> None:
    sel = pd.read_parquet(SELECTED)
    tr = p1.pull_trades(sel, run_cfg(), workers=8)
    print(f"{len(tr):,} trades on {tr['leg_id'].nunique()} legs")


def cmd_release() -> None:
    cfg = run_cfg()
    ev = pd.read_parquet(SELECTED)
    tr = p1.pull_trades(ev, cfg)  # served from the per-leg cache
    # Workaround 1: the Data API serves no block numbers (PROBE_FINDINGS issue 3) and P2's
    # bundle detector needs them. Proxy: Polygon makes a block about every 2 s, so
    # block ~ unix seconds // 2 (the same rule synthetic.py uses). Flagged in an extra column.
    tr["block"] = (tr["ts"].astype("int64") // 10**9 // 2).astype("Int64")
    tr["block_source"] = "ts_proxy"
    # Spreads from the live snapshot, dropping dead books (spread > 10c, where Polymarket
    # itself stops treating the quote as a mid). Without this, two price buckets with few
    # books came out at ~6c half-spread, driven by 1c/99c quotes on abandoned markets.
    books = p1.load_recorded_books(cfg).dropna(subset=["best_bid", "best_ask"])
    books = books[(books["best_ask"] - books["best_bid"]) <= MAX_BOOK_SPREAD]
    spreads = p1.spreads_from_books(books, cfg)
    prices = p1.rebuild_mids_from_trades(tr, spreads)
    fees = p1.build_fees(ev, cfg)
    # Workaround 2: build_fees leaves valid_to missing (open-ended) on the latest period, but
    # P3's fee lookup needs ts < valid_to, so open-ended periods would match nothing.
    fees["valid_to"] = fees["valid_to"].fillna(pd.Timestamp("2100-01-01"))
    out = p1.publish_release({"events": ev, "trades": tr, "prices": prices, "fees": fees,
                              "spreads": spreads}, RELEASE, cfg)
    print("published", out)
    print(json.loads((out / "manifest.json").read_text())["tables"])


def cmd_pipeline() -> None:
    import warnings
    warnings.filterwarnings("ignore")
    from fts.backtest.run import run_all
    from fts.evaluation.protocol import propose_split
    from fts.evaluation.report import build_report
    from fts.signals import analysis

    cfg = run_cfg()
    pd.set_option("display.width", 250)
    pd.set_option("display.max_columns", 40)

    print("== P2 signals")
    if "--reuse-shocks" in sys.argv:
        shocks = io.load("shocks", cfg)  # the table P2's run() already saved
        print(analysis.go_no_go(shocks))
    else:
        r = analysis.run(cfg)
        print(r["go_no_go"], "\n", r["saved_to"])
        shocks = r["shocks"]
    print(shocks.groupby("category").agg(shocks=("shock_id", "size"), events=("event_id", "nunique"),
                                         valid_cr5=("cr_5", "count")).to_string())
    print(shocks[["cr_1", "cr_5", "cr_15", "cr_60", "e_5", "e_60", "arb_share_5", "arb_share_60",
                  "fc_5", "fc_60", "R", "duration_min", "dp"]].describe().round(3).to_string())
    h5 = analysis.h5_table(shocks, cfg)
    print("H5:\n", h5.to_string(), "\nspearman(cr5, R) =", h5.attrs.get("spearman_cr5_R"))
    print("exhaustion found:", int(shocks["exhaustion_time"].notna().sum()))

    print("\n== P3 backtest")
    log = run_all(cfg)
    path = io.save(log, "trades_log", cfg)
    print(log.groupby("strategy").agg(trades=("pnl_pp", "size"), events=("event_id", "nunique"),
                                      mean_pnl=("pnl_pp", "mean"), mean_cost=("costs_pp", "mean"))
          .round(3).to_string())
    print(pd.crosstab(log["strategy"], log["exit_reason"]).to_string())
    print("saved", path)

    print("\n== P4 report (train = everything here: all data ends by 2024-12-31)")
    t = build_report(cfg, "train", n_variants=1)
    for k, v in t.items():
        print(f"\n-- {k}\n{v.round(3).to_string()}")


if __name__ == "__main__":
    c = sys.argv[1]
    if c == "events":
        cmd_events()
    elif c == "books":
        cmd_books()
    elif c == "select":
        cmd_select(int(sys.argv[2]), int(sys.argv[3]), float(sys.argv[4]) if len(sys.argv) > 4 else 2e7)
    elif c == "trades":
        cmd_trades()
    elif c == "release":
        cmd_release()
    elif c == "pipeline":
        cmd_pipeline()
    else:
        raise SystemExit(__doc__)
