"""Build the market universe from the Gamma API (resolved binary markets)."""
from __future__ import annotations

import json
import re

import numpy as np
import pandas as pd

from .config import UniverseConfig
from .api import GAMMA, get_json


def _parse_list(s):
    try:
        return json.loads(s) if isinstance(s, str) else (s or [])
    except json.JSONDecodeError:
        return []


def fetch_markets(cfg: UniverseConfig, verbose: bool = True) -> pd.DataFrame:
    """Page through /markets/keyset for closed markets matching the volume / end-date filters."""
    rows, cursor = [], None
    while True:
        params = dict(closed="true", limit=100, volume_num_min=cfg.volume_min,
                      end_date_min=cfg.end_date_min, end_date_max=cfg.end_date_max)
        if cursor:
            params["after_cursor"] = cursor
        page = get_json(f"{GAMMA}/markets/keyset", params)
        ms = page.get("markets", [])
        rows += ms
        cursor = page.get("next_cursor")
        if verbose and len(rows) % 1000 < 100:
            print(f"  fetched {len(rows)} markets")
        if not ms or not cursor:
            break
    return _flatten(rows)


def _flatten(raw: list[dict]) -> pd.DataFrame:
    out = []
    for m in raw:
        outcomes = _parse_list(m.get("outcomes"))
        prices = [float(x) for x in _parse_list(m.get("outcomePrices")) or []]
        tokens = _parse_list(m.get("clobTokenIds"))
        ev = (m.get("events") or [{}])[0]
        out.append(dict(
            market_id=str(m.get("id")),
            condition_id=m.get("conditionId"),
            question=m.get("question"),
            slug=m.get("slug"),
            event_id=str(ev.get("id")) if ev.get("id") is not None else None,
            event_slug=ev.get("slug"),
            event_title=ev.get("title"),
            category=m.get("category") or ev.get("category"),
            neg_risk=bool(m.get("negRisk")),
            outcome0=outcomes[0] if len(outcomes) > 0 else None,
            outcome1=outcomes[1] if len(outcomes) > 1 else None,
            n_outcomes=len(outcomes),
            token0=tokens[0] if len(tokens) > 0 else None,
            token1=tokens[1] if len(tokens) > 1 else None,
            # Final price of outcome 0 (1 = outcome 0 won, 0 = lost, 0.5 = 50/50 resolution)
            resolution_p0=prices[0] if prices else np.nan,
            uma_status=m.get("umaResolutionStatus"),
            start_date=m.get("startDate"),
            end_date=m.get("endDate"),           # scheduled end (known ex ante)
            closed_time=m.get("closedTime"),     # when trading actually stopped (ex post)
            volume_usd=m.get("volumeNum"),
            fees_enabled=m.get("feesEnabled"),
            taker_base_fee=m.get("takerBaseFee"),
            tick_size=m.get("orderPriceMinTickSize"),
        ))
    df = pd.DataFrame(out)
    for c in ("start_date", "end_date", "closed_time"):
        df[c] = pd.to_datetime(df[c], utc=True, errors="coerce", format="mixed")
    return df


_SPORTS = re.compile(
    r"\b(nba|nfl|mlb|nhl|epl|ucl|uefa|laliga|la-liga|serie-a|bundesliga|ligue|atp|wta|ufc|cs2|lol|dota|valorant|"
    r"ncaa|cbb|cfb|mls|fifa|world-cup|f1|golf|pga|tennis|boxing|ipl|cricket)\b|\bvs\.?\b|-vs-|spread|o/u|"
    r"exact score|win on \d{4}-\d{2}-\d{2}")
_CRYPTO = re.compile(r"bitcoin|\bbtc\b|ethereum|\beth\b|solana|\bxrp\b|crypto|\bdoge|memecoin|token|fdv|airdrop")
_POLITICS = re.compile(r"elect|president|senate|governor|mayor|primary|nominee|vote|parliament|prime minister|"
                       r"trump|biden|harris|congress|cabinet|confirmed as|impeach|ceasefire|nuclear deal|war\b")
_MACRO = re.compile(r"\bfed\b|interest rate|\bcpi\b|inflation|\bgdp\b|unemployment|recession|tariff|s&p|nasdaq|"
                    r"stock|earnings|ipo\b")


def guess_category(question: str, slug: str = "", event_slug: str = "") -> str:
    """Rough keyword bucket, only for stratifying / reporting. Gamma's own category field is mostly empty."""
    s = f"{question or ''} {slug or ''} {event_slug or ''}".lower()
    for name, rx in (("sports", _SPORTS), ("crypto", _CRYPTO), ("politics", _POLITICS), ("macro", _MACRO)):
        if rx.search(s):
            return name
    return "other"


def filter_universe(df: pd.DataFrame, cfg: UniverseConfig) -> pd.DataFrame:
    keep = df["n_outcomes"].eq(2) & df["condition_id"].notna()
    keep &= df["resolution_p0"].isin([0.0, 0.5, 1.0])
    life = (df["end_date"] - df["start_date"]).dt.total_seconds() / 86400
    keep &= life.ge(cfg.min_life_days) | life.isna()
    slug = df["slug"].fillna("")
    for s in cfg.exclude_slug_substrings:
        keep &= ~slug.str.contains(s, regex=False)
    out = df[keep].drop_duplicates("condition_id").reset_index(drop=True)
    out["category_guess"] = [guess_category(q, s, e) for q, s, e in
                             zip(out["question"], out["slug"], out["event_slug"])]
    return out
