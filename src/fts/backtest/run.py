"""P3 — run every strategy and save the hand-off for P4.

    python -m fts.backtest.run                 # core strategies, saves trades_log
    python -m fts.backtest.run --strategies A E

Reads every input through fts.io (synthetic until gate G1, real after) and writes
one combined trades_log at 1x cost with fts.io.save(df, "trades_log"). P4 rescales
it to 2x/3x as pnl_pp - (m - 1) * costs_pp; see engine.py for why that is exact.
"""
from __future__ import annotations

import argparse

import pandas as pd

from fts import io

from .engine import run_strategy

CORE = ["A", "A5", "B", "C", "E", "F"]


def _load_books(cfg: dict) -> pd.DataFrame | None:
    try:
        return io.load("books", cfg)
    except FileNotFoundError:
        return None  # no recorder data yet: size is left missing


def run_all(cfg: dict | None = None, strategies: list[str] = CORE,
            cost_multiple: float = 1.0) -> pd.DataFrame:
    cfg = cfg or io.load_config()
    t = {n: io.load(n, cfg) for n in ("shocks", "prices", "events", "fees", "spreads")}
    books = _load_books(cfg)
    logs = [run_strategy(s, t["shocks"], t["prices"], t["events"], t["fees"], t["spreads"],
                         cfg, books=books, cost_multiple=cost_multiple) for s in strategies]
    return pd.concat(logs, ignore_index=True)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--strategies", nargs="+", default=CORE)
    ap.add_argument("--no-save", action="store_true", help="print the summary only")
    args = ap.parse_args(argv)
    cfg = io.load_config()
    log = run_all(cfg, args.strategies)
    summary = log.groupby("strategy").agg(trades=("pnl_pp", "size"), mean_pnl_pp=("pnl_pp", "mean"),
                                          mean_cost_pp=("costs_pp", "mean"))
    print(f"source: {cfg['data']['source']}\n{summary.round(3).to_string()}")
    if not args.no_save:
        print(f"saved {io.save(log, 'trades_log', cfg)}")


if __name__ == "__main__":
    main()
