"""Step 1: list resolved binary markets from Gamma and save data/markets.parquet.

    python scripts/fetch_universe.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fading.config import DATA, MARKETS_FILE, UniverseConfig  # noqa: E402
from fading.universe import fetch_markets, filter_universe  # noqa: E402


def main():
    cfg = UniverseConfig()
    print(f"Fetching closed markets: volume >= {cfg.volume_min:,.0f}, end {cfg.end_date_min}..{cfg.end_date_max}")
    raw = fetch_markets(cfg)
    DATA.mkdir(parents=True, exist_ok=True)
    raw.to_parquet(DATA / "markets_raw.parquet", index=False)
    uni = filter_universe(raw, cfg)
    uni.to_parquet(MARKETS_FILE, index=False)
    print(f"raw: {len(raw)} markets -> universe: {len(uni)} markets  ({MARKETS_FILE})")
    print(uni.groupby(uni["end_date"].dt.to_period("Q")).size().to_string())


if __name__ == "__main__":
    main()
