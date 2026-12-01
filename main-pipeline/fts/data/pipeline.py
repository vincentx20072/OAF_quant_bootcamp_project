"""P1 — Data. Owner: P1. Pulls Polymarket data and publishes releases to data/real/<release>/.

Done = tests/acceptance/test_p1_data.py passes, then release v1 is published with every
table passing fts.schemas.validate, and config.yaml gets data.source: real (gate G1).
Evidence for every endpoint and field used here is in main-pipeline/fts/data/PROBE_FINDINGS.md.

Command line (run from the repo folder):
    python -m fts.data.pipeline probe                 # D1: re-check the API facts
    python -m fts.data.pipeline record-books          # D2: live book recorder (runs until stopped)
    python -m fts.data.pipeline sample --events 2     # 2-event real sample -> release "sample"
"""
from __future__ import annotations

import argparse
import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd
import requests

from .. import io
from ..schemas import SCHEMAS, validate

GAMMA = "https://gamma-api.polymarket.com"
DATA_API = "https://data-api.polymarket.com/v2"
CLOB = "https://clob.polymarket.com"

_session = requests.Session()
_session.headers.update({"User-Agent": "research-backtest/0.1"})


# ----------------------------------------------------------------------------- helpers

def _request(method: str, url: str, cfg: dict, retries: int = 8, **kw):
    """GET/POST with back-off on 429, 5xx and network errors. Polymarket's public APIs need no key."""
    delay = 1.0
    for _ in range(retries):
        try:
            r = _session.request(method, url, timeout=60, **kw)
        except requests.RequestException:
            time.sleep(delay)
            delay = min(2 * delay, 60.0)
            continue
        if r.status_code == 200:
            if cfg["data"]["sleep_s"]:
                time.sleep(cfg["data"]["sleep_s"])
            return r.json()
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(float(r.headers.get("Retry-After", delay)))
            delay = min(2 * delay, 60.0)
            continue
        raise RuntimeError(f"{method} {url} -> {r.status_code}: {r.text[:300]}")
    raise RuntimeError(f"{method} {url} failed after {retries} tries")


def _ts(value) -> pd.Timestamp:
    """Any Gamma/CLOB time (ISO string, '2024-11-06 15:17:41+00', epoch s) -> tz-naive UTC."""
    if value is None or (isinstance(value, float) and np.isnan(value)):
        return pd.NaT
    t = pd.Timestamp(value, unit="s") if isinstance(value, (int, float, np.integer)) else pd.Timestamp(value)
    return t.tz_convert("UTC").tz_localize(None) if t.tzinfo else t


def _raw_dir(cfg: dict, *parts: str) -> Path:
    p = io.ROOT / cfg["data"]["raw_dir"].strip("/")
    p = p.joinpath(*parts)
    p.mkdir(parents=True, exist_ok=True)
    return p


def _yes_price(df: pd.DataFrame) -> pd.Series:
    """A NO token traded at q is a YES-equivalent price of 1 - q."""
    return pd.Series(np.where(df["outcome"].to_numpy() == "YES", df["price"], 1.0 - df["price"]), index=df.index)


# ----------------------------------------------------------------------------- D1 probe

def _ascending(levels: list[dict]) -> bool:
    px = [float(x["price"]) for x in levels]
    return px == sorted(px)


