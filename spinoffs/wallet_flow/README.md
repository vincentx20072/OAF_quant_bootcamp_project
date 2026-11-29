# Wallet flow: who causes shocks?

Spinoff idea 4 in [../IDEAS.md](../IDEAS.md). [maker_fade](../maker_fade/README.md) showed that
the fade only works if you can tell *in advance* which shocks will revert. This asks whether the
wallets behind a shock tell you: is a shock pushed by one wallet different from one pushed by many,
or by wallets new to the market?

## Design (written before the wallet data was downloaded)

**Sample.** The 298 shocks in `news_link`'s cache (84 legs, 46 events, mostly politics, events
ending Apr–Nov 2026), the same sample as maker_fade. Development data, not a blind test.

**Data.** Each leg's trades re-pulled from the Data API (`/v2/trades`, the same request as
`full-analysis/fading/trades.py`), keeping `proxy_wallet`: the *taker's* wallet. Only wallet
addresses are stored; display names and pseudonyms are dropped. The cache is git-ignored.
Before use, the re-pull is checked against news_link's cached trades (same counts and timestamps).

**Features, known at detection.** Taken from taker trades in the shock window (from the shock's
`start_minute` to the end of the detection minute t0) that push the price in the shock's
direction:
- `top1_share`: share of that USD from the single largest wallet.
- `n_wallets`: number of distinct wallets pushing.
- `fresh_share`: share of that USD from wallets with no earlier trade on this leg (legs
  are untruncated, so "earlier" means the leg's whole history).

All three use only trades up to t0, so there's no look-ahead.

**Outcomes (labels, after the fact).**
- `rev_360`: points the price gave back 6 h after detection (from the shocks table).
- Strategy A net P&L per share, from maker_fade's `results/taker_A.csv` (the full analysis's
  own `simulate_trade`, each market's own fee rate).

**Primary test (the one test).** Do shocks with `top1_share` above the sample median revert more
than those below? Outcome `rev_360`, difference in means with t clustered by event, two-sided,
|t| > 1.96. Hypothesis: a one-wallet shock is more often one trader's liquidity need than news, so
it reverts more. The opposite (a single informed whale) is just as plausible, hence two-sided.

**Secondary (reported in full).** The same split for `n_wallets` (below median = few wallets) and
`fresh_share`. Strategy A net P&L in each half of all three splits: does any half make A profitable?

**Power.** 46 events is small. A null result here is weak evidence; a positive one is a reason to
pull a bigger sample, not a trading rule.
