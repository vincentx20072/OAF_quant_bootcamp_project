"""Check that audit.flat_cost (re-pricing a trade log at a flat 2c spread) equals a P3 run with the
spread forced to 2c, on the box office clean shocks (run `audit.py --clean boxoffice` first).

    PYTHONPATH=main-pipeline python main-pipeline/scripts/research_samples/check_flat2c.py
"""
import copy, sys, warnings
warnings.filterwarnings("ignore")
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np, pandas as pd
from audit import cfg_for, flat_cost
from fts import io
from fts.backtest import engine
from fts.backtest.run import run_all

def flat(g, spreads):
    g = g.set_index("ts").sort_index()[["mid", "bid", "ask"]].astype(float)
    g["up"] = 0.01
    g["dn"] = 0.01
    return g
engine.Market._prepare = staticmethod(flat)

cfg = cfg_for("boxoffice")
c = copy.deepcopy(cfg); c["data"]["out_dir"] += "_clean"      # the 510 clean shocks
p3 = run_all(c)
base = io.load("trades_log", cfg)
post = flat_cost(base[base["shock_id"].isin(set(p3["shock_id"]))], io.load("fees", cfg, prefer_outputs=False))
m = p3.merge(post, on=["shock_id", "strategy"], suffixes=("_p3", "_post"))
d = (m["pnl_pp_p3"] - m["pnl_pp_post"]).abs()
print(f"trades: P3 {len(p3)}, re-priced {len(post)}, matched {len(m)}")
print(f"|pnl difference| mean {d.mean():.4f}pp, max {d.max():.4f}pp; same exit times: {(m['exit_ts_p3'] == m['exit_ts_post']).mean():.3f}")
print(m.groupby("strategy")[["pnl_pp_p3", "pnl_pp_post", "costs_pp_p3", "costs_pp_post"]].mean().round(3).to_string())
