"""Offline tests for live.py:  pytest -q spinoffs/live_books"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import live  # noqa: E402


def _book(bids, asks, ltp="0.5"):
    # API order: bids ascending, asks descending (best last); book_row must not rely on it
    return dict(market="c1", asset_id="t1", timestamp="1700000000000", tick_size="0.01", last_trade_price=ltp,
                bids=[{"price": str(p), "size": str(s)} for p, s in sorted(bids)],
                asks=[{"price": str(p), "size": str(s)} for p, s in sorted(asks, reverse=True)])


def test_book_row_touch_depth_and_walk():
    r = live.book_row(_book([(0.48, 50), (0.47, 100), (0.40, 1000)], [(0.50, 60), (0.52, 100), (0.60, 5)]), 123)
    assert (r["best_bid"], r["best_ask"]) == (0.48, 0.50)
    assert r["bid_depth_2c"] == 150 and r["ask_depth_2c"] == 160
    assert r["buy100"] == pytest.approx((60 * 0.50 + 40 * 0.52) / 100)
    assert r["sell100"] == pytest.approx((50 * 0.48 + 50 * 0.47) / 100)
    assert np.isnan(r["buy1000"])                       # only 165 contracts offered
    assert r["ltp"] == 0.5 and r["ts"] == 123


def test_book_row_empty_side():
    r = live.book_row(_book([], [(0.5, 10)], ltp=""), 1)
    assert np.isnan(r["best_bid"]) and r["bid_depth_2c"] == 0 and np.isnan(r["ltp"])


def test_trigger_fires_on_hour_range_only():
    t = live.Trigger(window_min=60, threshold=0.06)
    assert not t.update("a", 0, 0.50, 0.50)
    assert not t.update("a", 30, 0.54, 0.55)
    assert t.update("a", 59, 0.50, 0.565)              # last trade ranged 6.5pp within the hour
    t2 = live.Trigger(window_min=60, threshold=0.06)
    t2.update("b", 0, 0.40, np.nan)
    assert not t2.update("b", 61, 0.47, np.nan)          # the 0.40 print fell out of the window


def _trades_with_shock(t_shock_min, base=0.30, jump=0.15, n_pre=200):
    """Raw Data API rows: a quiet market at `base`, then a burst of YES buys to base + jump."""
    rows, ts0 = [], (t_shock_min - n_pre) * 60
    for i in range(n_pre):                                  # alternate buys/sells 1c apart: spread est ~1c
        side, px = ("BUY", base + 0.005) if i % 2 else ("SELL", base - 0.005)
        rows.append(dict(timestamp=ts0 + i * 60, side=side, outcome_index=0, price=px, size=100,
                         token_id="t", transaction_hash=f"h{i}"))
    for j in range(10):                                     # the shock: 10 buys in 10 minutes
        rows.append(dict(timestamp=(t_shock_min - 9 + j) * 60 + 5, side="BUY", outcome_index=0,
                         price=base + jump * (j + 1) / 10, size=500, token_id="t", transaction_hash=f"s{j}"))
    return pd.DataFrame(rows)


META = dict(condition_id="c1", market_id="m1", event_id="e1", category_guess="politics", question="q",
            end_minute=None, resolution_p0=np.nan, event_end=None)


def test_detect_new_finds_shock_and_respects_bounds():
    t = 30_000_000
    tr = _trades_with_shock(t)
    out = live.detect_new(tr, META, now_minute=t + 2, min_t0=0)
    assert len(out) == 1
    s = out[0]
    assert s["direction"] == 1 and s["t0_minute"] <= t
    assert 0.01 <= s["est_spread_det"] <= 0.10
    # not yet complete: the detection minute is "now"
    assert live.detect_new(tr, META, now_minute=s["t0_minute"], min_t0=0) == []
    # before the recording window / inside cooldown
    assert live.detect_new(tr, META, now_minute=t + 2, min_t0=s["t0_minute"] + 1) == []


def test_detect_new_ignores_future_trades():
    """Trades in or after the current minute must not change what is detected (no look-ahead)."""
    t = 30_000_000
    tr = _trades_with_shock(t)
    later = pd.DataFrame([dict(timestamp=(t + 3) * 60 + 1, side="SELL", outcome_index=0, price=0.01, size=1e6,
                               token_id="t", transaction_hash="x")])
    a = live.detect_new(tr, META, t + 3, 0)
    b = live.detect_new(pd.concat([tr, later], ignore_index=True), META, t + 3, 0)
    assert [x["shock_id"] for x in a] == [x["shock_id"] for x in b]
    assert a[0]["est_spread_det"] == b[0]["est_spread_det"]


def _snap(ts, bid, ask, sell100=None, buy100=None):
    return pd.Series(dict(ts=ts, best_bid=bid, best_ask=ask, sell100=sell100 or bid, buy100=buy100 or ask))


def test_paper_trade_down_shock_buys_yes_at_ask():
    p = live.paper_trade(-1, _snap(0, 0.40, 0.42, buy100=0.43), _snap(1, 0.45, 0.46, sell100=0.44), 0.0, "100")
    assert p["entry_px"] == pytest.approx(0.43) and p["exit_px"] == pytest.approx(0.44)
    assert p["pnl"] == pytest.approx(0.01)


def test_paper_trade_up_shock_buys_no_and_pays_fees():
    e, x = _snap(0, 0.60, 0.62), _snap(1, 0.55, 0.57)
    p = live.paper_trade(+1, e, x, 0.05, "1")
    no_in, no_out = 1 - 0.60, 1 - 0.57
    assert p["entry_px"] == pytest.approx(no_in) and p["exit_px"] == pytest.approx(no_out)
    assert p["pnl"] == pytest.approx(no_out - no_in - 0.05 * no_in * (1 - no_in) - 0.05 * no_out * (1 - no_out))


def test_paper_trade_resolution_settles_without_exit_fee():
    p = live.paper_trade(+1, _snap(0, 0.60, 0.62), None, 0.05, "1", resolution_p0=0.0)   # YES lost: NO pays 1
    assert p["exit_px"] == 1.0
    assert p["pnl"] == pytest.approx(1 - 0.40 - 0.05 * 0.40 * 0.60)


def test_snap_at_tolerance():
    b = pd.DataFrame(dict(ts=[100, 160, 900]))
    assert live._snap_at(b, 150)["ts"] == 160
    assert live._snap_at(b, 161) is None                  # next one is 739 s late
    assert live._snap_at(b, 1000) is None


def test_build_universe_rule_flags():
    def m(cid, ev, q, vol, slug="x"):
        return dict(id=cid, conditionId=cid, question=q, slug=slug, events=[dict(id=ev, slug="e", title="E")],
                    outcomes='["Yes","No"]', outcomePrices='["0.5","0.5"]', clobTokenIds=f'["{cid}y","{cid}n"]',
                    startDate="2026-01-01T00:00:00Z", endDate="2027-01-01T00:00:00Z", volumeNum=vol,
                    enableOrderBook=True, acceptingOrders=True, feesEnabled=True,
                    feeSchedule={"rate": 0.05}, feeType="politics_elections_fees")
    raw = [m("a", 1, "Will X win the election?", 3e5), m("b", 1, "Will Y win the election?", 4e5),
           m("c", 2, "Will Z be president?", 3e7),                  # event's largest market > $20M
           m("d", 3, "Will it rain?", 5e5),                         # not politics
           m("e", 4, "Will W win the election?", 1e5)]              # under the volume filter
    u = live.build_universe(raw).set_index("condition_id")
    assert u.loc["a", "rule_universe"] and u.loc["b", "rule_universe"]
    assert not u.loc["c", "rule_universe"] and not u.loc["d", "rule_universe"]
    assert "e" not in u.index
    assert u.loc["a", "fee_rate"] == 0.05 and u.loc["a", "token0"] == "ay"
