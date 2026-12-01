"""Spinoff 2: record live order books to check blind test 2 (see PREREGISTRATION.md).

    python live.py register    # write prereg.json once (refuses to overwrite)
    python live.py record      # run until stopped: book snapshots every minute + live shock log
    python live.py status      # counts and quoted spreads so far (no P&L, by design)
    python live.py eval        # once, after the 28-day window: spreads, paper trades, backtest replica

Everything goes to cache/ (gitignored). Results of `eval` go to results/.

How it works
------------
* Every 60 s, POST /books for the YES (outcome-0) token of every open market with volume >= $250k, and keep
  a compact row per book: touch, sizes, depth within 2c, and the price to walk 100 / 1000 contracts each way.
* Shocks are detected exactly as in the backtest: Data API trades -> fading.bars.make_bars ->
  fading.shocks.detect_shocks (default ShockConfig). Trades are fetched for a market when its book mid or
  last trade has moved >= TRIGGER_PP within an hour (cheap trigger), and for every market every SWEEP_MIN
  minutes as a backstop. Detection uses only complete minutes before "now".
* The paper trade is done afterwards in `eval`, from the recorded snapshots at t0+1 and t0+1+360: the books
  a live trader would have faced. Detection lag therefore doesn't change the result; it is logged.

Imports from full-analysis/ (read-only) so the shock and spread definitions are the backtest's own.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import queue
import sys
import threading
import time
import traceback
from collections import deque
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "full-analysis"))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import requests  # noqa: E402

from fading.api import CLOB, DATA_API, GAMMA, get_json  # noqa: E402
from fading.backtest import simulate_trade  # noqa: E402
from fading.bars import make_bars  # noqa: E402
from fading.config import ExecConfig, ExitConfig, ShockConfig, UniverseConfig  # noqa: E402
from fading.metrics import cluster_t  # noqa: E402
from fading.shocks import detect_shocks  # noqa: E402
from fading.strategies import ShockWindow  # noqa: E402
from fading.trades import normalise  # noqa: E402
from fading.universe import _flatten, guess_category  # noqa: E402

CACHE = HERE / "cache"
BOOKS = CACHE / "books"
UNIVERSE_DIR = CACHE / "universe"
SHOCKS_LOG = CACHE / "shocks.jsonl"
STATE = CACHE / "state.json"
LOG = CACHE / "recorder.log"
PREREG = HERE / "prereg.json"
RESULTS = HERE / "results"

# --- the rule (blind test 2; PREREGISTRATION.md) ---------------------------------------
CATEGORY = "politics"
VOLUME_MIN = 250_000
MAX_EVENT_MARKETS = 25
MAX_MARKET_VOLUME = 20e6
SPREAD_RULE = 0.02
WINDOW_DAYS = 28
SIZE = 100                      # contracts walked through the book (blind test 2's Sharpe used 100)
SIZE_BIG = 1000
DEPTH_BAND = 0.02
DEPTH_CAP = 0.25                # CLAUDE.md: size <= 25% of visible depth

# --- recorder mechanics (not part of the rule) -----------------------------------------
SNAP_S = 60
FLUSH_EVERY = 30                # half-hour files, zstd: ~0.5 GB for 28 days of ~1,050 books a minute
BOOK_BATCH = 500
UNIVERSE_REFRESH_H = 6
TRIGGER_PP = 0.06               # loose: the rule itself needs 10pp on trades
SWEEP_MIN = 30
FETCH_HOURS = 3                 # trades fetched per detection: 60-min window + 60-min spread lookback + slack
MAX_TRADE_PAGES = 30
SNAP_TOL_S = 300                # an entry/exit snapshot more than 5 min late counts as missing

SHOCK_CFG = ShockConfig()
EXEC_CFG = ExecConfig()
EXIT_CFG = ExitConfig()
HOLD_MIN = EXIT_CFG.max_hold_min

_session = requests.Session()
_session.headers.update({"User-Agent": "research-backtest/0.1"})


def log(msg: str) -> None:
    CACHE.mkdir(parents=True, exist_ok=True)
    with LOG.open("a") as f:
        f.write(f"{datetime.now(timezone.utc).isoformat(timespec='seconds')} {msg}\n")


def post_json(url: str, payload, retries: int = 6, timeout: float = 60.0):
    delay = 1.0
    for _ in range(retries):
        try:
            r = _session.post(url, json=payload, timeout=timeout)
        except requests.RequestException:
            time.sleep(delay)
            delay = min(2 * delay, 30)
            continue
        if r.status_code == 200:
            return r.json()
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(float(r.headers.get("Retry-After", delay)))
            delay = min(2 * delay, 30)
            continue
        raise RuntimeError(f"POST {url} -> {r.status_code}: {r.text[:200]}")
    raise RuntimeError(f"POST {url} failed after {retries} tries")


# ===================================================================================== universe

def fetch_open_markets() -> list[dict]:
    rows, cursor = [], None
    while True:
        params = dict(closed="false", limit=100, volume_num_min=VOLUME_MIN)
        if cursor:
            params["after_cursor"] = cursor
        page = get_json(f"{GAMMA}/markets/keyset", params)
        ms = page.get("markets", [])
        rows += ms
        cursor = page.get("next_cursor")
        if not ms or not cursor:
            break
    return rows


def build_universe(raw: list[dict], ucfg: UniverseConfig | None = None) -> pd.DataFrame:
    """Open binary markets >= $250k, with the blind-test-2 eligibility flag `rule_universe`."""
    ucfg = ucfg or UniverseConfig()
    if not raw:
        return pd.DataFrame()
    df = _flatten(raw)
    extra = pd.DataFrame([dict(
        condition_id=m.get("conditionId"),
        accepting_orders=bool(m.get("acceptingOrders")),
        order_book=bool(m.get("enableOrderBook")),
        fee_rate=float((m.get("feeSchedule") or {}).get("rate") or 0.0) if m.get("feesEnabled") else 0.0,
        fee_type=m.get("feeType") or "",
    ) for m in raw]).drop_duplicates("condition_id")
    df = df.merge(extra, on="condition_id", how="left")
    keep = df["n_outcomes"].eq(2) & df["condition_id"].notna() & df["token0"].notna()
    keep &= df["order_book"].fillna(False) & df["volume_usd"].fillna(0).ge(VOLUME_MIN)
    life = (df["end_date"] - df["start_date"]).dt.total_seconds() / 86400
    keep &= life.ge(ucfg.min_life_days) | life.isna()
    slug = df["slug"].fillna("")
    for s in ucfg.exclude_slug_substrings:
        keep &= ~slug.str.contains(s, regex=False)
    df = df[keep].drop_duplicates("condition_id").reset_index(drop=True)
    df["category_guess"] = [guess_category(q, s, e) for q, s, e in
                            zip(df["question"], df["slug"], df["event_slug"])]
    ev = df.groupby("event_id").agg(n=("condition_id", "size"), maxvol=("volume_usd", "max"))
    ok_events = ev.index[(ev["n"] <= MAX_EVENT_MARKETS) & (ev["maxvol"] <= MAX_MARKET_VOLUME)]
    df["rule_universe"] = df["category_guess"].eq(CATEGORY) & df["event_id"].isin(ok_events)
    return df


def refresh_universe() -> pd.DataFrame:
    u = build_universe(fetch_open_markets())
    UNIVERSE_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    u.to_parquet(UNIVERSE_DIR / f"universe_{stamp}.parquet", index=False)
    return u


def load_universe_history() -> pd.DataFrame:
    """Every market ever in the recorded universe (latest row per market)."""
    files = sorted(UNIVERSE_DIR.glob("universe_*.parquet"))
    if not files:
        return pd.DataFrame()
    return (pd.concat([pd.read_parquet(f) for f in files], ignore_index=True)
            .drop_duplicates("condition_id", keep="last").reset_index(drop=True))


# ===================================================================================== books

def _walk(levels: list[tuple[float, float]], size: float) -> float:
    """Average price to take `size` contracts from levels ordered best-first; NaN if the book is too thin."""
    need, cost = size, 0.0
    for px, sz in levels:
        take = min(need, sz)
        cost += take * px
        need -= take
        if need <= 1e-9:
            return cost / size
    return np.nan


def book_row(b: dict, snap_ts: int) -> dict:
    """Compact stats for one CLOB /books entry (YES token). Levels are sorted here, not trusted."""
    bids = sorted(((float(x["price"]), float(x["size"])) for x in b.get("bids") or []), reverse=True)
    asks = sorted((float(x["price"]), float(x["size"])) for x in b.get("asks") or [])
    bb, ba = (bids[0] if bids else (np.nan, np.nan)), (asks[0] if asks else (np.nan, np.nan))
    ltp = b.get("last_trade_price")
    return dict(
        ts=snap_ts, token=str(b.get("asset_id")), condition_id=b.get("market"),
        book_ts=int(b["timestamp"]) if b.get("timestamp") else -1,
        best_bid=bb[0], best_ask=ba[0], bid_sz=bb[1], ask_sz=ba[1],
        bid_depth_2c=sum(s for p, s in bids if p >= bb[0] - DEPTH_BAND - 1e-9) if bids else 0.0,
        ask_depth_2c=sum(s for p, s in asks if p <= ba[0] + DEPTH_BAND + 1e-9) if asks else 0.0,
        buy100=_walk(asks, SIZE), sell100=_walk(bids, SIZE),
        buy1000=_walk(asks, SIZE_BIG), sell1000=_walk(bids, SIZE_BIG),
        ltp=float(ltp) if ltp not in (None, "") else np.nan,
        tick=float(b.get("tick_size") or np.nan),
        n_levels=len(bids) + len(asks),
    )


FLOAT32 = ["best_bid", "best_ask", "bid_sz", "ask_sz", "bid_depth_2c", "ask_depth_2c",
           "buy100", "sell100", "buy1000", "sell1000", "ltp", "tick"]


def snapshot(tokens: list[str]) -> list[dict]:
    snap_ts = int(time.time())
    rows = []
    for i in range(0, len(tokens), BOOK_BATCH):
        batch = [{"token_id": t} for t in tokens[i:i + BOOK_BATCH]]
        rows += [book_row(b, snap_ts) for b in post_json(f"{CLOB}/books", batch)]
    return rows


def flush_books(rows: list[dict]) -> None:
    if not rows:
        return
    BOOKS.mkdir(parents=True, exist_ok=True)
    df = pd.DataFrame(rows).astype({c: "float32" for c in FLOAT32} | {"n_levels": "int16"})
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    df.to_parquet(BOOKS / f"books_{stamp}.parquet", index=False, compression="zstd")


def load_books(tokens: set[str] | None = None) -> pd.DataFrame:
    files = sorted(BOOKS.glob("books_*.parquet"))
    if not files:
        return pd.DataFrame()
    filt = [("token", "in", sorted(tokens))] if tokens else None
    return pd.concat([pd.read_parquet(f, filters=filt) for f in files], ignore_index=True)


# ===================================================================================== detection

class Trigger:
    """Per-token rolling hour of book mid and last trade; fires on a range >= TRIGGER_PP."""

    def __init__(self, window_min: int = SHOCK_CFG.window_min, threshold: float = TRIGGER_PP):
        self.window, self.threshold = window_min, threshold
        self.hist: dict[str, deque] = {}

    def update(self, token: str, minute: int, mid: float, ltp: float) -> bool:
        h = self.hist.setdefault(token, deque())
        h.append((minute, mid, ltp))
        while h and h[0][0] < minute - self.window:
            h.popleft()
        for k in (1, 2):
            v = np.array([x[k] for x in h], dtype=float)
            v = v[np.isfinite(v)]
            if len(v) >= 2 and v.max() - v.min() >= self.threshold - 1e-12:
                return True
        return False


def fetch_recent_trades(condition_id: str, since_ts: int) -> tuple[pd.DataFrame, bool]:
    """Data API trades newest-first until the page reaches back past since_ts. Returns (oldest-first, covered)."""
    rows, cursor, pages = [], None, 0
    while True:
        params = {"condition": condition_id}
        params |= {"cursor": cursor} if cursor else {"limit": 1000}
        page = get_json(f"{DATA_API}/trades", params)
        data = page.get("data") or []
        rows += data
        pages += 1
        cursor = (page.get("pagination") or {}).get("next_cursor")
        oldest = min((int(d["timestamp"]) for d in data), default=since_ts)
        if not cursor or not data or oldest < since_ts:
            covered = True
            break
        if pages >= MAX_TRADE_PAGES:
            covered = False
            break
    if not rows:
        return pd.DataFrame(), True
    df = pd.DataFrame(rows)[["timestamp", "side", "outcome_index", "price", "size", "token_id", "transaction_hash"]]
    df = df.iloc[::-1].sort_values("timestamp", kind="stable").reset_index(drop=True)
    return df, covered


def market_meta(m: dict) -> dict:
    end = pd.Timestamp(m["end_date"]) if pd.notna(m.get("end_date")) else None
    return dict(condition_id=m["condition_id"], market_id=m.get("market_id"), event_id=m.get("event_id"),
                category_guess=m.get("category_guess"), question=m.get("question"),
                end_minute=int(end.timestamp() // 60) if end is not None else None,
                resolution_p0=np.nan, event_end=str(end) if end is not None else None)


def detect_new(trades: pd.DataFrame, meta: dict, now_minute: int, min_t0: int) -> list[dict]:
    """Backtest detector on trades before now_minute. Returns shocks with t0 in [min_t0, now_minute - 1]
    plus the estimated spread at detection (make_bars' estimate, clipped as in blind test 2)."""
    tr = normalise(trades)
    if tr.empty:
        return []
    tr = tr[tr["ts"] < now_minute * 60]                     # complete minutes only
    if tr.empty:
        return []
    bars = make_bars(tr, ex=EXEC_CFG)
    shocks, windows = detect_shocks(bars, meta, SHOCK_CFG)
    out = []
    for s in shocks:
        if not (min_t0 <= s["t0_minute"] <= now_minute - 1):
            continue
        # float64 bars, not the float32 window, so a 2c estimate isn't rounded across the rule's edge
        est = float(np.clip(float(bars.at[s["t0_minute"], "spread"]), EXEC_CFG.min_spread, EXEC_CFG.max_spread))
        out.append(s | {"est_spread_det": est})
    return out


def _jsonable(d: dict) -> dict:
    out = {}
    for k, v in d.items():
        if isinstance(v, pd.Timestamp):
            v = v.isoformat()
        elif isinstance(v, (np.floating, float)):
            v = None if not np.isfinite(v) else float(v)
        elif isinstance(v, np.integer):
            v = int(v)
        elif isinstance(v, np.bool_):
            v = bool(v)
        out[k] = v
    return out


def read_shocks() -> pd.DataFrame:
    if not SHOCKS_LOG.exists():
        return pd.DataFrame()
    return pd.DataFrame([json.loads(x) for x in SHOCKS_LOG.read_text().splitlines() if x.strip()])


class Detector(threading.Thread):
    """Runs detection off the snapshot thread. Priority 0 = triggered, 1 = sweep."""

    def __init__(self, start_minute: int):
        super().__init__(daemon=True)
        self.q: queue.PriorityQueue = queue.PriorityQueue()
        self.pending: set[str] = set()
        self.lock = threading.Lock()
        self.markets: dict[str, dict] = {}
        self.start_minute = start_minute
        old = read_shocks()
        self.seen = set(old["shock_id"]) if len(old) else set()
        self.last_t0 = old.groupby("condition_id")["t0_minute"].max().to_dict() if len(old) else {}
        self.n_runs = self.n_errors = 0

    def set_markets(self, u: pd.DataFrame) -> None:
        with self.lock:
            self.markets = {m["condition_id"]: m for m in u.to_dict("records")}

    def submit(self, cid: str, prio: int, source: str) -> None:
        with self.lock:
            if cid in self.pending or cid not in self.markets:
                return
            self.pending.add(cid)
        self.q.put((prio, time.time(), cid, source))

    def run(self) -> None:
        while True:
            prio, _, cid, source = self.q.get()
            with self.lock:
                self.pending.discard(cid)
                m = self.markets.get(cid)
            if m is None:
                continue
            now_min = int(time.time() // 60)
            if now_min < self.last_t0.get(cid, -10**9) + SHOCK_CFG.cooldown_min:
                continue
            try:
                self._detect(m, now_min, source)
            except Exception as err:  # keep running unattended
                self.n_errors += 1
                log(f"detect {cid} failed: {err!r}")
            self.n_runs += 1

    def _detect(self, m: dict, now_min: int, source: str) -> None:
        trades, covered = fetch_recent_trades(m["condition_id"], (now_min - FETCH_HOURS * 60) * 60)
        if trades.empty:
            return
        min_t0 = max(self.start_minute, self.last_t0.get(m["condition_id"], -10**9) + SHOCK_CFG.cooldown_min)
        for s in detect_new(trades, market_meta(m), now_min, min_t0):
            if s["shock_id"] in self.seen:
                continue
            row = s | dict(
                token0=m["token0"], event_title=m.get("event_title"), fee_rate=m.get("fee_rate"),
                fees_enabled=bool(m.get("fees_enabled")), rule_universe=bool(m.get("rule_universe")),
                rule_pass=bool(m.get("rule_universe")) and s["est_spread_det"] <= SPREAD_RULE + 1e-9,
                detected_at_utc=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                detect_lag_min=now_min - s["t0_minute"], trades_covered=covered, source=source)
            with SHOCKS_LOG.open("a") as f:
                f.write(json.dumps(_jsonable(row)) + "\n")
            self.seen.add(s["shock_id"])
            self.last_t0[m["condition_id"]] = s["t0_minute"]
            log(f"SHOCK {s['shock_id']} {m.get('category_guess')} dir {s['direction']:+d} "
                f"{s['p_pre']:.3f}->{s['p0']:.3f} est_spread {s['est_spread_det']:.3f} "
                f"rule_pass {row['rule_pass']} lag {row['detect_lag_min']}m via {source}")


# ===================================================================================== commands

def register() -> None:
    if PREREG.exists():
        print(f"{PREREG.name} already exists (registered {json.loads(PREREG.read_text())['registered_at_utc']}); "
              "not overwriting")
        return
    if BOOKS.exists() and any(BOOKS.glob("books_*.parquet")):
        sys.exit("books already recorded: a pre-registration written now would not be a pre-registration")
    body = dict(
        registered_at_utc=datetime.now(timezone.utc).isoformat(),
        document="PREREGISTRATION.md",
        rule=dict(category=CATEGORY, volume_min=VOLUME_MIN, max_event_markets=MAX_EVENT_MARKETS,
                  max_market_volume=MAX_MARKET_VOLUME, spread_rule=SPREAD_RULE,
                  shock_config=dataclasses.asdict(SHOCK_CFG), exec_config=dataclasses.asdict(EXEC_CFG),
                  hold_min=HOLD_MIN, size=SIZE, window_days=WINDOW_DAYS),
        primary=["quoted YES spread at the entry snapshot vs estimated spread at detection (rule-passing shocks)",
                 "mean net P&L per contract, 100 contracts walked through the book, fee feeSchedule.rate*p*(1-p); "
                 "success = mean > 0 and event-clustered t > 1.96"],
        commitment="No changes to the rule, costs, universe or window after the first snapshot.",
    )
    PREREG.write_text(json.dumps(body, indent=2))
    print(f"wrote {PREREG}")


def record(max_snapshots: int | None = None) -> None:
    if not PREREG.exists():
        sys.exit("no prereg.json: run `python live.py register` first")
    CACHE.mkdir(parents=True, exist_ok=True)
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    if "recording_started_utc" not in state:
        state["recording_started_utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        STATE.write_text(json.dumps(state, indent=1))
    start_minute = int(pd.Timestamp(state["recording_started_utc"]).timestamp() // 60)
    log(f"recorder start (window opened {state['recording_started_utc']})")

    det = Detector(start_minute)
    det.start()
    trig = Trigger()
    u = refresh_universe()
    det.set_markets(u)
    last_universe, last_sweep = time.time(), 0.0
    log(f"universe: {len(u)} markets, {int(u['rule_universe'].sum())} in the rule universe")
    buf, k = [], 0
    while max_snapshots is None or k < max_snapshots:
        if time.time() - last_universe > UNIVERSE_REFRESH_H * 3600:
            try:
                u = refresh_universe()
                det.set_markets(u)
                log(f"universe: {len(u)} markets, {int(u['rule_universe'].sum())} in the rule universe")
            except Exception as err:
                log(f"universe refresh failed: {err!r}")
            last_universe = time.time()
        t_start = time.time()
        tok2cid = dict(zip(u["token0"], u["condition_id"]))
        try:
            rows = snapshot(list(tok2cid))
            buf += rows
            minute = int(t_start // 60)
            for r in rows:
                mid = (r["best_bid"] + r["best_ask"]) / 2
                if trig.update(r["token"], minute, mid, r["ltp"]) and r["token"] in tok2cid:
                    det.submit(tok2cid[r["token"]], 0, "trigger")
        except Exception as err:
            log(f"snapshot {k} failed: {err!r}")
        if time.time() - last_sweep > SWEEP_MIN * 60:
            for cid in u["condition_id"]:
                det.submit(cid, 1, "sweep")
            last_sweep = time.time()
        k += 1
        if k % FLUSH_EVERY == 0 or (max_snapshots and k == max_snapshots):
            try:
                flush_books(buf)
            except Exception:
                log("flush failed: " + traceback.format_exc(limit=2))
            buf = []
            log(f"heartbeat: {k} snapshots, last {time.time() - t_start:.1f}s, detector runs {det.n_runs} "
                f"errors {det.n_errors} queue {det.q.qsize()}")
        if max_snapshots is None or k < max_snapshots:
            nxt = (int(time.time() // SNAP_S) + 1) * SNAP_S + 2      # 2 s into each minute
            time.sleep(max(0.0, nxt - time.time()))


# ===================================================================================== evaluation

def fee(px: float, rate: float) -> float:
    return rate * px * (1 - px)


def _snap_at(book: pd.DataFrame, ts: int) -> pd.Series | None:
    """First snapshot at or after ts, if within SNAP_TOL_S."""
    i = int(np.searchsorted(book["ts"].to_numpy(), ts, side="left"))
    if i >= len(book) or book["ts"].iloc[i] - ts > SNAP_TOL_S:
        return None
    return book.iloc[i]


def paper_trade(direction: int, entry: pd.Series, exit_: pd.Series | None, fee_rate: float,
                size: str = "100", resolution_p0: float | None = None) -> dict:
    """Strategy A on recorded YES books. size '100' walks 100 contracts; '1' uses the touch.
    Up-shock (direction +1): buy NO at 1 - YES bid, exit at the NO bid = 1 - YES ask.
    Down-shock: buy YES at the YES ask, exit at the YES bid. Resolution settles with no exit fee."""
    buy, sell = ("buy100", "sell100") if size == "100" else ("best_ask", "best_bid")
    long_yes = direction == -1
    entry_px = float(entry[buy]) if long_yes else 1 - float(entry[sell])
    if resolution_p0 is not None and np.isfinite(resolution_p0):
        exit_px, exit_fee = (resolution_p0 if long_yes else 1 - resolution_p0), 0.0
    elif exit_ is None:
        return dict(pnl=np.nan, entry_px=entry_px, exit_px=np.nan)
    else:
        exit_px = float(exit_[sell]) if long_yes else 1 - float(exit_[buy])
        exit_fee = fee(exit_px, fee_rate)
    pnl = exit_px - entry_px - fee(entry_px, fee_rate) - exit_fee
    return dict(pnl=pnl, entry_px=entry_px, exit_px=exit_px)


def _market_status(condition_ids: list[str]) -> pd.DataFrame:
    rows = []
    for cid in condition_ids:
        ms = get_json(f"{GAMMA}/markets", {"condition_ids": cid})
        if ms:
            rows += ms
    if not rows:
        return pd.DataFrame(columns=["condition_id", "resolution_p0", "closed_time", "closed"])
    df = _flatten(rows)
    df["closed"] = [bool(m.get("closed")) for m in rows]
    return df[["condition_id", "resolution_p0", "closed_time", "closed"]].drop_duplicates("condition_id")


def replica(s: dict, fee_rate_bt: float, resolution_p0: float) -> dict:
    """The full-analysis backtest on trade bars for one live shock (blind test 2's cost model)."""
    t0 = int(s["t0_minute"])
    since = (t0 - FETCH_HOURS * 60) * 60
    raw, covered = fetch_recent_trades(s["condition_id"], since)
    tr = normalise(raw)
    tr = tr[(tr["ts"] >= since) & (tr["ts"] < (t0 + HOLD_MIN + 10) * 60)]
    if tr.empty or not covered:
        return dict(replica_match=False, replica_pnl=np.nan)
    meta = dict(condition_id=s["condition_id"], end_minute=None, resolution_p0=resolution_p0)
    meta["end_minute"] = int(pd.Timestamp(s["event_end"]).timestamp() // 60) if s.get("event_end") else None
    bars = make_bars(tr, ex=EXEC_CFG)
    shocks, windows = detect_shocks(bars, meta, SHOCK_CFG)
    hit = [x for x in shocks if x["t0_minute"] == t0]
    if not hit:
        return dict(replica_match=False, replica_pnl=np.nan)
    sh = hit[0]
    w = windows[(windows["shock_id"] == sh["shock_id"]) & (windows["rel"] >= 0)].sort_values("rel")
    ex = dataclasses.replace(EXEC_CFG, fee_rate=fee_rate_bt)
    t = simulate_trade(ShockWindow(w), sh, 0, ex, EXIT_CFG)
    return dict(replica_match=True, replica_pnl=t["pnl_per_share"] if t else np.nan,
                replica_spread_entry=t["spread_at_entry"] if t else np.nan)


def evaluate_shocks(sh: pd.DataFrame, books: pd.DataFrame, status: pd.DataFrame | None = None,
                    with_replica: bool = False) -> pd.DataFrame:
    """One row per shock: quoted book at detection/entry/exit and paper-trade P&L."""
    out = []
    by_tok = {t: g.sort_values("ts").reset_index(drop=True) for t, g in books.groupby("token")}
    st = status.set_index("condition_id") if status is not None and len(status) else None
    for s in sh.to_dict("records"):
        book = by_tok.get(str(s["token0"]))
        r = dict(shock_id=s["shock_id"], event_id=s["event_id"], category=s["category"],
                 rule_universe=s["rule_universe"], rule_pass=s["rule_pass"], direction=s["direction"],
                 est_spread_det=s["est_spread_det"], fee_rate=s["fee_rate"], detect_lag_min=s["detect_lag_min"])
        entry = _snap_at(book, (s["t0_minute"] + 1) * 60) if book is not None else None
        if entry is None:
            out.append(r | dict(entry_found=False))
            continue
        exit_ = _snap_at(book, int(entry["ts"]) + HOLD_MIN * 60)
        res = None
        if st is not None and s["condition_id"] in st.index:
            m = st.loc[s["condition_id"]]
            if m["closed"] and pd.notna(m["closed_time"]) and \
                    pd.Timestamp(m["closed_time"]).timestamp() < int(entry["ts"]) + HOLD_MIN * 60:
                res = float(m["resolution_p0"])
        quoted = float(entry["best_ask"] - entry["best_bid"])
        held_depth = entry["ask_depth_2c"] if s["direction"] == -1 else entry["bid_depth_2c"]
        r |= dict(entry_found=True, exit_found=exit_ is not None or res is not None,
                  quoted_spread_entry=quoted, spread_gap=quoted - s["est_spread_det"],
                  touch_depth_2c=float(held_depth), fits_depth_cap=bool(SIZE <= DEPTH_CAP * held_depth),
                  resolved_in_hold=res is not None)
        for size in ("100", "1"):
            p = paper_trade(s["direction"], entry, exit_, s["fee_rate"] or 0.0, size, res)
            r |= {f"pnl_{size}": p["pnl"], f"entry_px_{size}": p["entry_px"], f"exit_px_{size}": p["exit_px"]}
        if with_replica:
            r |= replica(s, 0.01 if s["fees_enabled"] else 0.0, res if res is not None else np.nan)
        out.append(r)
    return pd.DataFrame(out)


def summarise(ev: pd.DataFrame, pnl_col: str | None) -> dict:
    x = ev[ev.get("entry_found", False) == True]  # noqa: E712
    d = {"n": len(x)}
    if not len(x):
        return d
    q = x["quoted_spread_entry"]
    d |= dict(quoted_median_c=100 * q.median(), quoted_mean_c=100 * q.mean(),
              share_quoted_le_2c=float((q <= SPREAD_RULE + 1e-9).mean()),
              est_mean_c=100 * x["est_spread_det"].mean(), gap_mean_c=100 * x["spread_gap"].mean(),
              share_fit_depth_cap=float(x["fits_depth_cap"].mean()))
    if pnl_col and pnl_col in x:
        y = x.dropna(subset=[pnl_col])
        d |= dict(n_pnl=len(y), events=int(y["event_id"].nunique()), mean_pnl_c=100 * y[pnl_col].mean(),
                  t_cl=cluster_t(y[pnl_col].to_numpy(), y["event_id"].to_numpy()) if len(y) >= 3 else np.nan,
                  win_rate=float((y[pnl_col] > 0).mean()))
    return d


def status() -> None:
    sh = read_shocks()
    files = sorted(BOOKS.glob("books_*.parquet"))
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    size_mb = sum(f.stat().st_size for f in files) / 1e6
    print(f"recording since {state.get('recording_started_utc')}; {len(files)} book files, {size_mb:.0f} MB")
    if not len(sh):
        print("no shocks yet")
        return
    print(f"shocks: {len(sh)} total, {int(sh['rule_universe'].sum())} in the rule universe, "
          f"{int(sh['rule_pass'].sum())} pass the rule")
    print(sh.groupby("category").size().to_string())
    ev = evaluate_shocks(sh, load_books(set(sh["token0"].astype(str))))
    for name, mask in (("rule-passing", ev["rule_pass"]), ("politics universe, all", ev["rule_universe"]),
                       ("all categories", ev["rule_pass"] | True)):
        print(f"{name}: {summarise(ev[mask], None)}")      # spreads only: P&L waits for `eval`


def evaluate() -> None:
    state = json.loads(STATE.read_text())
    start = pd.Timestamp(state["recording_started_utc"])
    end = start + pd.Timedelta(days=WINDOW_DAYS)
    if pd.Timestamp.now("UTC") < end + pd.Timedelta(minutes=HOLD_MIN + 10):
        sys.exit(f"the window runs to {end} (+6 h for exits); `eval` runs once, after that. Use `status` until then.")
    if (RESULTS / "verdict.json").exists():
        sys.exit("results/verdict.json exists: the pre-registered evaluation has already run once")
    sh = read_shocks()
    sh = sh[pd.to_datetime(sh["t0"]) < end]
    books = load_books(set(sh["token0"].astype(str)))
    ev = evaluate_shocks(sh, books, _market_status(sh["condition_id"].unique().tolist()), with_replica=True)
    rows = {"PRIMARY: rule-passing (100 contracts, book)": (ev["rule_pass"], "pnl_100"),
            "rule-passing, touch (1 contract)": (ev["rule_pass"], "pnl_1"),
            "rule-passing, backtest replica": (ev["rule_pass"], "replica_pnl"),
            "politics universe, no spread filter": (ev["rule_universe"], "pnl_100"),
            "all categories (spreads only)": (ev["rule_pass"] | True, None)}
    res = pd.DataFrame({k: summarise(ev[m], c) for k, (m, c) in rows.items()}).T
    prim = res.loc["PRIMARY: rule-passing (100 contracts, book)"]
    passed = bool(prim.get("mean_pnl_c", np.nan) > 0 and prim.get("t_cl", np.nan) > 1.96)
    RESULTS.mkdir(exist_ok=True)
    ev.to_csv(RESULTS / "shocks_evaluated.csv", index=False)
    res.to_csv(RESULTS / "results.csv")
    (RESULTS / "verdict.json").write_text(json.dumps(_jsonable({"passed": passed, **prim.to_dict()}), indent=2))
    pd.set_option("display.width", 200)
    print(res.round(3).to_string())
    print(f"\nRESULT: {'PASS' if passed else 'FAIL'}   (pre-registered {json.loads(PREREG.read_text())['registered_at_utc']})")


def notify(title: str, text: str) -> None:
    """macOS notification; silently skipped elsewhere."""
    import subprocess
    safe = lambda s: s.replace("\\", "").replace('"', "'")  # noqa: E731
    subprocess.run(["osascript", "-e", f'display notification "{safe(text)}" with title "{safe(title)}"'],
                   check=False, capture_output=True)


def daily() -> None:
    """Run once a day by launchd: health check while recording; the one `eval` once the window has closed."""
    import contextlib
    import io as _io
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    if not state:
        return
    end = pd.Timestamp(state["recording_started_utc"]) + pd.Timedelta(days=WINDOW_DAYS)
    due = pd.Timestamp.now("UTC") >= end + pd.Timedelta(minutes=HOLD_MIN + 10)
    files = sorted(BOOKS.glob("books_*.parquet"))
    age_h = (time.time() - files[-1].stat().st_mtime) / 3600 if files else np.inf
    sh = read_shocks()
    line = (f"{datetime.now(timezone.utc).isoformat(timespec='seconds')} files {len(files)}, last {age_h:.1f} h ago, "
            f"shocks {len(sh)}, rule-passing {int(sh['rule_pass'].sum()) if len(sh) else 0}")
    with (CACHE / "daily.log").open("a") as f:
        f.write(line + "\n")
    if not due and age_h > 2:
        notify("live_books: recorder stalled", f"No book file for {age_h:.0f} h. Check cache/recorder.log.")
    if due and not (RESULTS / "verdict.json").exists():
        buf = _io.StringIO()
        with contextlib.redirect_stdout(buf):
            evaluate()
        (CACHE / "eval_output.txt").write_text(buf.getvalue())
        v = json.loads((RESULTS / "verdict.json").read_text())
        q = v.get("quoted_median_c")
        notify("live_books: evaluation done",
               f"{'PASS' if v['passed'] else 'FAIL'}: n={v.get('n_pnl')}, quoted median "
               f"{'n/a' if q is None else f'{q:.1f}c'}. See spinoffs/live_books/results/.")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["register", "record", "status", "eval", "daily"])
    ap.add_argument("--snapshots", type=int, default=None, help="record: stop after N snapshots")
    a = ap.parse_args()
    {"register": register, "status": status, "eval": evaluate, "daily": daily}.get(
        a.cmd, lambda: record(a.snapshots))()


if __name__ == "__main__":
    main()
