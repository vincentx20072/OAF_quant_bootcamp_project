# Main pipeline on the niche-research samples

The team pipeline (P1 → P2 → P3 → P4) run on the samples the niche research studied, plus a
data-quality audit of the shocks and plain reversion tests. **Training periods only**: each
sample's `train_end` comes from P4's `propose_split` (about 70% of shocks, chosen from shock
times before any P&L); the test periods are still sealed.

| Sample | Events | train_end | Training shocks | Clean shocks |
|---|---|---|---|---|
| weather (the research's own events) | 41 | 2026-07-03 | 236 | 0 |
| box office | 136 | 2026-06-17 | 3,539 | 510 |
| economy | 145 | 2026-06-24 | 5,058 | 461 |
| AI | 183 | 2026-08-17 | 7,571 | 717 |
| politics | 141 | 2026-04-23 | 3,871 | 111 |
| tweets | 117 | 2026-03-15 | 4,782 | 554 |
| broad (no sports, no weather) | 134 | 2026-06-05 | 3,157 | 128 |

200 events were drawn per sample (end dates 2024-01 to 2026-11, spread over quarters); the
counts are events with a shock in the training period. Settings differ from `config.yaml` only
in: 60 s entry delay (no fills in the signal minute), and the 48 h rule measured from the
scheduled end (now also in P2). Costs are reported at a flat 2c bid-ask spread plus the actual
taker fees (`*_2c/`); the P1 spread table from one live book snapshot gave 1–5.5c depending
on the sample.

## Findings

1. **Most shocks are data artefacts** (`data_issues.csv`). The typical shock is 2 trades worth
   $10–120 in the hour (5–6 trades in tweets), and in 46–66% of shocks the whole move is one
   trade. 86–100% of
   shocks have at least one problem: thin move, stale price before the move, price below 10% or
   above 90%, market under 24 h old, 'Other' leg or a leg just added, onset mis-measured, event
   already decided, or a measured spread above 5c (rules in `audit.py`).
2. **Raw "reversion" is mostly bid-ask bounce** (`inefficiency_groups_*.csv`). Measured from the
   detection price, thin moves give back +2.0c; comparing buys at the ask only with later buys
   at the ask, −0.2c.
3. **Incoherent shocks revert more than coherent ones, and this held on hold-out samples.**
   Fading only shocks the other legs did not follow (CR_5 < 0.3), entering once CR_5 is known:
   - discovery samples (weather, box office, economy, AI): +0.61c per trade before costs
     (t 3.8, 1,776 trades) against +0.06c for coherent shocks;
   - pre-registered check on politics, tweets and broad (`PREREGISTERED_big_incoherent.md`,
     `preregistered_check_*.csv`): +1.09c (t 4.7, 1,019 trades) against +0.25c; the difference
     is +0.84c (t 2.75).
4. **The big-trade rule did not hold.** On the discovery samples, incoherent shocks moved by a
   trade of $1k or more did best (+1.35c, 37 trades). On the hold-out it was +0.86c (t 1.5,
   38 trades), and no better than coherent big trades.
5. **By market** (`markets_compared.csv`), strategy E on clean shocks, before costs:

   | Market | Trades (events) | Hit rate | Avg gain (t) | Net at 2c + fees |
   |---|---|---|---|---|
   | broad | 50 (24) | 58% | +1.55c (3.6) | −0.45c |
   | economy | 210 (59) | 57% | +1.40c (3.6) | −0.69c |
   | tweets | 263 (87) | 57% | +0.62c (2.1) | −1.38c |
   | politics | 51 (28) | 57% | +0.52c (0.5) | −1.50c |
   | AI | 367 (119) | 53% | +0.45c (1.4) | −2.67c |
   | box office | 207 (68) | 51% | +0.41c (1.0) | −1.68c |
   | weather | 0 | – | – | – |

   Nothing covers a 2c spread. Picking the best of seven on the same data overstates its edge,
   so a choice should be confirmed once on that market's sealed test period.
6. **Weather has no usable shocks.** Its markets open about 48 h before the scheduled end, and
   96% of weather trades fall in the last 48 h, which the shock rule excludes. What is left is
   the thin first hours of new markets.

**Caveats.** Prices are minute trade prices (no historical order books), so every reversion
number can contain bounce; the buys-vs-buys measure is the check. The exclusion rules were
fixed from the mechanism, but P&L by rule was seen while building them. Strategy A's hit rate is
43–57% everywhere; the incoherent/coherent gap, not the level, is the robust result.

## Reproduce

```
R=main-pipeline/scripts/research_samples
PYTHONPATH=main-pipeline python $R/run.py all <sample> 200 0     # universe → pipeline (P1-P4)
PYTHONPATH=main-pipeline python $R/audit.py <samples...>         # problem flags, waterfall
PYTHONPATH=main-pipeline python $R/audit.py --reversion <samples...>
PYTHONPATH=main-pipeline python $R/audit.py --reprice <samples...>   # flat 2c spread + fees
PYTHONPATH=main-pipeline python $R/audit.py --bigtrades <samples...> # trade sizes, buys vs buys
PYTHONPATH=main-pipeline python $R/audit.py --discovery          # tables behind the pre-registration
PYTHONPATH=main-pipeline python $R/audit.py --check              # the pre-registered check
PYTHONPATH=main-pipeline python $R/audit.py --markets <samples...>
PYTHONPATH=main-pipeline python $R/audit.py --collect <samples...>
PYTHONPATH=main-pipeline python $R/check_flat2c.py               # 2c re-pricing == P3 at 2c
```

Raw data and per-shock tables are under the gitignored `data/` (`data/real/research_<sample>/`,
`data/out_research/`, `data/research_work/`). `sample2024` is the earlier all-category 2024 run
(`data/out_sample2024_delay60`), audited the same way for comparison.

## Files

- `<sample>/`: P4 report of the pipeline run (P1's snapshot spreads); `<sample>_2c/` the same
  trades at a flat 2c spread; `<sample>_clean_2c/` clean shocks only, at 2c.
- `data_issues.csv`, `audit_summary_<sample>.csv`: share of shocks per problem, and A by flag.
- `clean_waterfall.csv`, `clean_vs_baseline.csv`: strategy A as each problem group is removed.
- `reversion_all.csv`: price back vs further at 5 min to 6 h, A's hit rate and exits.
- `big_trades_*`, `inefficiency_groups_*`, `coherence_A5_entry_*`: discovery-sample tables.
- `preregistered_check_politics_tweets_broad.csv`, `markets_compared.csv`.
