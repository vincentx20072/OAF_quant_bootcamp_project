"""Prototype: link Polymarket probability shocks to news articles.

Question: when one leg of a multi-outcome event jumps >= 10pp within an hour, was there
news about that leg around the move? And do shocks with no news nearby revert more?

Stages (each caches to cache/, so re-runs are cheap):
    python pipeline.py universe   # Gamma: resolved neg_risk legs with a searchable name
    python pipeline.py trades     # Data API v2 trades per leg (reuses Vince's fading/ code)
    python pipeline.py shocks     # minute bars -> shocks (Vince's detector, default settings)
    python pipeline.py news       # Google News RSS per shock: timestamped headlines naming the leg
    python pipeline.py placebo    # same queries at a random non-shock time on the same leg
    python pipeline.py analyze    # tables printed to stdout

News source: Google News RSS search (no key). GDELT was the first choice but refused
every request from this machine (HTTP 429). RSS returns at most 100 items per query
and some items carry a date-only stamp (exactly 08:00:00 GMT); those are dropped.
"""
from __future__ import annotations

import email.utils
import json
import re
import unicodedata
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "full-analysis"))  # Vince's package

from fading.api import GAMMA, get_json  # noqa: E402
from fading.bars import make_bars  # noqa: E402
from fading.config import ExecConfig, FetchConfig, ShockConfig  # noqa: E402
from fading.shocks import detect_shocks  # noqa: E402
from fading.trades import fetch_trades_raw, normalise  # noqa: E402
from fading.universe import guess_category  # noqa: E402

CACHE = HERE / "cache"
TRADES = CACHE / "trades"
NEWS = CACHE / "news"

END_MIN, END_MAX = "2026-04-01", "2026-11-28"   # resolved markets, recent enough for RSS search
VOLUME_MIN = 250_000
MAX_MARKETS = 220
MAX_PER_EVENT = 6
MAX_TRADE_PAGES = 120                            # 120k trades per leg, newest first
NEAR_H = 3                                       # hour level: "news near" = within 3h either side
BASE_DAYS = 7                                    # day level: baseline = the 7 days before
SPIKE_MIN, SPIKE_RATIO = 3, 3.0                  # news day: >= 3 articles and >= 3x baseline rate
PACIFIC = "America/Los_Angeles"                  # Google News dates are US-Pacific
RNG = np.random.default_rng(7)

STOP = set("""will who what which when the a an of in on at to for by be is are win wins winner next
election elections 2024 2025 2026 2027 most largest party seats mayor mayoral presidential parliamentary
nominee nomination announced announce out before after end year month us u.s. new""".split())


# --- universe ------------------------------------------------------------------------

def _searchable(name: str | None) -> bool:
    if not isinstance(name, str) or len(name) < 2 or re.search(
            r"\d|%|<|>|\+|\bother\b|\bnone\b|no one|\btie\b|^yes$|^no$|no change|^(up|down)$", name, re.I):
        return False
    return True


def _event_word(title: str) -> str:
    """The most distinctive word of the event title, to disambiguate short leg names."""
    words = [w.strip("?,.:'\"()") for w in (title or "").split()]
    words = [w for w in words if w and w.lower() not in STOP and not re.search(r"\d", w)]
    caps = [w for w in words if w[0].isupper()]
    pool = caps or words
    return max(pool, key=len) if pool else ""


PARTICLES = {"da", "de", "do", "dos", "das", "del", "la", "le", "van", "von", "der", "den", "bin", "al", "el"}
# One-word names the press uses that can't be derived from the leg name. Kept deliberately short.
ALIASES = {"Luiz Inácio Lula da Silva": ["Lula"]}


def _clean(leg: str) -> str:
    return re.sub(r"\s*\(.*?\)", "", leg).strip()               # "United Russia (ER)" -> "United Russia"


def name_keys(leg: str) -> list[str]:
    """Words that, in a headline, mean it is about this leg."""
    words = _clean(leg).split()
    if len(words) == 1:
        keys = words                                           # acronym or single name
    elif len(words) == 2:
        keys = [words[-1]]                                     # surname
    else:                                                      # every non-particle word but the first
        keys = [w for w in words[1:] if w.lower() not in PARTICLES and len(w) >= 3]
    return keys + ALIASES.get(leg, [])


