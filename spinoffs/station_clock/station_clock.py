"""Station clock: do measurement-day weather shocks between airport reports revert more?

Design and pre-registered primary test: README.md (written before the data was downloaded).

    python spinoffs/station_clock/station_clock.py stations   # resolving station per event (Gamma)
    python spinoffs/station_clock/station_clock.py obs        # METAR times + temps per station (IEM)
    python spinoffs/station_clock/station_clock.py analyze    # features, first stage, tests

Needs the full analysis's weather sample built first (see README).
"""
from __future__ import annotations

import io
import re
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import requests

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
FA = REPO / "full-analysis"
sys.path.insert(0, str(FA))

from fading.api import GAMMA, get_json  # noqa: E402

W = FA / "data" / "weather"
CACHE = HERE / "cache"
OBS = CACHE / "obs"
RESULTS = HERE / "results"

AFTER_MIN = 20                  # pre-registered: onset within 20 min of a report's observation time
HOLD_MIN = 360
IEM = "https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py"
UA = {"User-Agent": "research-client/0.1"}
PACE_S = 6.0
# Station codes as seen in market rules (probed): Wunderground daily-history URLs ending in the ICAO
# code (sometimes followed by "." in older descriptions), and weather.gov time series "?site=eddm".
STATION_RXS = (re.compile(r"wunderground\.com/history/daily/\S*?/([A-Za-z0-9]{4})(?=[./?#\s]|$)"),
               re.compile(r"weather\.gov/\S*?[?&]site=([A-Za-z0-9]{4})(?![A-Za-z0-9])"))
TEMP_RX = re.compile(r"\s(M?\d{2})/(M?\d{2})?\s")


# --- stations ----------------------------------------------------------------------------

def station_of(*texts: str | None) -> str | None:
    """First station code found, trying each text in order (resolutionSource, then description)."""
    for text in texts:
        for rx in STATION_RXS:
            m = rx.search(text or "")
            if m:
                return m.group(1).upper()
    return None


def stage_stations() -> pd.DataFrame:
    """One Gamma lookup per sampled event: its first market's resolutionSource -> ICAO code."""
    sample = pd.read_csv(W / "sample_markets.csv")
    markets = pd.read_parquet(W / "markets.parquet")[["condition_id", "market_id"]]
    first = sample.merge(markets, on="condition_id").drop_duplicates("event_id")
    rows = []
    for r in first.itertuples():
        m = get_json(f"{GAMMA}/markets/{r.market_id}")
        src = m.get("resolutionSource") or ""
        rows.append(dict(event_id=r.event_id, city=r.city, resolution_source=src,
                         station=station_of(src, m.get("description"))))
    df = pd.DataFrame(rows)
    CACHE.mkdir(parents=True, exist_ok=True)
    df.to_parquet(CACHE / "stations.parquet", index=False)
    print(f"{len(df)} events, {df.station.notna().sum()} with a station; "
          f"{df.station.nunique()} stations in {df.city.nunique()} cities")
    multi = df.dropna(subset=["station"]).groupby("city")["station"].nunique()
    if (multi > 1).any():
        print("cities whose station changed over time:", multi[multi > 1].to_dict())
    return df


# --- observations ---------------------------------------------------------------------------

def fetch_iem(station: str, start: pd.Timestamp, end: pd.Timestamp) -> str:
    params = dict(station=station, data="metar", tz="Etc/UTC", format="onlycomma", latlon="no",
                  year1=start.year, month1=start.month, day1=start.day,
                  year2=end.year, month2=end.month, day2=end.day)
    params = list(params.items()) + [("report_type", "3"), ("report_type", "4")]  # routine + special
    delay, last = 30.0, ""
    for _ in range(8):
        try:
            r = requests.get(IEM, params=params, headers=UA, timeout=120)
            if r.status_code == 200 and not r.text.startswith("Too many requests"):
                return r.text
            last = f"{r.status_code}: {r.text[:120]}"
        except requests.RequestException as e:      # timeouts / dropped connections: back off and retry
            last = repr(e)[:160]
        time.sleep(delay)
        delay = min(delay * 2, 600)
    raise RuntimeError(f"IEM {station}: gave up ({last})")


