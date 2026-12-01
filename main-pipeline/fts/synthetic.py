"""Synthetic data so all four roles can build and test from hour one.

SHARED FILE: change only with team agreement (see CLAUDE.md).

Three 4-leg neg_risk events, 600 minutes each. Leg L1 (30%) is shocked up by
12pp: +8pp at minute 201, +4pp at minute 202. The other legs are L0 40%, L2 20%, L3 10%.

- SYN-NOISE: nobody else reacts; L1 drifts back to 30% over minutes 240-330.
- SYN-NEWS:  the other legs fall by 12pp in total at the same time; no reversion.
- SYN-ARB:   nobody reacts for 6 minutes; then one wallet buys NO on every leg
             over minutes 207-215, pushing all four legs down by 12pp in total
             (3pp on L1, 9pp on the others). Prices end up "coherent" by 60 min
             even though no directional trader agreed with the shock.

EXPECTED holds the values a correct implementation of the signal spec should
produce on these events (tolerance about 0.1). They are P2's acceptance targets.
make_dataset() also returns a fake shocks table built from EXPECTED (so P3 can
start before P2 is done) and fake trade logs (so P4 can start before P3 is done).
"""
from __future__ import annotations

from functools import lru_cache

import numpy as np
import pandas as pd

N_MIN = 600
BASE_P = [0.40, 0.30, 0.20, 0.10]
SHOCK_LEG = 1
JUMP = 0.12
HALF_SPREAD = 0.01
START = pd.Timestamp("2026-03-02 00:00")
SCENARIOS = ["NOISE", "NEWS", "ARB"]


def _start(i: int) -> pd.Timestamp:
    return START + pd.Timedelta(days=i)


def _at(i: int, minute: int) -> pd.Timestamp:
    return _start(i) + pd.Timedelta(minutes=minute)


EXPECTED: dict[str, dict] = {
    f"SYN-{s}": {
        "leg_id": f"SYN-{s}-L1",
        "t0": _at(i, 202),   # first minute both shock conditions hold
        "tau": _at(i, 201),  # minute of the largest one-minute log-odds jump
        "direction": 1,
        "dp": JUMP,
        **vals,
    }
    for i, (s, vals) in enumerate([
        ("NOISE", {"cr_1": 0.0, "cr_5": 0.0, "cr_15": 0.0, "cr_60": 0.0, "R": 1.0,
                   "arb_share_60": 0.0, "fc_60": 0.0}),
        ("NEWS", {"cr_1": 1.0, "cr_5": 1.0, "cr_15": 1.0, "cr_60": 1.0, "R": np.nan,
                  "arb_share_60": 0.0, "fc_60": 1.0}),
        ("ARB", {"cr_1": 0.0, "cr_5": 0.0, "cr_15": 1.0, "cr_60": 1.0, "R": 0.25,
                 "arb_share_60": 0.7, "fc_60": 0.0}),
    ])
}
ARB_WALLET = "0xarb01"


def _ramp(t: np.ndarray, a: int, b: int) -> np.ndarray:
    return np.clip((t - a) / (b - a), 0.0, 1.0)


def _paths(scenario: str, rng: np.random.Generator) -> np.ndarray:
    t = np.arange(N_MIN, dtype=float)
    p = np.tile(np.array(BASE_P), (N_MIN, 1))
    others = [j for j in range(4) if j != SHOCK_LEG]
    w = np.array([BASE_P[j] for j in others]) / sum(BASE_P[j] for j in others)
    up = 0.08 * (t >= 201) + 0.04 * (t >= 202)  # one dominant jump, so tau is clear
    p[:, SHOCK_LEG] += up
    if scenario == "NOISE":
        p[:, SHOCK_LEG] -= JUMP * _ramp(t, 240, 330)
    elif scenario == "NEWS":
        for k, j in enumerate(others):
            p[:, j] -= w[k] * up
    elif scenario == "ARB":
        r = _ramp(t, 207, 215)
        p[:, SHOCK_LEG] -= 0.25 * JUMP * r
        for k, j in enumerate(others):
            p[:, j] -= w[k] * 0.75 * JUMP * r
    p += rng.normal(0.0, 0.0005, size=p.shape)  # tiny iid noise, no drift
    return np.clip(p, 0.02, 0.98)


