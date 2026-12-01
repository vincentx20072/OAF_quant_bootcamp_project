"""Shared contract tests. These must pass on main at all times."""
import pandas as pd
import pytest

from fts import schemas, synthetic


@pytest.mark.parametrize("name", sorted(schemas.SCHEMAS))
def test_synthetic_tables_follow_the_contract(ds, name):
    schemas.validate(ds[name], name)


def test_validate_reports_missing_columns(ds):
    with pytest.raises(schemas.SchemaError, match="missing column 'mid'"):
        schemas.validate(ds["prices"].drop(columns="mid"), "prices")


def test_validate_catches_crossed_quotes(ds):
    bad = ds["prices"].copy()
    bad.loc[0, "bid"] = bad.loc[0, "ask"] + 0.05
    with pytest.raises(schemas.SchemaError, match="bid <= mid <= ask"):
        schemas.validate(bad, "prices")


def test_timing_map_only_names_shock_columns():
    assert set(schemas.AVAILABLE_AFTER_TAU_MIN) <= set(schemas.SCHEMAS["shocks"])


def test_available_columns_hide_the_future():
    at5 = schemas.available_columns(5)
    assert "cr_5" in at5 and "cr_15" not in at5 and "cr_60" not in at5
    assert "R" not in schemas.available_columns(10_000)


def test_every_scenario_has_four_legs_summing_to_one(ds):
    first = ds["prices"].groupby("leg_id").first().reset_index()
    first["event_id"] = first["leg_id"].str.rsplit("-", n=1).str[0]
    sums = first.groupby("event_id")["mid"].sum()
    assert sums.between(0.98, 1.02).all(), sums


def test_expected_values_cover_every_scenario():
    assert set(synthetic.EXPECTED) == {f"SYN-{s}" for s in synthetic.SCENARIOS}


def test_config_has_the_shared_sections(cfg):
    for key in ("data", "shock", "coherence", "restoration", "arbitrage", "exhaustion",
                "strategies", "exits", "execution", "evaluation"):
        assert key in cfg, key