def probe_apis(cfg: dict | None = None) -> dict:
    """D1. Re-run the API checks behind PROBE_FINDINGS.md and save them to <raw_dir>/probe.json."""
    cfg = cfg or io.load_config()
    out: dict = {"run_at_utc": pd.Timestamp.now("UTC").isoformat()}
    page = _request("GET", f"{GAMMA}/events/keyset", cfg,
                    params={"limit": 100, "closed": "true", "tag_slug": "politics"})
    evs = page["events"]
    nr = [e for e in evs if e.get("negRisk") and len(e.get("markets") or []) >= cfg["universe"]["min_legs"]]
    out["gamma_events_keyset"] = {"events": len(evs), "neg_risk_3plus_legs": len(nr),
                                  "share_with_negRisk_field": float(np.mean(["negRisk" in e for e in evs])) if evs else None}
    ignored = _request("GET", f"{GAMMA}/events/keyset", cfg, params={"limit": 50, "closed": "true", "neg_risk": "true"})
    out["gamma_neg_risk_param_is_a_filter"] = all(e.get("negRisk") for e in ignored["events"])
    e = max(nr, key=lambda e: float(e.get("volume") or 0))
    m = max(e["markets"], key=lambda m: float(m.get("volumeNum") or 0))
    yes = json.loads(m["clobTokenIds"])[0]
    out["probe_leg"] = {"event": e["title"], "leg": m.get("groupItemTitle"), "condition_id": m["conditionId"]}
    out["market_fee_fields"] = {k: m.get(k) for k in ("feesEnabled", "takerBaseFee", "feeType", "feeSchedule")}

    start = int(_ts(m.get("createdAt")).timestamp()) if m.get("createdAt") else int(time.time()) - 86400
    h1 = _request("GET", f"{CLOB}/prices-history", cfg, params={"market": yes, "startTs": start, "endTs": start + 86400,
                                                                "fidelity": cfg["data"]["history_fidelity_min"]})
    gaps = np.diff([p["t"] for p in h1.get("history", [])])
    out["clob_prices_history_1day"] = {"points": len(h1.get("history", [])),
                                       "median_gap_s": float(np.median(gaps)) if len(gaps) else None}
    try:
        _request("GET", f"{CLOB}/prices-history", cfg, retries=1,
                 params={"market": yes, "startTs": start, "endTs": start + 30 * 86400, "fidelity": 1})
        out["clob_prices_history_30day_range"] = "accepted"
    except RuntimeError as err:
        out["clob_prices_history_30day_range"] = str(err)[-120:]

    tr = _request("GET", f"{DATA_API}/trades", cfg, params={"condition": m["conditionId"], "limit": 1})
    out["data_api_trade_fields"] = sorted(tr["data"][0]) if tr.get("data") else []

    live = _request("GET", f"{GAMMA}/events/keyset", cfg, params={"limit": 20, "closed": "false", "tag_slug": "politics"})
    live_tokens = [json.loads(m["clobTokenIds"])[0] for e in live["events"] for m in e.get("markets") or []
                   if m.get("clobTokenIds") and not m.get("closed")][:5]
    book = _request("POST", f"{CLOB}/books", cfg, json=[{"token_id": t} for t in live_tokens])
    out["clob_books_live"] = {"asked": len(live_tokens), "returned": len(book),
                              "fields": sorted(book[0]) if book else [],
                              "bids_sorted_ascending": bool(book) and _ascending(book[0].get("bids") or []),
                              "asks_sorted_descending": bool(book) and _ascending((book[0].get("asks") or [])[::-1])}
    path = _raw_dir(cfg) / "probe.json"
    path.write_text(json.dumps(out, indent=1, default=str))
    return out


# ----------------------------------------------------------------------------- D4 events

def _category(e: dict, cfg: dict) -> str:
    labels = {(t.get("label") or "").lower() for t in e.get("tags") or []}
    for tag in cfg["data"]["category_tags"]:
        if tag.lower() in labels:
            return tag.lower()
    return (e.get("category") or "other").lower()


def _flatten_event(e: dict, cfg: dict) -> list[dict]:
    rows = []
    cat = _category(e, cfg)
    for m in e.get("markets") or []:
        if not m.get("clobTokenIds") or not m.get("conditionId"):
            continue
        toks, outs = json.loads(m["clobTokenIds"]), json.loads(m.get("outcomes") or "[]")
        if len(toks) != 2 or [o.lower() for o in outs] != ["yes", "no"]:
            continue
        sched = m.get("feeSchedule") or {}
        prices = json.loads(m.get("outcomePrices") or "[]")
        rows.append(dict(
            event_id=str(e["id"]), leg_id=m["conditionId"],
            leg_name=m.get("groupItemTitle") or m.get("question") or "",
            neg_risk=bool(m.get("negRisk", e.get("negRisk"))), category=cat,
            end_time=_ts(m.get("closedTime")) if m.get("closedTime") else _ts(m.get("endDate") or e.get("endDate")),
            # extra columns (allowed by the contract): what later steps need
            scheduled_end=_ts(m.get("endDate") or e.get("endDate")), created_at=_ts(m.get("createdAt")),
            market_id=str(m["id"]), yes_token=toks[0], no_token=toks[1],
            event_title=e.get("title") or "", event_slug=e.get("slug") or "",
            neg_risk_other=bool(m.get("negRiskOther")), closed=bool(m.get("closed")),
            resolution_yes=float(prices[0]) if m.get("closed") and prices else np.nan,
            volume_usd=float(m.get("volumeNum") or m.get("volume") or 0.0),
            fee_type=m.get("feeType") or "", fees_enabled=bool(m.get("feesEnabled")),
            fee_rate=float(sched.get("rate") or 0.0) if m.get("feesEnabled") else 0.0,
        ))
    return rows