def news_query(leg: str, event_title: str) -> str:
    words = _clean(leg).split()
    if len(words) == 1:                                        # short names need the event as context
        return f'"{words[0]}" {_event_word(event_title)}'.strip()
    if len(words) == 2:
        return f'"{_clean(leg)}"'
    pairs = [f'"{a} {b}"' for a, b in zip(words, words[1:])
             if a.lower() not in PARTICLES and b.lower() not in PARTICLES]
    alts = [f'"{_clean(leg)}"'] + pairs + [f'"{a}"' for a in ALIASES.get(leg, [])]
    return " OR ".join(dict.fromkeys(alts))


def stage_universe() -> pd.DataFrame:
    rows, cursor = [], None
    while True:
        params = dict(closed="true", limit=100, volume_num_min=VOLUME_MIN,
                      end_date_min=END_MIN, end_date_max=END_MAX)
        if cursor:
            params["after_cursor"] = cursor
        page = get_json(f"{GAMMA}/markets/keyset", params)
        for m in page.get("markets", []):
            ev = (m.get("events") or [{}])[0]
            prices = re.findall(r"[\d.]+", m.get("outcomePrices") or "")
            rows.append(dict(
                condition_id=m.get("conditionId"), market_id=str(m.get("id")),
                question=m.get("question"), slug=m.get("slug"), leg=m.get("groupItemTitle"),
                event_id=str(ev.get("id")), event_title=ev.get("title"), event_slug=ev.get("slug"),
                neg_risk=bool(m.get("negRisk")), volume_usd=m.get("volumeNum"),
                end_date=m.get("endDate"), closed_time=m.get("closedTime"),
                resolution_p0=float(prices[0]) if prices else np.nan))
        cursor = page.get("next_cursor")
        if not page.get("markets") or not cursor:
            break
    df = pd.DataFrame(rows)
    for c in ("end_date", "closed_time"):
        df[c] = pd.to_datetime(df[c], utc=True, errors="coerce", format="mixed")
    df["category"] = [guess_category(q, s, e) for q, s, e in zip(df.question, df.slug, df.event_slug)]
    sporty = df.event_title.fillna("").str.contains(
        r"League|Cup\b|Championship|Grand Prix|Open\b|Series|Super Bowl|Ballon|MVP|Stanley|Finals|Masters|Wimbledon|Major\b|IEM\b", regex=True)
    keep = (df.neg_risk & df.condition_id.notna() & df.resolution_p0.isin([0.0, 1.0])
            & (df.category != "sports") & ~sporty & df.leg.map(_searchable))
    df = df[keep].sort_values("volume_usd", ascending=False)
    df = df.groupby("event_id").head(MAX_PER_EVENT).head(MAX_MARKETS).reset_index(drop=True)
    df["query"] = [news_query(l, t) for l, t in zip(df.leg, df.event_title)]
    CACHE.mkdir(exist_ok=True)
    df.to_parquet(CACHE / "universe.parquet", index=False)
    print(f"{len(df)} legs in {df.event_id.nunique()} events; categories: "
          f"{df.category.value_counts().to_dict()}")
    print(df[["leg", "event_title", "query"]].head(15).to_string(index=False))
    return df


# --- trades and shocks ---------------------------------------------------------------

def stage_trades() -> None:
    uni = pd.read_parquet(CACHE / "universe.parquet")
    TRADES.mkdir(parents=True, exist_ok=True)
    cfg = FetchConfig(max_pages=MAX_TRADE_PAGES)
    t0 = time.time()
    todo = [c for c in uni.condition_id if not (TRADES / f"{c}.parquet").exists()]

    def one(cid: str) -> None:
        try:
            raw, _ = fetch_trades_raw(cid, cfg)
            tmp = TRADES / f"{cid}.tmp"
            normalise(raw).to_parquet(tmp, index=False)
            tmp.rename(TRADES / f"{cid}.parquet")   # atomic: no half-written files if interrupted
        except Exception as e:  # keep going; one bad market shouldn't stop the pull
            print(f"  {cid}: {e}", flush=True)

    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(4) as pool:
        for i, _ in enumerate(pool.map(one, todo)):
            if i % 10 == 0:
                print(f"  {i + 1}/{len(todo)} legs, {time.time() - t0:.0f}s", flush=True)


