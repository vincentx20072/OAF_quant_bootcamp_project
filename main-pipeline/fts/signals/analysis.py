"""P2 — run the signals on whatever data source config.yaml points at, and make P2's outputs.

    python -m fts.signals.analysis            # build + save shocks, go/no-go, figures

Outputs (in data/out/<source>/):
    shocks.parquet                       hand-off to P3 (via fts.io.save)
    figures/event_study.png              headline chart: shocked-leg path, low vs high CR_5
    figures/cr5_vs_cr60.png              arbitrage effect: CR_60 piles up near 1, CR_5 doesn't
    figures/h5_restoration.png           does low CR_5 predict that the shocked leg gives back?

The test period is sealed (CLAUDE.md): until evaluation.params_locked is true, only data
up to evaluation.train_end is used. On real data, train_end must be set first (P4).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from fts import io
from fts.signals import core

MINUTE = pd.Timedelta(minutes=1)


# ---------------------------------------------------------------------------------------
# Seal
# ---------------------------------------------------------------------------------------

def sealed(df: pd.DataFrame, ts_col: str, cfg: dict) -> pd.DataFrame:
    """Drop rows after train_end unless parameters are locked."""
    ev = cfg["evaluation"]
    if ev.get("params_locked"):
        return df
    if ev.get("train_end") is None:
        if cfg["data"]["source"] == "real":
            raise RuntimeError("evaluation.train_end is not set: ask P4 before running on real data")
        return df
    return df[df[ts_col] <= pd.Timestamp(ev["train_end"])]


# ---------------------------------------------------------------------------------------
# Go / no-go
# ---------------------------------------------------------------------------------------

def go_no_go(shocks: pd.DataFrame, min_shocks: int = 100) -> dict:
    """G2: at least min_shocks shocks with a valid CR_5 (the number is the team's gate in CLAUDE.md)."""
    valid = shocks["cr_5"].notna()
    return {
        "shocks": int(len(shocks)),
        "valid_cr5": int(valid.sum()),
        "low_cr5": int((shocks["cr_5"] < 0.3).sum()),
        "events": int(shocks["event_id"].nunique()),
        "slow_shocks": int(shocks.get("slow", pd.Series(dtype=bool)).sum()),
        "go": bool(valid.sum() >= min_shocks),
    }


# ---------------------------------------------------------------------------------------
# Event study (H3 headline chart)
# ---------------------------------------------------------------------------------------

def event_study(shocks: pd.DataFrame, prices: pd.DataFrame, cfg: dict,
                before_min: int = 10, after_min: int = 360) -> pd.DataFrame:
    """Shocked-leg log-odds path from tau - 1, signed by direction and scaled by the shock's
    dz, so 1 = the full shock and 0 = back where it started. Averaged within each event
    first (shocks in one event aren't independent), then across events.

    Returns one row per minute offset with mean and standard error for 'low' and 'high' CR_5."""
    thr = cfg["coherence"]["threshold"]
    s = shocks[shocks["cr_5"].notna()].copy()
    s["group"] = np.where(s["cr_5"] < thr, "low", "high")
    px = prices[prices["leg_id"].isin(s["leg_id"])].copy()
    px["ts"] = px["ts"].dt.floor("min")
    by_leg = {leg: g.set_index("ts")["mid"].sort_index() for leg, g in px.groupby("leg_id")}
    offsets = np.arange(-before_min, after_min + 1)

    paths = []
    for _, r in s.iterrows():
        p = by_leg[r["leg_id"]]
        grid = r["tau"] + offsets * MINUTE
        p = p.reindex(p.index.union(grid)).ffill().reindex(grid)
        z = core._logit(p.to_numpy())
        z[np.isnan(p.to_numpy())] = np.nan
        z0 = core._logit([p.loc[r["tau"] - MINUTE]])[0]
        paths.append(pd.DataFrame({"offset": offsets, "y": r["direction"] * (z - z0) / abs(r["dz"]),
                                   "event_id": r["event_id"], "group": r["group"]}))
    if not paths:
        return pd.DataFrame(columns=["offset", "group", "mean", "se", "n_events"])
    allp = pd.concat(paths)
    per_event = allp.groupby(["group", "event_id", "offset"])["y"].mean().reset_index()
    g = per_event.groupby(["group", "offset"])["y"]
    out = pd.DataFrame({"mean": g.mean(), "se": g.std(ddof=1) / np.sqrt(g.count()),
                        "n_events": g.count()}).reset_index()
    return out


def plot_event_study(es: pd.DataFrame, path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(8, 4.5))
    for grp, colour, label in [("low", "#c0392b", "Incoherent (low CR₅)"),
                               ("high", "#2c3e50", "Coherent (high CR₅)")]:
        d = es[es["group"] == grp]
        if d.empty:
            continue
        n = int(d["n_events"].max())
        ax.plot(d["offset"], d["mean"], color=colour, label=f"{label}, {n} event{'s' * (n != 1)}")
        ax.fill_between(d["offset"], d["mean"] - 2 * d["se"].fillna(0),
                        d["mean"] + 2 * d["se"].fillna(0), color=colour, alpha=0.15, lw=0)
    ax.axhline(0, color="grey", lw=0.8)
    ax.axhline(1, color="grey", lw=0.8, ls=":")
    ax.axvline(5, color="grey", lw=0.8, ls="--")
    ax.text(6, ax.get_ylim()[1] * 0.95, "CR₅ measured", fontsize=8, color="grey", va="top")
    ax.set_xlabel("Minutes after shock onset τ")
    ax.set_ylabel("Shocked leg move, share of shock (log-odds)")
    ax.set_title("Do incoherent shocks give back more of their move?")
    ax.legend(frameon=False)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    fig.tight_layout()
    fig.savefig(path, dpi=160)
    plt.close(fig)


# ---------------------------------------------------------------------------------------
# CR_5 vs CR_60 (the arbitrage effect)
# ---------------------------------------------------------------------------------------

def plot_cr_distributions(shocks: pd.DataFrame, path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    bins = np.linspace(-0.5, 1.5, 41)
    fig, ax = plt.subplots(figsize=(8, 4.5))
    for col, colour, label in [("cr_5", "#c0392b", "CR at 5 min"), ("cr_60", "#2c3e50", "CR at 60 min")]:
        x = shocks[col].dropna().clip(bins[0], bins[-1])
        ax.hist(x, bins=bins, histtype="step", lw=1.8, color=colour, label=f"{label} (n={len(x)})")
    ax.axvline(1, color="grey", lw=0.8, ls=":")
    ax.set_xlabel("Coherence ratio (clipped to [-0.5, 1.5])")
    ax.set_ylabel("Shocks")
    ax.set_title("If bots restore the sum, CR piles up near 1 by 60 minutes")
    ax.legend(frameon=False)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    fig.tight_layout()
    fig.savefig(path, dpi=160)
    plt.close(fig)


# ---------------------------------------------------------------------------------------
# H5: restoration
# ---------------------------------------------------------------------------------------

def h5_table(shocks: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    """Mean R and share of shocks by CR_5 bucket, plus the Spearman rank correlation.
    H5 predicts R falls as CR_5 rises (noise is restored by the shocked leg)."""
    s = shocks.dropna(subset=["cr_5", "R"])
    if s.empty:
        return pd.DataFrame()
    buckets = pd.cut(s["cr_5"], [-np.inf, 0.3, 0.7, np.inf], labels=["< 0.3", "0.3–0.7", "≥ 0.7"])
    t = s.groupby(buckets, observed=False).agg(n=("R", "size"), mean_R=("R", "mean"),
                                               median_R=("R", "median")).reset_index()
    t.attrs["spearman_cr5_R"] = float(s["cr_5"].rank().corr(s["R"].rank())) if len(s) > 2 else np.nan
    return t


def plot_h5(shocks: pd.DataFrame, path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    s = shocks.dropna(subset=["cr_5", "R"])
    fig, ax = plt.subplots(figsize=(6, 4.5))
    ax.scatter(s["cr_5"].clip(-0.5, 1.5), s["R"].clip(-0.5, 1.5), s=14, alpha=0.6, color="#2c3e50")
    ax.set_xlabel("CR₅ (known at entry)")
    ax.set_ylabel("Restoration share R (ex post)")
    ax.set_title("Low CR₅ should mean the shocked leg gives the move back")
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    fig.tight_layout()
    fig.savefig(path, dpi=160)
    plt.close(fig)


# ---------------------------------------------------------------------------------------
# Run
# ---------------------------------------------------------------------------------------

def run(cfg: dict | None = None, save: bool = True) -> dict:
    cfg = cfg or io.load_config()
    prices = sealed(io.load("prices", cfg, prefer_outputs=False), "ts", cfg)
    trades = sealed(io.load("trades", cfg, prefer_outputs=False), "ts", cfg)
    events = io.load("events", cfg, prefer_outputs=False)
    shocks = core.build_shock_table(prices, trades, events, cfg)
    result = {"go_no_go": go_no_go(shocks), "shocks": shocks}
    if save:
        out = io.save(shocks, "shocks", cfg)
        figs = out.parent / "figures"
        figs.mkdir(parents=True, exist_ok=True)
        plot_event_study(event_study(shocks, prices, cfg), figs / "event_study.png")
        plot_cr_distributions(shocks, figs / "cr5_vs_cr60.png")
        plot_h5(shocks, figs / "h5_restoration.png")
        result["saved_to"] = str(out)
    return result


if __name__ == "__main__":
    r = run()
    print(r["go_no_go"])
    print(r.get("saved_to", ""))
