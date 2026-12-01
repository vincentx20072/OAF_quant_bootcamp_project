# Fading the Shock

**Question.** When one outcome in a Polymarket event jumps sharply in price, does the jump
tend to reverse, and can you profit by trading against it?

**Answer so far.** The jump does partly reverse, but trading costs eat the profit. And
the twist we set out to test, that jumps the *other* outcomes don't confirm reverse
more, came out the other way.

---

## The idea in one example

A Polymarket event has several mutually exclusive outcomes ("legs"), and exactly one pays $1.
So the leg prices should add up to about 100%. Suppose candidate A jumps from 30% to 45%:

| Leg | Before | After: **coherent** shock | After: **incoherent** shock |
| --- | --- | --- | --- |
| Candidate A | 30% | **45%** (+15) | **45%** (+15) |
| Candidate B | 40% | 31% (−9) | 40% (0) |
| Candidate C | 20% | 16% (−4) | 20% (0) |
| Other | 10% | 8% (−2) | 10% (0) |
| **Sum** | 100% | 100% | **115%** |
| CR₅ (coherence ratio) | | **1.0**: the other legs moved to make room | **0.0**: nobody else agreed |

- A **coherent** shock looks like real news: the whole market reprices.
- An **incoherent** shock looks like one large order pushing one order book. Our hypothesis was that
  these should snap back more, so they're the ones worth trading against ("fading").
- The catch: arbitrage bots see the 115% sum and sell every leg within minutes, which can make
  a noise shock *look* coherent later. That's why coherence is measured early, at 5 minutes (CR₅).

Exact definitions (shock, onset τ, CR_h, restoration share R, flow coherence, exits, execution)
are in [CLAUDE.md](CLAUDE.md). Every parameter is in [config.yaml](config.yaml).

## What we found

Source: the niche research in [`niche-research/`](niche-research/) (8 samples, 10,874 shocks,
6-hour hold, cents per $1 contract), reviewed by P4 in [docs/evaluation/REVIEW.md](docs/evaluation/REVIEW.md).

| Finding | Number |
| --- | --- |
| Shocks partly reverse (before costs) | **+0.5c to +3.6c** per contract, positive in all 8 samples |
| ...but costs eat it (after spread and fees) | **−0.4c to −3.5c**, negative in all 8 samples; spread paid ≈ 3c |
| Waiting doesn't help | ~45% of the 6-hour bounce has already happened by minute 30 |
| Blind test 1 (politics + general, tight spread, fast spike) | **failed**: −0.67c, t −0.49 |
| Blind test 2 (politics, spread ≤ 2c at detection) | **passed**: +1.30c, clustered t 2.76, 1,266 trades. But it's fragile and shrinking (2024 +3.06c, 2025 +1.38c, 2026 +0.66c) |
| Posting a resting order instead of paying the spread ([maker fade](spinoffs/maker_fade/)) | **fails**: fills land on the shocks that keep going (−3.2c filled vs +1.3c unfilled) |

**The plan's four hypotheses** (P4's answers from the full analysis):

| | Hypothesis | Answer |
| --- | --- | --- |
| H1 | Fading at detection (A) makes money after costs | **No.** Yes before costs |
| H2 | Waiting for exhaustion (C) beats a fixed 30-min delay (B) | **No.** C is slightly worse |
| H3 | Incoherent shocks (low CR₅) are better to fade | **Reversed**, on indirect evidence: unconfirmed shocks bounced *less* (2.9c vs 4.2c, weather). A direct CR₅ test is still to run |
| H4 | The coherence filter improves exhaustion entries | **No.** It picks the worse trades |

## How the pipeline fits together

Four people build one pipeline in parallel. Each role reads and writes only through
`fts.io`, so everyone can work against synthetic data before the real data arrives.

```mermaid
flowchart LR
    D["<b>P1 Data</b><br/>events, minute mids,<br/>books, trades, fees"]
    S["<b>P2 Signals</b><br/>shocks, onset τ,<br/>CR_h, E_h, R, FC_h"]
    B["<b>P3 Backtest</b><br/>entries A, A5, B, C, E, F<br/>fills, fees, exits"]
    E["<b>P4 Evaluation</b><br/>train/test seal, clustered SEs,<br/>H1–H4 table, costs ×1/2/3"]
    Y["synthetic.py<br/>(stand-in data until gate G1)"]
    D -- prices --> S -- shocks --> B -- trade logs --> E
    Y -.-> S
    Y -.-> B
    Y -.-> E
```

