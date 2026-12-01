# Wallets: who causes shocks

Spinoff idea 4 in [../IDEAS.md](../IDEAS.md). The full analysis found a real bounce before costs
(+0.5 to +3.6c) that the ~3c spread eats. Strategies D (price impact) and E (cross-market
confirmation) were indirect guesses at "uninformed" shocks, and both did worse. Here we measure it
directly: **who** pushed the price, and does it matter whether they were new?

## Design (written 2026-11-29, before any wallet feature was compared with an outcome)

**Sample.** The shocks cached by `news_link` (298 shocks on 84 legs in 46 events, mostly politics,
events ending Apr–Nov 2026; the full analysis's default `ShockConfig`). This is the same sample as
`maker_fade`. It is frozen by copying `news_link/cache/shocks.parquet` to `cache/shocks.parquet` at the
first run. It is **development data**: it overlaps the period of the full analysis's blind test 2, so
nothing here is a blind test. The team's `evaluation.train_end` is unset, so no team-sealed data is touched.

**Data** (see [PROBE.md](PROBE.md)).
- Per leg: `/v2/trades?condition=`, raw, keeping `proxy_wallet` and `transaction_hash`. Every fill is
  served once, on its taker side, so each wallet is the aggressor. Normalised to Yes space exactly as
  `full-analysis/fading/trades.py` does (`dir = +1` pushes Yes up).
- Per driver wallet: `/v2/trades?user=<wallet>&end=<shock start>`, paging back up to 10 pages
  (10,000 trades). These are the wallet's taker trades in **every** market before the shock began, so
  nothing after the decision time is used.

**Shock window and driver.** Trades with timestamp in [start_minute, t0_minute + 1 min), i.e. from the
first minute of the move to the end of the detection minute. *Shock-side* trades are those with
`dir == direction`. The **driver** is the wallet with the largest shock-side USD.

**Features (all known at detection time t0).**
- `driver_prior_n`: the driver's taker trades on Polymarket before the shock start (capped at 10,000).
- `driver_age_d`: days from the driver's first trade to the shock start (missing when capped; treated as old).
- `top_share`: the driver's share of shock-side USD.
- `n_wallets`: distinct wallets on the shock side.

**Outcome.** Strategy A on the same shocks, run with the full analysis's own `simulate_trade`, as in
`maker_fade`: entry at t0 + 1 crossing the estimated spread, 6 h hold, each market's own fee rate
(read-only from `maker_fade/cache/fees.parquet`). Reported both net (all costs) and gross
(entry at last price to exit last price, `side * (p_exit - p_entry_ref)`), in cents per share.

**Primary test (the one test).**
- *Fresh driver* = `driver_prior_n < 100`.
- If either group has fewer than 30 shocks, the split is replaced by the sample median of
  `driver_prior_n` (decided now, before seeing the distribution).
- Statistic: the difference in mean Strategy A **net** P&L, fresh minus rest, from an OLS on a fresh
  dummy with standard errors clustered by event. Prediction: positive. Pass bar: clustered t ≥ 1.96.
- Also reported: the fresh group's own net mean and clustered t (does it clear costs?).

**Secondary (reported in full, never cherry-picked; all logged in `results/variants.csv`).**
1. Same split on the gross outcome.
2. `top_share` ≥ 0.5 (one wallet did most of the push) vs < 0.5.
3. Terciles of `driver_prior_n`.
4. `driver_age_d` < 7 days vs the rest.
5. Primary split after dropping shocks whose driver is in an arbitrage bundle, found with P2's
   `fts.signals.core.arb_bundles` (imported read-only). Caveat: our trades have no block number, so
   `block` is approximated as `timestamp // 2` (Polygon ~2 s blocks), and the event's legs are only the
   ≤6 sampled legs per event.

**Pitfalls stated up front.**
- Taker fills only: a wallet's resting-order (maker) history is invisible, so a market maker may look "fresh".
- 46 events is a small cluster count. A null here is weak evidence; a pass is development evidence only.
- The sample is mostly politics. The weather sample (largest gross bounce) is the natural next sample.

## Results (2026-12-01, development data)

**Sample actually run.** 297 shocks with a driver and a Strategy A trade, in 45 events, driven by
216 distinct wallets. One shock had no shock-side trades. Across all of them Strategy A loses
−1.09c per share after costs (t −1.48): +0.96c before costs against a 2.26c spread.
Prior taker trades of the driver: median 846, 10th percentile 14; 42 drivers hit the 10,000 cap.

**Verdict: the pre-registered primary test passes.** Shocks pushed by a fresh wallet revert enough
to clear costs. Shocks pushed by everyone else don't.

| | Shocks | Events | Strategy A after costs, c/share (t) | Before costs, c (t) |
|---|---|---|---|---|
| **Fresh driver** (< 100 prior trades) | 64 | 31 | **+2.84 (2.50)** | +4.84 (4.24) |
| Everyone else | 233 | — | −2.17 | −0.11 |
| **Difference, fresh minus rest** | | | **+5.01 (t 3.25)** | +4.94 (t 3.24) |

The pass bar was t ≥ 1.96 on the difference. The 30-shock fallback didn't trigger.

**Secondary tests (all pre-registered, all in [results/variants.csv](results/variants.csv)).**
- One wallet did most of the push (`top_share` ≥ 0.5): +0.35c vs −3.27c, difference t 2.30.
- Fewest prior trades (lowest third): +2.17c (t 3.30); most prior trades (top third): −3.55c (t −1.67).
- Young driver (first trade < 7 days before the shock): +1.82c on only 20 shocks (difference t 1.72).
- Primary split after dropping drivers found in an arbitrage bundle: +2.90c (t 2.36), difference t 2.60.

**Robustness checks** (`robustness.py`, written after the primary result; [results/robustness.csv](results/robustness.csv)):
- **Threshold.** The fresh group is positive after costs at every cut tried: < 25, 50, 100, 200 and
  500 prior trades give +2.62, +1.76, +2.84, +2.31 and +1.48c. The difference has t ≥ 2.35 at every cut.
- **Not one event.** Leaving out any single event, the fresh mean stays between +2.39 and +3.49c.
  Dropping the 3 best fresh events (11 shocks) leaves +1.40c (t 1.41), still positive but not significant.
- **Outliers.** Winsorising P&L at 5/95 gives +1.95c (t 1.86). The median fresh trade is +1.73c, with 59% winners.
- **Subsets.** Politics: +3.16c (t 2.42, 49 shocks). Other: +1.78c (t 0.70, 15 shocks).
  Before June 2026: +2.57c (t 2.01); from June: +3.35c (t 1.82). Up-shocks (buy No): +3.12c;
  down-shocks (buy Yes): +2.11c.
- **Not cheaper trades.** Fresh-driver shocks are the same size (13.5 vs 13.8pp) and pay a *wider*
  spread (2.57 vs 2.18c). As expected, a fresh driver is usually alone: median `top_share` 0.80 vs 0.52.
- **No truncation artifact.** None of the fresh drivers hit the 10,000-trade cap, so none is a busy
  wallet misread as new. Ten have no prior taker trades at all.

**What this means.** It is the first rule in the project that clears costs, and it was written down
before the data was seen. It also matches the project's idea directly: a big move pushed by a wallet
with no track record is an uninformed order, and it bounces back. But it is **development evidence,
not a blind test**:
- 64 shocks in 31 events, and the after-cost mean is sensitive to the best few events.
- The period overlaps blind test 2, and spreads are estimated from trades (REVIEW.md, threat 1).
  The fresh group pays wider spreads, so a real-book check matters here too.
- Only taker fills are visible, so a market maker could look "fresh".

**Next step:** a blind test on new shocks. Freeze this rule (fresh driver, < 100 prior taker
trades, Strategy A) and run it on a sample this project hasn't touched. Shocks from December 2026
onward, or a fresh draw of earlier events outside the news_link sample, would both work.

## Run

```bash
python spinoffs/wallets/wallets.py trades    # raw per-leg trades with wallets -> cache/trades/
python spinoffs/wallets/wallets.py history   # driver histories up to each shock -> cache/history.parquet
python spinoffs/wallets/wallets.py run       # features, Strategy A, tests -> results/
python spinoffs/wallets/robustness.py        # checks on the primary result -> results/robustness.csv
```
