# Maker fade

Spinoff idea 1 in [../IDEAS.md](../IDEAS.md). The full analysis found that fading a shock earns
+0.5 to +3.6c before costs and loses after the ~3c spread. A taker *pays* the spread; a maker
*earns* it. So instead of crossing the spread at detection (Strategy A), rest a limit order at
the price we would fade at, and see whether the fills make money.

## Design (written before any results were looked at)

**Sample.** The 210 shocks cached by `news_link` (57 legs, mostly politics, events ending
Apr–Nov 2026, detected with the full analysis's default `ShockConfig`). This is development data:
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
