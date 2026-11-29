"""P1 acceptance tests. Skipped until the functions exist; your job is to make them pass.
The live-API tasks (D1, D2, D4, D5) can't run offline: check them with a probe
run and the data-quality note instead."""
import pandas as pd

from fts import schemas
from fts.data import pipeline as p1


def test_vwap_mids_follow_contract(ds, call):
    out = call(p1.rebuild_mids_from_trades, ds["trades"])
    schemas.validate(out, "prices")
    assert (out["source"] == "vwap").all()
    assert not out.duplicated(["leg_id", "ts"]).any()


def test_vwap_converts_no_trades_to_yes_prices(ds, call):
    t = ds["trades"]
    arb = t[(t.wallet == "0xarb01") & (t.leg_id == "SYN-ARB-L0")].iloc[:1]
    out = call(p1.rebuild_mids_from_trades, arb)
    # a NO bought at q is a YES-equivalent price of 1 - q
    assert abs(out["mid"].iloc[0] - (1 - arb["price"].iloc[0])) < 1e-9


def test_spreads_from_books(ds, call):
    out = call(p1.spreads_from_books, ds["books"])
    schemas.validate(out, "spreads")
    mid_bucket = out[(out.price_low <= 0.3) & (out.price_high > 0.3)]
    assert abs(mid_bucket["half_spread"].iloc[0] - 0.01) < 1e-6
