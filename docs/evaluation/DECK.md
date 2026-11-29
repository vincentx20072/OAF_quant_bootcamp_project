# Deck plan and literature (P4)

> **Update 29 Nov:** Vince's finished analysis (`full-analysis/`) already has an 18-slide
> deck. P4's audit of it, and the fixes it needs, are in [REVIEW.md](REVIEW.md). The
> outline below was written for the starter pipeline. Its H1–H4 slide (7) still applies:
> REVIEW.md section 3 answers it from the full analysis.

Every number on a slide comes from `data/out/real/results_<period>/` or P2's event-study
output. Nothing is typed in by hand. Train-period numbers are labelled "train"; the
test and hold-out numbers are shown as they come out, including if they're worse.

## Slides (8 + backup)

| # | Slide | Content | Owner of the input |
| --- | --- | --- | --- |
| 1 | The question | One line: does a shock that linked contracts ignore revert more than one they agree with? The 30% → 42% example: other legs fall 12pp (coherent) vs. barely move, so the event sums to 1.10 (incoherent). | P4 |
| 2 | Why it could work | Informed flow reprices the whole event; one large order hits one book. Prior work: volume-driven moves revert, informed ones don't (see literature). | P4 |
| 3 | Data | Universe, number of events / legs / shocks, period, where the mids come from, the data-quality note. | P1 |
| 4 | Signal | Log-odds shock rule and CR_5 in one equation each; why we measure coherence at 5 min (arbitrage bots restore the sum within minutes). | P2 |
| 5 | **Headline: event study** | Average price path after coherent vs. incoherent shocks, with bands. | P2 |
| 6 | Strategies | Forest chart `strategies.png`: mean net P&L per trade, 95% CI clustered by event, train then test. | P3 → P4 |
| 7 | H1–H4 verdicts | `hypotheses.csv` as four lines: supported / not, difference in pp, adjusted p. Number of variants tried. | P4 |
| 8 | Can you trade it? Caveats | Net at 1×/2×/3× cost and the break-even multiple; depth cap; who restores the sum (the restoration share R: shocked leg reverts vs. others catch up); what would break it in real life. | P3, P2, P4 |
| B1 | Hold-out category | Same table for the hold-out category. | P4 |
| B2 | Robustness | Cost multiples, CR threshold, k. | P3 |
| B3 | Method details | Train/test split, purge, seal, clustered SEs, Bonferroni. | P4 |

## Literature (short review)

**Check each reference against the journal before it goes on a slide.** These are
standard papers I'm confident exist with these titles. Volume and issue numbers are left
off on purpose, so nothing in this list is a guessed detail.

Prediction markets and their biases
- Wolfers & Zitzewitz (2004), "Prediction Markets", *Journal of Economic Perspectives*.
  Prices as probabilities; when markets aggregate information well.
- Thaler & Ziemba (1988), "Anomalies: Parimutuel Betting Markets: Racetracks and
  Lotteries", *Journal of Economic Perspectives*. The favourite–longshot bias.
- Snowberg & Wolfers (2010), "Explaining the Favorite–Long Shot Bias: Is It Risk-Love or
  Misperceptions?", *Journal of Political Economy*. Why low probabilities are overpriced.
  Relevant to our 3% / 97% exclusions and to shocks on long-shot legs.
- Rothschild & Sethi (2016), "Trading Strategies and Market Microstructure: Evidence from
  a Prediction Market", *Algorithmic Finance* (as in the team deck; an earlier version of
  this file said *Journal of Prediction Markets*, so check the venue). One large trader moved a single
  Intrade contract away from related markets: the closest precedent for an "incoherent"
  shock.

Informed vs. uninformed price moves, and reversal
- Kyle (1985), "Continuous Auctions and Insider Trading", *Econometrica*. How informed
  and noise flow move prices.
- Campbell, Grossman & Wang (1993), "Trading Volume and Serial Correlation in Stock
  Returns", *Quarterly Journal of Economics*. Price moves on high volume, driven by
  liquidity rather than news, tend to reverse. The equity version of strategy C's logic.
- Llorente, Michaely, Saar & Wang (2002), "Dynamic Volume-Return Relation of Individual
  Stocks", *Review of Financial Studies*. Hedging-driven moves reverse; informed ones
  continue. Coherence is our proxy for which is which.
- Lehmann (1990), "Fads, Martingales, and Market Efficiency", *Quarterly Journal of
  Economics*. Short-horizon reversals in stocks.

Evaluation method
- Petersen (2009), "Estimating Standard Errors in Finance Panel Data Sets: Comparing
  Approaches", *Review of Financial Studies*. Why we cluster by event.
- Cameron, Gelbach & Miller (2008), "Bootstrap-Based Improvements for Inference with
  Clustered Errors", *Review of Economics and Statistics*. The cluster bootstrap.
- Harvey, Liu & Zhu (2016), "…and the Cross-Section of Expected Returns", *Review of
  Financial Studies*. Multiple testing: why we count the variants tried.
- Bailey & López de Prado (2014), "The Deflated Sharpe Ratio: Correcting for Selection
  Bias, Backtest Overfitting, and Non-Normality", *Journal of Portfolio Management*.
