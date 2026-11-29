"""Corrected strategy variants (weather), pre-declared, evaluated on train and test, gross and net.

V0  A            fade immediately (baseline)
V1  C            original exhaustion rule
V2  C-peak       exhaustion only while the price is still near its peak (<= 25% of the shock retraced)
V3  C-flow-peak  taker flow flips against the shock while the price is still near its peak
V4  A, not-D     fade only shocks D would REJECT (relative price impact below the train threshold)
V5  A, not-E     fade only shocks E would REJECT (sibling buckets already confirmed the move)
V6  A, off-clock fade only shocks that start outside scheduled information windows:
                 - forecast-model release windows (UTC, approximate): GFS 03:30-04:45, 09:30-10:45, 15:30-16:45,
                   21:30-22:45; ECMWF 06:00-07:30, 18:00-19:30
                 - on the measurement day, the local hours the extreme is being set:
                   highest-temp markets 09:00-18:00 local, lowest-temp markets 00:00-09:00 local

    python scripts/corrections.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from fading.backtest import run_strategy  # noqa: E402
from fading.config import RESULTS, make_config, paths  # noqa: E402
from fading.metrics import cluster_t  # noqa: E402
from fading.siblings import confirmation  # noqa: E402
from fading.strategies import signal_A, signal_C  # noqa: E402
from fading.weather import CITY_TZ  # noqa: E402
from scripts.run_backtest import load_windows, split_shocks  # noqa: E402

MODEL_WINDOWS_UTC = [(3.5, 4.75), (9.5, 10.75), (15.5, 16.75), (21.5, 22.75), (6.0, 7.5), (18.0, 19.5)]


def make_c_peak(max_retrace=0.25, mode="absorption"):
    def sig(w, shock, cfg):
        base = shock["base_usd_per_min"]
        if not np.isfinite(base) or base <= 0:
            return None
        d, W, mag = shock["direction"], cfg.c_window_min, shock["magnitude"]
        hi = min(cfg.c_max_wait_min, w.last)
        cu = np.r_[0.0, np.cumsum(w.usd)]
        cf = np.r_[0.0, np.cumsum((w.buy - w.sell) * d)]
        need = cfg.c_vol_mult * base * W
        for t in range(W, hi + 1):
            peak = (w.p[:t + 1] * d).max()
            if (peak - w.p[t] * d) > max_retrace * mag:      # bounce already under way -> too late
                return None
            if cu[t + 1] - cu[t + 1 - W] < need:
                continue
            if mode == "absorption":
                seg = w.p[t - W:t + 1] * d
                if seg.max() - seg[0] <= cfg.c_max_extension:
                    return t
            elif cf[t + 1] - cf[t + 1 - W] <= 0:              # flow: net taker pressure no longer with the shock
                return t
        return None
    return sig


def on_info_clock(sh: pd.DataFrame, markets: pd.DataFrame) -> pd.Series:
    kind = sh["condition_id"].map(markets.set_index("condition_id")["temp_kind"])
    start = pd.to_datetime(sh["start_minute"] * 60, unit="s", utc=True)
    h = start.dt.hour + start.dt.minute / 60
    model = pd.Series(False, index=sh.index)
    for a, b in MODEL_WINDOWS_UTC:
        model |= (h >= a) & (h < b)
    local_h = pd.Series([s.tz_convert(CITY_TZ[c]).hour if c in CITY_TZ else np.nan
                         for s, c in zip(start, sh["city"])], index=sh.index)
    meas = sh["phase"].eq("measurement_day")
    obs = meas & (((kind == "highest") & local_h.between(9, 17)) | ((kind == "lowest") & local_h.between(0, 8)))
    return model | obs


def evaluate(name, sig, sub, windows, cfg_net, cfg_gross):
    out = {}
    for label, cfg in (("net", cfg_net), ("gross", cfg_gross)):
        tr = run_strategy(name, sig, sub, windows, cfg.strategy, cfg.execution, cfg.exits)
        if tr.empty:
            continue
        tr = tr.merge(sub[["shock_id", "split", "event_id"]], on="shock_id")
        for sp in ("train", "test"):
            x = tr[tr.split == sp]
            out[(sp, f"{label}_pp")] = 100 * x.pnl_per_share.mean() if len(x) else np.nan
            if label == "net":
                out[(sp, "n")] = len(x)
                out[(sp, "win")] = (x.pnl_per_share > 0).mean() if len(x) else np.nan
                out[(sp, "t_cl")] = cluster_t(x.pnl_per_share.values, x.event_id.values) if len(x) > 5 else np.nan
    return out


def main():
    P = paths("weather")
    cfg_net = make_config("weather")
    cfg_gross = make_config("weather")
    cfg_gross.execution.min_spread = cfg_gross.execution.max_spread = 0.0
    cfg_gross.execution.fee_rate = 0.0
    sh = pd.read_parquet(P["shocks"])
    sh["split"] = split_shocks(sh, cfg_net.split.split_date)
    sh = sh[sh.split.isin(["train", "test"])]
    windows = load_windows(sh, P["windows"])
    markets = pd.read_parquet(P["markets"])

    d_thr = sh.loc[sh.split == "train", "rel_impact"].quantile(cfg_net.strategy.d_impact_quantile)
    conf0 = pd.Series({r["shock_id"]: confirmation(r, windows[r["shock_id"]].sib_sum[0],
                                                   windows[r["shock_id"]].sib_maxabs[0])
                       for r in sh.to_dict("records") if r["n_sib"] > 0})
    sh["conf0"] = sh["shock_id"].map(conf0)
    sh["on_clock"] = on_info_clock(sh, markets)

    variants = [
        ("V0 A (baseline)", signal_A, sh),
        ("V1 C (original)", signal_C, sh),
        ("V2 C-peak", make_c_peak(0.25, "absorption"), sh),
        ("V3 C-flow-peak", make_c_peak(0.25, "flow"), sh),
        ("V4 A, not-D (low impact)", signal_A, sh[sh.rel_impact < d_thr]),
        ("V5 A, not-E (confirmed)", signal_A, sh[sh.conf0 >= cfg_net.strategy.e_max_confirmation]),
        ("V6 A, off info-clock", signal_A, sh[~sh.on_clock]),
        ("   (contrast: A, on info-clock)", signal_A, sh[sh.on_clock]),
    ]
    rows = []
    for name, sig, sub in variants:
        r = evaluate(name, sig, sub, windows, cfg_net, cfg_gross)
        rows.append(pd.Series(r, name=name))
    df = pd.DataFrame(rows)
    df.columns = pd.MultiIndex.from_tuples(df.columns)
    df = df[[(s, c) for s in ("train", "test") for c in ("n", "gross_pp", "net_pp", "win", "t_cl") if (s, c) in df]]
    pd.set_option("display.width", 220)
    print(f"Weather, 6h hold. net = estimated spread + 1% fee. On info-clock share of shocks: {sh.on_clock.mean():.0%}")
    print(df.round(2).to_string())
    df.to_csv(RESULTS / "weather_corrections.csv")


if __name__ == "__main__":
    main()
