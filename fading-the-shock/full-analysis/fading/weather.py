"""Weather universe: closed daily temperature events ("Highest/Lowest temperature in <city> on <date>?").

Each event is a neg-risk set of ~11 temperature-bucket markets (exactly one resolves Yes),
which is what makes the cross-market Strategy E natural here.
"""
from __future__ import annotations

import re

import pandas as pd

from .api import GAMMA, get_json
from .universe import _flatten

TEMP_RX = re.compile(r"^(highest|lowest) temperature in (.+?) on (.+?)\?*$", re.I)


CITY_TZ = {
    "Amsterdam": "Europe/Amsterdam", "Ankara": "Europe/Istanbul", "Atlanta": "America/New_York",
    "Austin": "America/Chicago", "Beijing": "Asia/Shanghai", "Buenos Aires": "America/Argentina/Buenos_Aires",
    "Busan": "Asia/Seoul", "Cape Town": "Africa/Johannesburg", "Chengdu": "Asia/Shanghai",
    "Chicago": "America/Chicago", "Chongqing": "Asia/Shanghai", "DC": "America/New_York",
    "Dallas": "America/Chicago", "Denver": "America/Denver", "Dubai": "Asia/Dubai",
    "Guangzhou": "Asia/Shanghai", "Helsinki": "Europe/Helsinki", "Hong Kong": "Asia/Hong_Kong",
    "Houston": "America/Chicago", "Istanbul": "Europe/Istanbul", "Jakarta": "Asia/Jakarta",
    "Jeddah": "Asia/Riyadh", "Jinan": "Asia/Shanghai", "Karachi": "Asia/Karachi",
    "Kuala Lumpur": "Asia/Kuala_Lumpur", "Lagos": "Africa/Lagos", "London": "Europe/London",
    "Los Angeles": "America/Los_Angeles", "Lucknow": "Asia/Kolkata", "Madrid": "Europe/Madrid",
    "Manila": "Asia/Manila", "Mexico City": "America/Mexico_City", "Miami": "America/New_York",
    "Milan": "Europe/Rome", "Moscow": "Europe/Moscow", "Munich": "Europe/Berlin", "NYC": "America/New_York",
    "Panama City": "America/Panama", "Paris": "Europe/Paris", "Phoenix": "America/Phoenix",
    "Qingdao": "Asia/Shanghai", "San Francisco": "America/Los_Angeles", "Sao Paulo": "America/Sao_Paulo",
    "Seattle": "America/Los_Angeles", "Seoul": "Asia/Seoul", "Seoul (Incheon)": "Asia/Seoul",
    "Shanghai": "Asia/Shanghai", "Shenzhen": "Asia/Shanghai", "Singapore": "Asia/Singapore",
    "Taipei": "Asia/Taipei", "Tel Aviv": "Asia/Jerusalem", "Tokyo": "Asia/Tokyo", "Toronto": "America/Toronto",
    "Warsaw": "Europe/Warsaw", "Wellington": "Pacific/Auckland", "Wuhan": "Asia/Shanghai",
    "Zhengzhou": "Asia/Shanghai",
}


def _measure_date(date_txt: str, end_date: pd.Timestamp):
    """'August 29' + scheduled end -> date (year chosen closest to the end date)."""
    if not isinstance(date_txt, str) or pd.isna(end_date):
        return pd.NaT
    best = None
    for y in (end_date.year - 1, end_date.year, end_date.year + 1):
        d = pd.to_datetime(f"{date_txt} {y}", errors="coerce", format="mixed")
        if pd.notna(d) and (best is None or abs((d - end_date.tz_localize(None)).days)
                            < abs((best - end_date.tz_localize(None)).days)):
            best = d
    return best.date() if best is not None else pd.NaT


def shock_phase(t0: pd.Timestamp, tz: str, measure_date) -> str:
    """forecast = before the local measurement day; measurement_day = during it; after = awaiting resolution."""
    if not tz or pd.isna(measure_date):
        return "unknown"
    local = t0.tz_convert(tz).date()
    return "forecast" if local < measure_date else ("measurement_day" if local == measure_date else "after")


def fetch_weather_events(end_date_min: str = "2024-01-01", end_date_max: str = "2026-11-01",
                         verbose: bool = True) -> list[dict]:
    events, cursor = [], None
    while True:
        params = dict(closed="true", limit=100, tag_slug="weather",
                      end_date_min=end_date_min, end_date_max=end_date_max)
        if cursor:
            params["after_cursor"] = cursor
        page = get_json(f"{GAMMA}/events/keyset", params)
        evs = page.get("events", [])
        events += evs
        cursor = page.get("next_cursor")
        if verbose and len(events) % 2000 < 100:
            print(f"  fetched {len(events)} events", flush=True)
        if not evs or not cursor:
            break
    return events


def flatten_weather(events: list[dict]) -> pd.DataFrame:
    rows = []
    for e in events:
        title = e.get("title") or ""
        mt = TEMP_RX.match(title.strip())
        ev_meta = {"id": e.get("id"), "slug": e.get("slug"), "title": title, "category": "weather"}
        for m in e.get("markets") or []:
            m = dict(m, events=[ev_meta])
            parsed = (mt.group(1).lower(), mt.group(2), mt.group(3)) if mt else (None, None, None)
            rows.append((m, *parsed))
    df = _flatten([r[0] for r in rows])
    df["temp_kind"] = [r[1] for r in rows]           # highest / lowest / None (other weather)
    df["city"] = [r[2] for r in rows]
    df["date_txt"] = [r[3] for r in rows]
    df["category_guess"] = "weather"
    df["event_volume"] = df.groupby("event_id")["volume_usd"].transform("sum")
    return df


def temperature_universe(df: pd.DataFrame) -> pd.DataFrame:
    """Daily temperature bucket markets with a resolved outcome, a known city time zone and measurement date."""
    t = df[df["temp_kind"].notna() & df["n_outcomes"].eq(2) & df["condition_id"].notna()
           & df["resolution_p0"].isin([0.0, 0.5, 1.0])].copy()
    t["tz"] = t["city"].map(CITY_TZ)
    ev_dates = t.drop_duplicates("event_id").set_index("event_id")
    md = {eid: _measure_date(r.date_txt, r.end_date) for eid, r in ev_dates.iterrows()}
    t["measure_date"] = t["event_id"].map(md)
    return t[t["tz"].notna() & t["measure_date"].notna()].drop_duplicates("condition_id").reset_index(drop=True)
