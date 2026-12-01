# Fading the Shock: shared brief for every Claude session

You are helping one of four students (P1-P4) who are building this project **at the
same time**. Each person runs their own Claude session in this repo. Sessions never
talk to each other: they coordinate only through this file, the data contract in
`main-pipeline/fts/schemas.py`, and the tests. Ask the person which role they are (P1-P4) if
they haven't said.

**Folders:** `main-pipeline/` is this project (the `fts` package, its tests, scripts and results).
`niche-research/` is a separate, finished study with its own `fading/` package (proposal
Strategies A-D on broad, weather, niche and politics samples). `presentation/` holds the deck,
`spinoffs/` the side projects.

## The project

We test whether a large, sudden probability shock on one leg of a multi-outcome
Polymarket event reverts more often when the other legs do not move with it (an
"incoherent" shock). Real news reprices all legs; a single uninformed order moves one
book. Arbitrage bots restore the event sum within minutes, so coherence is measured
early (5 min) and checked against how the sum is later restored.

## Definitions (parameters are in config.yaml; never hard-code them)

- **Universe:** Polymarket `neg_risk` events (mutually exclusive; exactly one leg pays
  $1) with 3+ legs over a volume filter. Event sums include placeholder and "Other" legs.
- **Prices:** true mids, (best bid + best ask) / 2. Polymarket's displayed price switches
  to the last trade when the spread is above 10 cents, so it is never used as a mid.
- **Shock** on leg i at minute t0: |change in log-odds z over 60 min| > k AND
  |change in p| >= 3pp, with p inside [3%, 97%], not in the last 48 h before the event's scheduled end (known in
  advance; the actual close is not),
  one per leg per 6 h cool-down. z = ln(p / (1 - p)).
- **Onset tau:** the minute with the largest one-minute |change in z| in [t0 - 60, t0].
  All changes are measured from tau - 1.
- **CR_h** = -(sum over other legs j with p_j >= 3% of change in p_j) / (change in p_i),
  for h in {1, 5, 15, 60} min after tau. Missing if the shocked leg is back within 1pp.
  CR_5 is the trading signal.
- **Event sum** S(t) = sum of mids; band W = sum of asks - sum of bids; E_h = change in S / (W / 2).
- **Restoration share R** (ex post; a label, never a trading input): with D(t) = S(t) - S(tau - 1),
  t_pk = argmax |D| in [tau, tau + 15 min], t_end = first minute after t_pk with |D| < 25%
  of its peak (cap 6 h): R = change in p_i / change in D between t_pk and t_end.
  Missing if |D| never exceeds 1pp.
- **Arbitrage bundle:** one wallet buying the same token (all YES or all NO) on >= 80% of
  an event's legs within one tx or 2 blocks. **Flow coherence FC_h** = CR_h computed from
  non-arb net signed YES-equivalent volume instead of price changes.
- **Exhaustion:** first 10-min window after t0 with volume >= the shock window's median
  10-min volume and |change in z| < 0.1k; none within 3 h means missing.
- **Strategies (entry):** A at t0; A5 at max(t0, tau + 5 min); B at t0 + 30 min;
  C at exhaustion; E at max(t0, tau + 5 min) only if CR_5 < threshold; F at exhaustion
  only if CR_5 < threshold.
- **Exits (all strategies), first to hit:** 6 h horizon; target = 50% of the shock
  retraced; stop = shock extends a further 0.5x; confirm = linked legs move >= 5pp in
  total in the shock's direction after entry; resolution.
- **Execution:** fade an up-shock by buying NO (pay 1 - YES bid), a down-shock by buying
  YES (pay the YES ask); exit at the bid of the token held. Fees as in force at the
  trade's date and category; size <= 25% of visible depth; report 1x, 2x, 3x costs.

## How four people work at once

1. **Everyone reads and writes through `fts.io`:** `load("prices")`, `save(df, "shocks")`.
   While `config.yaml` says `data.source: synthetic`, `load()` serves synthetic tables
   from `main-pipeline/fts/synthetic.py`, including a fake shocks table (so P3 needn't wait for
   P2) and fake trade logs (so P4 needn't wait for P3). At gate G1, P1 flips the source
   to `real` and nobody else changes code.
2. **Your target is your acceptance test file.** `main-pipeline/tests/acceptance/test_pN_*.py` is
   skipped while your functions raise `NotImplementedError` and must pass when you're
   done. Don't edit another role's acceptance tests; if one looks wrong, tell the team.
3. **Ownership: only edit your own folder** (plus new test files of your own):

   | Role | Folder | Acceptance tests |
   | --- | --- | --- |
   | P1 Data | `main-pipeline/fts/data/` | `main-pipeline/tests/acceptance/test_p1_data.py` |
   | P2 Signals | `main-pipeline/fts/signals/` | `main-pipeline/tests/acceptance/test_p2_signals.py` |
   | P3 Backtest | `main-pipeline/fts/backtest/` | `main-pipeline/tests/acceptance/test_p3_backtest.py` |
   | P4 Evaluation | `main-pipeline/fts/evaluation/` | `main-pipeline/tests/acceptance/test_p4_evaluation.py` |

4. **Shared files change only with all four agreeing**, in a separate pull request:
   `CLAUDE.md`, `config.yaml` keys (values are fine to tune locally), `main-pipeline/fts/schemas.py`,
   `main-pipeline/fts/synthetic.py`, `main-pipeline/fts/io.py`, `main-pipeline/tests/test_contract.py`.
5. **Never wait.** If you need something another role hasn't built, build against the
   synthetic stand-in, or propose an addition to `synthetic.py`. Don't copy another
   role's half-finished code.
6. **Git:** one branch per person (`p1-data`, `p2-signals`, ...). Merge to `main` at
   least once a day; `pytest` must pass on `main` (skips are fine, failures are not).
   Pull `main` every morning.

## Rules for Claude

- Python 3.11+, pandas, numpy, pyarrow, pytest. Run `pytest -q` after every change and
  report the result.
- Every parameter comes from `config.yaml` via `fts.io.load_config()`. No magic numbers.
- **The test period is sealed.** Never load, plot or summarise data after
  `evaluation.train_end` unless `evaluation.params_locked` is true and the git tag
  `params-locked` exists.
- **No look-ahead.** An entry rule may read only `fts.schemas.available_columns(minutes after tau)`.
  R, t_pk and t_end are labels for analysis only.
- Don't invent Polymarket or Dune endpoints, field names, fee formulas or paper titles.
  If unsure, say so and write a small probe script to check.
- Work in small steps: say what you'll do, write the code and its tests, run them,
  report. Flag anything in the design that looks wrong or leaks future information.

## Gates

- **G1 (day 5) data frozen:** P1 publishes `data/real/v1/` and flips `data.source: real`.
- **G2 (day 6) shock table frozen:** P2 saves `shocks`; go/no-go needs >= 100 shocks with valid CR_5 in the training period.
- **G3 (day 8) parameters locked:** P4 sets `params_locked: true` and tags `params-locked`. The test set opens once, on day 9.
