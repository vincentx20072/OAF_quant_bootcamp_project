"""P2's own tests: edge cases the shared acceptance tests don't cover."""
import copy

import numpy as np
import pandas as pd
import pytest

from fts import io, schemas
from fts.signals import core as p2

T0 = pd.Timestamp("2026-05-01 00:00")


def _event(paths: dict[str, np.ndarray], end_hours: float = 72, eid: str = "T") -> tuple:
    """Build events + prices for one neg_risk event from per-leg mid paths (one per minute)."""
    n = len(next(iter(paths.values())))
    ev = pd.DataFrame([dict(event_id=eid, leg_id=f"{eid}-{k}", leg_name=k, neg_risk=True,
                            category="test", end_time=T0 + pd.Timedelta(hours=end_hours))
                       for k in paths])
    rows = [dict(leg_id=f"{eid}-{k}", ts=T0 + pd.Timedelta(minutes=m), mid=float(p[m]),
                 bid=float(p[m]) - 0.01, ask=float(p[m]) + 0.01, source="synthetic")
            for k, p in paths.items() for m in range(n)]
    return ev, pd.DataFrame(rows)


def _no_trades() -> pd.DataFrame:
    return pd.DataFrame({c: pd.Series(dtype="object") for c in schemas.SCHEMAS["trades"]}).astype(
        {"ts": "datetime64[ns]", "price": float, "size": float, "block": "int64"})


@pytest.fixture
def cfg():
    c = copy.deepcopy(io.load_config())
    c["data"]["source"] = "synthetic"
    return c


def _paths(n=400, jump_at=200, jump=0.12, shocked="B"):
    base = {"A": 0.40, "B": 0.30, "C": 0.20, "D": 0.10}
    out = {k: np.full(n, v) for k, v in base.items()}
    out[shocked] = out[shocked] + jump * (np.arange(n) >= jump_at)
    return out


def test_down_shock_is_detected_with_direction_minus_one(cfg):
    ev, px = _event(_paths(jump=-0.12))
    s = p2.detect_shocks(px, ev, cfg)
    assert len(s) == 1 and s.direction.iloc[0] == -1 and s.dp.iloc[0] == pytest.approx(-0.12)


def test_small_move_on_a_cheap_leg_is_not_a_shock(cfg):
    # 4% -> 6.5%: big in log-odds (0.51) but under the 3pp floor
    paths = _paths(jump=0.0)
    paths["D"] = np.where(np.arange(400) >= 200, 0.065, 0.04)
    ev, px = _event(paths)
    assert p2.detect_shocks(px, ev, cfg).empty


def test_cooldown_allows_one_shock_per_leg_per_6h(cfg):
    n = 60 * 10
    p = _paths(n=n, jump=0.0)
    m = np.arange(n)
    p["B"] = 0.30 + 0.12 * (m >= 100) - 0.12 * (m >= 200) + 0.12 * (m >= 300)  # 3 jumps < 6 h
    ev, px = _event(p)
    s = p2.detect_shocks(px, ev, cfg)
    assert len(s) == 1


def test_shock_in_last_48h_before_resolution_is_excluded(cfg):
    ev, px = _event(_paths(), end_hours=40)
    assert p2.detect_shocks(px, ev, cfg).empty


def test_48h_rule_uses_the_scheduled_end_not_the_actual_close(cfg):
    # Settled early by news: closed 40 h after T0 but scheduled for 200 h. A trader at the
    # time could not know about the early close, so the shock must be kept.
    ev, px = _event(_paths(), end_hours=40)
    ev["scheduled_end"] = T0 + pd.Timedelta(hours=200)
    assert len(p2.detect_shocks(px, ev, cfg)) == 1
    # Scheduled to end 40 h after T0 (closed late, as UMA resolution often is): excluded.
    ev, px = _event(_paths(), end_hours=200)
    ev["scheduled_end"] = T0 + pd.Timedelta(hours=40)
    s = p2.detect_shocks(px, ev, cfg)
    assert s.empty