def pull_events(cfg: dict | None = None, closed: bool = True, tag_slug: str | None = None,
                max_events: int | None = None) -> pd.DataFrame:
    """D4. One row per leg of every neg_risk event with >= universe.min_legs legs and
    event volume >= universe.min_volume_usd. Closed events are limited to scheduled ends in
    [data.end_date_min, data.end_date_max]. Gamma ignores a neg_risk query parameter, so the
    flag is filtered here. Extra columns carry tokens, fees and resolution for later steps."""
    cfg = cfg or io.load_config()
    d, u = cfg["data"], cfg["universe"]
    params = {"limit": d["events_page_limit"], "closed": str(closed).lower()}
    if closed:
        params |= {"end_date_min": d["end_date_min"], "end_date_max": d["end_date_max"]}
    if tag_slug:
        params["tag_slug"] = tag_slug
    rows, kept, cursor = [], 0, None
    while True:
        page = _request("GET", f"{GAMMA}/events/keyset", cfg, params=params | ({"after_cursor": cursor} if cursor else {}))
        for e in page.get("events") or []:
            if not e.get("negRisk") or float(e.get("volume") or 0) < u["min_volume_usd"]:
                continue
            legs = _flatten_event(e, cfg)
            if len(legs) >= u["min_legs"]:
                rows += legs
                kept += 1
        cursor = page.get("next_cursor")
        if not cursor or not page.get("events") or (max_events and kept >= max_events):
            break
    ev = pd.DataFrame(rows)
    if max_events and len(ev):
        ev = ev[ev["event_id"].isin(ev["event_id"].drop_duplicates().head(max_events))]
    return validate(ev.reset_index(drop=True), "events")


# ----------------------------------------------------------------------------- D5 trades

def _empty_trades() -> pd.DataFrame:
    return pd.DataFrame({c: pd.Series(dtype=t) for c, t in
                         dict(leg_id=object, ts="datetime64[ns]", outcome=object, side=object, price=float,
                              size=float, wallet=object, tx_hash=object, block="Int64").items()})


def _pull_leg_trades(leg_id: str, cfg: dict, overwrite: bool = False) -> pd.DataFrame:
    path = _raw_dir(cfg, "trades") / f"{leg_id}.parquet"
    if path.exists() and not overwrite:
        return pd.read_parquet(path)
    d = cfg["data"]
    rows, cursor = [], None
    for _ in range(d["max_trade_pages"]):
        params = {"condition": leg_id, "cursor": cursor} if cursor else {"condition": leg_id, "limit": d["trades_page_limit"]}
        page = _request("GET", f"{DATA_API}/trades", cfg, params=params)
        rows += page.get("data") or []
        cursor = (page.get("pagination") or {}).get("next_cursor")
        if not cursor:
            break
    raw = pd.DataFrame(rows)
    if raw.empty:
        out = _empty_trades()
    else:
        raw = raw[raw["outcome_index"].isin([0, 1])].iloc[::-1]          # API is newest-first
        out = pd.DataFrame(dict(
            leg_id=leg_id, ts=pd.to_datetime(raw["timestamp"].astype("int64"), unit="s"),
            outcome=np.where(raw["outcome_index"] == 0, "YES", "NO"), side=raw["side"].astype(str),
            price=raw["price"].astype(float), size=raw["size"].astype(float),
            wallet=raw["proxy_wallet"].astype(str), tx_hash=raw["transaction_hash"].astype(str),
            block=pd.array([pd.NA] * len(raw), dtype="Int64"),   # not served by the Data API: see PROBE_FINDINGS
        )).sort_values("ts", kind="stable").reset_index(drop=True)
    if cursor is not None:  # hit max_trade_pages: the earliest trades are missing
        with (path.parent / "truncated.log").open("a") as f:
            f.write(f"{leg_id} first_kept={out['ts'].min()}\n")
    out.to_parquet(path, index=False)
    return out


def pull_trades(events: pd.DataFrame, cfg: dict | None = None, workers: int = 4) -> pd.DataFrame:
    """D5. Every fill on every leg from Data API /v2/trades (served once, on the taker side),
    with the taker's proxy wallet and tx hash. Cached per leg in <raw_dir>/trades/, so reruns resume."""
    cfg = cfg or io.load_config()
    legs = events["leg_id"].drop_duplicates().tolist()
    with ThreadPoolExecutor(workers) as ex:
        parts = list(ex.map(lambda leg: _pull_leg_trades(leg, cfg), legs))
    parts = [p for p in parts if len(p)]
    tr = pd.concat(parts, ignore_index=True) if parts else _empty_trades()
    return validate(tr.sort_values(["ts", "leg_id"], kind="stable").reset_index(drop=True), "trades")


