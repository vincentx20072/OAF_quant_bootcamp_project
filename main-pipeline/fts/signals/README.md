# P2 — Signals: status and notes

**Status:** `main-pipeline/tests/acceptance/test_p2_signals.py` passes (10/10). Own tests in
`main-pipeline/tests/test_p2_extra.py` (11) cover down-shocks, the 3pp floor, cooldown, the 48 h
exclusion, no look-ahead in detection, reverted legs, tail legs, the universe filter,
the test-period seal and an end-to-end run.

## Files

| File | What |
|---|---|
| `core.py` | `detect_shocks`, `arb_bundles`, `build_shock_table` (the spec in CLAUDE.md) |
| `analysis.py` | `run()`: build + save `shocks`, go/no-go count, event-study chart, CR₅ vs CR₆₀ plot, H5 table and plot |

Run on whatever `config.yaml` points at:

```bash
python -m fts.signals.analysis
```

## Choices the spec left open (shout if you disagree)

- **dp, dz, p_pre** are measured from τ − 1 (last pre-shock minute) to t₀, so P3's
  retrace target and stop are relative to the true pre-shock price.
- **Gaps:** each event goes on a 1-minute grid; a leg with no update keeps its last mid.
- **Volumes are in shares**, not dollars. Arb share uses shares too.
- **Bot trades removed from flow coherence** = every trade inside a detected bundle,
  plus all trades by wallets tagged `arb_wallet` (10+ bundles in the training period).
  Needed because the synthetic bot only makes 9 bundles.
- **Exhaustion time is the END of the qualifying 10-minute window**, i.e. the first moment
  the signal is known. P3 can enter at it without look-ahead.
- **Extra columns** beyond the schema: `slow`, plus the 1- and 15-minute versions of
  tail move, E, arb share and FC. Ignored by the contract, useful for robustness.

## Open points for the team

1. **Exhaustion may fire too easily.** The threshold is the median 10-minute volume of
   the 60-minute shock window. Where volume is steady, normal background trading already
   clears it, so exhaustion fires as soon as the price stops moving (t₀ + 10 in two of the
   synthetic events). Worth checking on real data; a higher bar (e.g. a multiple of
   pre-shock volume) would need a new config key.
2. **Neg Risk Adapter conversions** aren't in the `trades` schema, so bundle detection
   uses trades only. Add them if P1's on-chain pull includes them.
3. **Volume filter** (`universe.min_volume_usd`) is assumed applied by P1 when building `events`.
4. **Real-data runs need `evaluation.train_end` set** (P4). `run()` refuses otherwise,
   to keep the test period sealed.
