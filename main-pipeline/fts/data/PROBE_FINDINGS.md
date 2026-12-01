# P1 probe findings (D1), 2026-11-29

Re-run any time with `python -m fts.data.pipeline probe` (writes `data/raw/probe.json`).
All endpoints are public; no API keys are needed.

## What the APIs give us

| Question | Finding | Evidence |
|---|---|---|
| neg_risk flag | `negRisk` on each Gamma event and market. Gamma **ignores** `neg_risk=true` as a query filter, so `pull_events` filters client-side. | 20/20 events returned with `neg_risk=true` were not neg-risk |
| Category | Gamma `category` is mostly empty. We use the first match from `data.category_tags` among the event's tags. | Live universe: sports 4,587 legs, politics 3,626, culture 2,163, tech 1,449, geopolitics 896, … |
| Price history granularity | CLOB `/prices-history` gives **1-minute points for closed markets back to 2024**, if you pass `startTs`/`endTs` (`interval=max` returns nothing). Ranges of 30 days are rejected; 15 days are accepted. | 1,440 points/day, 60 s apart, for Oct 2024 |
| Mid or displayed price? | History values are **quote-based, not last trades**, so most likely the displayed price (the mid while the spread is ≤10c). They equal the last trade in only 3% of minutes and sit between the last taker sell and buy 70% of the time. CLAUDE.md says the displayed price is never a mid, so it ships as `prices_clob` (outside the contract) for checking. | 1,708 trade-minutes, one leg, Aug 2025 |
| Trades | Data API `/v2/trades?condition=` returns every fill once on the taker side, with `proxy_wallet` (the taker) and `transaction_hash`. There is **no block number** and no time filter: it pages newest-first. v1 is retired (HTTP 410). | Field list in `probe.json` |
| Order books | `POST /books` takes up to 500 tokens per call (~0.3 s). Bids are sorted ascending and asks descending, so the best price is last. The book's `timestamp` is its **last change** (can be over a day old), so the recorder stamps its own snapshot time and keeps `book_ts` separately. | 500 tokens → 225 books in 0.26 s |
| Rate limits | No rate-limit headers, and no 429s on 30 rapid `/book` calls. `_request` backs off on 429/5xx anyway. | |
| Fees (D6) | Docs: `fee = shares × rate × p × (1−p)`, takers only, makers never pay ([docs](https://docs.polymarket.com/polymarket-learn/trading/fees)). The rate is the market's **`feeSchedule.rate`**. `takerBaseFee` is 1000 on every fee-enabled market, whatever the rate, so don't use it. | Live: politics_fees 0.01, politics_elections_fees 0.05, sports 0.03–0.05, weather 0.01, geopolitics/zero_fees 0 |

## Release `sample` (`data/real/sample/`)

These are two closed politics neg-risk events: *When will the Government shutdown end?* (6 legs, $7.0M) and *NYC Mayoral Election: Staten Island Winner* (4 legs, $5.4M).

| Table | Rows | Notes |
|---|---|---|
| events | 10 | Extra columns: tokens, `created_at`, `scheduled_end`, `fee_type`, `fee_rate`, `resolution_yes`. `end_time` = the leg's actual close. |
| trades | 19,115 | `block` is missing (see below) |
| prices | 14,583 | `source = vwap`: minutes with trades only. bid/ask are missing until `spreads` exists. |
| fees | 1 | politics, rate 0 (fees were off on these markets) |
| prices_clob | 314,580 | 1-minute displayed price, for comparison only |

To try it: set `data.source: real` and `data.release: sample` locally (don't commit that).

## Open issues for the team

1. **Mids (affects P2).** Historical true mids don't exist. Choose one:
   - (a) VWAP mids from trades. These follow the contract but are sparse on thin legs.
   - (b) CLOB 1-minute history. It is dense, but it is the displayed price, so it breaks the CLAUDE.md rule when the spread is >10c.
   - (c) (b) only where the trade-estimated spread is ≤10c.

   P1 suggests (c), with bid/ask from `spreads`.
2. **Size of a full 1-minute pull.** The sample's 10 legs produced 315k history rows. Thousands of events at 1-minute resolution over their whole life won't fit in a few GB. We could pull only ±N days around activity, use 5-minute fidelity outside shock windows, or drop sports.
3. **Block numbers and Neg Risk Adapter conversions (affects P2's arb bundles).** The Data API has neither. Same-tx bundles work through `tx_hash`; the 2-block gap needs `block`. Options: Polygon RPC receipts per tx hash, or Dune (needs someone's Dune API key).
4. **Fee history.** Gamma serves only each market's *current* fee schedule. `fees` is built from markets' creation months, and `events.fee_rate` is the per-leg rate. On-chain fills record the fee actually paid, which would give the real history (Dune/RPC again).
5. **Category order.** "Fed Interest Rates" is tagged Politics as well as Economy. The order of `data.category_tags` decides the label, which matters for P4's hold-out category.
6. **New config keys.** P1 added keys under `data:` (pull, recorder and spread-bucket settings) and changed `.gitignore` `data/` → `/data/`. The old rule also ignored `src/fts/data/`, which is why `main` failed to collect. Both need everyone's OK.