| Role | Who | Folder | Status |
| --- | --- | --- | --- |
| P1 Data | Vince | [`main-pipeline/fts/data/`](main-pipeline/fts/data/) | Pipeline, API probe findings, book recorder, sample release |
| P2 Signals | daran | [`main-pipeline/fts/signals/`](main-pipeline/fts/signals/) | Shock detection, onset, CR/E/R/FC metrics |
| P3 Backtest | Evan | [`main-pipeline/fts/backtest/`](main-pipeline/fts/backtest/) | Engine, entry rules, look-ahead guard, runner |
| P4 Evaluation | myroskaN | [`main-pipeline/fts/evaluation/`](main-pipeline/fts/evaluation/) | Train/test seal, clustered stats, H1–H4 table, [review](docs/evaluation/REVIEW.md) |

**Where things stand:** all four roles' acceptance tests pass (`pytest -q`: 83 passed), but the
pipeline still runs on **synthetic** data. Gates G1 (real data, `data.source: real`), G2 (frozen
shock table) and G3 (`params_locked` + git tag) haven't been reached. Its one real-data run (250
events ending in 2024) is in [`main-pipeline/results/plan_coherence_2024/`](main-pipeline/results/plan_coherence_2024/);
the other headline results above come from `niche-research/`.

## What's in this repo

```
README.md, CLAUDE.md        this page; the shared brief every Claude session reads
config.yaml                 every main-pipeline parameter (changing a key needs all four to agree)
main-pipeline/              MAIN PIPELINE: the team's P1-P4 project
  fts/                      io.py, schemas.py (data contract), synthetic.py, one folder per role
  tests/                    test_contract.py (shared) + acceptance/test_pN_*.py (each role's definition of done)
  scripts/, results/        real-data runs (plan_coherence_2024: the 2024 coherence test, deck slides 12 and 18)
niche-research/             NICHE RESEARCH: proposal Strategies A-D market by market on broad, weather,
                            niche and politics samples, two blind tests; own package, scripts, results
presentation/               the deck (Fading_the_Shock.pptx), drawing on both
docs/                       project plan (PDF) and P4's evaluation protocol, review and deck notes
spinoffs/                   side projects built on the results; status in spinoffs/IDEAS.md
overnight-intraday[archive]/  earlier, separate mini-project (US stocks: overnight vs intraday returns)
```

**Spinoffs** ([full list and status](spinoffs/IDEAS.md)):

| Spinoff | Question | Status |
| --- | --- | --- |
| [`news_link/`](spinoffs/news_link/) | Can shocks be matched to news headlines? | Prototype |
| [`maker_fade/`](spinoffs/maker_fade/) | Does earning the spread instead of paying it rescue the fade? | Done: no |
| [`wallets/`](spinoffs/wallets/) | Do shocks driven by new or small wallets revert more? | Design written, not yet run |
| [`station_clock/`](spinoffs/station_clock/) | Are weather shocks between station reports noise? | Design written, not yet run |

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest -q                          # 83 tests, all passing on synthetic data
python -m fts.backtest.run         # P3: run every strategy, save one combined trade log
```

The niche research has its own setup and scripts: see [niche-research/README.md](niche-research/README.md).
The overnight vs intraday project (archived): see [overnight-intraday[archive]/README.md](overnight-intraday%5Barchive%5D/README.md).

## Team rules (short version)

- **Own folder, own branch:** `p1-data`, `p2-signals`, `p3-backtest`, `p4-evaluation`. Shared files
  (`CLAUDE.md`, `schemas.py`, `synthetic.py`, `io.py`, config keys) change only with all four agreeing.
- **Read and write through `fts.io`**: `load("prices")`, `save(df, "shocks")`.
- **No magic numbers:** every parameter comes from `config.yaml`.
- **No look-ahead:** an entry rule may only read columns available at its entry time. P3's
  `ShockView` raises an error otherwise.
- **The test period is sealed** until P4 sets `params_locked: true` and tags `params-locked`.
- `pytest` must pass on `main`. Skips are fine, failures are not.
