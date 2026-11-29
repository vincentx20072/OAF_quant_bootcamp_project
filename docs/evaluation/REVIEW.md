# P4 review of the full analysis (29 Nov 2026)

What was reviewed:
- `full-analysis/` as committed on `main` in fc34bdf: code, `results/` and `presentation/Fading_the_Shock.pptx` (18 slides);
- P3's `p3-backtest` branch (b72ecd8).

Units are cents per contract (= pp per share), as on the slides.

## Summary

1. **Most deck numbers trace to a committed results file.** Five slides don't: the
   numbers on slides 8, 10, 11, 12 and 16 (robustness bars) are in no committed file. Two
   slides disagree about the same number: broad sample, strategy A after costs, −0.84c on
   slide 7 and −0.78c on slide 9.
2. **The statistics are sound.** The clustered t-statistic is the standard CR1 estimator
   (identical to P4's `clustered_se`). The hold-out protocol is honest. The
   before-costs bounce is not an artefact of bid–ask bounce.
3. **Blind test 2's pass rests on the spread estimate.** The rule keeps only shocks
   whose *estimated* spread is low, then charges that same estimate. Errors in the
   estimate therefore flatter the result. The deck shows the check that exposes this (a
   2c spread floor removes significance) but doesn't explain why it matters.
4. **H1–H4 can be answered from these results:** H1 no after costs, H2 no, H3 reversed,
   H4 no. The deck doesn't mention the coherence idea (H3/H4) at all, although it's the
   project plan's headline.
5. **P3 + P4 work together** (59 tests pass with both branches combined). But the
   starter pipeline has no real data, and Vince's analysis already answers the question.
   The team should decide what the starter is for (section 5).

## 1. Deck number audit

✅ = matches a committed file. ⚠️ = matches, with a caveat. ❌ = no committed source, or a contradiction.

| Slide | Claim | Source | Status |
| --- | --- | --- | --- |
| 1 | "[Your name] · [Date]" | — | ❌ placeholder left in |
| 4 | Markets / shocks per sample; total 10,874 | sums check (2,500 + 1,793 + 1,718 + 2,624 + 2,239) | ✅ |
| 4 | "Resolved markets with ≥$250k volume" | `config.py` `volume_min` | ⚠️ not true for weather: `fetch_weather_universe.py` uses event volume ≥ $50k |
| 6 | 8/8 bounce before costs, 0.5–3.6c | `*_gross/summary.csv`, `holdout_politics_test` | ✅ (tweets 0.53, weather 3.56) |
| 6 | "t 4.1 to 8.4 in the four large samples" | weather gross 4.14, broad 7.00, politics-2 gross 8.42 | ⚠️ blind test 1 before-costs t isn't committed |
| 7 | Before costs, 8 samples | weather, broad, niches, politics-2 ✅ | ⚠️ politics-1 before costs (2.18) isn't committed |
| 7 | After costs, 8 samples | weather −0.91 (`weather_x3_fees`), politics-1 −1.18, politics-2 −0.44, niches ✅ | ❌ broad −0.84 comes from `broad_holdout_test` (per-market fees); slide 9 uses −0.78 (`broad_sample1500`, no fee) for the same thing |
| 8 | Bounce path; 30-min share 44–47% | — | ❌ no committed file |
| 9 | Before costs A–D, weather and broad | `weather_x3_gross`, `broad_sample1500_gross` | ✅ |
| 9 | After costs A–D | weather from `weather_x3_fees` (1% fee), broad from `broad_sample1500` (fee 0) | ⚠️ the two columns use different cost models; say so, or rerun broad with fees |
| 10 | 3.56 → 2.03 | `weather_x3_gross` | ✅ |
| 10 | 0.57c vs 3.69c (and B 1.00c) on early-C shocks | — | ❌ no committed file |
| 11 | 2.1c vs 4.2c, high vs low impact | — | ❌ no committed file |
| 12 | +2.4c test period, spread ≤ 2c; +1.3c with 3c floor; order-book table | — | ❌ no committed file; the order-book snapshot isn't committed either |
| 14 | Blind test 1 table | `holdout_holdout_test/results.csv` | ✅ all six rows |
| 15 | +1.30c, t 2.76, 1,266 trades, 313 events, 56%, Sharpe 1.7, before costs +3.14c, unfiltered −0.44c | `holdout_politics_test/results.csv` | ✅ |
| 16 | By year 3.06 / 1.38 / 0.66 (t 2.08 / 1.88 / 0.98) | same | ✅ |
| 16 | Robustness bars: 1.33, 1.75, 0.64, 0.32, −0.45 | — | ❌ no committed file |
| 18 | arXiv:2508.03474, arXiv:2603.03152 | — | ❌ not checked: arxiv.org is blocked from this session. The slide notes already say to check them |
| 18 | Rothschild & Sethi (2016) *Algorithmic Finance* | — | check the venue (P4's DECK.md had a different journal; corrected to match) |

**Fix:** commit the small output tables behind slides 8, 10, 11, 12 and 16, and use
one cost model for broad on slides 7 and 9. These numbers should be reproducible from
`results/` before the deck goes out, since that's the project's own rule.

## 2. Statistical review

**Correct as implemented**
- **Clustered t:** `metrics.cluster_t` uses the CR1 sandwich (G/(G−1) correction), the
  same as P4's `stats.clustered_se`.
- **Fills:** the signal is at the close of minute *t* and the fill at *t+1*. Every
  after-costs fill crosses the estimated spread. The last print is treated as one side
  of the book, with the other side one spread away.
- **Bid–ask bounce:** the gap between before- and after-costs P&L for strategy A is
  about one average spread (weather 4.2c vs 4.3c; broad 3.0c vs 2.7c), which is what a
  correct round-trip cost looks like. So the before-costs bounce isn't mostly the last
  trade sitting on the ask.
- **Hold-out protocol:**
  - both pre-registrations are timestamped before download;
  - samples exclude every event already downloaded;
  - the bar was raised to t > 1.96 for the second test (Bonferroni over the two tests);
  - failures are reported.

**Threats to state on the slides**
1. **Selecting on the cost estimate (the most important).** Blind test 2 keeps shocks
   whose trade-based spread estimate is ≤ 2c and charges that same estimate. Wherever
   the estimate is too low by chance, the rule selects the shock *and* undercharges it,
   so costs in the selected set are biased down. Slide 16's "spread never below 2c" check
   (t 2.76 → 1.35) is exactly this test, and it fails. The honest reading: the edge
   exists only if live politics books really quote ≤ 2c at those moments, and that
   hasn't been measured yet (it's already listed as a next step on slide 18).
2. **Clustering by event may be too generous for politics.** Shocks in *different*
   events move together on debate nights, election nights and other news days.
   Clustering by event-day, or two-way by event and day, would be the conservative
   check for test 2's t = 2.76. The README already names event-day clustering, but
   `trades.parquet` isn't committed, so it can't be rerun from the repo.
3. **How the test-2 rule was chosen.** "Politics only" came from a 57-trade breakdown
   (t 0.40) in test 1, and "spread filter only" from test 1's filter ablations. Test 2's
   data is new, so the test is valid. But the slide should say the rule was chosen from
   test 1's breakdown, and that ~25 variants were tried on development data. Slide 13
   says the second part, not the first.
4. **The weather result (slide 12) isn't a blind test.** The ≤2c filter was chosen while
   looking at weather results. Label it development, not confirmation.

## 3. H1–H4 from the full analysis

The full analysis follows the original proposal (strategies A–D, plus its own E). The
mapping to the plan's hypotheses:

| # | Plan's test | Closest result here | Answer |
| --- | --- | --- | --- |
| H1 | A > 0 after costs | A after costs < 0 in all 8 samples (weather −0.91c, t −1.07; broad −0.78c, t −2.58). Before costs > 0 in all 8. Only exception: the narrow test-2 rule, +1.30c | **No** after costs; yes before costs |
| H2 | C > B | Paired on the same shocks, C − B: weather −0.49c (t_cl −1.71), broad −0.12c (t_cl −0.85) | **No**: C is no better than waiting, and slightly worse |
| H3 | E (immediate, coherence filter) > A5 | Not run as specified: the analysis's E waits for C's exhaustion signal, so it's the plan's **F**. README: shocks the sibling markets didn't confirm bounce *less* (2.9c vs 4.2c, weather; not in a committed file) | **Reversed**, on indirect evidence |
| H4 | F > C and F > E | Analysis's E vs C, C's trades split by whether E also selects them: weather −1.94c (t_cl −1.21), broad −1.20c (t_cl −1.70) | **No**: the coherence filter picks C's *worse* trades |

A cleaner H3 test would run A5 split by sibling confirmation at 5 minutes (the plan's
CR_5) on weather and broad. In the starter code that's the
`A5: incoherent vs coherent` row of `hypothesis_table`. In the full analysis it would be
a few lines on top of `make_signal_E`'s `confirmation()`. Either way, the deck should
have one slide saying the coherence idea was tested and came out the other way. That's a
clean, citable null result in the plan's own terms.

## 4. P3 + P4 integration (synthetic data)

- **Setup:** `p3-backtest` combined with `p4-evaluation` in a scratch copy (not pushed).
- **Tests:** 59 pass, 10 skipped (P2 stubs, plus P1's file, which can't load; see below).
- **End to end:** `fts.backtest.run.run_all` → `stats.split` → `summarize` →
  `hypothesis_table` → `cost_sensitivity` runs without changes.
- **Coherence contrast:** works on P3's output, because P3's shock ids match the shocks
  table.
- **E's filter:** E correctly skips the "news" scenario.
- **C and F:** make no trades on synthetic data, because the fake shocks have no
  exhaustion time. That's expected until P2 delivers.
- **`costs_pp`:** P3's definition (half-spreads at entry and exit plus fees, at 1×) is
  exactly what `cost_sensitivity` assumes. PROTOCOL.md question 1 is resolved.
- **Still blocking `main`:** `.gitignore`'s `data/` rule hides `src/fts/data/`, so
  `tests/acceptance/test_p1_data.py` can't import and `pytest` fails on every branch.
  Fix: change it to `/data/` and re-add P1's `pipeline.py`.

## 5. Decision for the team

There are now two codebases for one question:

| | Starter (`src/fts`, P1–P4) | Full analysis (`full-analysis/`) |
| --- | --- | --- |
| Data | none yet (P1 folder missing) | 8 samples, 10,874 shocks, rebuilt from Polymarket trades |
| Tests the plan's H3 (CR_5, immediate entry) | yes, once P1/P2 deliver | not directly |
| Blind tests | protocol written, not run | two run, one passed |
| Deck | outline (DECK.md) | 18 slides, mostly traceable |

**Options**
- **A. Present the full analysis; freeze the starter.** P4 fixes the deck (section 1),
  adds the H1–H4 slide (section 3) and the caveats (section 2). Lowest risk for 2 Dec.
- **B. Same as A, plus one targeted H3 run.** Add "A5 split by sibling confirmation at
  5 min" to the full analysis (a small script reusing `confirmation()`), so the coherence
  slide rests on a committed number rather than the README.
- **C. Finish the starter as planned.** Needs P1's real data, P2's shock table, and the
  gates G1–G3. Not realistic before 2 Dec on the plan's own timeline, and it would
  re-derive results the full analysis already has.

**P4 recommendation: B.** It answers the plan's headline question with a committed
number, and the deck fixes in section 1 are needed either way.
