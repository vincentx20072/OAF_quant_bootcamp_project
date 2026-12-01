# Niche research — fading probability shocks across Polymarket niches

> A completed, self-contained research project (own `fading/` package, scripts and results). It tests the proposal's
> Strategies A–D market by market on a broad sample, weather, four niches (tweet counts, economy, AI, box office) and
> politics, with two pre-registered blind tests. It is separate from the team's [main pipeline](../main-pipeline/)
> (`main-pipeline/fts/`, P1–P4) and does not change it. Most of the deck's numbers come from here.

Do large, sudden probability moves (>10pp within an hour) on Polymarket tend to reverse,
and do trade-flow and liquidity signals improve trading against them?

## Quick start

Two datasets share the same pipeline (`--dataset broad|weather`):

```bash
# weather: daily "Highest/Lowest temperature in <city> on <date>?" bucket markets
python scripts/fetch_weather_universe.py --per-quarter 13          # 1. events + sample of whole events
python scripts/fetch_trades.py --dataset weather --ids-file data/weather/sample_markets.csv   # 2. trades
python scripts/build_shocks.py --dataset weather --sample-file data/weather/sample_markets.csv # 3. shocks
python scripts/run_backtest.py --dataset weather --tag base        # 4. Strategies A–E, train/test, comparisons

# broad: non-sports cross-section (comparison sample)
python scripts/fetch_universe.py && python scripts/make_sample.py --target 1500
python scripts/fetch_trades.py --ids-file data/sample_markets.csv
python scripts/build_shocks.py --sample-file data/sample_markets.csv
python scripts/run_backtest.py --tag base

python tests/test_core.py                        # synthetic sanity checks (incl. a look-ahead test)

# blind tests (rules pre-registered in results/*preregistration.json before any data was downloaded)
python scripts/make_holdout.py                   # blind test 1: sample + pre-registration
python scripts/fetch_trades.py --dataset holdout --ids-file data/holdout/sample_markets.csv
python scripts/build_shocks.py --dataset holdout --sample-file data/holdout/sample_markets.csv
python scripts/holdout_test.py --dataset holdout
python scripts/holdout_politics.py make          # blind test 2 (politics), then fetch/build as above
python scripts/holdout_politics.py eval
```

All parameters live in [fading/config.py](fading/config.py) (`make_config` holds the weather overrides).
Steps 1–3 cache to `data/` (downloads stop before `data/` exceeds 4 GB). Step 4 only reads the cached
shock windows, so re-running with new parameters takes seconds.

## Sample choice

**Sports are excluded.** In live game markets, almost every >10pp/hour move is a scoring event, which is
public information that permanently changes the outcome. There is evidence that in-play betting prices absorb
goals quickly and correctly (Croxson & Reade, *Economic Journal* 2014). Sports would also:
- make up ~24k of 38k markets and dominate the results;
- drift mechanically toward 0/1 as the clock runs;
- resolve within hours of most shocks;
- fall almost entirely in 2025–26, so there would be no training data.

The exclusion was decided on mechanism, not results. In the pilot, sports shocks were if anything *better* to fade.

**Weather (main study).**
- **Markets.** Daily temperature events in 57 cities. Each event is ~11 mutually exclusive bucket markets, opens ~55h before its scheduled end, and trades ~$40k in total (median).
- **Why it fits.** There is one homogeneous information mechanism: forecast updates, then on-the-day observations. The buckets sum to 1, which makes cross-market confirmation (Strategy E) clean. And there are many independent events.
- **Phases.** Shocks are labelled *forecast* (before the local measurement day), *measurement_day*, or *after*.
- **Settings changed for weather.** The minimum shock volume is $100, since the markets are thin. The pre-shock baseline needs only 6h of history. The 24h-before-end rule is replaced by the phase split.

## Data

| What | Source | Notes |
|---|---|---|
| Market list, dates, resolution | Gamma API `/markets/keyset` | no key needed; `category` is mostly empty, so `category_guess` is a keyword bucket |
| Every trade, with aggressor side | Data API v2 `/v2/trades?condition=` | ~3-year window; each fill once on the taker side; ~1s per 1,000 trades |
| Order book history | **not available** from Polymarket | spread is inferred from trades (see below) |

Trades are mapped into outcome-0 ("Yes") probability space: a trade in the No token at price *q*
becomes *1 − q*, and its direction flips. `dir = +1` means the taker pushed the Yes probability up.

Price history from `/v2/prices-history` is only kept at 1–30-minute resolution for recent
weeks, so the study rebuilds minute prices and volume from trades instead.

## How the proposal is turned into rules

**Shock** (`fading/shocks.py`): at the first minute where the last trade price is ≥10pp away from its
min/max over the previous 60 minutes. Filters: ≥$1,000 and ≥5 trades during the move; post-shock
price in [0.05, 0.95]; one shock per market per 6 hours.

| | Entry rule (all fade the shock direction) | Code |
|---|---|---|
| **A** Immediate | at detection | `signal_A` |
| **B** Fixed delay | 30 minutes after detection | `signal_B` |
| **C** Exhaustion | first minute (within 3h) where the last 10 minutes had ≥2× normal volume **and** the price did not extend >1pp further in the shock direction. Alternative `c_mode="flow"`: net taker flow no longer in the shock direction | `signal_C` |
| **D** Liquidity + exhaustion | C, only for shocks whose price impact per $ is unusually high relative to the market's own previous 7 days (`rel_impact` ≥ train-set 67th percentile) | `make_signal_D` |

