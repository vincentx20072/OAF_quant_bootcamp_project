"""Wallets: who causes shocks, and do shocks pushed by fresh wallets revert more?

Design and pre-registered primary test: README.md (written before results).

    python spinoffs/wallets/wallets.py trades    # raw per-leg trades with wallets -> cache/trades/
    python spinoffs/wallets/wallets.py history   # driver histories up to each shock -> cache/history.parquet
    python spinoffs/wallets/wallets.py run       # features, Strategy A, tests -> results/

Yes space throughout, as in full-analysis/fading/trades.py: dir = +1 means the taker pushed Yes up.
"""
from __future__ import annotations

import dataclasses
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "full-analysis"))
sys.path.insert(0, str(REPO / "src"))

from fading.api import DATA_API, get_json  # noqa: E402
from fading.backtest import simulate_trade  # noqa: E402
from fading.bars import make_bars  # noqa: E402
from fading.config import ExecConfig, ExitConfig  # noqa: E402
from fading.metrics import cluster_t  # noqa: E402
from fading.strategies import ShockWindow  # noqa: E402

NEWS = REPO / "spinoffs" / "news_link" / "cache"
FEES = REPO / "spinoffs" / "maker_fade" / "cache" / "fees.parquet"
CACHE = HERE / "cache"
TRADES = CACHE / "trades"
RESULTS = HERE / "results"

PAGE_LIMIT = 1000            # max allowed by /v2/trades
LEG_MAX_PAGES = 120          # same cap as news_link's trade pull (newest first)
HIST_MAX_PAGES = 10          # driver history: 10,000 trades, then "capped"
FRESH_N = 100                # pre-registered: fresh driver = fewer prior taker trades than this
MIN_GROUP = 30               # if a group is smaller, fall back to a median split (pre-registered)
TOP_SHARE_CUT = 0.5
YOUNG_DAYS = 7
RAW_COLS = ["timestamp", "side", "outcome_index", "price", "size", "proxy_wallet", "transaction_hash"]


# --- data ------------------------------------------------------------------------------

def shocks_frozen() -> pd.DataFrame:
    path = CACHE / "shocks.parquet"
    if not path.exists():
        CACHE.mkdir(parents=True, exist_ok=True)
        shutil.copy(NEWS / "shocks.parquet", path)   # freeze the sample (news_link may be re-run)
    return pd.read_parquet(path)


def _pages(params: dict, max_pages: int) -> tuple[list, bool]:
    rows, cursor = [], None
    for _ in range(max_pages):
        q = dict(params, **({"cursor": cursor} if cursor else {"limit": PAGE_LIMIT}))
        page = get_json(f"{DATA_API}/trades", q)
        rows.extend(page.get("data") or [])
        cursor = (page.get("pagination") or {}).get("next_cursor")
        if not cursor:
            return rows, False
    return rows, True


def normalise(raw: pd.DataFrame) -> pd.DataFrame:
    """Same mapping as fading.trades.normalise, keeping the wallet and tx hash."""
    raw = raw[raw["outcome_index"].isin([0, 1])]
    is0 = raw["outcome_index"].to_numpy() == 0
    buy = raw["side"].to_numpy() == "BUY"
    q, size = raw["price"].to_numpy(float), raw["size"].to_numpy(float)
    return pd.DataFrame({
        "ts": raw["timestamp"].to_numpy(np.int64), "p": np.where(is0, q, 1 - q),
        "dir": np.where(is0 == buy, 1, -1).astype(np.int8), "shares": size, "usd": size * q,
        "wallet": raw["proxy_wallet"].to_numpy(), "tx": raw["transaction_hash"].to_numpy(),
        "outcome_index": raw["outcome_index"].to_numpy(np.int8), "side": raw["side"].to_numpy(),
        "price": q,
    })


def stage_trades() -> None:
    """Raw trades with wallets for every sampled leg of every event that has a shock."""
    sh = shocks_frozen()
    uni = pd.read_parquet(NEWS / "universe.parquet")
    legs = uni[uni.event_id.isin(sh.event_id)].condition_id.tolist()
    TRADES.mkdir(parents=True, exist_ok=True)
    todo = [c for c in legs if not (TRADES / f"{c}.parquet").exists()]
    t0 = time.time()

    def one(cid: str) -> None:
        try:
            rows, trunc = _pages({"condition": cid}, LEG_MAX_PAGES)
            raw = pd.DataFrame(rows)[RAW_COLS].iloc[::-1]
            df = normalise(raw.sort_values("timestamp", kind="stable")).assign(truncated=trunc)
            tmp = TRADES / f"{cid}.tmp"
            df.to_parquet(tmp, index=False)
            tmp.rename(TRADES / f"{cid}.parquet")
        except Exception as e:  # one bad market shouldn't stop the pull
            print(f"  {cid}: {e}", flush=True)

    print(f"{len(todo)} of {len(legs)} legs to fetch", flush=True)
    with ThreadPoolExecutor(4) as pool:
        for i, _ in enumerate(pool.map(one, todo)):
            if i % 20 == 0:
                print(f"  {i + 1}/{len(todo)} legs, {time.time() - t0:.0f}s", flush=True)


