"""P2 acceptance tests: the three synthetic events must produce synthetic.EXPECTED."""
import numpy as np
import pytest

from fts import schemas, synthetic
from fts.signals import core as p2

TOL = 0.1


@pytest.fixture
def shocks(ds, cfg, call):
    out = call(p2.build_shock_table, ds["prices"], ds["trades"], ds["events"], cfg)
    return schemas.validate(out, "shocks")


def test_one_shock_per_event_on_the_right_leg_and_minute(ds, cfg, call):
    found = call(p2.detect_shocks, ds["prices"], ds["events"], cfg)
    assert len(found) == 3, found
    for eid, e in synthetic.EXPECTED.items():
        row = found[found.event_id == eid].iloc[0]
        assert row.leg_id == e["leg_id"]
        assert row.t0 == e["t0"], (eid, row.t0, e["t0"])
        assert row.tau == e["tau"], (eid, row.tau, e["tau"])
        assert row.direction == 1


@pytest.mark.parametrize("col", ["cr_1", "cr_5", "cr_15", "cr_60"])
def test_coherence_ratio_by_horizon(shocks, col):
    for eid, e in synthetic.EXPECTED.items():
        got = shocks.loc[shocks.event_id == eid, col].iloc[0]
        assert abs(got - e[col]) < TOL, (eid, col, got, e[col])


def test_bots_fake_coherence_by_60_minutes_but_not_by_5(shocks):
    arb = shocks[shocks.event_id == "SYN-ARB"].iloc[0]
    assert arb.cr_5 < 0.3 and arb.cr_60 > 0.7


def test_restoration_share(shocks):
    for eid, e in synthetic.EXPECTED.items():
        got = shocks.loc[shocks.event_id == eid, "R"].iloc[0]
        if np.isnan(e["R"]):
            assert np.isnan(got), (eid, got)  # the event sum never moved
        else:
            assert abs(got - e["R"]) < TOL, (eid, got, e["R"])


def test_arb_bundles_find_only_the_arb_wallet(ds, cfg, call):
    b = call(p2.arb_bundles, ds["trades"], ds["events"], cfg)
    assert set(b["wallet"]) == {synthetic.ARB_WALLET}
    assert (b["event_id"] == "SYN-ARB").all()


def test_arb_share_and_flow_coherence(shocks):
    arb = shocks[shocks.event_id == "SYN-ARB"].iloc[0]
    assert arb.arb_share_60 > 0.5
    assert arb.fc_60 < 0.3  # with the bots removed, nobody agreed with the shock
    news = shocks[shocks.event_id == "SYN-NEWS"].iloc[0]
    assert news.arb_share_60 == 0 and news.fc_60 > 0.7


def test_no_future_columns_leak_into_detection(ds, cfg, call):
    found = call(p2.detect_shocks, ds["prices"], ds["events"], cfg)
    assert not {"R", "t_pk", "t_end", "cr_15", "cr_60"} & set(found.columns)
