# Spinoff ideas

Side projects that build on Fading the Shock. Each idea gets its own folder under `spinoffs/`.
Spinoffs never edit the team's code (`src/fts/`) or the completed analysis (`full-analysis/`);
they import from them read-only, like `news_link/` does.

**Before you start one:** read the results section of [full-analysis/README.md](../full-analysis/README.md)
and the threats in [docs/evaluation/REVIEW.md](../docs/evaluation/REVIEW.md). Mark the idea as
claimed in the table below, in your first commit, so two agents don't build the same thing.

## What we already know (the starting point for every idea)

- **The bounce is real, but costs eat it.** Fading a >10pp/hour shock (Strategy A) is positive before
  costs in all eight samples (+0.5 to +3.6c per contract), and negative after the spread and fees in all
  eight (−0.4 to −3.5c). The average spread paid is about 3c.
- **Waiting makes things worse.** About 45% of the 6-hour bounce happens by minute 30.
- **One rule passed a blind test:** politics, spread ≤ 2c at detection: +1.30c, clustered t 2.76.
  But it is fragile (it fails with a 2c spread floor), it is shrinking by year
  (2024 +3.06c, 2025 +1.38c, 2026 +0.66c), and it uses a trade-based spread estimate that may be
  too low by chance (REVIEW.md, threat 1).

- **Who pushed the price matters (wallets/, 2026-12-01).** Shocks driven by a wallet with < 100 prior
  taker trades earn +2.84c after costs (t 2.50, 64 shocks, 31 events). That was the pre-registered test;
  everyone else earns −2.17c. It is development data from the blind-test-2 period, so it still needs a blind test.
- **News is a filter, not a strategy (news_link/, exploratory).** Shocks after a burst of news on the
  2 days before keep going (−4.5c after costs). No news group clears costs on its own.

## Rules that still apply

- **No look-ahead.** A decision at time t may use only data up to t.
- **The team's test period is sealed** (CLAUDE.md). Spinoffs work on the full-analysis samples or on
  data collected live from now on, never on the team's sealed test set.
- Don't invent Polymarket, Kalshi or other API endpoints or field names. If unsure, write a small
  probe script first and record what you found.
- Log every variant you try. Treat a result as development, not confirmation, unless the rule was
  written down before the data was looked at.

## Status

| # | Idea | Folder | Status |
|---|---|---|---|
| — | Link shocks to news headlines | `news_link/` | Done (exploratory): shocks after a news burst keep going; no group clears costs (see its README) |
| 1 | Maker fade: post the fade instead of crossing the spread | `maker_fade/` | Done: **doesn't work** (adverse selection; see its README) |
| 2 | Live order books to check blind test 2 | `live_books/` | **Stalled**: recorder started 2026-11-29 but recorded no books; needs a 28-day window |
| 3 | Weather shocks vs forecast-model release times | — | Open |
| 4 | Who causes shocks (wallet-level) | `wallets/` | Done: **pre-registered test passes**. Fresh-wallet shocks +2.84c after costs (t 2.50); development data, needs a blind test |
| 5 | Why the edge is shrinking | — | Open |
| 6 | Polymarket vs Kalshi | — | Open |
| 7 | Weather measurement-day shocks vs station observation times | `station_clock/` | **In progress** (claimed 2026-11-29) |

## The ideas

### 1. Maker fade: post the fade instead of crossing the spread

**Question.** The bounce exists and the spread kills it. If you post a resting limit order at the
price you would fade at, and earn the spread instead of paying it, does the fade make money?

**Method.** Simulate fills from historical trades. After a shock at t0, rest a buy order for the
fading token at a limit price. Count it as filled when a later trade prints at or through that price.
Exit on the full analysis's 6-hour horizon. Compare against Strategy A as a taker on the same shocks.

**What to measure.** Fill rate, P&L per fill, and **adverse selection**: are fills concentrated in
shocks that keep going? A maker gets filled exactly when someone wants to trade against them.

**Pitfalls.** Queue position is unknown, so "a trade printed at my price" overstates fills. Also
test a stricter rule where a trade must print *through* the limit, and check the gap between
the two. Fees differ for makers and takers (PROBE_FINDINGS.md: takers only), so state the fee assumption.

### 2. Live order books to check blind test 2

**Question.** Do live politics books really quote ≤ 2c at the moment a shock fires? Blind test 2's
edge exists only if they do (REVIEW.md, threat 1).

**Method.** Run P1's `record_books` (`src/fts/data/pipeline.py`) on politics markets for two to four
weeks. Detect shocks live from the recorded mids, log the real quoted spread and depth at detection,
and paper-trade the blind-test-2 rule forward. Write the rule down before recording starts.