def shock_side(tr: pd.DataFrame, s: dict) -> pd.DataFrame:
    """Shock-side trades: in [start_minute, t0_minute + 1 min), pushing in the shock's direction."""
    lo, hi = int(s["start_minute"]) * 60, (int(s["t0_minute"]) + 1) * 60
    w = tr[(tr.ts >= lo) & (tr.ts < hi)]
    return w[w["dir"] == int(s["direction"])]


def drivers() -> pd.DataFrame:
    rows = []
    for cid, grp in shocks_frozen().groupby("condition_id"):
        tr = pd.read_parquet(TRADES / f"{cid}.parquet")
        for s in grp.to_dict("records"):
            side = shock_side(tr, s)
            by = side.groupby("wallet")["usd"].sum().sort_values(ascending=False)
            if by.empty:
                rows.append(dict(shock_id=s["shock_id"])); continue
            rows.append(dict(shock_id=s["shock_id"], driver=by.index[0], top_share=by.iloc[0] / by.sum(),
                             n_wallets=len(by), side_usd=by.sum(), start_ts=int(s["start_minute"]) * 60))
    return pd.DataFrame(rows)


def stage_history() -> None:
    """Each driver's taker trades in every market strictly before the shock started."""
    d = drivers().dropna(subset=["driver"])
    path = CACHE / "history.parquet"
    done = pd.read_parquet(path) if path.exists() else pd.DataFrame(columns=["driver", "start_ts"])
    key = set(zip(done.driver, done.start_ts))
    todo = [(w, int(t)) for w, t in zip(d.driver, d.start_ts) if (w, int(t)) not in key]
    todo = list(dict.fromkeys(todo))
    t0 = time.time()

    def one(item):
        w, ts = item
        rows, capped = _pages({"user": w, "end": ts - 1}, HIST_MAX_PAGES)
        tss = [r["timestamp"] for r in rows if r["timestamp"] < ts]   # belt and braces on `end`
        return dict(driver=w, start_ts=ts, prior_n=len(tss), capped=capped,
                    first_ts=min(tss) if tss else np.nan, n_markets=len({r["condition_id"] for r in rows}))

    print(f"{len(todo)} (driver, shock start) pairs to fetch", flush=True)
    out = []
    with ThreadPoolExecutor(4) as pool:
        for i, r in enumerate(pool.map(one, todo)):
            out.append(r)
            if i % 25 == 0:
                print(f"  {i + 1}/{len(todo)}, {time.time() - t0:.0f}s", flush=True)
    pd.concat([done, pd.DataFrame(out)], ignore_index=True).to_parquet(path, index=False)


# --- analysis --------------------------------------------------------------------------

def ols_diff(y: np.ndarray, d: np.ndarray, g: np.ndarray) -> tuple[float, float]:
    """b and its event-clustered t from y = a + b*d (CR1 small-sample correction)."""
    X = np.column_stack([np.ones(len(y)), d.astype(float)])
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    u = y - X @ beta
    bread = np.linalg.inv(X.T @ X)
    meat = np.zeros((2, 2))
    for gid in np.unique(g):
        m = g == gid
        sg = X[m].T @ u[m]
        meat += np.outer(sg, sg)
    n, k, G = len(y), 2, len(np.unique(g))
    V = bread @ meat @ bread * G / (G - 1) * (n - 1) / (n - k)
    return float(beta[1]), float(beta[1] / np.sqrt(V[1, 1]))