# ----------------------------------------------------------------------------- D4 price history

def pull_price_history(events: pd.DataFrame, cfg: dict | None = None, workers: int = 4) -> pd.DataFrame:
    """D4. CLOB /prices-history for each leg's YES token at data.history_fidelity_min, in
    data.history_chunk_days chunks over [created_at, end_time]. Returns leg_id, ts, p_display.

    This is the DISPLAYED price (quote-based: mid while the spread is <= 10c), not a true mid,
    so it is shipped as an extra table (prices_clob) for checking, not as `prices`."""
    cfg = cfg or io.load_config()
    d = cfg["data"]
    step = d["history_chunk_days"] * 86400

    def one(row) -> pd.DataFrame:
        path = _raw_dir(cfg, "history") / f"{row.leg_id}.parquet"
        if path.exists():
            return pd.read_parquet(path)
        a = int(row.created_at.timestamp()) if pd.notna(row.created_at) else int(row.end_time.timestamp()) - step
        b = int(row.end_time.timestamp()) if pd.notna(row.end_time) else int(time.time())
        pts = []
        for s in range(a, b, step):
            pts += _request("GET", f"{CLOB}/prices-history", cfg, params={
                "market": row.yes_token, "startTs": s, "endTs": min(s + step, b), "fidelity": d["history_fidelity_min"],
            }).get("history") or []
        h = pd.DataFrame(pts, columns=["t", "p"]).drop_duplicates("t")
        out = pd.DataFrame(dict(leg_id=row.leg_id, ts=pd.to_datetime(h["t"].astype("int64"), unit="s"),
                                p_display=h["p"].astype(float))).sort_values("ts").reset_index(drop=True)
        out.to_parquet(path, index=False)
        return out

    legs = events.drop_duplicates("leg_id")
    with ThreadPoolExecutor(workers) as ex:
        parts = list(ex.map(one, legs.itertuples(index=False)))
    return pd.concat(parts, ignore_index=True)


# ----------------------------------------------------------------------------- D6 fees

def build_fees(events: pd.DataFrame, cfg: dict | None = None) -> pd.DataFrame:
    """D6. Fee schedule by category and date, from each market's own Gamma feeSchedule.rate
    (0 where feesEnabled is false). Polymarket serves only each market's CURRENT schedule and
    no history, so periods are built from market creation months: the most common rate among
    markets created that month, with consecutive equal months merged. valid_to is missing
    (open-ended) for the last period. P3: the per-leg events.fee_rate is the sharper input."""
    cfg = cfg or io.load_config()
    ev = events.drop_duplicates("leg_id").dropna(subset=["created_at"]).copy()
    ev["month"] = ev["created_at"].dt.to_period("M").dt.to_timestamp()
    modal = (ev.groupby(["category", "month"])["fee_rate"]
             .agg(lambda s: s.round(6).value_counts().idxmax()).reset_index())
    rows = []
    for cat, g in modal.sort_values("month").groupby("category"):
        g = g[g["fee_rate"].ne(g["fee_rate"].shift())]
        starts = g["month"].tolist()
        for i, (start, rate) in enumerate(zip(starts, g["fee_rate"])):
            rows.append(dict(valid_from=start, valid_to=starts[i + 1] if i + 1 < len(starts) else pd.NaT,
                             category=cat, fee_rate=float(rate)))
    fees = pd.DataFrame(rows, columns=list(SCHEMAS["fees"]))
    fees["valid_to"] = pd.to_datetime(fees["valid_to"])
    return validate(fees, "fees")


# ----------------------------------------------------------------------------- D7 mids and spreads

