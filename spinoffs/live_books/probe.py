"""Probe the live endpoints this spinoff relies on; writes cache/probe.json.

    python spinoffs/live_books/probe.py
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "full-analysis"))

import requests  # noqa: E402

from fading.api import CLOB, DATA_API, GAMMA, get_json  # noqa: E402
from fading.universe import _flatten, guess_category  # noqa: E402

out: dict = {}
# 1. Open markets over the volume filter: does /markets/keyset accept closed=false + volume_num_min?
rows, cursor, pages = [], None, 0
while True:
    params = dict(closed="false", limit=100, volume_num_min=250_000)
    if cursor:
        params["after_cursor"] = cursor
    page = get_json(f"{GAMMA}/markets/keyset", params)
    ms = page.get("markets", [])
    rows += ms
    pages += 1
    cursor = page.get("next_cursor")
    if not ms or not cursor or pages > 200:
        break
out["open_markets_vol250k"] = len(rows)
out["market_fields"] = sorted(rows[0]) if rows else []
df = _flatten(rows)
df["category_guess"] = [guess_category(q, s, e) for q, s, e in zip(df["question"], df["slug"], df["event_slug"])]
out["by_category"] = df["category_guess"].value_counts().to_dict()
out["accepting_orders_field"] = {k: rows[0].get(k) for k in ("active", "closed", "acceptingOrders", "enableOrderBook",
                                                              "feesEnabled", "feeSchedule", "feeType", "takerBaseFee")}
pol = df[df.category_guess == "politics"]
out["politics_markets"] = len(pol)
out["politics_events"] = int(pol["event_id"].nunique())
fee = [{k: m.get(k) for k in ("feesEnabled", "feeSchedule", "feeType", "takerBaseFee")} for m in rows
       if m.get("conditionId") in set(pol["condition_id"])][:5]
out["politics_fee_examples"] = fee

# 2. /books: fields, whether last_trade_price exists, how many levels, time for one batch
toks = pol["token0"].dropna().tolist()[:500]
t = time.time()
r = requests.post(f"{CLOB}/books", json=[{"token_id": x} for x in toks], timeout=60)
out["books_status"] = r.status_code
books = r.json()
out["books_seconds_500"] = round(time.time() - t, 2)
out["books_returned"] = len(books)
out["book_fields"] = sorted(books[0]) if books else []
out["book_example_top"] = {k: v for k, v in books[0].items() if k not in ("bids", "asks")} if books else {}
out["levels_median"] = sorted(len(b.get("bids") or []) + len(b.get("asks") or []) for b in books)[len(books) // 2]

# 3. Data API trades: newest-first page of one live politics leg, and lag of the newest trade
cid = pol.sort_values("volume_usd", ascending=False)["condition_id"].iloc[0]
tr = get_json(f"{DATA_API}/trades", {"condition": cid, "limit": 1000})
data = tr.get("data") or []
out["trades_page_rows"] = len(data)
out["trades_fields"] = sorted(data[0]) if data else []
if data:
    out["newest_trade_age_s"] = int(time.time() - max(int(d["timestamp"]) for d in data))
    out["page_span_hours"] = round((max(int(d["timestamp"]) for d in data) - min(int(d["timestamp"]) for d in data)) / 3600, 1)
out["trades_pagination"] = tr.get("pagination")

(HERE / "cache").mkdir(exist_ok=True)
(HERE / "cache" / "probe.json").write_text(json.dumps(out, indent=1, default=str))
print(json.dumps(out, indent=1, default=str))