def stage_shocks() -> pd.DataFrame:
    uni = pd.read_parquet(CACHE / "universe.parquet")
    scfg, ex = ShockConfig(), ExecConfig()
    out = []
    for m in uni.to_dict("records"):
        path = TRADES / f"{m['condition_id']}.parquet"
        if not path.exists():
            continue
        tr = pd.read_parquet(path)
        if len(tr) < 50:
            continue
        bars = make_bars(tr, ex=ex)
        end_min = int(m["end_date"].timestamp() // 60) if pd.notna(m["end_date"]) else None
        shocks, _ = detect_shocks(bars, dict(m, end_minute=end_min, category_guess=m["category"]), scfg)
        p = bars["p"]
        for s in shocks:
            t = s["t0_minute"]
            for h in (60, 360):   # signed reversal after detection, in pp (+ = gave the move back)
                s[f"rev_{h}"] = -s["direction"] * (p.get(t + h, np.nan) - s["p0"]) * 100 \
                    if t + h <= p.index[-1] else np.nan
            s.update(leg=m["leg"], query=news_query(m["leg"], m["event_title"]), event_title=m["event_title"])
            # did the shock point toward the eventual outcome? (ex post label)
            s["toward_outcome"] = bool((m["resolution_p0"] - s["p_pre"]) * s["direction"] > 0)
            s["trade_span_start"] = pd.Timestamp(int(p.index[0]) * 60, unit="s", tz="UTC")
            out.append(s)
    df = pd.DataFrame(out)
    df["start"] = pd.to_datetime(df.start_minute * 60, unit="s", utc=True)
    young = df.start < df.trade_span_start + pd.Timedelta(days=2)  # opening price discovery, not a shock
    print(f"dropped {int(young.sum())} shocks in a leg's first 2 days of trading")
    df = df[~young].reset_index(drop=True)
    df.to_parquet(CACHE / "shocks.parquet", index=False)
    print(f"{len(df)} shocks on {df.condition_id.nunique()} legs in {df.event_id.nunique()} events")
    return df


# --- news ----------------------------------------------------------------------------

def _rss(query: str, day_lo: pd.Timestamp, day_hi: pd.Timestamp) -> tuple[list, int]:
    """(ts, title, precise) per item. Google's after:/before: are US-Pacific dates; items
    older than ~a week come back date-only, stamped at Pacific midnight (precise=False)."""
    query = unicodedata.normalize("NFKD", query).encode("ascii", "ignore").decode()  # wider match
    q = f"{query} after:{day_lo:%Y-%m-%d} before:{day_hi:%Y-%m-%d}"
    url = ("https://news.google.com/rss/search?q=" + urllib.parse.quote_plus(q)
           + "&hl=en-US&gl=US&ceid=US:en")
    items = []
    for attempt in range(3):  # Google sometimes serves an empty feed; retry before believing it
        # curl, because this Python build lacks CA certificates
        body = subprocess.run(["curl", "-s", "-m", "40", "-A", "Mozilla/5.0 (research prototype)", url],
                              capture_output=True, text=True).stdout
        items = re.findall(r"<item>.*?<title>(.*?)</title>.*?<pubDate>(.*?)</pubDate>", body, re.S)
        if items:
            break
        time.sleep(4 * (attempt + 1))
    out = []
    for title, date in items:
        ts = pd.Timestamp(email.utils.parsedate_to_datetime(date)).tz_convert("UTC")
        local = ts.tz_convert(PACIFIC)
        precise = not (local.hour == 0 and local.minute == 0 and local.second == 0)
        out.append((ts, re.sub(r"<.*?>|&\w+;", " ", title), precise))
    return out, len(items)


def _fold(s: str) -> str:
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()


def _names_leg(title: str, leg: str) -> bool:
    t = _fold(title)
    return any(re.search(rf"\b{re.escape(_fold(k))}\b", t) for k in name_keys(leg))


def pacific_day(ts: pd.Timestamp) -> pd.Timestamp:
    return ts.tz_convert(PACIFIC).normalize().tz_localize(None)


def _articles_around(query: str, leg: str, day: pd.Timestamp, tag: str) -> tuple[pd.DataFrame, int]:
    """Headlines dated day - BASE_DAYS .. day + 1 (Pacific dates), plus the raw item count."""
    path, meta = NEWS / f"{tag}.parquet", NEWS / f"{tag}.json"
    if path.exists() and meta.exists():
        return pd.read_parquet(path), json.loads(meta.read_text())["n_raw"]
    items, n_raw = _rss(query, day - pd.Timedelta(days=BASE_DAYS + 1), day + pd.Timedelta(days=1))
    df = pd.DataFrame(items, columns=["ts", "title", "precise"])
    df["names_leg"] = df["title"].map(lambda t: _names_leg(t, leg)).astype(bool) if len(df) else []
    NEWS.mkdir(parents=True, exist_ok=True)
    df.to_parquet(path, index=False)
    meta.write_text(json.dumps({"n_raw": n_raw, "query": query}))
    time.sleep(1.5)  # be polite
    return df, n_raw


def news_features(arts: pd.DataFrame, n_raw: int, start: pd.Timestamp, t0: pd.Timestamp) -> dict:
    """Day level: articles naming the leg on the shock's day and the next, vs the BASE_DAYS before.

    n_raw = 0 means the search returned nothing at all: coverage unknown, not 'no news'.
    Hour level (only where stamps are precise, i.e. the last ~week): first article vs shock start.
    """
    a = arts[arts.names_leg] if len(arts) else arts
    day = pacific_day(start)
    days = (a.ts.map(pacific_day) - day).dt.days if len(a) else pd.Series(dtype=float)
    n_event = int(days.between(0, 1).sum())
    base = float(days.between(-BASE_DAYS, -1).sum()) / BASE_DAYS
    ratio = (n_event / 2) / max(base, 0.5)          # floor: half an article a day
    out = dict(n_raw=n_raw, covered=n_raw > 0, saturated=n_raw >= 100, n_articles=len(a),
               n_event_days=n_event, base_per_day=base, spike_ratio=ratio,
               news_day=bool(n_event >= SPIKE_MIN and ratio >= SPIKE_RATIO))
    p = a[a.precise] if len(a) else a
    out["precise_share"] = float(arts.precise.mean()) if len(arts) else np.nan
    if len(p) and out["precise_share"] > 0.8:
        rel = ((p.ts - start) / pd.Timedelta(hours=1)).to_numpy()
        dur = (t0 - start) / pd.Timedelta(hours=1)
        near = rel[(rel >= -NEAR_H) & (rel <= dur + NEAR_H)]
        out.update(news_near=bool(len(near)), first_lag_h=float(near.min()) if len(near) else np.nan)
    else:
        out.update(news_near=np.nan, first_lag_h=np.nan)
    return out


def stage_news(placebo: bool = False) -> pd.DataFrame:
    sh = pd.read_parquet(CACHE / "shocks.parquet")
    rows = []
    for i, s in enumerate(sh.to_dict("records")):
        start, t0 = s["start"], s["t0"]
        if placebo:
            # same leg, a random time 2-10 days away, not within 2 days of any shock on that leg
            others = sh.loc[sh.condition_id == s["condition_id"], "start"]
            cand = None
            for _ in range(50):
                off = pd.Timedelta(hours=float(RNG.uniform(48, 240))) * RNG.choice([-1, 1])
                c = start + off
                if (c >= s["trade_span_start"] + pd.Timedelta(days=BASE_DAYS)
                        and (abs(others - c) > pd.Timedelta(days=2)).all()):
                    cand = c
                    break
            if cand is None:
                continue
            t0, start = cand + (t0 - start), cand
        tag = f"{'P_' if placebo else ''}{s['shock_id']}"
        arts, n_raw = _articles_around(s["query"], s["leg"], pacific_day(start), tag)
        rows.append(dict(shock_id=s["shock_id"], **news_features(arts, n_raw, start, t0)))
        if i % 25 == 0:
            print(f"  {i + 1}/{len(sh)}", flush=True)
    out = pd.DataFrame(rows)
    out.to_parquet(CACHE / f"{'placebo' if placebo else 'news'}.parquet", index=False)
    return out


# --- analysis ------------------------------------------------------------------------

def clustered_mean(x: pd.Series, groups: pd.Series) -> tuple[float, float, int]:
    """Mean, event-clustered standard error, n."""
    ok = x.notna()
    x, g = x[ok], groups[ok]
    if len(x) < 2:
        return float(x.mean()) if len(x) else np.nan, np.nan, len(x)
    m = x.mean()
    sums = (x - m).groupby(g).sum()
    G = len(sums)
    se = np.sqrt(G / max(G - 1, 1) * (sums ** 2).sum()) / len(x)
    return float(m), float(se), len(x)


def stage_analyze() -> None:
    sh = pd.read_parquet(CACHE / "shocks.parquet")
    df = sh.merge(pd.read_parquet(CACHE / "news.parquet"), on="shock_id")
    pl = pd.read_parquet(CACHE / "placebo.parquet") if (CACHE / "placebo.parquet").exists() else None
    pd.set_option("display.width", 160)

    print(f"shocks: {len(df)}; dropped {int((~df.covered).sum())} whose news search returned nothing")
    df = df[df.covered]
    if pl is not None:
        pl = pl[pl.covered]
    print(f"analysed: {len(df)} on {df.condition_id.nunique()} legs, {df.event_id.nunique()} events")
    print(f"searches at the 100-item cap: {df.saturated.mean():.0%}; "
          f"median leg-naming articles per 9-day window: {df.n_articles.median():.0f}\n")

    def group_row(name, g):
        r = {"group": name, "shocks": len(g), "events": g.event_id.nunique()}
        for h in (60, 360):
            m, se, n = clustered_mean(g[f"rev_{h}"], g.event_id)
            r[f"rev_{h}m"] = round(m, 2)
            r[f"t_{h}m"] = round(m / se, 2) if se and np.isfinite(se) and se > 0 else np.nan
        r["toward_outcome"] = f"{g.toward_outcome.mean():.0%}"
        r["size_pp"] = round(g.magnitude.mean() * 100, 1)
        return r

    print("1. Do shocks land on news days more than random days on the same leg?")
    print(f"   news day = >= {SPIKE_MIN} leg-naming articles on the shock day + next, and >= "
          f"{SPIKE_RATIO:.0f}x the daily rate of the {BASE_DAYS} days before")
    print(f"   shocks:          {df.news_day.mean():.0%} on a news day   "
          f"(median spike ratio {df.spike_ratio.median():.2f})")
    if pl is not None:
        print(f"   placebo days:    {pl.news_day.mean():.0%} on a news day   "
              f"(median spike ratio {pl.spike_ratio.median():.2f}, n={len(pl)})")
    print()

    print("2. Reversal after detection (pp of probability; + = shock given back), event-clustered t")
    rows = [group_row("news day", df[df.news_day]), group_row("quiet day", df[~df.news_day]),
            group_row("all", df)]
    print(pd.DataFrame(rows).to_string(index=False))
    a, b = df[df.news_day], df[~df.news_day]
    diff = b.rev_360.mean() - a.rev_360.mean()
    # cluster bootstrap over events for the difference
    ev = df.event_id.unique()
    boots = []
    for _ in range(2000):
        pick = RNG.choice(ev, len(ev))
        d = pd.concat([df[df.event_id == e] for e in pick])
        q, n = d[~d.news_day].rev_360, d[d.news_day].rev_360
        if q.notna().any() and n.notna().any():
            boots.append(q.mean() - n.mean())
    lo, hi = np.nanpercentile(boots, [2.5, 97.5])
    print(f"   quiet minus news at 6h: {diff:+.2f}pp  (95% event-bootstrap CI {lo:+.2f} to {hi:+.2f})\n")

    print("3. Dose-response: 6h reversal by spike-ratio tercile")
    df["tercile"] = pd.qcut(df.spike_ratio.rank(method="first"), 3, labels=["low", "mid", "high"])
    print(pd.DataFrame([group_row(f"spike {t}", g) for t, g in df.groupby("tercile", observed=True)])
          .to_string(index=False))
    print()

    print("4. Size-matched: shocks of 10-15pp only (so news days aren't just bigger moves)")
    m = df[df.magnitude.between(0.10, 0.15)]
    print(pd.DataFrame([group_row("news day", m[m.news_day]), group_row("quiet day", m[~m.news_day])])
          .to_string(index=False))
    print()

    print("5. By category")
    print(df.groupby("category").agg(shocks=("shock_id", "size"), news_day=("news_day", "mean"),
                                     rev_6h=("rev_360", "mean"), toward=("toward_outcome", "mean"))
          .round(2).to_string())

    hp = df[df.news_near.notna()]
    if len(hp):
        print(f"\n6. Hour level (only {len(hp)} shocks recent enough for precise news times)")
        print(hp[["leg", "t0", "magnitude", "news_near", "first_lag_h", "rev_360"]].to_string(index=False))

if __name__ == "__main__":
    stage = sys.argv[1] if len(sys.argv) > 1 else "analyze"
    {"universe": stage_universe, "trades": stage_trades, "shocks": stage_shocks,
     "news": stage_news, "placebo": lambda: stage_news(placebo=True),
     "analyze": stage_analyze}[stage]()