"Normal" volume and price impact are measured over the 7 days *before* the shock started
(Amihud-style: Σ|hourly Δp| / Σ hourly $ volume).

**Execution** (`fading/bars.py`, `fading/backtest.py`):
- Signal at the close of minute *t*, fill at minute *t+1*.
- Every entry and exit crosses the spread. The last print is on one side of the book. The other side is one estimated spread away.
- The spread estimate is the rolling median of (last taker-buy price − last taker-sell price) while both are fresh, clipped to [1c, 10c].
- Optional slippage and Polymarket's taker fee, `fee_rate × p × (1−p)` per side (weather 1%; blind tests use each market's own rate).
- A position still open when the market closes settles at the resolution price (0/1).

**Exits**: the proposal doesn't specify them. The default is a 6-hour time stop shared by all strategies,
fixed before looking at results, with optional take-profit (fraction of the gap back to the pre-shock price) and stop-loss.

**Returns**: PnL per share ÷ capital at risk (*p* for a long Yes, *1 − p* for a long No).
Dollar figures assume a fixed $100 stake per trade.

**Train/test** (`run_backtest.py`):
- *train*: events ending before `split_date`.
- *test*: events ending after it, using only shocks that also happen after it. Every test trade is therefore in an unseen market and an unseen period.
- *embargo*: shocks from later events that happened before the split. These are dropped.
- Tuned parameters (C window/volume/extension, D quantile, hold) must be chosen on train only.

**Metrics**: trades, fill rate, win rate, mean/median return, t-stat, total PnL, annualised Sharpe of
daily PnL, max drawdown, holding time. B vs C and C vs D are also compared on the *same shocks*
(paired mean difference, bootstrap CI). This keeps C's selectivity from being confused with better timing.

## Results (2026-11-29)

Slides: [../presentation/Fading_the_Shock.pptx](../presentation/Fading_the_Shock.pptx). Eight samples, 10,874 shocks, 6-hour hold, cents per contract.

- **The bounce is real.** Before costs, Strategy A is positive in all eight samples (+0.5 to +3.6c; t 4.1 to 8.4 in the four large ones).
- **Costs eat it.** After the spread and fees, A is negative in all eight (−0.4 to −3.5c). Average spreads paid are ~3c.
- **The refinements do worse.** Before costs: weather A 3.56, B 2.03, C 1.13, D 0.12; broad A 2.24, B 1.26, C 0.85, D 1.00.
  - B and C enter late: about 45% of the 6-hour bounce has happened by minute 30, and C's "no further extension" trigger is also met by a price that is already reverting.
  - D keeps high-impact shocks, which bounce less (2.1c vs 4.2c in weather). That is consistent with high price impact signalling informed trading.
  - Strategy E (cross-market confirmation, `make_signal_E`) is implemented but also does worse: unconfirmed shocks bounce 2.9c vs 4.2c for confirmed ones.
- **Blind test 1 failed.** Politics + general, spread ≤2c + fast spike + >7 days to end: −0.67c, t −0.49, 168 trades ([pre-registration](results/holdout_preregistration.json), [results](results/holdout_holdout_test/results.csv)).
- **Blind test 2 passed.** Politics only, spread ≤2c at detection: **+1.30c, clustered t 2.76 (bar 1.96), 1,266 trades in 313 events** ([pre-registration](results/holdout_politics_preregistration.json), [results](results/holdout_politics_test/results.csv)).
  - It is fragile: it no longer passes with a 2c spread floor (+0.64c, t 1.35) or 0.5c extra slippage per side (+0.32c, t 0.68).
  - It is shrinking: by event-end year, 2024 +3.06c, 2025 +1.38c, 2026 +0.66c.
- About 25 variants were tried on the development data before the blind tests, so treat blind test 2 as promising, not proven.

Only small result files (summaries, pre-registrations) are committed; `data/` and `trades.parquet` files are rebuilt by the scripts.

## Known threats to validity (to address in the write-up)

- **Bid–ask bounce** can make last-trade prices look mean-reverting. This is why every fill crosses the estimated spread.
- **Correlated shocks.** Sibling markets in one event (e.g. every candidate in an election) shock together, so effective N < trades. Cluster by event or event-day.
- **Information vs liquidity shocks.** A goal in a live game or an election call is information and should not revert. Category splits matter.
- **Capacity.** A fixed $100 stake ignores depth. Larger sizes would need order-book data that isn't available historically. A live snapshot of weather books found only ~$20–25 within 5c of mid per side.
- **Survivorship / selection.** The universe is filtered on *lifetime* volume, which is known only ex post. This is acceptable for selecting markets to study, but should be stated.

## Layout

```
fading/      config, api, universe, trades, bars, shocks, strategies, backtest, metrics
scripts/     fetch_universe -> fetch_trades -> build_shocks -> run_backtest; holdout_* blind tests
tests/       synthetic checks
data/        cached downloads (gitignored)
results/     one folder per run tag: summary.csv, paired.csv, config.json (trades.parquet gitignored)
```
