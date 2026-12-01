"""P3 acceptance tests, run on synthetic prices and the fake shocks table
(so they don't wait for P2)."""
import pandas as pd
import pytest

from fts import schemas
from fts.backtest import engine as p3


def run(call, ds, cfg, strategy, **kw):
    out = call(p3.run_strategy, strategy, ds["shocks"], ds["prices"], ds["events"],
               ds["fees"], ds["spreads"], cfg, **kw)
    return schemas.validate(out, "trades_log")


def by_event(log, eid):
    rows = log[log.event_id == eid]
    return rows.iloc[0] if len(rows) else None


def test_fading_an_up_shock_buys_no_at_one_minus_bid(ds, cfg, call):
    log = run(call, ds, cfg, "A")
    t = by_event(log, "SYN-NOISE")
    assert t.side == "NO"
    assert abs(t.entry_px - 0.59) < 0.01  # YES bid 0.41 at t0 -> NO costs 0.59


def test_noise_shock_pays_and_news_shock_loses(ds, cfg, call):
    log = run(call, ds, cfg, "A")
    assert by_event(log, "SYN-NOISE").pnl_pp > 0
    assert by_event(log, "SYN-NEWS").pnl_pp < 0


def test_noise_trade_exits_at_the_retrace_target(ds, cfg, call):
    log = run(call, ds, cfg, "A")
    assert by_event(log, "SYN-NOISE").exit_reason == "target"


def test_a5_enters_five_minutes_after_onset(ds, cfg, call):
    log = run(call, ds, cfg, "A5")
    t = by_event(log, "SYN-NOISE")
    tau = ds["shocks"].set_index("event_id").loc["SYN-NOISE", "tau"]
    assert t.entry_ts == tau + pd.Timedelta(minutes=5)


def test_e_skips_coherent_shocks(ds, cfg, call):
    log = run(call, ds, cfg, "E")
    assert by_event(log, "SYN-NEWS") is None          # cr_5 = 1: coherent, no trade
    assert by_event(log, "SYN-NOISE") is not None     # cr_5 = 0: fade it


def test_higher_costs_lower_pnl(ds, cfg, call):
    a1 = run(call, ds, cfg, "A", cost_multiple=1.0)
    a3 = run(call, ds, cfg, "A", cost_multiple=3.0)
    assert a3["pnl_pp"].sum() < a1["pnl_pp"].sum()


def test_entry_rule_reading_the_future_is_refused(ds, cfg, call):
    # Without cr_5, E must fail loudly, never fall back on cr_15 / cr_60 / R.
    leaky = ds["shocks"].drop(columns=["cr_5"])
    with pytest.raises((p3.LookAheadError, ValueError, KeyError)):
        call(p3.run_strategy, "E", leaky, ds["prices"], ds["events"],
             ds["fees"], ds["spreads"], cfg)
