# Station clock: weather shocks vs airport observation times

Spinoff idea 7 in [../IDEAS.md](../IDEAS.md). On the measurement day, a daily temperature market
moves on the resolving station's observations. Those arrive on a clock: airport METAR reports,
usually every 30 or 60 minutes. A shock that starts just after a report is plausibly information;
a shock that starts between reports has no new data behind it. If that distinction is real,
between-report shocks should revert more, and that would be a signal for choosing which shocks to fade.

## Probes (2026-11-29)

- **Which station.** Each market's `resolutionSource` is a Weather Underground daily-history URL
  ending in the station's ICAO code, e.g. `.../gb/london/EGLC` (London City), `.../fr/bonneuil-en-france/LFPB`
  (Paris-Le Bourget), `.../br/guarulhos/SBGR`. The rules say the market resolves on the highest
  (or lowest) temperature WU records for that station and day, in whole degrees.
- **Observation times.** The Iowa Environmental Mesonet ASOS archive
  (`mesonet.agron.iastate.edu/cgi-bin/request/asos.py`, `data=metar`, `report_type=3,4` for
  routine and special reports) returns each raw METAR with its observation time. EGLC reports at :20
  and :50 past each hour. The service rate-limits quickly, so requests are paced: one request
  per station for the whole period.
- **Caveat.** The archive gives the *observation* time, not when the report became public or when
  WU displayed it. Publication usually follows within minutes, so the "after a report" window
  below is 20 minutes wide.

## Design (written before the sample was downloaded)

**Sample.** Rebuilt with the full analysis's own weather pipeline: `fetch_weather_universe.py
--per-quarter 39 --seed 3` (about 3× the README default, to approach the `weather_x3` run's
~300 events), then `fetch_trades.py` and `build_shocks.py --dataset weather`, unchanged. Shocks
are restricted to `shock_phase == "measurement_day"` (local measurement day at the market's city).
The full analysis's train/test split doesn't apply: spinoffs may use the niche-research samples, and
everything here is development data.

**Observation features, all known at the shock's onset** (`start_minute`, the first minute of the
move). Only reports with observation time before the onset are used.
- `mins_since_report`: minutes from the latest report to the onset.
- `after_report`: `mins_since_report < 20`.
- `new_extreme`: whether that latest report set a new running high (for "highest temperature"
  markets) or low (for "lowest") for the local day so far, in whole °C from the METAR temperature group.

**Outcome.** `rev_360`: cents the shocked price gave back 6 h after detection, signed so that
positive = reverted (same definition as news_link). Also Strategy A net P&L per share, from the full
analysis's own `run_strategy` with the weather config (fee rate 1%).

**First stage (is the clock real?).** If reports drive measurement-day shocks, onsets should
cluster in the 20 minutes after a report, more often than the share of the day those windows cover.
Reported as the observed vs expected share, by station reporting interval.

**Primary test (the one test).** Do between-report shocks (`after_report` false) revert more than
after-report shocks? Difference in mean `rev_360`, t clustered by event, two-sided, |t| > 1.96.

**Secondary (reported in full).** The same comparison split by `new_extreme`; Strategy A net P&L
in each group; the first-stage table.

**What would kill it early.** Fewer than ~100 measurement-day shocks with a matched station, or
no first-stage clustering. In either case the result is reported and the idea stops there.
