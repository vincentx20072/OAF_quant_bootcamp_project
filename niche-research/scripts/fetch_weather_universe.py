"""Weather dataset, step 1: list closed daily-temperature events and draw a sample of whole events.

    python scripts/fetch_weather_universe.py --per-quarter 13 --min-event-volume 50000
Writes data/weather/markets.parquet (full temperature universe) and data/weather/sample_markets.csv.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd  # noqa: E402

from fading.config import paths  # noqa: E402
from fading.weather import TEMP_RX, fetch_weather_events, flatten_weather, temperature_universe  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--per-quarter", type=int, default=13, help="events sampled per calendar quarter")
    ap.add_argument("--min-event-volume", type=float, default=50_000)
    ap.add_argument("--seed", type=int, default=3)
    ap.add_argument("--refetch", action="store_true")
    args = ap.parse_args()

    p = paths("weather")
    p["base"].mkdir(parents=True, exist_ok=True)
    raw_file = p["base"] / "markets_all.parquet"
    if raw_file.exists() and not args.refetch:
        df = pd.read_parquet(raw_file)
    else:
        df = flatten_weather(fetch_weather_events())
        df.to_parquet(raw_file, index=False)
    if "date_txt" not in df:
        df["date_txt"] = [m.group(3) if (m := TEMP_RX.match(str(t).strip())) else None for t in df["event_title"]]

    uni = temperature_universe(df)
    uni.to_parquet(p["markets"], index=False)
    ev = uni.groupby("event_id").agg(vol=("event_volume", "first"), end=("end_date", "max"))
    ev = ev[ev.vol >= args.min_event_volume]
    ev["q"] = ev["end"].dt.tz_localize(None).dt.to_period("Q")
    chosen = (ev.groupby("q", group_keys=False)
                .apply(lambda g: g.sample(n=min(args.per_quarter, len(g)), random_state=args.seed))).index
    s = uni[uni["event_id"].isin(chosen)]
    s[["condition_id", "event_id", "city", "temp_kind", "measure_date", "volume_usd", "end_date", "question"]] \
        .to_csv(p["base"] / "sample_markets.csv", index=False)
    print(f"temperature universe: {uni.event_id.nunique()} events / {len(uni)} markets")
    print(f"sample: {len(chosen)} events / {len(s)} markets (event volume >= ${args.min_event_volume:,.0f})")
    print(s.drop_duplicates("event_id").groupby(s.end_date.dt.tz_localize(None).dt.to_period("Q")).size().to_string())


if __name__ == "__main__":
    main()
