"""Diagnostics on the sample2024 run. Writes nothing to the repo; results printed and
saved under data/out_sample2024/real/diagnostics/."""
import sys, warnings
warnings.filterwarnings("ignore")
import numpy as np, pandas as pd
sys.path.insert(0, str(__import__('pathlib').Path(__file__).resolve().parent))
from real_run import run_cfg
from fts import io
from fts.backtest.engine import run_strategy
from fts.evaluation import stats
from fts.evaluation.hypotheses import coherence_contrast, compare

cfg = run_cfg()
out = io.ROOT / "data/out_sample2024/real/diagnostics"
out.mkdir(parents=True, exist_ok=True)
shocks = io.load("shocks", cfg)
log = io.load("trades_log", cfg)
t = {n: io.load(n, cfg) for n in ("prices", "events", "fees", "spreads")}

# 1. Does A's edge survive a 1-minute execution delay?
a = log[log.strategy == "A"]
print(f"A trades filled on the detection minute itself (entry_ts == t0): "
      f"{(a.merge(shocks[['shock_id','t0']], on='shock_id').eval('entry_ts == t0')).mean():.1%}")
rows = []
for delay in (0, 60, 120, 300):
    c = {**cfg, "execution": {**cfg["execution"], "entry_delay_s": delay}}
    lg = run_strategy("A", shocks, t["prices"], t["events"], t["fees"], t["spreads"], c)
    s = stats.summarize(lg, c).loc["A"]
    gross = (lg.pnl_pp + lg.costs_pp).mean()
    rows.append(dict(entry_delay_s=delay, trades=int(s.n_trades), events=int(s.n_events),
                     gross_pp=gross, net_pp=s.mean_pnl_pp, t_stat=s.t_stat, ci_low=s.ci_low, ci_high=s.ci_high))
d = pd.DataFrame(rows)
d.to_csv(out / "A_entry_delay.csv", index=False)
print("\n1) Strategy A with an execution delay\n", d.round(3).to_string(index=False))

# 2. H3 robustness: only shocks where some other leg actually traded in [tau-1, tau+5]
tr = io.load("trades", cfg)[["leg_id", "ts"]].merge(t["events"][["event_id", "leg_id"]], on="leg_id")
tr["m"] = tr.ts.dt.floor("min")
by_ev = {e: g for e, g in tr.groupby("event_id")}
def others_traded(r):
    g = by_ev.get(r.event_id)
    if g is None: return False
    w = g[(g.m >= r.tau - pd.Timedelta(minutes=1)) & (g.m <= r.tau + pd.Timedelta(minutes=5)) & (g.leg_id != r.leg_id)]
    return len(w) > 0
shocks["others_traded_5"] = [others_traded(r) for r in shocks.itertuples()]
rows = []
for name, sub in [("all shocks", shocks), ("other legs traded by tau+5", shocks[shocks.others_traded_5])]:
    r = coherence_contrast(log, sub, cfg, "A5")
    lgE, lgA5 = log[(log.strategy == "E") & log.shock_id.isin(sub.shock_id)], log[(log.strategy == "A5") & log.shock_id.isin(sub.shock_id)]
    e = compare(lgE, lgA5, cfg)
    rows.append(dict(sample=name, A5_incoh_n=r["n_a"], A5_coh_n=r["n_b"], A5_incoh_minus_coh=r["diff_pp"], p_contrast=r["p_value"],
                     E_minus_A5=e["diff_pp"], p_E_vs_A5=e["p_value"]))
d = pd.DataFrame(rows)
d.to_csv(out / "H3_robustness.csv", index=False)
print("\n2) H3 robustness\n", d.round(3).to_string(index=False))

# 3. Exhaustion timing
lag = (shocks.exhaustion_time - shocks.t0).dt.total_seconds() / 60
print(f"\n3) Exhaustion found for {lag.notna().mean():.1%} of shocks; minutes after t0: "
      f"median {lag.median():.0f}, share at exactly t0+10: {(lag == 10).mean():.1%}")

# 4. Gross vs net by strategy (for the chart)
g = log.assign(gross=log.pnl_pp + log.costs_pp).groupby("strategy").agg(gross=("gross", "mean"), net=("pnl_pp", "mean"), cost=("costs_pp", "mean"))
print("\n4) mean per trade (pp)\n", g.round(3).to_string())
