"""Generic niche universes: closed events under a Gamma tag (e.g. tweets-markets, economy, ai, box-office)."""
from __future__ import annotations

import re

import pandas as pd

from .api import GAMMA, get_json
from .universe import _flatten


def fetch_events_by_tag(tag_slug: str, end_date_min: str = "2024-01-01", end_date_max: str = "2026-11-01",
                        max_pages: int = 500) -> list[dict]:
    events, cursor = [], None
    for _ in range(max_pages):
        params = dict(closed="true", limit=100, tag_slug=tag_slug, end_date_min=end_date_min, end_date_max=end_date_max)
        if cursor:
            params["after_cursor"] = cursor
        page = get_json(f"{GAMMA}/events/keyset", params)
        evs = page.get("events", [])
        events += evs
        cursor = page.get("next_cursor")
        if not evs or not cursor:
            break
    return events


def flatten_events(events: list[dict], category: str, title_regex: str | None = None) -> pd.DataFrame:
    rx = re.compile(title_regex, re.I) if title_regex else None
    mk = []
    for e in events:
        title = e.get("title") or ""
        if rx and not rx.search(title):
            continue
        ev_meta = {"id": e.get("id"), "slug": e.get("slug"), "title": title, "category": category}
        mk += [dict(m, events=[ev_meta]) for m in (e.get("markets") or [])]
    df = _flatten(mk)
    df["category_guess"] = category
    df["event_volume"] = df.groupby("event_id")["volume_usd"].transform("sum")
    keep = df["n_outcomes"].eq(2) & df["condition_id"].notna() & df["resolution_p0"].isin([0.0, 0.5, 1.0])
    return df[keep].drop_duplicates("condition_id").reset_index(drop=True)