def rebuild_mids_from_trades(trades: pd.DataFrame, spreads: pd.DataFrame | None = None) -> pd.DataFrame:
    """D7. Per-minute VWAP of YES-equivalent trade prices (a NO at q counts as 1 - q).
    Rows only for minutes with trades. With a spreads table, bid/ask = mid -/+ the bucket's
    half spread (clipped to [0, 1]); without one they are missing."""
    t = trades[trades["size"] > 0].copy()
    t["p"] = _yes_price(t)
    t["minute"] = t["ts"].dt.floor("min")
    t["pv"] = t["p"] * t["size"]
    g = t.groupby(["leg_id", "minute"], sort=True)[["pv", "size"]].sum()
    out = pd.DataFrame({"leg_id": g.index.get_level_values(0).astype(str),
                        "ts": g.index.get_level_values(1), "mid": (g["pv"] / g["size"]).to_numpy()})
    if spreads is not None and len(spreads):
        hs = _lookup_half_spread(out["mid"], spreads)
        out["bid"] = np.clip(out["mid"] - hs, 0.0, 1.0)
        out["ask"] = np.clip(out["mid"] + hs, 0.0, 1.0)
    else:
        out["bid"] = np.nan
        out["ask"] = np.nan
    out["source"] = "vwap"
    return validate(out.reset_index(drop=True), "prices")


def _lookup_half_spread(mid: pd.Series, spreads: pd.DataFrame) -> np.ndarray:
    s = spreads.sort_values("price_low")
    idx = np.clip(np.searchsorted(s["price_low"].to_numpy(), mid.to_numpy(), side="right") - 1, 0, len(s) - 1)
    return s["half_spread"].to_numpy()[idx]


def spreads_from_books(books: pd.DataFrame, cfg: dict | None = None) -> pd.DataFrame:
    """D7. Median half spread by mid-price bucket (edges: data.spread_buckets) from recorded
    top-of-book snapshots. Snapshots missing a side, or crossed, are dropped. n_obs is extra."""
    cfg = cfg or io.load_config()
    edges = cfg["data"]["spread_buckets"]
    b = books.dropna(subset=["best_bid", "best_ask"])
    b = b[b["best_ask"] >= b["best_bid"]]
    mid = (b["best_bid"] + b["best_ask"]) / 2
    half = (b["best_ask"] - b["best_bid"]) / 2
    bucket = pd.cut(mid, edges, right=False, include_lowest=True)
    g = half.groupby(bucket, observed=True).agg(["median", "size"])
    out = pd.DataFrame({"price_low": [iv.left for iv in g.index], "price_high": [iv.right for iv in g.index],
                        "half_spread": g["median"].to_numpy(), "n_obs": g["size"].to_numpy()})
    return validate(out.astype({"price_low": float, "price_high": float}), "spreads")


# ----------------------------------------------------------------------------- D2 book recorder

def _parse_book(b: dict, snapshot_ts: pd.Timestamp) -> dict:
    """ts = our snapshot time. The book's own timestamp is its last change (can be a day old): book_ts."""
    bids = [(float(x["price"]), float(x["size"])) for x in b.get("bids") or []]
    asks = [(float(x["price"]), float(x["size"])) for x in b.get("asks") or []]
    bb = max(bids) if bids else (np.nan, np.nan)
    ba = min(asks) if asks else (np.nan, np.nan)
    return dict(leg_id=b.get("market"), token=b.get("asset_id"), ts=snapshot_ts,
                book_ts=_ts(int(b["timestamp"]) / 1000) if b.get("timestamp") else pd.NaT,
                best_bid=bb[0], best_ask=ba[0], bid_depth=bb[1], ask_depth=ba[1],
                tick_size=float(b.get("tick_size") or np.nan))


def record_books(legs: pd.DataFrame | None = None, cfg: dict | None = None,
                 n_snapshots: int | None = None) -> Path:
    """D2. Snapshot the top of book of every YES token in `legs` (default: the live universe,
    pull_events(closed=False)) every data.recorder_interval_s seconds, via POST /books in
    batches of data.recorder_batch. Writes <raw_dir>/books/books_<utc>.parquet every
    data.recorder_flush_every snapshots. Runs until stopped unless n_snapshots is given;
    a failed snapshot is logged and skipped, so it can run unattended."""
    cfg = cfg or io.load_config()
    d = cfg["data"]
    if legs is None:
        legs = pull_events(cfg, closed=False)
        legs = legs[~legs["closed"]]          # resolved legs inside live events have no book
    tokens = legs.drop_duplicates("yes_token")["yes_token"].tolist()
    out_dir = _raw_dir(cfg, "books")
    log = out_dir / "recorder.log"
    buf, k = [], 0
    while n_snapshots is None or k < n_snapshots:
        t_start = time.time()
        snap = _ts(t_start).floor("s")
        try:
            for i in range(0, len(tokens), d["recorder_batch"]):
                batch = [{"token_id": t} for t in tokens[i:i + d["recorder_batch"]]]
                buf += [_parse_book(b, snap) for b in _request("POST", f"{CLOB}/books", cfg, json=batch)]
        except Exception as err:  # keep recording through outages
            with log.open("a") as f:
                f.write(f"{pd.Timestamp.now('UTC')} snapshot {k} failed: {err}\n")
        k += 1
        if buf and (k % d["recorder_flush_every"] == 0 or k == n_snapshots):
            stamp = pd.Timestamp.now("UTC").strftime("%Y%m%d_%H%M%S")
            df = pd.DataFrame(buf)
            validate(df, "books").to_parquet(out_dir / f"books_{stamp}.parquet", index=False)
            buf = []
        if n_snapshots is None or k < n_snapshots:
            time.sleep(max(0.0, d["recorder_interval_s"] - (time.time() - t_start)))
    return out_dir


