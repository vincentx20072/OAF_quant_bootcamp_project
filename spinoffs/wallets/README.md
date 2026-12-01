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
  `niche-research/fading/trades.py` does (`dir = +1` pushes Yes up).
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

## Run

```bash
python spinoffs/wallets/wallets.py trades    # raw per-leg trades with wallets -> cache/trades/
python spinoffs/wallets/wallets.py history   # driver histories up to each shock -> cache/history.parquet
python spinoffs/wallets/wallets.py run       # features, Strategy A, tests -> results/
```
