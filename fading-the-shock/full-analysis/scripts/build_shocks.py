"""Step 3 (Stage 1): trades -> minute bars -> shocks + bar windows around each shock.

Processes one *event* at a time so each shock can record what its sibling markets
did (Strategy E). Writes data/shocks.parquet and data/windows/<conditionId>.parquet.

    python scripts/build_shocks.py --sample-file data/sample_markets.csv
"""
import argparse
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd  # noqa: E402

from fading.bars import make_bars  # noqa: E402
from fading.config import make_config, paths  # noqa: E402
from fading.shocks import detect_shocks  # noqa: E402
from fading.siblings import PriceSeries, add_sibling_columns  # noqa: E402
from fading.trades import load_trades, trades_path  # noqa: E402
from fading.weather import shock_phase  # noqa: E402


def _minute(ts):
    return None if pd.isna(ts) else int(ts.timestamp() // 60)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", default="broad")
    ap.add_argument("--sample-file", default=None, help="restrict to condition_ids in this CSV")
    args = ap.parse_args()

    cfg = make_config(args.dataset)
    P = paths(args.dataset)
    SHOCKS_FILE, WINDOWS = P["shocks"], P["windows"]
    uni = pd.read_parquet(P["markets"])
    uni["event_end"] = uni.groupby("event_id")["end_date"].transform("max").fillna(uni["end_date"])
    if args.sample_file:
        uni = uni[uni["condition_id"].isin(pd.read_csv(args.sample_file)["condition_id"])]
    have = uni[[trades_path(c).exists() for c in uni["condition_id"]]]
    print(f"{len(have)} markets with trades in {have['event_id'].nunique()} events")
    if WINDOWS.exists():
        shutil.rmtree(WINDOWS)                     # windows must match the current shock set
    WINDOWS.mkdir(parents=True)

    all_shocks, stats, t_start, done = [], [], time.time(), 0
    for ev_id, ev in have.groupby("event_id", sort=False):
        # pass 1: bars + shocks per market, keep compact price series for sibling lookups
        per_market, prices = {}, {}
        for m in ev.to_dict("records"):
            cid = m["condition_id"]
            tr = load_trades(cid)
            if len(tr) < 50:
                stats.append({"condition_id": cid, "n_trades": len(tr), "n_shocks": 0, "category": m["category_guess"]})
                continue
            bars = make_bars(tr, end_minute=_minute(m["closed_time"]), ex=cfg.execution)
            prices[cid] = PriceSeries(bars)
            shocks, win = detect_shocks(bars, dict(m, end_minute=_minute(m["end_date"])), cfg.shock)
            for s in shocks:
                s["neg_risk"] = bool(m["neg_risk"])
                if m.get("tz"):                       # weather: forecast phase vs measurement day
                    s["phase"] = shock_phase(s["t0"], m["tz"], m["measure_date"])
                    s["city"] = m["city"]
            per_market[cid] = (shocks, win)
            stats.append({"condition_id": cid, "n_trades": len(tr), "n_shocks": len(shocks),
                          "minutes": len(bars), "category": m["category_guess"]})
        # pass 2: sibling columns
        for cid, (shocks, win) in per_market.items():
            if not shocks:
                continue
            sibs = {k: v for k, v in prices.items() if k != cid}
            win = add_sibling_columns(shocks, win, sibs)
            win.to_parquet(WINDOWS / f"{cid}.parquet", index=False)
            all_shocks += shocks
        done += len(ev)
        if done % 100 < len(ev):
            print(f"  {done}/{len(have)} markets, {len(all_shocks)} shocks, {time.time() - t_start:.0f}s", flush=True)

    sh = pd.DataFrame(all_shocks)
    sh.to_parquet(SHOCKS_FILE, index=False)
    st = pd.DataFrame(stats)
    st.to_csv(SHOCKS_FILE.with_name("shock_build_stats.csv"), index=False)
    print(f"\n{len(sh)} shocks from {(st.n_shocks > 0).sum()}/{len(st)} markets -> {SHOCKS_FILE}")
    if len(sh):
        grp = "phase" if "phase" in sh else "category"
        print(sh.groupby(grp).agg(shocks=("shock_id", "size"), markets=("condition_id", "nunique"),
                                         med_mag=("magnitude", "median"), med_usd=("shock_usd", "median"),
                                         with_sib=("n_sib", lambda x: (x > 0).mean())).round(3).to_string())


if __name__ == "__main__":
    main()
