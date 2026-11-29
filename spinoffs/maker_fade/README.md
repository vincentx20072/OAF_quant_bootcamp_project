# Maker fade

Spinoff idea 1 in [../IDEAS.md](../IDEAS.md). The full analysis found that fading a shock earns
+0.5 to +3.6c before costs and loses after the ~3c spread. A taker *pays* the spread; a maker
*earns* it. So instead of crossing the spread at detection (Strategy A), rest a limit order at
the price we would fade at, and see whether the fills make money.

## Design (written before any results were looked at)

**Sample.** The shocks cached by `news_link` (210 on 57 legs when this was written; see Results
for the sample actually run), mostly politics, events ending Apr–Nov 2026, detected with the
full analysis's default `ShockConfig`. This is development data:
it overlaps the period of the full analysis's blind test 2, so nothing here counts as a blind test.

**Baseline.** Strategy A, run with the full analysis's own `simulate_trade` on the same shocks:
enter at minute t0 + 1 by crossing the estimated spread, exit 6 h later at the bid/ask, taker fee
on both sides.

**Maker entry.**
- Decision at the close of the detection minute t0. The order is live from the start of minute
  t0 + 2 (one minute of latency, the same as A), so it can't be filled by the shock's own trades
  before we could react.
- Fading an up-shock means selling Yes (= buying No). We rest an ask on Yes at
  L = p_ref + offset, where p_ref is the last trade price at t0. A down-shock is the mirror: a bid at
  L = p_ref − offset.
- The order is cancelled if not filled within the time-to-live (TTL).
- Size: $100 of the token we buy, as in the full analysis.
- **Fill rules** (queue position is unknown, so we bracket it):
  - `through` (conservative): filled at L when a taker trade prints strictly through L (a taker
    buy above an ask at L, or a taker sell below a bid at L). The level was exhausted, so a
    small resting order there was filled whatever its queue position.
  - `touch` (optimistic): filled once taker volume at or through L adds up to our size, as if we
    were first in the queue.
- Fill price is L. Makers pay no fee (Polymarket docs, PROBE_FINDINGS.md D6).

**Exit.** 6 h after the fill, as a taker at the estimated bid/ask, paying the taker fee once.
If the market stopped trading before then and resolved, settle at the resolution price (as A does).

**Fees.** Each market's own `feeSchedule.rate` from Gamma (0 where `feesEnabled` is false). Not
`takerBaseFee`: P1 found it is 1000 on every market whatever the rate. Fee per share =
rate × p × (1 − p).

**Primary variant (the one test):** offset 1c, TTL 60 min, `through` fills. Reported: mean P&L per
share in cents with t-stats clustered by event, against A on the same shocks.

**Grid (reported in full, never cherry-picked):** offset {0, 1, 2, 3}c × TTL {30, 60, 120} min ×
fill rule {through, touch} = 24 variants.

**Adverse selection (the main risk).** A maker gets filled exactly when someone wants to trade
against them, i.e. when the shock keeps going. Measured two ways:
1. A's P&L on the shocks where the maker was filled vs on those where it wasn't.
2. Mark-outs: the signed move from L to the last price 60 min and 360 min after the fill.

## Run

```bash
python spinoffs/maker_fade/maker_fade.py fees   # Gamma feeSchedule per market -> cache/fees.parquet
python spinoffs/maker_fade/maker_fade.py run    # simulate; writes results/ and prints tables
```

Needs `spinoffs/news_link/cache/` (run news_link's `universe`, `trades` and `shocks` stages first).

## Results (2026-11-29, development data)

**Sample actually run.** 298 shocks on 84 legs in 46 events. Between writing the design and running it,
another session re-ran `news_link`'s shocks stage and the cache grew from 210 to 298 shocks. Nothing
was chosen from results. Fee rates (each market's `feeSchedule.rate`): 1% on 168 shocks, 0 on 80, 5% on 50.

**Verdict: the maker fade doesn't work. Adverse selection eats the spread it earns.**

| | Trades | Fill rate | Mean, c/share | Clustered t |
|---|---|---|---|---|
| Strategy A (taker), all shocks | 298 | — | −1.10 | −1.50 |
| **Maker, primary** (1c, 60 min, `through`) | 160 | 54% | **−1.08** | −0.94 |
| Maker, best of the 24 variants (2c, 60 min) | 137 | 46% | −0.85 | −0.68 |
| Maker, worst of the 24 variants (0c, 120 min) | 213 | 72% | −1.99 | −2.28 |

- **All 24 variants are negative** (−0.85 to −1.99c). Full table: [results/grid.csv](results/grid.csv).
- **Adverse selection is large.** For the primary variant, Strategy A earns **−3.2c** on the shocks where
  the maker gets filled and **+1.3c** on the shocks where it doesn't. The resting order fills when the
  shock keeps going and misses the ones that revert. The same split holds in every variant
  (`A_on_filled_c` vs `A_on_unfilled_c`).
- **A free exit wouldn't save it.** Six hours after the fill, the last price has moved +0.08c
  in the fade's favour from the fill price (`markout_360_c`; best variant +0.30c). Fills lose 0.82c
  before fees after paying the exit spread, and fees cost about 0.26c more.
- **The fill rule barely matters.** `touch` and `through` give nearly the same results, because almost
  every fill comes from a print through the level. So the unknown queue position isn't driving the result.
- The median fill is slightly positive (+0.58c, 53% winners) while the mean is negative: fills lose
  through a tail of shocks that kept going.

**Caveats.** 46 events is a small sample, the exits use a spread estimated from trades (as in the full
analysis), and this is the same period as blind test 2. A different shock definition or category could
behave differently, but the mechanism here (fills select the continuing shocks) is generic.

**What would change the conclusion.** A signal that predicts *which* shocks revert, used to decide
whether to post at all. That's the job of the coherence signal (CR_5) and of `news_link`; the maker
mechanics alone add nothing.

Code checks: `python -m pytest spinoffs/maker_fade -q` (5 fill-rule tests). An early version of the
`touch` rule didn't count a print through the level as a fill. It was fixed before this write-up and
doesn't affect the primary variant, which uses `through`.
