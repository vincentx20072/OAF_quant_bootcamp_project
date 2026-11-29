# Live check of blind test 2: pre-registration

Written 2026-11-29, before any order book for this spinoff was recorded. The machine-readable
copy is `prereg.json` (with a UTC timestamp, written by `python live.py register`). `record`
refuses to start without it, and `register` refuses to overwrite it.

## Why

Blind test 2 (`full-analysis/results/holdout_politics_preregistration.json`) passed: politics shocks with
an **estimated** spread ≤ 2c at detection earned +1.30c per contract after costs (clustered t 2.76). But
the same trade-based estimate both selects the shock and sets its cost, so wherever the estimate is too low
by chance the rule picks the shock *and* undercharges it (REVIEW.md, threat 1). The only way to settle this
is to look at the real quoted book at those moments. Polymarket has no historical books, so we record them
live from now on. That data is new, so it doesn't touch any sealed set.

## The rule (copied from blind test 2, not changed)

- **Universe:** open binary Polymarket markets with lifetime volume ≥ $250k and `category_guess == "politics"`
  (`fading.universe.guess_category`), life ≥ 2 days, not "up-or-down" slugs. Their events must have ≤ 25 such
  markets and the largest market ≤ $20M. The universe is re-read from Gamma every 6 hours, so markets that
  cross $250k are added. Current volume only: no look-ahead.
- **Shock:** `fading.shocks.detect_shocks` with the default `ShockConfig` (≥ 10pp from the 60-minute extreme
  of the last-trade price, ≥ $1,000 and ≥ 5 trades in the move, price in [5%, 95%], ≥ 24 h to the scheduled
  end, one per market per 6 h). Bars come from Data API trades via `fading.bars.make_bars`, as in the backtest.
- **Filter:** trade-based estimated spread (`make_bars`' `spread`, clipped to [1c, 10c]) at the detection
  minute ≤ 2c.
- **Trade:** strategy A. Fade at the first book snapshot at or after the start of minute t0 + 1 (signal at the
  close of the detection minute, fill one minute later). Up-shock: buy NO, paying 1 − YES bid. Down-shock:
  buy YES at the YES ask. Exit at the first snapshot at or after entry + 360 minutes, at the bid of the token
  held. If the market resolves first, settle at the resolution price with no exit fee.

## What is measured (decided now)

**Primary 1: the spread (threat 1).** For rule-passing shocks: the **quoted** YES spread (best ask − best bid)
in the entry snapshot, against the estimated spread at detection.
- Reported: median and mean quoted spread, the share with quoted ≤ 2c, and the mean of (quoted − estimated).
- Reading: if the median quoted spread is > 2c, the blind-test-2 edge rests on an estimate the real book
  doesn't support.

**Primary 2: the paper trade.** Mean net P&L per contract, at a size of 100 contracts walked through the
recorded book (entry and exit), minus the taker fee `rate × p × (1 − p)` per share each side, with `rate`
= the market's Gamma `feeSchedule.rate` when `feesEnabled` (PROBE_FINDINGS.md, D6).
- Success, as in blind test 2: mean > 0 and event-clustered t > 1.96.

**Secondary (reported, not tested):**
- the same trade at top of book (1 contract);
- the backtest replica: the full-analysis `simulate_trade` on trade bars for the same shocks, with the
  blind test's cost model (estimated spread, fee 0.01 where fees are enabled). The gap between it and
  primary 2 is the bias threat 1 is about;
- all politics shocks, without the spread filter;
- the quoted spread at detection for every shock in every category (books are recorded for all open
  markets ≥ $250k);
- depth within 2c of the touch, and whether 100 contracts fit in 25% of visible depth.

**Window:** 28 days from the first recorded snapshot, plus 6 hours so the last trades can exit.
The evaluation runs once at the end. Interim `status` reports show counts and spreads only, not P&L.

**Power, stated now:** blind test 2 averaged roughly 35 rule trades a month over a larger historical universe.
Live, with ~300 politics markets, expect perhaps 10–40 trades in 28 days. Primary 2 will very likely be
underpowered at an edge of ~1c. A non-significant result is not evidence against the edge. Primary 1 is
the main result.

**No changes** to the rule, costs, universe or window after recording starts. Code fixes that don't change
the rule (crashes, parsing) are logged in `CHANGES.md`.
