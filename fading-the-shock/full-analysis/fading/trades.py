"""Download and normalise trade-level data from the Data API v2 /trades feed.

Every fill is served once, on its *taker* side (taker_only=true), so each row
tells us who was the aggressor. We map every trade into outcome-0 ("Yes")
probability space:

    trade on outcome 0 at price q:  p = q,     direction = +1 if taker BUY else -1
    trade on outcome 1 at price q:  p = 1 - q, direction = -1 if taker BUY else +1

direction = +1 means the taker pushed the Yes probability up (lifted the Yes ask).
"""
from __future__ import annotations

import time
from pathlib import Path

import numpy as np
import pandas as pd

from .config import RAW_TRADES, FetchConfig
from .api import DATA_API, get_json


def trades_path(condition_id: str) -> Path:
    return RAW_TRADES / f"{condition_id}.parquet"


def fetch_trades_raw(condition_id: str, cfg: FetchConfig) -> tuple[pd.DataFrame, bool]:
    """Return (raw trades oldest-first, truncated_flag)."""
    rows, cursor, pages = [], None, 0
    while True:
        params = {"condition": condition_id}
        if cursor:
            params["cursor"] = cursor
        else:
            params["limit"] = cfg.page_limit
        page = get_json(f"{DATA_API}/trades", params)
        rows.extend(page.get("data") or [])
        pages += 1
        cursor = (page.get("pagination") or {}).get("next_cursor")
        if not cursor:
            break
        if pages >= cfg.max_pages:
            break
        if cfg.sleep_s:
            time.sleep(cfg.sleep_s)
    truncated = cursor is not None
    if not rows:
        return pd.DataFrame(), truncated
    df = pd.DataFrame(rows)[["timestamp", "side", "outcome_index", "price", "size", "token_id", "transaction_hash"]]
    # API serves newest-first; reverse so same-second trades keep their sequence order.
    df = df.iloc[::-1].reset_index(drop=True)
    df = df.sort_values("timestamp", kind="stable").reset_index(drop=True)
    return df, truncated


def normalise(raw: pd.DataFrame) -> pd.DataFrame:
    """Raw API rows -> ts, p (outcome-0 prob), dir (+1/-1), shares, usd."""
    if raw.empty:
        return pd.DataFrame(columns=["ts", "p", "dir", "shares", "usd"])
    raw = raw[raw["outcome_index"].isin([0, 1])]
    is0 = raw["outcome_index"].to_numpy() == 0
    buy = raw["side"].to_numpy() == "BUY"
    q = raw["price"].to_numpy(dtype=float)
    size = raw["size"].to_numpy(dtype=float)
    return pd.DataFrame({
        "ts": raw["timestamp"].to_numpy(dtype=np.int64),
        "p": np.where(is0, q, 1.0 - q),
        "dir": np.where(is0 == buy, 1, -1).astype(np.int8),
        "shares": size,
        "usd": size * q,              # cash that actually changed hands
    })


def download_market(condition_id: str, cfg: FetchConfig, overwrite: bool = False) -> dict:
    path = trades_path(condition_id)
    if path.exists() and not overwrite:
        return {"condition_id": condition_id, "status": "cached"}
    raw, truncated = fetch_trades_raw(condition_id, cfg)
    tr = normalise(raw)
    path.parent.mkdir(parents=True, exist_ok=True)
    tr.to_parquet(path, index=False)
    return {"condition_id": condition_id, "status": "ok", "n_trades": len(tr), "truncated": truncated}


def load_trades(condition_id: str) -> pd.DataFrame:
    return pd.read_parquet(trades_path(condition_id))