def load_recorded_books(cfg: dict | None = None) -> pd.DataFrame:
    """All recorder files so far, as one books table."""
    cfg = cfg or io.load_config()
    files = sorted(_raw_dir(cfg, "books").glob("books_*.parquet"))
    if not files:
        raise FileNotFoundError("no recorded books yet: run `python -m fts.data.pipeline record-books`")
    return validate(pd.concat([pd.read_parquet(f) for f in files], ignore_index=True), "books")


def books_to_prices(books: pd.DataFrame) -> pd.DataFrame:
    """True mids from recorded books: last snapshot per leg per minute, source 'book'."""
    b = books.dropna(subset=["best_bid", "best_ask"]).copy()
    b["ts"] = b["ts"].dt.floor("min")
    b = b.sort_values("ts").drop_duplicates(["leg_id", "ts"], keep="last")
    out = pd.DataFrame(dict(leg_id=b["leg_id"].astype(str), ts=b["ts"], mid=(b["best_bid"] + b["best_ask"]) / 2,
                            bid=b["best_bid"], ask=b["best_ask"], source="book"))
    return validate(out.reset_index(drop=True), "prices")


# ----------------------------------------------------------------------------- publish

def publish_release(tables: dict[str, pd.DataFrame], release: str | None = None, cfg: dict | None = None) -> Path:
    """Validate every contract table and write data/real/<release>/<name>.parquet, plus a
    manifest.json with row counts. Tables outside the contract (e.g. prices_clob) are written
    unvalidated; fts.io.load only serves contract names."""
    cfg = cfg or io.load_config()
    release = release or cfg["data"]["release"]
    out = io.ROOT / cfg["data"]["real_dir"] / release
    out.mkdir(parents=True, exist_ok=True)
    manifest = {"release": release, "built_at_utc": pd.Timestamp.now("UTC").isoformat(), "tables": {}}
    for name, df in tables.items():
        if name in SCHEMAS:
            validate(df, name)
        df.to_parquet(out / f"{name}.parquet", index=False)
        manifest["tables"][name] = {"rows": int(len(df)), "in_contract": name in SCHEMAS}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1))
    return out


# ----------------------------------------------------------------------------- CLI

def _sample(cfg: dict, n_events: int, tag: str) -> Path:
    """A small real release ('sample') so P2/P3 can check the real format early."""
    ev = pull_events(cfg, closed=True, tag_slug=tag, max_events=n_events)
    tr = pull_trades(ev, cfg)
    try:
        spreads = spreads_from_books(load_recorded_books(cfg), cfg)
    except FileNotFoundError:
        spreads = None
    tables = {"events": ev, "trades": tr, "prices": rebuild_mids_from_trades(tr, spreads),
              "fees": build_fees(ev, cfg), "prices_clob": pull_price_history(ev, cfg)}
    if spreads is not None:
        tables["spreads"] = spreads
    return publish_release(tables, "sample", cfg)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m fts.data.pipeline")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("probe")
    rb = sub.add_parser("record-books")
    rb.add_argument("--snapshots", type=int, default=None, help="stop after N snapshots (default: run forever)")
    sp = sub.add_parser("sample")
    sp.add_argument("--events", type=int, default=2)
    sp.add_argument("--tag", default="politics")
    a = ap.parse_args(argv)
    cfg = io.load_config()
    if a.cmd == "probe":
        print(json.dumps(probe_apis(cfg), indent=1, default=str))
    elif a.cmd == "record-books":
        print("recording to", record_books(cfg=cfg, n_snapshots=a.snapshots))
    elif a.cmd == "sample":
        print("published", _sample(cfg, a.events, a.tag))


if __name__ == "__main__":
    main()
