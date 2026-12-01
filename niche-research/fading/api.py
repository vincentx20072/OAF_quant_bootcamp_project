"""Small HTTP helper with retry on 429 / 5xx. Polymarket public APIs need no key."""
from __future__ import annotations

import time

import requests

GAMMA = "https://gamma-api.polymarket.com"
DATA_API = "https://data-api.polymarket.com/v2"
CLOB = "https://clob.polymarket.com"

_session = requests.Session()
_session.headers.update({"User-Agent": "research-backtest/0.1"})


def get_json(url: str, params: dict | None = None, retries: int = 8, timeout: float = 60.0):
    delay = 1.0
    for attempt in range(retries):
        try:
            r = _session.get(url, params=params, timeout=timeout)
        except requests.RequestException:
            time.sleep(delay)
            delay = min(delay * 2, 60)
            continue
        if r.status_code == 200:
            return r.json()
        if r.status_code == 429 or r.status_code >= 500:
            wait = float(r.headers.get("Retry-After", delay))
            time.sleep(wait)
            delay = min(delay * 2, 60)
            continue
        raise RuntimeError(f"GET {url} {params} -> {r.status_code}: {r.text[:300]}")
    raise RuntimeError(f"GET {url} {params} failed after {retries} retries")
