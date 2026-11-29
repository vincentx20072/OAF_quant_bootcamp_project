"""P3's own tests, beyond the acceptance file: guard, mirror symmetry, costs, exits, seal."""
import copy

import numpy as np
import pandas as pd
import pytest

from fts import schemas
from fts.backtest import engine as p3
from fts.backtest import rules


def run(ds, cfg, strategy="A", **kw):
    log = p3.run_strategy(strategy, ds["shocks"], ds["prices"], ds["events"], ds["fees"],
                          ds["spreads"], cfg, **kw)
    return schemas.validate(log, "trades_log")


def row(log, eid):
    return log.set_index("event_id").loc[eid]


# --- look-ahead guard ----------------------------------------------------------------

def test_rule_reading_cr_15_at_five_minutes_is_refused(ds, cfg):
    peeky = rules.Rule(rules.after_onset, lambda s, c: s["cr_15"] < 0.3)
    shock = ds["shocks"].iloc[0]
    with pytest.raises(rules.LookAheadError, match="cr_15"):
        rules.decide_entry("E", shock, cfg, rule=peeky)


def test_restoration_label_is_never_readable(ds, cfg):
    peeky = rules.Rule(rules.fixed_delay, lambda s, c: s["R"] > 0.5)
    with pytest.raises(rules.LookAheadError, match="ex-post"):
        rules.decide_entry("B", ds["shocks"].iloc[0], cfg, rule=peeky)


def test_e_with_a_shorter_delay_than_cr5_fails_loudly(ds, cfg):
    cfg["strategies"]["delay_A5_min"] = 3  # cr_5 not known yet at tau + 3
    with pytest.raises(rules.LookAheadError):
        run(ds, cfg, "E")


def test_missing_cr_5_means_no_e_trade(ds, cfg):
    ds["shocks"].loc[ds["shocks"].event_id == "SYN-NOISE", "cr_5"] = np.nan  # leg reverted
    assert "SYN-NOISE" not in set(run(ds, cfg, "E").event_id)


# --- execution and costs -------------------------------------------------------------

def mirror(ds):
    """Same events with YES and NO swapped: every up-shock becomes a down-shock."""
    ds = copy.deepcopy(ds)
    px = ds["prices"]
    px["mid"], px["bid"], px["ask"] = 1 - px["mid"], 1 - px["ask"], 1 - px["bid"]
    sh = ds["shocks"]
    sh["direction"], sh["p_pre"] = -sh["direction"], 1 - sh["p_pre"]
    return ds


def test_down_shock_buys_yes_and_mirrors_the_up_shock(ds, cfg):
    up, down = run(ds, cfg), run(mirror(ds), cfg)
    assert (down.side == "YES").all()
    assert abs(row(down, "SYN-NOISE").entry_px - 0.59) < 0.01  # YES ask 1 - 0.41
    cols = ["entry_ts", "exit_ts", "exit_reason"]
    pd.testing.assert_frame_equal(up[cols], down[cols])
    np.testing.assert_allclose(up.pnl_pp, down.pnl_pp, atol=1e-9)


def test_cost_multiple_rescales_exactly(ds, cfg):
    """P4 rescales a 1x log as pnl - (m - 1) * costs; that must equal running at m x."""
    a1, a3 = run(ds, cfg, cost_multiple=1.0), run(ds, cfg, cost_multiple=3.0)
    pd.testing.assert_series_equal(a1.exit_ts, a3.exit_ts)
    np.testing.assert_allclose(a3.pnl_pp, a1.pnl_pp - 2 * a1.costs_pp, atol=1e-9)


def test_fees_use_the_rate_in_force(ds, cfg):
    cut = pd.Timestamp("2026-03-03")  # fees switch on from the NEWS day
    ds["fees"] = pd.DataFrame(dict(
        valid_from=[pd.Timestamp("2024-01-01"), cut], valid_to=[cut, pd.Timestamp("2027-01-01")],
        category="politics", fee_rate=[0.0, 0.02]))
    log = run(ds, cfg)
    noise, news = row(log, "SYN-NOISE"), row(log, "SYN-NEWS")
    assert noise.costs_pp == pytest.approx(2.0, abs=1e-6)  # spread only
    fee = 100 * 0.02 * (news.entry_px * (1 - news.entry_px) + news.exit_px * (1 - news.exit_px))
    assert news.costs_pp == pytest.approx(2.0 + fee, abs=1e-6)