def arb_drivers(df: pd.DataFrame) -> set[str]:
    """Drivers that appear in an arbitrage bundle, via P2's arb_bundles (read-only)."""
    from fts.io import load_config
    from fts.signals.core import arb_bundles
    uni = pd.read_parquet(NEWS / "universe.parquet")
    uni = uni[uni.event_id.isin(df.event_id)]
    want = set(df.driver.dropna())
    parts = []
    for cid in uni.condition_id:
        t = pd.read_parquet(TRADES / f"{cid}.parquet")
        t = t[t.wallet.isin(want)]
        parts.append(pd.DataFrame({
            "leg_id": cid, "ts": pd.to_datetime(t.ts, unit="s", utc=True),
            "outcome": np.where(t.outcome_index == 0, "YES", "NO"), "side": t.side, "price": t.price,
            "size": t.shares, "wallet": t.wallet, "tx_hash": t.tx, "block": (t.ts // 2).astype(np.int64)}))
    trades = pd.concat(parts, ignore_index=True)
    events = uni.rename(columns={"condition_id": "leg_id"})[["leg_id", "event_id"]]
    b = arb_bundles(trades, events, load_config())
    return set(b.wallet)


def strategy_a(shocks: pd.DataFrame) -> pd.DataFrame:
    fees = pd.read_parquet(FEES).set_index("market_id")["fee_rate"]
    ex, xc = ExecConfig(), ExitConfig()
    out = []
    for cid, grp in shocks.groupby("condition_id"):
        tr = pd.read_parquet(NEWS / "trades" / f"{cid}.parquet").sort_values("ts", kind="stable").reset_index(drop=True)
        bars = make_bars(tr, ex=ex)
        for s in grp.to_dict("records"):
            exr = dataclasses.replace(ex, fee_rate=float(fees[str(s["market_id"])]))
            a = simulate_trade(ShockWindow(bars.loc[s["t0_minute"]:]), s, 0, exr, xc)
            if a is not None:
                out.append(dict(shock_id=s["shock_id"], net_c=a["pnl_per_share"] * 100,
                                gross_c=a["side"] * (a["exit_px"] - a["p_entry_ref"]) * 100,
                                spread_c=a["spread_at_entry"] * 100))
    return pd.DataFrame(out)


def compare(df: pd.DataFrame, flag: pd.Series, name: str, y: str = "net_c") -> dict:
    d = df[flag.notna()]
    f = flag[flag.notna()].astype(bool).to_numpy()
    yy, g = d[y].to_numpy(float), d["event_id"].to_numpy()
    b, t = ols_diff(yy, f, g) if 0 < f.sum() < len(f) else (np.nan, np.nan)
    a, r = d[f], d[~f]
    return dict(variant=name, outcome=y, n_flag=len(a), n_rest=len(r),
                events_flag=a.event_id.nunique(), mean_flag=a[y].mean(), mean_rest=r[y].mean(),
                t_flag=cluster_t(a[y].to_numpy(), a.event_id.to_numpy()) if len(a) > 1 else np.nan,
                diff=b, t_diff=t)


def stage_run() -> None:
    sh = shocks_frozen()
    hist = pd.read_parquet(CACHE / "history.parquet")
    df = sh.merge(drivers(), on="shock_id", how="left")
    df = df.merge(hist, on=["driver", "start_ts"], how="left")
    df["driver_age_d"] = (df.start_ts - df.first_ts) / 86400
    df.loc[df.capped.fillna(False).astype(bool), "driver_age_d"] = np.inf    # capped = long history
    df = df.merge(strategy_a(sh), on="shock_id", how="inner")
    df = df.dropna(subset=["prior_n"]).reset_index(drop=True)

    fresh = df.prior_n < FRESH_N
    split = f"prior_n < {FRESH_N}"
    if min(fresh.sum(), (~fresh).sum()) < MIN_GROUP:
        med = df.prior_n.median()
        fresh, split = df.prior_n < med, f"prior_n < median ({med:.0f}) [fallback]"
    try:
        arb = arb_drivers(df)
    except Exception as e:  # report, don't hide
        print(f"arb-bundle check failed: {e}"); arb = None

    terc = pd.qcut(df.prior_n.rank(method="first"), 3, labels=["low", "mid", "high"])
    rows = [compare(df, fresh, f"PRIMARY fresh: {split}"),
            compare(df, fresh, f"fresh: {split}", "gross_c"),
            compare(df, df.top_share >= TOP_SHARE_CUT, f"top_share >= {TOP_SHARE_CUT}"),
            compare(df, df.top_share >= TOP_SHARE_CUT, f"top_share >= {TOP_SHARE_CUT}", "gross_c"),
            compare(df, terc == "low", "prior_n tercile low vs rest"),
            compare(df, terc == "high", "prior_n tercile high vs rest"),
            compare(df, df.driver_age_d < YOUNG_DAYS, f"driver_age_d < {YOUNG_DAYS}"),
            compare(df, df.driver_age_d < YOUNG_DAYS, f"driver_age_d < {YOUNG_DAYS}", "gross_c")]
    if arb is not None:
        keep = ~df.driver.isin(arb)
        rows.append(compare(df[keep], fresh[keep], f"fresh, arb-bundle drivers dropped ({(~keep).sum()} shocks)"))
    res = pd.DataFrame(rows)

    RESULTS.mkdir(parents=True, exist_ok=True)
    cols = ["shock_id", "event_id", "condition_id", "t0", "direction", "magnitude", "shock_usd", "driver",
            "top_share", "n_wallets", "prior_n", "capped", "driver_age_d", "n_markets", "net_c", "gross_c", "spread_c"]
    df[cols].to_csv(RESULTS / "shocks_with_drivers.csv", index=False)
    res.to_csv(RESULTS / "variants.csv", index=False)

    pd.set_option("display.width", 220)
    print(f"{len(df)} shocks with a driver and a Strategy A trade, {df.event_id.nunique()} events, "
          f"{df.driver.nunique()} distinct drivers")
    print(f"all: net {df.net_c.mean():+.2f}c (t {cluster_t(df.net_c.to_numpy(), df.event_id.to_numpy()):.2f}), "
          f"gross {df.gross_c.mean():+.2f}c, spread {df.spread_c.mean():.2f}c")
    print("\nprior_n quantiles:", df.prior_n.quantile([.1, .25, .5, .75, .9]).round(0).to_dict(),
          f"| capped: {int(df.capped.sum())}")
    print("top_share quantiles:", df.top_share.quantile([.25, .5, .75]).round(2).to_dict())
    print("\n" + res.round(2).to_string(index=False))


if __name__ == "__main__":
    {"trades": stage_trades, "history": stage_history, "run": stage_run}[sys.argv[1]]()
