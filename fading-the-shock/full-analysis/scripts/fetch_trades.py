"""Step 2: download trades for markets in a dataset's markets.parquet (cached, resumable).

    python scripts/fetch_trades.py --ids-file data/sample_markets.csv
    python scripts/fetch_trades.py --dataset weather --ids-file data/weather/sample_markets.csv
    python scripts/fetch_trades.py --per-category 30 --max-volume 1e7   # stratified pilot

Stops before data/ grows past MAX_DATA_GB (config.py).
"""
import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd  # noqa: E402

from fading.config import DATA, MAX_DATA_GB, FetchConfig, paths  # noqa: E402
from fading.trades import download_market  # noqa: E402


def dir_gb(path: Path) -> float:
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file()) / 1e9


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", default="broad")
    ap.add_argument("--sample", type=int, default=None)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--max-volume", type=float, default=None)
    ap.add_argument("--per-category", type=int, default=None,
                    help="stratified sample: N markets from each category_guess bucket")
    ap.add_argument("--ids-file", default=None, help="CSV with a condition_id column (e.g. data/sample_markets.csv)")
    args = ap.parse_args()

    p = paths(args.dataset)
    uni = pd.read_parquet(p["markets"])
    if args.ids_file:
        uni = uni[uni["condition_id"].isin(pd.read_csv(args.ids_file)["condition_id"])]
    if args.max_volume:
        uni = uni[uni["volume_usd"] <= args.max_volume]
    if args.per_category:
        uni = (uni.groupby("category_guess", group_keys=False)
                  .apply(lambda g: g.sample(n=min(args.per_category, len(g)), random_state=args.seed)))
    elif args.sample:
        uni = uni.sample(n=min(args.sample, len(uni)), random_state=args.seed)
    cfg = FetchConfig()
    log, t0 = [], time.time()
    for i, cid in enumerate(uni["condition_id"], 1):
        if i % 50 == 0 and dir_gb(DATA) > MAX_DATA_GB:
            print(f"STOP: data/ exceeds {MAX_DATA_GB} GB")
            break
        try:
            res = download_market(cid, cfg)
        except Exception as e:  # keep going; failures are logged and can be retried
            res = {"condition_id": cid, "status": f"error: {e}"[:300]}
        log.append(res)
        if res["status"] != "cached":
            print(f"[{i}/{len(uni)}] {cid[:12]} {res.get('status')} n={res.get('n_trades')} "
                  f"trunc={res.get('truncated')} elapsed={time.time() - t0:.0f}s", flush=True)
    pd.DataFrame(log).to_csv(p["base"] / "fetch_log.csv", index=False)


if __name__ == "__main__":
    main()
