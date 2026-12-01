"""P4 — the H1-H4 results table and cost sensitivity. Owner: P4.

Every comparison is a difference in mean net P&L per trade (pp per share) between two
sets of trades, with the uncertainty from a block bootstrap that resamples whole events
jointly for both sets. Joint resampling matters: E is a subset of A5's shocks and F of
C's, so the two means are strongly correlated and treating them as independent would
overstate the standard error.

Which comparison answers which hypothesis (plan p.3, refined to the strategies in CLAUDE.md):
- H1 shocks revert:                A  vs 0
- H2 exhaustion beats waiting:     C  vs B
- H3 incoherent shocks revert more: E vs A5 (primary: same entry time, so the only
  difference is the CR_5 filter), E vs A (as in the plan), and, when the shocks table
  is given, incoherent vs coherent trades within A5 (the cleanest contrast).
- H4 the signals combine:          F vs C and F vs E; supported only if both are
  (intersection-union test: p = the larger of the two p-values).
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from .stats import _cluster_draws, _norm_p_two_sided, clustered_se

COMPARISON_COLUMNS = ["hypothesis", "comparison", "n_a", "n_b", "mean_a", "mean_b", "diff_pp",
                      "se", "ci_low", "ci_high", "p_value", "p_adjusted", "supported"]

# (hypothesis, label, strategy a, strategy b or None for "vs 0")
PLAN: list[tuple[str, str, str, str | None]] = [
    ("H1", "A vs 0", "A", None),
    ("H2", "C vs B", "C", "B"),
    ("H3", "E vs A5", "E", "A5"),
    ("H3", "E vs A", "E", "A"),
    ("H4", "F vs C", "F", "C"),
    ("H4", "F vs E", "F", "E"),
]


def compare(a: pd.DataFrame, b: pd.DataFrame | None, cfg: dict, level: float = 0.95) -> dict:
    """mean(a) - mean(b) (or mean(a) if b is None), clustered by event_id.

    se and p_value: from the joint event bootstrap (normal approximation); for the
    one-sample case, the analytic clustered SE. CI: bootstrap percentile.
    """
    ev = cfg["evaluation"]
    va, ca = a["pnl_pp"].to_numpy(float), a["event_id"].to_numpy()
    mean_a = float(va.mean()) if va.size else float("nan")
    out = dict(n_a=int(va.size), mean_a=mean_a)
    q = [(1 - level) / 2, 1 - (1 - level) / 2]
    if b is None:
        se = clustered_se(a["pnl_pp"], a["event_id"])
        draws = (_cluster_draws([(va, ca)], np.unique(ca), ev["bootstrap_reps"], ev["seed"])[0]
                 if va.size else np.array([np.nan]))
        diff = mean_a
        out.update(n_b=0, mean_b=float("nan"))
    else:
        vb, cb = b["pnl_pp"].to_numpy(float), b["event_id"].to_numpy()
        mean_b = float(vb.mean()) if vb.size else float("nan")
        diff = mean_a - mean_b
        if va.size and vb.size:
            da, db = _cluster_draws([(va, ca), (vb, cb)], np.unique(np.concatenate([ca, cb])),
                                    ev["bootstrap_reps"], ev["seed"])
            draws = da - db
            se = float(np.nanstd(draws, ddof=1))
        else:
            draws, se = np.array([np.nan]), float("nan")
        out.update(n_b=int(vb.size), mean_b=mean_b)
    lo, hi = (np.nanquantile(draws, q) if np.isfinite(draws).any() else (np.nan, np.nan))
    t = diff / se if se and np.isfinite(se) and se > 0 else float("nan")
    out.update(diff_pp=float(diff), se=float(se), ci_low=float(lo), ci_high=float(hi),
               p_value=_norm_p_two_sided(t))
    return out


def coherence_contrast(trades_log: pd.DataFrame, shocks: pd.DataFrame, cfg: dict,
                       strategy: str = "A5") -> dict:
    """H3, cleanest form: within one strategy, incoherent (CR_5 < threshold) minus coherent
    (CR_5 >= threshold) trades. Trades whose CR_5 is missing are left out of both groups."""
    thr = cfg["coherence"]["threshold"]
    log = trades_log[trades_log["strategy"] == strategy].merge(
        shocks[["shock_id", "cr_5"]], on="shock_id", how="left", validate="many_to_one")
    log = log[log["cr_5"].notna()]
    return compare(log[log["cr_5"] < thr], log[log["cr_5"] >= thr], cfg)


def hypothesis_table(trades_log: pd.DataFrame, cfg: dict, shocks: pd.DataFrame | None = None,
                     n_variants: int = 1, alpha: float = 0.05) -> pd.DataFrame:
    """One row per comparison in PLAN (plus the within-A5 contrast if shocks are given).

    n_variants: how many parameter/strategy variants were tried before the lock. p_adjusted
    is the Bonferroni p-value (p * n_variants, capped at 1); 'supported' means the
    difference is positive and p_adjusted < alpha. H4's two rows both carry the
    intersection-union p-value (the larger of the two), since H4 needs both.
    """
    if n_variants < 1:
        raise ValueError("n_variants must be >= 1")
    by = {s: g for s, g in trades_log.groupby("strategy")}
    empty = trades_log.iloc[0:0]
    rows = []
    for hyp, label, sa, sb in PLAN:
        if sa not in by or (sb is not None and sb not in by):
            continue
        rows.append(dict(hypothesis=hyp, comparison=label,
                         **compare(by[sa], None if sb is None else by.get(sb, empty), cfg)))
    if shocks is not None and "A5" in by:
        r = coherence_contrast(trades_log, shocks, cfg, "A5")
        if r["n_a"] and r["n_b"]:  # skip when no A5 trade matched a shock with a valid CR_5
            rows.append(dict(hypothesis="H3", comparison="A5: incoherent vs coherent", **r))
    out = pd.DataFrame(rows)
    if out.empty:
        return pd.DataFrame(columns=COMPARISON_COLUMNS)
    h4 = out["hypothesis"] == "H4"
    if h4.sum() == 2:
        out.loc[h4, "p_value"] = out.loc[h4, "p_value"].max()
    out["p_adjusted"] = np.minimum(out["p_value"] * n_variants, 1.0)
    out["supported"] = (out["diff_pp"] > 0) & (out["p_adjusted"] < alpha)
    if h4.sum() == 2:
        out.loc[h4, "supported"] = bool(out.loc[h4, "supported"].all())
    return out[COMPARISON_COLUMNS]


def cost_sensitivity(trades_log: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    """Mean net P&L per trade at each of execution.cost_multiples.

    Assumes the log was produced at 1x cost and that costs_pp holds every cost that scales
    with the multiple (so net at m x = pnl_pp - (m - 1) * costs_pp). Fills, sizes and exits
    do not depend on the multiple, so this is exact under that assumption. Also reports the
    break-even multiple: gross mean / mean cost (NaN if costs are zero).
    """
    rows = []
    for s, g in trades_log.groupby("strategy", sort=True):
        gross = g["pnl_pp"] + g["costs_pp"]
        mean_cost = float(g["costs_pp"].mean())
        row = {"strategy": s, "gross_pp": float(gross.mean()), "mean_cost_pp": mean_cost}
        for m in cfg["execution"]["cost_multiples"]:
            net = g["pnl_pp"] - (m - 1) * g["costs_pp"]
            se = clustered_se(net, g["event_id"])
            row[f"net_{m}x_pp"] = float(net.mean())
            row[f"t_{m}x"] = float(net.mean() / se) if se and np.isfinite(se) and se > 0 else math.nan
        row["breakeven_multiple"] = float(gross.mean() / mean_cost) if mean_cost > 0 else math.nan
        rows.append(row)
    return pd.DataFrame(rows).set_index("strategy")
