"""Niche dataset, step 1: closed events under a Gamma tag -> universe + stratified sample of whole events.

    python scripts/fetch_niche_universe.py --name tweets --tag tweets-markets --events 80
Writes data/<name>/markets.parquet and data/<name>/sample_markets.csv.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fading.config import paths  # noqa: E402
from fading.niche import fetch_events_by_tag, flatten_events  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", required=True)
    ap.add_argument("--tag", required=True)
    ap.add_argument("--title-regex", default=None)
    ap.add_argument("--events", type=int, default=80, help="total events to sample (spread evenly over quarters)")
    ap.add_argument("--min-event-volume", type=float, default=30_000)
    ap.add_argument("--max-event-markets", type=int, default=40)
    ap.add_argument("--seed", type=int, default=5)
    args = ap.parse_args()

    p = paths(args.name)
    p["base"].mkdir(parents=True, exist_ok=True)
    uni = flatten_events(fetch_events_by_tag(args.tag), args.name, args.title_regex)
    uni.to_parquet(p["markets"], index=False)
    ev = uni.groupby("event_id").agg(vol=("event_volume", "first"), n=("condition_id", "size"),
                                     end=("end_date", "max"), title=("event_title", "first"))
    ev = ev[(ev.vol >= args.min_event_volume) & (ev.n <= args.max_event_markets) & ev.end.notna()]
    ev["q"] = ev["end"].dt.tz_localize(None).dt.to_period("Q")
    per_q = max(1, args.events // max(1, ev["q"].nunique()))
    chosen = ev.groupby("q", group_keys=False).apply(
        lambda g: g.sample(n=min(per_q, len(g)), random_state=args.seed)).index
    s = uni[uni["event_id"].isin(chosen)]
    s[["condition_id", "event_id", "event_title", "volume_usd", "end_date", "neg_risk", "question"]] \
        .to_csv(p["base"] / "sample_markets.csv", index=False)
    print(f"[{args.name}] universe: {uni.event_id.nunique()} events / {len(uni)} markets; eligible events: {len(ev)}")
    print(f"[{args.name}] sample: {len(chosen)} events / {len(s)} markets")
    print(ev.loc[chosen].groupby("q").size().to_dict())
    print(ev.loc[chosen].title.str.replace(r"\d", "#", regex=True).value_counts().head(8).to_string())


if __name__ == "__main__":
    main()
