"""Run the main pipeline (P1 -> P2 -> P3 -> P4) on the samples the niche research studied.

The niche research (niche-research/) tested fading market by market on weather, four niches,
politics and a broad sample. This script pulls the same kinds of events with P1's code, keeps
only what the main pipeline can use (neg-risk events with 3+ legs, every leg), and runs the
team pipeline on each sample separately so the two projects can be compared.

Nothing in the repo is edited. Settings are applied to an in-memory copy of config.yaml and
everything is written under the gitignored /data/:
    data/research_work/<ds>/       universe, selected events, live legs, split.json
    data/real/research_<ds>/       the release (events, trades, prices, fees, spreads)
    data/out_research/<ds>/real/   shocks, trades_log, figures, results_train/
Small result tables are copied to main-pipeline/results/research_samples/<ds>/.

Seal (CLAUDE.md): train_end is chosen per sample with P4's propose_split (about 70% of shocks,
from shock times only, before any P&L is computed), and only the training period is reported.

    PYTHONPATH=main-pipeline python main-pipeline/scripts/research_samples/run.py universe <ds>
    ... select <ds> [n_events] [seed]   # weather: the research's own 312 events
    ... books <ds>                      # one live order-book snapshot of this sample's markets -> spreads
    ... trades <ds>                     # resumable; per-leg cache in data/raw/trades
    ... release <ds>
    ... split <ds>                      # P4 propose_split -> train_end
    ... pipeline <ds>                   # P2 signals, P3 backtest, P4 report (train period)
    ... all <ds> [n_events] [seed]      # every step in order
"""
from __future__ import annotations

import json
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import numpy as np
import pandas as pd

from fts import io
from fts.data import pipeline as p1

# One entry per research sample. tag = Gamma tag_slug (None = every neg-risk event).
DATASETS = {
    "weather":   dict(tag="weather", min_vol=0, end_min="2024-01-01"),  # filtered to the research's events
    "tweets":    dict(tag="tweets-markets", min_vol=30_000, end_min="2024-01-01"),
    "economy":   dict(tag="economy", min_vol=30_000, end_min="2024-01-01"),
    "ai":        dict(tag="ai", min_vol=30_000, end_min="2024-01-01"),
    "boxoffice": dict(tag="box-office", min_vol=30_000, end_min="2024-01-01"),
    "politics":  dict(tag="politics", min_vol=50_000, end_min="2024-01-01"),
    "broad":     dict(tag=None, min_vol=50_000, end_min="2024-01-01", exclude=("sports", "weather")),
}
END_MAX = "2026-11-01"
MAX_EVENT_VOL = 2e7          # skip the very largest events (millions of fills per leg), as in the 2024 run
MAX_BOOK_SPREAD = 0.10       # books wider than this are dead quotes, not a spread
RESEARCH_WEATHER = io.ROOT / "niche-research/data/weather/sample_markets.csv"


def ds_cfg(ds: str) -> dict:
    d = DATASETS[ds]
    cfg = io.load_config()
    cfg["data"]["source"] = "real"
    cfg["data"]["release"] = f"research_{ds}"
    cfg["data"]["out_dir"] = f"data/out_research/{ds}"
    cfg["data"]["end_date_min"] = d["end_min"]
    cfg["data"]["end_date_max"] = END_MAX
    cfg["universe"]["min_volume_usd"] = d["min_vol"]
    cfg["execution"]["entry_delay_s"] = 60   # 0 fills on the signal minute (the +2.0c artifact)
    split = work(ds) / "split.json"
    if split.exists():
        cfg["evaluation"]["train_end"] = json.loads(split.read_text())["train_end"]
    return cfg


def work(ds: str) -> Path:
    p = io.ROOT / "data/research_work" / ds
    p.mkdir(parents=True, exist_ok=True)
    return p


def log(msg: str) -> None:
    print(f"[{pd.Timestamp.now():%H:%M:%S}] {msg}", flush=True)


def per_event(ev: pd.DataFrame) -> pd.DataFrame:
    return ev.groupby("event_id").agg(vol=("volume_usd", "sum"), legs=("leg_id", "size"),
                                      cat=("category", "first"), end=("scheduled_end", "max"),
                                      title=("event_title", "first"))


@contextmanager
def server_volume_floor(min_vol: float):
    """Ask Gamma for events at or above the volume floor only (/events/keyset accepts volume_min:
    probed 2026-12-01, every event returned was above it). pull_events drops smaller events
    anyway, so the result is the same; without it the untagged broad pull pages through every
    closed event since 2024 and stalls on rate limits."""
    orig = p1._request

    def req(method, url, cfg, **kw):
        if min_vol and url.endswith("/events/keyset"):
            kw["params"] = {**kw.get("params", {}), "volume_min": min_vol}
        return orig(method, url, cfg, **kw)
    p1._request = req
    try:
        yield
    finally:
        p1._request = orig


