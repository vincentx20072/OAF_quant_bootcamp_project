# Live order books: checking blind test 2

Spinoff idea 2 in [../IDEAS.md](../IDEAS.md). **Status: recording** (28-day window; see `cache/state.json` for the start).

Blind test 2 passed: politics shocks with an *estimated* spread ≤ 2c earned +1.30c after costs. But that
estimate both selects the shocks and prices them (REVIEW.md, threat 1). This spinoff records the real
books every minute from now on and checks two things on shocks detected live with the backtest's own code:

1. **The spread.** Is the quoted spread really ≤ 2c when the rule fires?
2. **The trade.** Does strategy A make money on the recorded books, 100 contracts walked through the book,
   with the real fee?

The rule and the measurements were fixed before recording started: [PREREGISTRATION.md](PREREGISTRATION.md)
and `prereg.json`.

## Running it

```bash
cd spinoffs/live_books
python live.py register                      # once; already done
nohup ./run.sh >/dev/null 2>&1 &             # recorder, restarts itself after a crash
python live.py status                        # any time: shocks so far and their quoted spreads (no P&L)
python live.py eval                          # once, after the window closes
kill "$(cat cache/run.pid)"                  # stop
pytest -q .                                  # offline tests
```

`run.sh` uses `caffeinate -i`, which stops the Mac idling to sleep, but closing the lid still sleeps it.
Gaps show up in `cache/recorder.log` (heartbeats every 30 minutes). An entry or exit snapshot more than
5 minutes late counts as missing.

## Files

| Path | What |
|---|---|
| `live.py` | universe, book recorder, live shock detector, `status`, `eval` |
| `probe.py` | the endpoint probe behind the design (`cache/probe.json`) |
| `cache/books/` | one row per book per minute: touch, sizes, depth within 2c, price to walk 100 / 1000 contracts, last trade |
| `cache/universe/` | the universe at each 6-hourly refresh |
| `cache/shocks.jsonl` | every shock detected live (all categories), with the estimated spread at detection |
| `results/` | written by `eval` |

## What the probe found (2026-11-29)

- Gamma `/markets/keyset?closed=false&volume_num_min=250000` gives ~1,050 open markets. 298 of them are
  politics by `guess_category`. Only **71 (in 37 events) pass blind test 2's event filters** (≤ 25 markets,
  largest ≤ $20M), because the big election events are excluded.
- `POST /books` returns `last_trade_price`, `tick_size` and `timestamp` (the last change), and up to ~100 levels.
  All ~1,050 books take ~1 s.
- Politics fees: `feeSchedule.rate` is 0.01 (`politics_fees`), 0.05 (`politics_elections_fees`), or fees are off.
  Blind test 2 charged 0.01 wherever fees were on (`takerBaseFee / 1e5`), so it undercharged the 0.05 markets.
  The live trade uses the real rate; the backtest replica keeps 0.01 for comparability.
- First snapshot: the median quoted spread in the rule universe was 0.9c, and 82% of books were ≤ 2c. That's a
  quiet-time snapshot, not the moment of a shock, which is what this measures.

## Design notes

- Detection is the backtest's `detect_shocks` on trade bars, run only on complete minutes. A cheap trigger
  (book mid or last trade moving ≥ 6pp in an hour) plus a 30-minute sweep of every market decides *when* to
  fetch trades. The paper trade uses the snapshots at t0 + 1 and t0 + 361 minutes whenever detection
  happened, so the lag doesn't affect the result; it's logged as `detect_lag_min`.
- Only the YES (outcome-0) book is recorded. Buying NO is priced as 1 − YES bid, as in CLAUDE.md.
- `eval` re-detects every shock from trades fetched afterwards (the backtest replica). `replica_match`
  says whether the backtest would have found the same shock at the same minute.
- Expected sample: perhaps 10–40 rule trades in 28 days, so the P&L test will probably be underpowered.
  The spread measurement is the main result.