def test_unknown_fee_category_fails_loudly(ds, cfg):
    ds["shocks"]["category"] = "sports"
    with pytest.raises(ValueError, match="no fee rate"):
        run(ds, cfg)


def test_missing_book_falls_back_on_the_spreads_table(ds, cfg):
    ds["prices"][["bid", "ask"]] = np.nan
    ds["spreads"]["half_spread"] = 0.02
    t = row(run(ds, cfg), "SYN-NOISE")
    assert t.entry_px == pytest.approx(1 - (0.42 - 0.02), abs=0.005)
    assert t.costs_pp == pytest.approx(4.0, abs=1e-6)


def test_size_is_capped_at_a_quarter_of_the_touch(ds, cfg):
    assert (run(ds, cfg, books=ds["books"])["size"] == 500.0).all()
    assert run(ds, cfg)["size"].isna().all()  # no books given: size unknown


# --- entries -------------------------------------------------------------------------

def test_c_and_f_enter_at_exhaustion(ds, cfg):
    ex = ds["shocks"]["t0"] + pd.Timedelta(minutes=20)
    ds["shocks"]["exhaustion_time"] = ex
    c, f = run(ds, cfg, "C"), run(ds, cfg, "F")
    assert set(c.event_id) == {"SYN-NOISE", "SYN-NEWS", "SYN-ARB"}
    assert (c.entry_ts.values == ex.values).all()
    assert set(f.event_id) == {"SYN-NOISE", "SYN-ARB"}  # cr_5 = 1 for NEWS


def test_b_enters_thirty_minutes_after_detection(ds, cfg):
    t = row(run(ds, cfg, "B"), "SYN-NOISE")
    assert t.entry_ts == ds["shocks"].set_index("event_id").loc["SYN-NOISE", "t0"] + pd.Timedelta(minutes=30)


def test_entry_delay_moves_the_fill_to_the_next_bar(ds, cfg):
    cfg["execution"]["entry_delay_s"] = 30
    t = row(run(ds, cfg), "SYN-NOISE")
    assert t.entry_ts == ds["shocks"].set_index("event_id").loc["SYN-NOISE", "t0"] + pd.Timedelta(minutes=1)


# --- exits ---------------------------------------------------------------------------

def test_stop_when_the_shock_extends(ds, cfg):
    px = ds["prices"]
    leg = "SYN-NEWS-L1"
    later = (px.leg_id == leg) & (px.ts >= pd.Timestamp("2026-03-03 04:00"))
    px.loc[later, ["mid", "bid", "ask"]] += 0.07  # 0.42 -> 0.49, past 0.30 + 1.5 * 0.12 = 0.48
    t = row(run(ds, cfg), "SYN-NEWS")
    assert t.exit_reason == "stop" and t.exit_ts == pd.Timestamp("2026-03-03 04:00")


def test_confirm_when_linked_legs_move_against_the_shocked_leg(ds, cfg):
    t = row(run(ds, cfg), "SYN-ARB")  # bots push the other legs down 9pp after entry
    assert t.exit_reason == "confirm"


def test_resolution_cuts_the_trade_short(ds, cfg):
    end = pd.Timestamp("2026-03-03 05:00")
    ds["events"].loc[ds["events"].event_id == "SYN-NEWS", "end_time"] = end
    t = row(run(ds, cfg), "SYN-NEWS")
    assert t.exit_reason == "resolution" and t.exit_ts <= end


# --- the sealed test period ----------------------------------------------------------

def test_nothing_after_train_end_is_read_while_sealed(ds, cfg):
    cfg["evaluation"]["train_end"] = "2026-03-03 06:00"  # mid-way through the NEWS trade
    log = run(ds, cfg)
    assert set(log.event_id) == {"SYN-NOISE"}  # NEWS would exit after train_end; ARB is after
    assert log.exit_ts.max() <= pd.Timestamp(cfg["evaluation"]["train_end"])


def test_unknown_strategy_is_rejected(ds, cfg):
    with pytest.raises(ValueError, match="unknown strategy"):
        run(ds, cfg, "Z")