def _block(ts: pd.Timestamp) -> int:
    return 50_000_000 + int((ts - START).total_seconds() // 2)  # ~2 s Polygon blocks


@lru_cache(maxsize=4)
def _build(seed: int) -> dict[str, pd.DataFrame]:
    rng = np.random.default_rng(seed)
    ev_rows, px_rows, tr_rows, bk_rows = [], [], [], []
    tx = 0

    def trade(leg, ts, outcome, side, price, size, wallet, tx_hash=None):
        nonlocal tx
        if tx_hash is None:
            tx += 1
            tx_hash = f"0xtx{tx:07d}"
        tr_rows.append(dict(leg_id=leg, ts=ts, outcome=outcome, side=side, price=float(price),
                            size=float(size), wallet=wallet, tx_hash=tx_hash, block=_block(ts)))

    for i, s in enumerate(SCENARIOS):
        eid = f"SYN-{s}"
        legs = [f"{eid}-L{j}" for j in range(4)]
        for j, leg in enumerate(legs):
            ev_rows.append(dict(event_id=eid, leg_id=leg, leg_name=f"Candidate {j}", neg_risk=True,
                                category="politics", end_time=_start(i) + pd.Timedelta(days=3)))
        p = _paths(s, rng)
        for m in range(N_MIN):
            ts = _at(i, m)
            for j, leg in enumerate(legs):
                mid = p[m, j]
                px_rows.append(dict(leg_id=leg, ts=ts, mid=mid, bid=mid - HALF_SPREAD,
                                    ask=mid + HALF_SPREAD, source="synthetic"))
                bk_rows.append(dict(leg_id=leg, ts=ts, best_bid=mid - HALF_SPREAD,
                                    best_ask=mid + HALF_SPREAD, bid_depth=2000.0, ask_depth=2000.0))
                if m % 5 == j % 5:  # background two-way flow, nets to ~zero
                    side = "BUY" if (m // 5) % 2 == 0 else "SELL"
                    trade(leg, ts, "YES", side, mid, 50, f"0xbg{rng.integers(20):02d}")
        shocked = legs[SHOCK_LEG]
        for m in (201, 202):
            ts = _at(i, m)
            if s == "NEWS":
                trade(shocked, ts, "YES", "BUY", p[m, SHOCK_LEG] + HALF_SPREAD, 2250, f"0xnews{m}a")
                for j, leg in enumerate(legs):
                    if j != SHOCK_LEG:
                        trade(leg, ts, "NO", "BUY", 1 - p[m, j] + HALF_SPREAD, 750, f"0xnews{m}{j}")
            else:
                trade(shocked, ts, "YES", "BUY", p[m, SHOCK_LEG] + HALF_SPREAD, 4500, "0xnoise")
        if s == "ARB":
            for m in range(207, 216):
                ts = _at(i, m)
                tx += 1
                h = f"0xtx{tx:07d}"
                for j, leg in enumerate(legs):
                    trade(leg, ts, "NO", "BUY", 1 - p[m, j] + HALF_SPREAD, 800, ARB_WALLET, tx_hash=h)

    events = pd.DataFrame(ev_rows)
    prices = pd.DataFrame(px_rows)
    trades = pd.DataFrame(tr_rows).sort_values(["ts", "leg_id"], kind="stable").reset_index(drop=True)
    books = pd.DataFrame(bk_rows)
    fees = pd.DataFrame([
        # Placeholder rates; P1 replaces these with the real schedule (task D6).
        dict(valid_from=pd.Timestamp("2024-01-01"), valid_to=pd.Timestamp("2026-03-30"),
             category="politics", fee_rate=0.0),
        dict(valid_from=pd.Timestamp("2026-03-30"), valid_to=pd.Timestamp("2027-12-31"),
             category="politics", fee_rate=0.02),
    ])
    spreads = pd.DataFrame(dict(price_low=[0.0, 0.1, 0.9], price_high=[0.1, 0.9, 1.0],
                                half_spread=[0.005, 0.01, 0.005]))
    return dict(events=events, prices=prices, trades=trades, books=books, fees=fees,
                spreads=spreads, shocks=_fake_shocks(events), trades_log=_fake_trades_log(seed))


def _fake_shocks(events: pd.DataFrame) -> pd.DataFrame:
    """Shock rows built from EXPECTED, so P3 can start before P2's code exists."""
    rows = []
    p0 = BASE_P[SHOCK_LEG]
    dz = float(np.log((p0 + JUMP) / (1 - p0 - JUMP)) - np.log(p0 / (1 - p0)))
    for eid, e in EXPECTED.items():
        rows.append(dict(
            shock_id=f"{eid}-S1", event_id=eid, leg_id=e["leg_id"], category="politics",
            t0=e["t0"], tau=e["tau"], duration_min=1, direction=1, p_pre=p0, dz=dz, dp=JUMP,
            n_legs=4, spread_pre=2 * HALF_SPREAD,
            cr_1=e["cr_1"], cr_5=e["cr_5"], cr_15=e["cr_15"], cr_60=e["cr_60"],
            reverted_by_1=False, reverted_by_5=False, reverted_by_15=False, reverted_by_60=False,
            tail_move_5=0.0, tail_move_60=0.0,
            e_5=JUMP * (1 - e["cr_5"]) / (4 * HALF_SPREAD),
            e_60=JUMP * (1 - e["cr_60"]) / (4 * HALF_SPREAD),
            band_pre=8 * HALF_SPREAD, arb_share_5=0.0, arb_share_60=e["arb_share_60"],
            fc_5=e["fc_60"], fc_60=e["fc_60"],
            exhaustion_time=pd.NaT, R=e["R"], t_pk=pd.NaT, t_end=pd.NaT,
            hours_to_resolution=float((events.loc[events.event_id == eid, "end_time"].iloc[0]
                                       - e["t0"]) / pd.Timedelta(hours=1)),
        ))
    df = pd.DataFrame(rows)
    for c in ("exhaustion_time", "t_pk", "t_end"):
        df[c] = pd.to_datetime(df[c])
    return df


def _fake_trades_log(seed: int, n_events: int = 60, per_event: int = 6) -> pd.DataFrame:
    """Random trade logs with event-level clustering, so P4 can build the stats first.

    Strategy means (pp per trade) are made up: A -0.3, A5 -0.1, B 0.0, C 0.2, E 0.6, F 0.8.
    """
    rng = np.random.default_rng(seed + 1)
    mu = {"A": -0.3, "A5": -0.1, "B": 0.0, "C": 0.2, "E": 0.6, "F": 0.8}
    cats = ["politics", "sports", "crypto", "culture"]
    t_lo, t_hi = pd.Timestamp("2025-06-01"), pd.Timestamp("2026-10-31")
    span_min = int((t_hi - t_lo) / pd.Timedelta(minutes=1))
    rows = []
    for k in range(n_events):
        eid, cat = f"FAKE-{k:03d}", cats[k % 4]
        effect = rng.normal(0, 2.0)
        t_ev = t_lo + pd.Timedelta(minutes=int(rng.integers(span_min)))
        for strat in mu:
            for _ in range(per_event // 6 or 1):
                entry = t_ev + pd.Timedelta(minutes=int(rng.integers(0, 60)))
                hold = pd.Timedelta(minutes=int(rng.integers(5, 360)))
                pnl = mu[strat] + effect + rng.normal(0, 3.0)
                px = float(rng.uniform(0.3, 0.7))
                rows.append(dict(
                    shock_id=f"{eid}-S1", strategy=strat, event_id=eid, category=cat,
                    side=str(rng.choice(["YES", "NO"])), entry_ts=entry, entry_px=px,
                    exit_ts=entry + hold, exit_px=float(np.clip(px + (pnl + 1.0) / 100, 0, 1)),
                    exit_reason=str(rng.choice(["horizon", "target", "stop", "confirm"])),
                    size=100.0, costs_pp=1.0, pnl_pp=float(pnl)))
    return pd.DataFrame(rows)


def make_dataset(seed: int = 0) -> dict[str, pd.DataFrame]:
    """All synthetic tables, keyed by schema name. Returns fresh copies."""
    return {k: v.copy() for k, v in _build(seed).items()}