def parse_metar(text: str) -> pd.DataFrame:
    df = pd.read_csv(io.StringIO(text))
    df["valid"] = pd.to_datetime(df["valid"], utc=True)
    temp = df["metar"].astype(str).str.extract(TEMP_RX)[0]
    df["temp_c"] = pd.to_numeric(temp.str.replace("M", "-", regex=False), errors="coerce")
    return df[["station", "valid", "temp_c"]].drop_duplicates("valid").sort_values("valid").reset_index(drop=True)


def stage_obs() -> None:
    st = pd.read_parquet(CACHE / "stations.parquet").dropna(subset=["station"])
    sample = pd.read_csv(W / "sample_markets.csv", parse_dates=["measure_date"])
    span = sample.merge(st[["event_id", "station"]], on="event_id").groupby("station")["measure_date"].agg(["min", "max"])
    OBS.mkdir(parents=True, exist_ok=True)
    for i, (station, r) in enumerate(span.iterrows()):
        out = OBS / f"{station}.parquet"
        if out.exists():
            continue
        text = fetch_iem(station, r["min"] - pd.Timedelta(days=1), r["max"] + pd.Timedelta(days=2))
        obs = parse_metar(text)
        obs.to_parquet(out, index=False)
        print(f"  {i + 1}/{len(span)} {station}: {len(obs)} reports", flush=True)
        time.sleep(PACE_S)


# --- features ------------------------------------------------------------------------------

def report_features(onset: pd.Timestamp, obs: pd.DataFrame, tz: str, measure_date, temp_kind: str) -> dict:
    """Features from reports observed strictly before the onset (no look-ahead), plus the slot length
    to the next report, which is used only for the first-stage null, never as a signal."""
    v = obs["valid"]
    k = int(v.searchsorted(onset, side="left")) - 1
    if k < 0:
        return dict(mins_since_report=np.nan)
    last = obs.iloc[k]
    mins = (onset - last["valid"]).total_seconds() / 60
    nxt = obs["valid"].iloc[k + 1] if k + 1 < len(obs) else pd.NaT
    slot = (nxt - last["valid"]).total_seconds() / 60 if pd.notna(nxt) else np.nan
    local_day = v.dt.tz_convert(tz).dt.date
    same_day = obs[(local_day == measure_date) & (v < last["valid"])]["temp_c"].dropna()
    t = last["temp_c"]
    new_ext = False
    if pd.notna(t) and len(same_day) and local_day.iloc[k] == measure_date:
        new_ext = bool(t > same_day.max()) if temp_kind == "highest" else bool(t < same_day.min())
    return dict(mins_since_report=mins, slot_min=slot, after_report=mins < AFTER_MIN, new_extreme=new_ext,
                report_temp_c=t)


def clustered_diff(y: np.ndarray, d: np.ndarray, g: np.ndarray) -> tuple[float, float]:
    """OLS y = a + b*d with event-clustered SEs. Returns (b, t)."""
    X = np.column_stack([np.ones_like(y), d.astype(float)])
    XtX_inv = np.linalg.inv(X.T @ X)
    beta = XtX_inv @ X.T @ y
    u = y - X @ beta
    meat = np.zeros((2, 2))
    groups = pd.unique(g)
    for grp in groups:
        s = (X[g == grp] * u[g == grp, None]).sum(0)
        meat += np.outer(s, s)
    G, n = len(groups), len(y)
    V = XtX_inv @ meat @ XtX_inv * G / (G - 1) * (n - 1) / (n - 2)
    return float(beta[1]), float(beta[1] / np.sqrt(V[1, 1]))


