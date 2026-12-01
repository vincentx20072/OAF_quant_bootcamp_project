"""python -m pytest spinoffs/station_clock -q"""
import datetime as dt
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from station_clock import clustered_diff, parse_metar, report_features, station_of  # noqa: E402

TEXT = """station,valid,metar
EGLC,2026-06-01 10:20,EGLC 011020Z AUTO 25008KT 9999 NCD 17/10 Q1017
EGLC,2026-06-01 10:50,EGLC 011050Z AUTO 24007KT 9999 NCD 19/10 Q1017
EGLC,2026-06-01 11:20,EGLC 011120Z AUTO 24007KT 9999 NCD 18/11 Q1017
EGLC,2026-06-01 11:50,EGLC 011150Z AUTO 24007KT 9999 NCD M02/M05 Q1017
"""
OBS = parse_metar(TEXT)
DAY = dt.date(2026, 6, 1)


def at(hhmm):
    return pd.Timestamp(f"2026-06-01 {hhmm}", tz="UTC")


def test_station_from_wunderground_url():
    assert station_of("https://www.wunderground.com/history/daily/gb/london/EGLC") == "EGLC"
    assert station_of("https://example.com/no-code-here") is None
    assert station_of("", "source: https://www.wunderground.com/history/daily/us/ny/new-york-city/KLGA. Rev") == "KLGA"
    assert station_of("https://www.weather.gov/wrh/timeseries?site=eddm") == "EDDM"


def test_parse_temps_including_minus():
    assert OBS["temp_c"].tolist() == [17, 19, 18, -2]


def test_uses_only_reports_strictly_before_onset():
    f = report_features(at("10:50"), OBS, "UTC", DAY, "highest")   # report at 10:50 itself is not yet known
    assert f["mins_since_report"] == 30 and f["report_temp_c"] == 17


def test_after_report_window_and_slot():
    f = report_features(at("11:00"), OBS, "UTC", DAY, "highest")
    assert f["mins_since_report"] == 10 and f["after_report"] and f["slot_min"] == 30


def test_new_extreme_high_and_low():
    assert report_features(at("11:00"), OBS, "UTC", DAY, "highest")["new_extreme"]       # 19 > 17
    assert not report_features(at("11:30"), OBS, "UTC", DAY, "highest")["new_extreme"]   # 18 < 19
    assert report_features(at("11:55"), OBS, "UTC", DAY, "lowest")["new_extreme"]        # -2 < 17
    assert not report_features(at("10:30"), OBS, "UTC", DAY, "highest")["new_extreme"]   # first report of day


def test_clustered_diff_recovers_difference():
    rng = np.random.default_rng(0)
    d = np.r_[np.zeros(200), np.ones(200)]
    y = 1.0 + 2.0 * d + rng.normal(0, 0.1, 400)
    b, t = clustered_diff(y, d, np.arange(400) % 40)
    assert abs(b - 2.0) < 0.05 and t > 20