def test_detection_ignores_everything_after_t0(cfg):
    ev, px = _event(_paths())
    a = p2.detect_shocks(px, ev, cfg)
    later = px["ts"] > a.t0.iloc[0]
    px2 = px.copy()
    px2.loc[later, ["mid", "bid", "ask"]] = px2.loc[later, ["mid", "bid", "ask"]] * 0.5
    b = p2.detect_shocks(px2, ev, cfg)
    key = ["leg_id", "t0"]
    pd.testing.assert_frame_equal(a.reset_index(drop=True),
                                  a[key].merge(b, on=key, how="left")[a.columns])


def test_reverted_leg_gives_missing_cr_and_flag(cfg):
    p = _paths()
    p["B"] = np.where((np.arange(400) >= 200) & (np.arange(400) < 203), 0.42, 0.30)  # back by +3
    ev, px = _event(p)
    out = p2.build_shock_table(px, _no_trades(), ev, cfg)
    r = out.iloc[0]
    assert r.reverted_by_5 and np.isnan(r.cr_5)
    assert not r.reverted_by_1 and r.cr_1 == pytest.approx(0.0)


def test_cheap_legs_go_to_tail_move_not_cr(cfg):
    p = _paths()
    p["E"] = np.full(400, 0.02)
    p["A"] = p["A"] - 0.02
    p["E"] = p["E"] - 0.01 * (np.arange(400) >= 200)  # cheap leg moves; must not count in CR
    ev, px = _event(p)
    r = p2.build_shock_table(px, _no_trades(), ev, cfg).iloc[0]
    assert r.cr_5 == pytest.approx(0.0, abs=1e-9)
    assert r.tail_move_5 == pytest.approx(-0.01)


def test_binary_and_non_neg_risk_events_are_out_of_universe(cfg):
    ev, px = _event({"Y": np.full(400, 0.3) + 0.12 * (np.arange(400) >= 200),
                     "N": np.full(400, 0.7) - 0.12 * (np.arange(400) >= 200)})
    assert p2.detect_shocks(px, ev, cfg).empty          # only 2 legs
    ev4, px4 = _event(_paths())
    ev4["neg_risk"] = False
    assert p2.detect_shocks(px4, ev4, cfg).empty


def test_empty_input_gives_a_valid_empty_table(cfg):
    ev, px = _event(_paths(jump=0.0))
    out = p2.build_shock_table(px, _no_trades(), ev, cfg)
    assert out.empty and set(schemas.SCHEMAS["shocks"]) <= set(out.columns)


def test_seal_blocks_real_data_without_train_end_and_filters_after_it(cfg):
    from fts.signals import analysis
    df = pd.DataFrame({"ts": pd.to_datetime(["2026-01-01", "2026-06-01"])})
    real = copy.deepcopy(cfg)
    real["data"]["source"] = "real"
    with pytest.raises(RuntimeError):
        analysis.sealed(df, "ts", real)
    real["evaluation"]["train_end"] = "2026-03-01"
    assert len(analysis.sealed(df, "ts", real)) == 1
    real["evaluation"]["params_locked"] = True
    assert len(analysis.sealed(df, "ts", real)) == 2


def test_analysis_runs_end_to_end_on_synthetic(cfg, tmp_path):
    from fts import synthetic
    from fts.signals import analysis
    r = analysis.run(cfg, save=False)
    assert r["go_no_go"]["valid_cr5"] == 3
    es = analysis.event_study(r["shocks"], synthetic.make_dataset()["prices"], cfg)
    low = es[(es.group == "low") & (es.offset == 360)]["mean"].iloc[0]
    high = es[(es.group == "high") & (es.offset == 360)]["mean"].iloc[0]
    assert low < high  # the incoherent shocks gave back more of their move
    analysis.plot_event_study(es, tmp_path / "es.png")
    analysis.plot_cr_distributions(r["shocks"], tmp_path / "cr.png")
    assert (tmp_path / "es.png").exists() and (tmp_path / "cr.png").exists()