def stage_analyze() -> None:
    from fading.backtest import run_strategy
    from fading.config import make_config
    from fading.strategies import signal_A
    sys.path.insert(0, str(FA / "scripts"))
    from run_backtest import load_windows

    sh = pd.read_parquet(W / "shocks.parquet")
    n_all = len(sh)
    sample = pd.read_csv(W / "sample_markets.csv", parse_dates=["measure_date"])
    meta = pd.read_parquet(W / "markets.parquet")[["condition_id", "tz", "temp_kind"]].drop_duplicates("condition_id")
    sh = sh.merge(sample[["condition_id", "measure_date"]], on="condition_id", how="left", suffixes=("", "_s"))
    sh = sh.merge(meta, on="condition_id", how="left", suffixes=("", "_m"))
    st = pd.read_parquet(CACHE / "stations.parquet")[["event_id", "station"]]
    sh["event_id"] = sh["event_id"].astype(str)
    st["event_id"] = st["event_id"].astype(str)
    sh = sh.merge(st, on="event_id", how="left")
    md = sh[sh["phase"] == "measurement_day"].copy()
    print(f"{n_all} weather shocks; {len(md)} on the measurement day; "
          f"{md.station.notna().sum()} with a station; events {md.event_id.nunique()}")

    feats = []
    obs_cache: dict[str, pd.DataFrame] = {}
    for s in md.to_dict("records"):
        f = dict(shock_id=s["shock_id"])
        stn = s["station"]
        if isinstance(stn, str) and (OBS / f"{stn}.parquet").exists():
            obs = obs_cache.setdefault(stn, pd.read_parquet(OBS / f"{stn}.parquet"))
            onset = pd.Timestamp(int(s["start_minute"]) * 60, unit="s", tz="UTC")
            mdate = pd.Timestamp(s["measure_date"]).date()
            f.update(report_features(onset, obs, s["tz"], mdate, s["temp_kind"]))
        feats.append(f)
    md = md.merge(pd.DataFrame(feats), on="shock_id", how="left")

    cfg = make_config("weather")
    windows = load_windows(md, W / "windows")
    a = run_strategy("A", signal_A, md, windows, cfg.strategy, cfg.execution, cfg.exits)
    md = md.merge(a[["shock_id", "pnl_per_share"]], on="shock_id", how="left")
    rev = {}
    for s in md.to_dict("records"):
        w = windows[s["shock_id"]]
        if HOLD_MIN <= w.last:
            p_end = w.p[HOLD_MIN]
        elif s.get("window_hits_close") and np.isfinite(s.get("resolution_p0", np.nan)):
            p_end = s["resolution_p0"]
        else:
            p_end = w.p[w.last]
        rev[s["shock_id"]] = -s["direction"] * (p_end - s["p0"]) * 100
    md["rev_360"] = md["shock_id"].map(rev)

    RESULTS.mkdir(parents=True, exist_ok=True)
    keep = ["shock_id", "event_id", "city", "station", "temp_kind", "t0", "start_minute", "direction",
            "magnitude", "mins_since_report", "slot_min", "after_report", "new_extreme", "rev_360", "pnl_per_share"]
    d = md.dropna(subset=["mins_since_report", "rev_360"]).copy()
    d[[c for c in keep if c in d]].to_csv(RESULTS / "shocks_features.csv", index=False)
    print(f"analysable: {len(d)} shocks in {d.event_id.nunique()} events, {d.station.nunique()} stations\n")

    # First stage: do onsets cluster right after reports, beyond what the slot lengths imply?
    slot = d["slot_min"].clip(lower=1)
    expected = (np.minimum(AFTER_MIN, slot) / slot).mean()
    observed = d["after_report"].mean()
    print(f"FIRST STAGE: onset within {AFTER_MIN} min after a report: observed {observed:.1%}, "
          f"expected if unrelated {expected:.1%} (n={len(d)})")
    bins = pd.cut(d["mins_since_report"], [0, 5, 10, 15, 20, 30, 45, 60, 1e9], right=False)
    print(d.groupby(bins, observed=True).agg(shocks=("rev_360", "size"), rev_360_c=("rev_360", "mean"),
                                             A_net_c=("pnl_per_share", lambda x: x.mean() * 100)).round(2).to_string())

    rows = []
    for name, flag in (("after_report", d["after_report"].astype(bool)), ("new_extreme", d["new_extreme"].astype(bool))):
        y, g = d["rev_360"].to_numpy(float), d["event_id"].to_numpy()
        b, t = clustered_diff(y, (~flag).to_numpy(), g)   # coefficient = (flag false) minus (flag true)
        for val in (True, False):
            sub = d[flag == val]
            rows.append(dict(split=name, value=val, shocks=len(sub), events=sub.event_id.nunique(),
                             rev_360_c=sub.rev_360.mean(), A_net_c=sub.pnl_per_share.mean() * 100,
                             diff_false_minus_true_c=b, t_clustered=t))
    res = pd.DataFrame(rows)
    res.to_csv(RESULTS / "tests.csv", index=False)
    print("\nPRIMARY: split = after_report; diff = between-report minus after-report rev_360 (cents)")
    print(res.round(3).to_string(index=False))


if __name__ == "__main__":
    {"stations": stage_stations, "obs": stage_obs, "analyze": stage_analyze}[sys.argv[1]]()