# ----------------------------------------------------------------------------- steps

def cmd_universe(ds: str) -> None:
    d = DATASETS[ds]
    with server_volume_floor(d["min_vol"]):
        ev = p1.pull_events(ds_cfg(ds), closed=True, tag_slug=d["tag"])
    if d.get("exclude"):
        ev = ev[~ev["category"].isin(d["exclude"])]
    ev.to_parquet(work(ds) / "universe.parquet", index=False)
    per = per_event(ev)
    log(f"{ds}: {len(per)} neg-risk events with 3+ legs, {len(ev)} legs")
    print(per["cat"].value_counts().head(10).to_string())
    print(per.groupby(pd.to_datetime(per["end"]).dt.year).size().to_string())
    print(per["vol"].describe(percentiles=[.25, .5, .75, .9, .99]).round(0).to_string())


def cmd_select(ds: str, n: int | None, seed: int) -> None:
    ev = pd.read_parquet(work(ds) / "universe.parquet")
    per = per_event(ev)
    if ds == "weather":  # the pool is the research's own weather sample
        ids = pd.read_csv(RESEARCH_WEATHER, usecols=["event_id"])["event_id"].astype(str).unique()
        pool = per[per.index.isin(ids)].copy()
        log(f"weather: {len(pool)} of the research's {len(ids)} events are neg-risk with 3+ legs")
    else:
        pool = per[per["vol"] <= MAX_EVENT_VOL].copy()
    pool["q"] = pd.to_datetime(pool["end"]).dt.tz_localize(None).dt.to_period("Q")
    if n is None or n >= len(pool):
        pick = pool.index
    else:  # spread evenly over end-date quarters (as the research's samples were), then top up to n
        rng = np.random.default_rng(seed)
        per_q = n // pool["q"].nunique()
        pick = list(pool.groupby("q", group_keys=False).apply(
            lambda g: g.sample(n=min(per_q, len(g)), random_state=seed)).index)
        rest = pool.index.difference(pick)
        pick += list(rng.choice(rest, size=n - len(pick), replace=False))
        pick = pd.Index(pick)
    log(f"{ds}: selected {len(pick)} events (pool {len(pool)} with volume <= ${MAX_EVENT_VOL:,.0f})")
    sel = ev[ev["event_id"].isin(pick)]
    sel.to_parquet(work(ds) / "selected.parquet", index=False)
    s = per.loc[pick]
    print(f"{len(sel)} legs; event volume median ${s['vol'].median():,.0f}, total ${s['vol'].sum():,.0f}")
    print(s.groupby(pd.to_datetime(s["end"]).dt.year).size().to_string())


def cmd_books(ds: str) -> None:
    cfg = ds_cfg(ds)
    with server_volume_floor(DATASETS[ds]["min_vol"]):
        live = p1.pull_events(cfg, closed=False, tag_slug=DATASETS[ds]["tag"])
    if DATASETS[ds].get("exclude"):
        live = live[~live["category"].isin(DATASETS[ds]["exclude"])]
    live = live[~live["closed"]]
    live.to_parquet(work(ds) / "live_legs.parquet", index=False)
    log(f"{ds}: {len(live)} live legs; recording one book snapshot")
    p1.record_books(live, cfg, n_snapshots=1)
    print(spreads_for(ds, cfg).to_string())


def spreads_for(ds: str, cfg: dict) -> pd.DataFrame:
    live = set(pd.read_parquet(work(ds) / "live_legs.parquet")["leg_id"])
    books = p1.load_recorded_books(cfg).dropna(subset=["best_bid", "best_ask"])
    books = books[books["leg_id"].isin(live)]
    books = books[books["ts"] == books["ts"].max()]          # this sample's latest snapshot only
    books = books[(books["best_ask"] - books["best_bid"]) <= MAX_BOOK_SPREAD]
    return p1.spreads_from_books(books, cfg)


def cmd_trades(ds: str) -> None:
    sel = pd.read_parquet(work(ds) / "selected.parquet")
    t = time.time()
    tr = p1.pull_trades(sel, ds_cfg(ds), workers=8)
    log(f"{ds}: {len(tr):,} trades on {tr['leg_id'].nunique()} of {sel['leg_id'].nunique()} legs "
        f"in {time.time() - t:,.0f}s")


