# Pre-registered check: big incoherent shocks (written 2026-12-01, before the samples below were seen)

Found on the training periods of weather, box office, economy and AI (pooled, every bucket reported
in `big_trades_*.csv`, `coherence_A5_entry.csv`, `inefficiency_groups.csv`):

- Incoherent shocks (CR_5 < 0.3) revert more than coherent ones, in every sample.
- Price moves made by small trades "revert" only through bid-ask bounce: comparing shock-side
  trades with later shock-side trades, trades under $1k show no reversion.
- Moves whose largest shock-side trade is $1k or more do revert when incoherent
  (37 shocks, 30 events: A5 hit 60%, +1.35c before costs) and do not when coherent
  (73 shocks: hit 34%, -2.0c).

The big-trade rule was chosen after looking at these four samples, so it is tested here on samples
nobody has looked at yet: **politics, tweets and broad** (training periods only; shocks already in the
four samples above are dropped). Nothing below changes after their results are seen.

**Shocks:** none of the non-size problem flags in `audit.py` (stale price, market under 24 h,
price outside 10-90%, event decided, 'Other' leg or leg just added, onset mis-measured, measured
spread > 5c).

**Signal:** largest single shock-side trade in [tau, t0] >= $1,000 and CR_5 < 0.3.

**Trade:** strategy A5 as in config.yaml (entry at max(t0, tau + 5 min) + 60 s delay; exits target /
stop / confirm / 6 h / resolution). Before costs (gross, mid to mid).

**Tests (event-clustered t, one-sided, 5%):**
1. Primary: mean A5 gross on big incoherent shocks > 0.
2. Mean A5 gross on big incoherent shocks > big coherent shocks.
3. All sizes: incoherent > coherent.

Reported whatever the outcome: counts, hit rate, mean gross, t, target-first and stop-first shares.

## Outcome (added 2026-12-01, after the check ran)

`preregistered_check_politics_tweets_broad.csv`, shocks already in the discovery samples dropped:

| Test | Result | Pass at 5% one-sided? |
|---|---|---|
| 1. Big incoherent > 0 | +0.86c, t 1.50 (38 trades, 27 events; hit 55%) | No |
| 2. Big incoherent > big coherent | +0.37c difference, t 0.35 (coherent: +0.49c, 41 trades) | No |
| 3. Incoherent > coherent, all sizes | +0.84c difference, t 2.75 (+1.09c on 1,019 trades vs +0.25c on 512) | Yes |

The coherence effect replicates on samples nobody had looked at; the $1k big-trade rule does not.
