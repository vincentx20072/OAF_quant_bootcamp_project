"""Performance metrics and paired strategy comparisons."""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import stats


def cluster_t(x: np.ndarray, groups: np.ndarray) -> float:
    """t-stat of the mean with standard errors clustered by group (e.g. event): shocks in one event aren't independent."""
    x = np.asarray(x, float)
    n = len(x)
    g = pd.Series(x - x.mean()).groupby(np.asarray(groups)).sum().to_numpy()
    G = len(g)
    if G < 2:
        return np.nan
    se = np.sqrt((g ** 2).sum() * G / (G - 1)) / n
    return float(x.mean() / se) if se > 0 else np.nan


def _sharpe_dd(tr: pd.DataFrame, col: str) -> tuple[float, float]:
    """Annualised Sharpe of daily PnL (by exit day, zero-filled) and max drawdown of cumulative PnL."""
    pnl = tr.sort_values("exit_time")[col].to_numpy()
    cum = np.cumsum(pnl)
    dd = float((np.maximum.accumulate(np.r_[0.0, cum])[1:] - cum).max())
    daily = tr.groupby(tr["exit_time"].dt.floor("D"))[col].sum()
    if len(daily) > 1:
        daily = daily.reindex(pd.date_range(daily.index.min(), daily.index.max(), freq="D"), fill_value=0.0)
    sharpe = daily.mean() / daily.std() * np.sqrt(365) if len(daily) > 1 and daily.std() > 0 else np.nan
    return float(sharpe), dd


def summarise(tr: pd.DataFrame, n_shocks: int | None = None) -> dict:
    """Two sizing conventions:
    *_pp : fixed number of shares -> PnL in probability points per share (bounded, symmetric). Headline.
    *_ret: fixed $ stake -> return on capital (cheap contracts give lottery-like returns).
    """
    if tr.empty:
        return {"trades": 0}
    pp = tr["pnl_per_share"].to_numpy()
    r = tr["ret"].to_numpy()
    tr = tr.assign(pnl_100sh=tr["pnl_per_share"] * 100)      # $ PnL holding 100 shares
    sh_pp, dd_pp = _sharpe_dd(tr, "pnl_100sh")
    sh_usd, dd_usd = _sharpe_dd(tr, "pnl_usd")
    span_m = max((tr["entry_time"].max() - tr["entry_time"].min()).days / 30.44, 1e-9)
    t_pp = stats.ttest_1samp(pp, 0.0)[0] if len(pp) > 1 else np.nan
    t_r = stats.ttest_1samp(r, 0.0)[0] if len(r) > 1 else np.nan
    return {
        "trades": len(tr),
        "fill_rate": len(tr) / n_shocks if n_shocks else np.nan,
        "win_rate": float((pp > 0).mean()),
        "mean_pp": float(pp.mean() * 100),          # in percentage points
        "median_pp": float(np.median(pp) * 100),
        "t_pp": float(t_pp),
        "t_pp_cl": cluster_t(pp, tr["event_id"]) if "event_id" in tr else np.nan,
        "events": int(tr["event_id"].nunique()) if "event_id" in tr else np.nan,
        "sharpe_pp": sh_pp,
        "max_dd_100sh": dd_pp,
        "mean_ret": float(r.mean()),
        "median_ret": float(np.median(r)),
        "t_ret": float(t_r),
        "total_pnl_usd": float(tr["pnl_usd"].sum()),
        "sharpe_usd": sh_usd,
        "max_dd_usd": dd_usd,
        "avg_hold_h": float(tr["hold_min"].mean() / 60),
        "pct_resolution": float((tr["exit_reason"] == "resolution").mean()),
        "trades_per_month": len(tr) / span_m,
        "avg_spread_entry": float(tr["spread_at_entry"].mean()),
    }


def reversal_profile(sh: pd.DataFrame, windows: dict, horizons=(5, 30, 60, 360, 1440),
                     group: str | None = None) -> pd.DataFrame:
    """Gross retracement after detection, as a fraction of the shock size (no costs, no trading rule).

    retrace(h) = -direction * (p[h] - p[0]) / magnitude;  1 = fully back to pre-shock level, <0 = kept going.
    """
    rows = []
    for s in sh.to_dict("records"):
        w = windows[s["shock_id"]]
        for h in horizons:
            if h <= w.last:
                rows.append({"h": h, "g": s.get(group) if group else "all",
                             "retrace": -s["direction"] * (w.p[h] - w.p[0]) / s["magnitude"]})
    df = pd.DataFrame(rows)
    out = df.groupby(["g", "h"])["retrace"].agg(
        n="size", mean="mean", median="median",
        se=lambda x: x.std() / np.sqrt(len(x)), share_reverting=lambda x: (x > 0).mean())
    return out.reset_index().rename(columns={"g": group or "group", "h": "minutes"})


def subset_compare(tr: pd.DataFrame, mask: pd.Series, label: str, col: str = "pnl_per_share") -> dict:
    """Unpaired Welch test: trades where mask is True vs False (e.g. C trades on D-selected vs D-rejected shocks)."""
    a, b = tr.loc[mask, col].to_numpy(), tr.loc[~mask, col].to_numpy()
    if len(a) < 3 or len(b) < 3:
        return {"pair": label, "n_in": len(a), "n_out": len(b)}
    t, p = stats.ttest_ind(a, b, equal_var=False)
    out = {"pair": label, "n_in": len(a), "n_out": len(b), "mean_in": float(a.mean()),
           "mean_out": float(b.mean()), "mean_diff": float(a.mean() - b.mean()), "t_stat": float(t),
           "p_value": float(p)}
    if "event_id" in tr:   # same difference, event-clustered SEs (OLS of col on the indicator)
        import statsmodels.api as sm
        X = sm.add_constant(mask.astype(float).to_numpy())
        fit = sm.OLS(tr[col].to_numpy(), X).fit(cov_type="cluster", cov_kwds={"groups": tr["event_id"].to_numpy()})
        out.update({"t_cl": float(fit.tvalues[1]), "p_cl": float(fit.pvalues[1])})
    return out


def paired_compare(tr: pd.DataFrame, a: str, b: str, col: str = "pnl_per_share",
                   n_boot: int = 5000, seed: int = 0) -> dict:
    """Compare strategy b vs a on the shocks both traded: mean(b - a) of `col`."""
    x = tr[tr.strategy == a].set_index("shock_id")[col]
    y = tr[tr.strategy == b].set_index("shock_id")[col]
    common = x.index.intersection(y.index)
    if len(common) < 3:
        return {"pair": f"{b} - {a}", "n_common": len(common)}
    d = (y.loc[common] - x.loc[common]).to_numpy()
    rng = np.random.default_rng(seed)
    boots = rng.choice(d, size=(n_boot, len(d)), replace=True).mean(axis=1)
    t, p = stats.ttest_1samp(d, 0.0)
    t_cl = np.nan
    if "event_id" in tr:
        ev = tr.drop_duplicates("shock_id").set_index("shock_id")["event_id"].loc[common].to_numpy()
        t_cl = cluster_t(d, ev)
    return {
        "pair": f"{b} - {a}",
        "n_common": len(common),
        "mean_diff": float(d.mean()),
        "ci95_lo": float(np.percentile(boots, 2.5)),
        "ci95_hi": float(np.percentile(boots, 97.5)),
        "t_stat": float(t),
        "p_value": float(p),
        "t_cl": float(t_cl),
        "frac_b_better": float((d > 0).mean()),
    }