def cmd_release(ds: str) -> None:
    cfg = ds_cfg(ds)
    ev = pd.read_parquet(work(ds) / "selected.parquet")
    tr = p1.pull_trades(ev, cfg)  # served from the per-leg cache
    # Same two workarounds as the 2024 run (see main-pipeline/results/plan_coherence_2024/README.md):
    # no block numbers from the Data API -> unix seconds // 2; open-ended fee periods -> 2100.
    tr["block"] = (tr["ts"].astype("int64") // 10**9 // 2).astype("Int64")
    tr["block_source"] = "ts_proxy"
    spreads = spreads_for(ds, cfg)
    prices = p1.rebuild_mids_from_trades(tr, spreads)
    fees = p1.build_fees(ev, cfg)
    fees["valid_to"] = fees["valid_to"].fillna(pd.Timestamp("2100-01-01"))
    out = p1.publish_release({"events": ev, "trades": tr, "prices": prices, "fees": fees,
                              "spreads": spreads}, cfg["data"]["release"], cfg)
    log(f"published {out}")
    print(json.loads((out / "manifest.json").read_text())["tables"])


def cmd_split(ds: str) -> None:
    """P4 step E1: choose train_end from shock times only. Nothing else about the shocks is
    printed or saved here, and no P&L exists yet."""
    from fts.evaluation.protocol import propose_split
    from fts.signals import core
    cfg = ds_cfg(ds)
    cfg["evaluation"]["train_end"] = None
    # detect_shocks gives the same t0s as build_shock_table at a fraction of the cost. CR_5 is
    # not computed here, so the valid-CR_5 count is left to the pipeline step's go/no-go.
    shocks = core.detect_shocks(io.load("prices", cfg, prefer_outputs=False),
                                io.load("events", cfg, prefer_outputs=False), cfg)
    shocks = shocks.assign(shock_id=shocks["leg_id"] + "-" + shocks["t0"].dt.strftime("%Y%m%d%H%M"), cr_5=np.nan)
    prop = propose_split(shocks[["shock_id", "t0", "event_id", "category", "cr_5"]], train_frac=0.7)
    prop["n_valid_cr5_train"] = None
    cats = prop.pop("categories")
    (work(ds) / "split.json").write_text(json.dumps(prop, indent=2))
    log(f"{ds}: {json.dumps(prop)}")
    print(cats.to_string())


def cmd_pipeline(ds: str) -> None:
    import warnings
    warnings.filterwarnings("ignore")
    from fts.backtest.run import run_all
    from fts.evaluation.report import build_report
    from fts.signals import analysis

    cfg = ds_cfg(ds)
    if cfg["evaluation"]["train_end"] is None:
        raise SystemExit(f"run `split {ds}` first")
    log(f"{ds}: train_end = {cfg['evaluation']['train_end']} (training period only)")
    r = analysis.run(cfg)
    shocks = r["shocks"]
    log(f"P2: {len(shocks)} shocks in {shocks['event_id'].nunique()} events; go/no-go {r['go_no_go']}")
    trades_log = run_all(cfg)
    io.save(trades_log, "trades_log", cfg)
    log(f"P3: {len(trades_log)} trades")
    tables = build_report(cfg, "train", n_variants=1)
    dest = io.ROOT / "main-pipeline/results/research_samples" / ds
    dest.mkdir(parents=True, exist_ok=True)
    for name, t in tables.items():
        t.to_csv(dest / f"{name}.csv")
    facts = dict(train_end=cfg["evaluation"]["train_end"], shocks=int(len(shocks)),
                 events=int(shocks["event_id"].nunique()), valid_cr5=int(shocks["cr_5"].notna().sum()),
                 incoherent=int((shocks["cr_5"] < cfg["coherence"]["threshold"]).sum()),
                 trades=int(len(trades_log)), go_no_go=r["go_no_go"])
    (dest / "facts.json").write_text(json.dumps(facts, indent=2, default=str))
    (dest / "split.json").write_text((work(ds) / "split.json").read_text())
    for name, t in tables.items():
        print(f"\n-- {name}\n{t.round(3).to_string()}")


if __name__ == "__main__":
    if len(sys.argv) < 3 or sys.argv[2] not in DATASETS:
        raise SystemExit(__doc__ + f"\ndatasets: {', '.join(DATASETS)}")
    c, ds = sys.argv[1], sys.argv[2]
    n = int(sys.argv[3]) if len(sys.argv) > 3 else None
    seed = int(sys.argv[4]) if len(sys.argv) > 4 else 0
    steps = {"universe": lambda: cmd_universe(ds), "select": lambda: cmd_select(ds, n, seed),
             "books": lambda: cmd_books(ds), "trades": lambda: cmd_trades(ds),
             "release": lambda: cmd_release(ds), "split": lambda: cmd_split(ds),
             "pipeline": lambda: cmd_pipeline(ds)}
    if c == "all":
        for k in ("universe", "select", "books", "trades", "release", "split", "pipeline"):
            log(f"== {k} {ds}")
            steps[k]()
    elif c in steps:
        steps[c]()
    else:
        raise SystemExit(__doc__)
