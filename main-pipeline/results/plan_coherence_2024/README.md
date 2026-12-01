# Coherence test with the project plan's definitions (2024 sample)

Numbers behind deck slides 12 (coherence) and 18 (H1–H4). Produced on 30 Nov 2026 by running the
team pipeline in `main-pipeline/fts` (P1 pull → P2 signals → P3 backtest → P4 report) on real Polymarket data,
with the scripts in [`../../scripts/plan_coherence_2024/`](../../scripts/plan_coherence_2024/).

**Sample.** 250 random neg-risk events (3+ outcomes, event volume $50k–$20M, seed 0) with a scheduled
end in 2024: 1,366 outcomes, 559,400 trades, 3,580 shocks in 167 events. `train_end` was set to
2024-12-31 23:59 in memory only, so no plausible test period was read. Sports are included, as in the
plan; `*_nonsports.csv` repeats the tables without them.

**Settings that differ from `config.yaml`** (applied in memory, not committed):
- `execution.entry_delay_s = 60`. With 0, the backtest fills at the price of the minute that triggered
  the signal; Strategy A then shows +2.0c (t 7.8), which disappears with any delay
  (`A_entry_delay.csv`).
- Spreads: one live order-book snapshot (30 Nov 2026), books with a spread over 10c dropped.
  Fees were 0 for these 2024 markets.
- Two workarounds for P1→P2/P3 mismatches: trade `block` numbers (not served by the Data API) are
  approximated as unix seconds // 2; open-ended fee periods get `valid_to = 2100-01-01`.

| File | What |
| --- | --- |
| `summary.csv`, `hypotheses.csv`, `costs.csv` | P4 report, train period = whole sample, 60 s fill delay |
| `*_nonsports.csv` | Same without sports events |
| `event_study.csv` | Share of the shock given back by minute, incoherent (CR₅ < 0.3) vs coherent |
| `H3_robustness.csv` | H3 on all shocks vs only shocks where another outcome traded by τ + 5 |
| `A_entry_delay.csv` | Strategy A at 0, 60, 120, 300 s fill delay |
| `facts.json` | Counts quoted on the slides |

**Caveat.** Prices are rebuilt from trades. In 38% of shocks with a valid CR₅, no other outcome traded
within 5 minutes, so CR₅ = 0 by construction and the shock counts as incoherent.
