# Evaluation protocol (P4)

Written before any real results exist. Changes after gate G2 must be listed at the
bottom with the date and the reason, so the deck can say what was decided before and
after seeing data.

## 1. Periods

| Period | Rows | When it opens |
| --- | --- | --- |
| train | `ts <= train_end`, hold-out category removed, rows whose outcome is known only after `train_end` purged (`exit_ts` or `t_end` past the cut) | now |
| test | `ts > train_end`, hold-out category removed | once, day 9, after G3 |
| holdout | every row of `holdout_category`, any date | once, day 9, after G3 |

The three periods don't overlap. `ts` is `entry_ts` for trade logs and `t0` for shocks.

- **Choosing `train_end` (E1, before G2):** `protocol.propose_split(shocks, 0.7)` puts
  about 70% of shocks in training and snaps the cut to 23:59 UTC. It reads only shock
  times, event ids, categories and whether CR_5 is valid. It reads no prices after the
  shock, no P&L and no labels, so results can't steer the cut. Prefer a cut with few
  events straddling it.
- **Choosing the hold-out category:** one category with roughly 10–25% of shocks and at
  least ~20 events, so its result means something on its own. It's chosen from shock
  counts only, before G2.
- **The seal:** `stats.split` refuses `test` and `holdout` unless `params_locked` is
  true, the git tag `params-locked` exists, *and* every config section except `data` is
  identical to `config.yaml` at that tag. Re-tuning after the test set opens fails loudly.

## 2. What may be tuned, and how it's counted

On the training period only: `shock.k_logodds`, `coherence.threshold`, the exhaustion
parameters and the exit horizon. Every combination anyone runs counts as one variant.
Log it in the table at the bottom, even when it's thrown away. The total goes into
`--n-variants`, which Bonferroni-adjusts every p-value in the H1–H4 table.

**Selection rule (fixed now):** choose the parameters that maximise the event-clustered
t-statistic of **E vs A5** on training data, subject to at least 50 E trades. Use the
t-statistic rather than the mean so a few big trades can't win it. Everything else uses
the plan's starting values unless a variant beats them on that rule.

## 3. Metrics (per strategy, `stats.summarize`)

Units are percentage points per share (1 share pays $1).

- **Mean net P&L per trade, with its event-clustered standard error** (CR1: the
  sandwich estimator with a G/(G−1) correction), **t-statistic, p-value and 95%
  confidence interval.** The interval comes from a block bootstrap that resamples whole
  events (2000 draws, seed 0, from config). **This is the headline metric.**
- Hit rate, total P&L, number of trades and events.
- Maximum drawdown of cumulative P&L, in trade-exit order.
- Sharpe ratio of daily P&L, annualised with √365. P&L is booked on the exit day, and
  days with no trade count as 0. Sparse strategies get a low Sharpe ratio, which is
  correct. Report it, but don't lead with it.

## 4. Hypotheses → comparisons (`hypotheses.hypothesis_table`)

Every difference is computed with a bootstrap that resamples whole events **jointly**
for both strategies. E's shocks are a subset of A5's, so the two means are correlated.
Treating them as independent would overstate the error several times over.

| # | Comparison | Supported if |
| --- | --- | --- |
| H1 | A vs 0 | mean > 0 and adjusted p < 0.05 |
| H2 | C vs B | difference > 0 and adjusted p < 0.05 |
| H3 | **E vs A5** (primary), E vs A, within A5: incoherent vs coherent | primary row supported; the other two should agree in sign |
| H4 | F vs C **and** F vs E | both differences > 0, with p = the larger of the two (intersection–union) |

Why **E vs A5** and not E vs A, which is what the plan says: E enters 5 minutes after
the shock's onset, when CR_5 becomes known, and A enters at detection. E vs A mixes
"the filter helps" with "waiting 5 minutes helps". A5 has E's entry time without the
filter, so E vs A5 isolates the filter. The within-A5 contrast (incoherent minus
coherent trades) is the cleanest version of the same question.

**H3's event study** (P2's chart) is the headline whatever the P&L shows: a clear gap
between the coherent and incoherent average price paths is a finding even if every
strategy loses money after costs.

## 5. Costs

`hypotheses.cost_sensitivity` reports net P&L at each multiple in
`execution.cost_multiples`, and the break-even multiple (gross ÷ cost). It assumes the
log was run at 1× and that `costs_pp` holds every cost that scales with the multiple
(see question 1 below).

## 6. Day-9 procedure (once)

1. Everyone merges to `main`. P4 sets `params_locked: true` in `config.yaml` and
   commits it.
2. P4 runs `python -m fts.evaluation.protocol` until it reports no problems, then
   `git tag -a params-locked -m "parameters locked"` and pushes the tag.
3. `python -m fts.evaluation.report --period test --n-variants N`, then the same with
   `--period holdout`. Results go in the deck as they come out, including the bad ones.

## Open questions for the team

1. **P3: what's in `costs_pp`?** For the cost multiples to be right, it should be
   *all* trading costs measured from the mid:
   (entry price − mid at entry) + (mid at exit − exit price) + fees. Then
   `pnl_pp + costs_pp` is the gross mid-to-mid return. If it's fees only, the spread
   (already inside `entry_px`/`exit_px`) won't scale at 2× and 3×.
2. **Proposed config keys (shared file, needs agreement):** `evaluation.alpha: 0.05`,
   `evaluation.train_frac: 0.7`, `evaluation.n_variants` (filled in at G3). They're
   function arguments for now.
3. **Proposed `synthetic.py` change:** the fake trade logs use shock ids (`FAKE-…`) that
   aren't in the fake shocks table (`SYN-…`), and every strategy trades every event.
   Making E and F subsets of A5 and C, with matching shock ids, would let the within-A5
   contrast and the subset logic be tested end to end before G2.
4. **The seal and `propose_split`:** choosing `train_end` counts shocks on both sides of
   the cut. It reads no prices, P&L or labels, but under a strict reading of "never
   summarise data after train_end" it's still a count. If the team prefers, pick the cut
   from calendar dates alone (70% of the data's date range), at some cost in balance.

## Variant log

| Date | Who | What was run (parameters) | Kept? |
| --- | --- | --- | --- |
| | | | |

## Changes after G2

| Date | Change | Reason |
| --- | --- | --- |
| | | |
