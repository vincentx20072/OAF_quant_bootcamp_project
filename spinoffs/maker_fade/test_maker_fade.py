"""Fill-rule checks on hand-made trade tapes.  python -m pytest spinoffs/maker_fade -q"""
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from maker_fade import maker_fill  # noqa: E402


def tape(rows):
    return pd.DataFrame(rows, columns=["ts", "p", "dir", "shares"])


# Fading an up-shock: side -1, resting ask on Yes at 0.60. Fillers are taker buys (dir +1).
ASK = dict(side=-1, limit=0.60, live_from_s=1000, ttl_min=10)


def test_through_needs_a_print_above_the_ask():
    t = tape([(1010, 0.60, 1, 500), (1020, 0.61, 1, 1)])
    assert maker_fill(t, rule="through", shares=100, **ASK) == (1020, 0.60)


def test_touch_fills_on_enough_volume_at_the_level():
    t = tape([(1010, 0.60, 1, 60), (1020, 0.60, 1, 60)])
    assert maker_fill(t, rule="touch", shares=100, **ASK) == (1020, 0.60)
    assert maker_fill(t, rule="through", shares=100, **ASK) is None


def test_touch_is_never_later_than_through():
    t = tape([(1010, 0.61, 1, 1)])                     # tiny print through the level
    assert maker_fill(t, rule="touch", shares=100, **ASK) == (1010, 0.60)


def test_ignores_wrong_side_before_live_and_after_ttl():
    t = tape([(990, 0.70, 1, 999),                     # before the order is live
              (1010, 0.70, -1, 999),                   # taker sell: can't hit our ask
              (1000 + 10 * 60, 0.70, 1, 999)])         # TTL expired
    assert maker_fill(t, rule="touch", shares=100, **ASK) is None


def test_down_shock_mirror():
    t = tape([(1010, 0.39, -1, 1)])                    # taker sell below our bid at 0.40
    assert maker_fill(t, side=1, limit=0.40, live_from_s=1000, ttl_min=10,
                      rule="through", shares=100) == (1010, 0.40)