**Why it's cheap.** The recorder exists, and the data is new, so it doesn't touch any sealed set.

### 3. Weather shocks vs forecast-model release times

**Question.** In daily temperature markets, is a shock that comes just after a forecast-model run
information, and one between runs noise? Prediction: between-run shocks revert more.

**Method.** Model runs come on a fixed schedule (00z/06z/12z/18z), which gives an objective information
clock with no news matching. Label each weather shock by the minutes since the last run's data became
available, and compare bounce sizes. The weather sample (57 cities) is in `full-analysis/`.

**Pitfall.** Run times aren't when the data becomes public. Probe a forecast source (e.g. Open-Meteo)
for actual availability times before relying on them. Also, HRRR runs every hour and traders watch
several models (GFS, ECMWF, HRRR, NBM), so "between runs" may be blurry for forecast-phase shocks. Idea 7
is a sharper version for measurement-day shocks.

### 4. Who causes shocks (wallet-level)

**Question.** Do shocks driven by one fresh or small wallet revert more than shocks driven by wallets
with a good track record?

**Method.** Polymarket trades carry a wallet address. Score wallets on their past trades only (no
look-ahead), then split shocks by who traded most of the shock's volume. This is a wallet-level
version of flow coherence (FC_h in CLAUDE.md), and it overlaps with P2's arbitrage-bundle detection.

**Why it's promising.** Strategies D (price impact) and E (cross-market confirmation) were indirect
guesses at "uninformed" shocks, and both did worse. Wallet identity measures it directly. Weather A is
+3.6c before costs against ~3c of costs, so a subset of shocks driven by unskilled wallets that bounces
clearly more than average could be the first rule to clear costs. A null result is still informative
(informed vs uninformed flow).

**Data (probed 2026-11-29).** Data API v2 `/trades?condition=` returns `proxy_wallet` (plus
`pseudonym`, `name`) on every row. Each fill is served once, on its taker side, so the wallet is the
aggressor, i.e. whoever pushed the price. `full-analysis/fading/trades.py` drops the field in
`fetch_trades_raw`/`normalise`, so trades must be re-fetched keeping it (in the spinoff's own code;
don't edit `full-analysis/`). The per-wallet history endpoint (trades in *other* markets) has not been
probed yet. Do that before relying on it; the safe first version scores wallets on their earlier trades
within the sampled markets only.

**Reuse P2.** `src/fts/signals/core.py` already tags `arb_wallet`s (10+ arbitrage bundles in the
training period) and removes their trades from flow coherence. Import it read-only rather than
rebuilding it.

**Pitfall.** Wallets are fragmented, and many shocks may be driven by wallets with too little history
to score. Have look-ahead-free fallbacks ready: wallet age, count of past trades, and how concentrated
the shock's volume is in one wallet.

### 5. Why the edge is shrinking

**Question.** The politics edge fell from +3.1c (2024) to +0.7c (2026). Is that competition?

**Method.** By year: count arbitrage bundles and distinct fast-reacting wallets, and measure how quickly
event sums are restored after a shock (restoration share R in CLAUDE.md). If competition explains the
decay, it's a market-efficiency story even without a trading rule.

**Share data with idea 4.** The wallet-tagged trades that idea 4 fetches give the bundle and
fast-wallet counts by year for free, so it's cheapest to run the two together. With only three years
(2024–26), treat any trend as suggestive, not proof.

### 6. Polymarket vs Kalshi

**Question.** For events listed on both venues, does a shock on one venue that doesn't appear on the
other revert more? It's the coherence idea across venues instead of across legs.

**Method.** Match events across the venues, pull both price histories, and compute a cross-venue
coherence ratio. This needs the most setup. Kalshi's API hasn't been probed yet, so start with a
probe script.

### 7. Weather measurement-day shocks vs station observation times

**Question.** On the measurement day, temperature markets move on station observations, not forecasts.
Is a shock that lands just after a new observation is published information, and one between
observations noise? Prediction: between-observation shocks revert more.

**Method.** Airport stations publish routine METAR reports about hourly (often near :51–:56 past the
hour; special reports come in between). That gives an information clock that is sharper than model runs.
Restrict to shocks the full analysis labels `measurement_day` (`fading/weather.py`, `shock_phase`). For
each one, find the resolving station's most recent report before t0, and compare bounce sizes by minutes
since that report.

**Pitfalls.** Probe an observation archive first to get the actual publication times, and confirm which
station each market resolves on (from the market rules). Don't assume the report time is when the data
became public. Measurement-day shocks are a subset of the weather sample, so check the count before
building anything.
