# News link: do shocks with no news behind them revert more?

The first spinoff (listed as "—" in [../IDEAS.md](../IDEAS.md)). When one outcome of a multi-outcome
event jumps ≥ 10pp within an hour, was there news about that outcome? And do shocks with no news
revert more? This is the news-based version of the project's question: real news should stick,
while an uninformed order should bounce back.

**Status: exploratory.** The design was not written down before the data was looked at, so nothing
here is a confirmation. It is the same period as the full analysis's blind test 2.

## Method

- **Sample.** Resolved `neg_risk` outcomes with ≥ $250k volume, events ending Apr–Nov 2026, at most
  6 outcomes per event. Shocks were found with the full analysis's own detector (`fading.shocks`,
  default `ShockConfig`): **298 shocks on 84 outcomes in 46 events**, t0 from Aug 2025 to Oct 2026,
  201 politics and 97 other. `maker_fade` and `wallets` use the same frozen sample.
- **News.** For each shock, the script searches Google News RSS for headlines naming the outcome
  over the shock's US-Pacific day ±. GDELT refused every request from this machine with HTTP 429.
  Items older than about a week carry a date only, so news can be placed by day, not by hour.
- **News day** (the pipeline's split): ≥ 3 headlines naming the outcome on the shock's day plus the
  next day, and ≥ 3× the daily rate of the 7 days before. A **placebo** runs the same search at a
  random non-shock time on the same outcome.
- **Outcome.** `rev_360` is the pp of probability given back 6 h after detection (positive means it
  reverted), measured at mid prices.
- **After costs** (`costs.py`): Strategy A on the same shocks, taken from
  [../maker_fade/results/taker_A.csv](../maker_fade/results/taker_A.csv). It enters at t0 + 1 by
  crossing the estimated spread, holds 6 h, and pays each market's own fee rate.

## Look-ahead in the news-day split

The pipeline's `news_day` counts headlines from the shock's day **and the day after**, so it is not
known when the shock is detected. It describes which shocks reverted; it can't be traded.
`costs.py` adds a version with no look-ahead, **prior news**: ≥ 3 headlines naming the outcome on the
2 days *before* the shock's day, and ≥ 3× the rate of the 5 days before that. Same-day news can't be
split into before and after the shock, because the dates have no times.

## Results (2026-12-01; 288 shocks with search coverage, 46 events)

**1. Shocks do land on news.** 26% of shocks fall on a news day, against 5% of placebo days on the
same outcomes.

**2. Shocks without news revert, and shocks with news don't.** All t-stats are clustered by event.

| Group | Shocks | 6 h reversal, pp (t) | Strategy A before costs, c (t) | Strategy A after costs, c (t) |
|---|---|---|---|---|
| All | 288 | +1.80 (2.45) | +0.75 (1.10) | −1.29 (−1.74) |
| News day *(uses next-day news)* | 75 | +0.62 (0.44) | −0.58 (−0.38) | −2.27 (−1.53) |
| Quiet day *(uses next-day news)* | 213 | +2.22 (2.95) | +1.22 (1.84) | −0.95 (−1.32) |
| Prior news *(no look-ahead)* | 45 | −1.56 (−0.69) | −1.98 (−1.08) | **−4.49 (−2.28)** |
| No prior news *(no look-ahead)* | 243 | +2.42 (2.98) | +1.26 (1.72) | −0.70 (−0.91) |
| Politics, all | 191 | +3.13 (5.02) | +2.05 (3.50) | +0.27 (0.48) |
| Politics, no prior news | 173 | +3.49 (5.03) | +2.24 (3.36) | +0.57 (0.90) |

- The quiet-minus-news gap in 6 h reversal is +1.6pp, with a 95% event-bootstrap interval of
  −1.1 to +5.5. That is suggestive, not significant.
- **Dose-response.** 6 h reversal falls as the news spike rises: +2.6, +1.7 and +1.0pp across
  spike-ratio terciles.
- **Not just size.** Among 10–15pp shocks only, quiet days give back +1.5pp and news days −0.2pp.
- **The version without look-ahead separates as well as the original.** Shocks that follow a burst of
  news on the previous two days keep going and lose 4.5c per share after costs (t −2.3).

**3. Costs still win.** No group makes significant money after costs. The best is politics with no
prior news: +2.2c before costs (t 3.4), but only +0.6c after a ~2.1c average spread (t 0.9).

**Takeaway.** News is a usable *filter*: skip shocks that follow a news burst. It is not a strategy by
itself. Its value is in combination with something that lowers costs or sharpens the signal: tighter
spreads (blind test 2's rule), coherence (CR_5), or wallet identity (`../wallets/`).

## Caveats

- 46 events is a small number of clusters, and politics is two-thirds of the sample.
- The splits were chosen after looking at the data (`prior news` after seeing `news_day`).
  Treat every number as development evidence.
- Spreads are estimated from trades, as in the full analysis (REVIEW.md, threat 1).
- Google News RSS returns at most 100 items. 24% of searches hit that cap, which undercounts news
  on busy outcomes.

## Run

```bash
python spinoffs/news_link/pipeline.py universe | trades | shocks | news | placebo   # cached in cache/
python spinoffs/news_link/pipeline.py analyze    # reversal tables
python spinoffs/news_link/costs.py               # after-cost table -> results/costs.csv
```

`costs.py` needs `maker_fade/results/taker_A.csv` (from `maker_fade.py run`).
