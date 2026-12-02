# Fading the Shock: talk script

For `Fading_the_Shock_OAF.pptx` (11 slides). About 9–10 minutes at a relaxed pace.
Lines in [brackets] are cues, not to be read out. Every number matches the slides
(broad market, training period up to 5 June 2026).

If three of you present, the natural hand-offs are marked **Hand-off**: slides 1–5
(research), 6–9 (strategies), 10 and questions.

---

## 1. Title (15 s)

Hi, we're Vincent, Myroslav and Dara, and our project is *Fading the Shock*.

On Polymarket, prices sometimes jump sharply within a few minutes. We asked: when do those
jumps come back, and can the rest of the market tell us which ones will?

## 2. Contents (15 s)

There are two parts. First the research: the idea, two real examples, and which market the
idea works best in. Then the strategies: we take that market and test six trading strategies
on it. We'll cover the data, the signal, four control strategies, two new ones, and finally
how robust the result is and what could break it.

## 3. Introduction (60 s)

[left] Here's the idea. When real news arrives, it moves several outcomes at once. If one
candidate becomes more likely to win, the others have to become less likely. But a single
order from someone with no new information only moves the one book it trades in.

So if one outcome jumps and the others don't react, which we call an *incoherent* jump, it's
more likely to be noise, and it should come back. Our trade is simple: fade the incoherent
jumps and leave the coherent ones alone.

[right] The market is Polymarket's multi-outcome events, for example *"Which company has the
best AI model at the end of March?"* Each outcome is its own contract, which we call a
*leg*. Exactly one leg pays a dollar, so the prices are probabilities and should add up to
about 100%. The books are thin, so one order can push a price by several points.

[illustration] These two pictures use made-up prices. On the left, leg 1 drops 20 points
and the other legs pick it up, so the total stays at 100%. That looks like news, so we don't
trade. On the right nobody follows and the total drops to 80%. That looks like one order,
so we fade it.

## 4. Example: two real shocks (75 s)

Here are two real cases. In both, Google drops in an AI-model market.

[left] On the left, on 15 January, about 410 dollars of selling clears all of Google's bids
at 83%. The next few trades are tiny, three or four dollars each, and they print anywhere
from 59 to 80%. There was almost nothing in the book underneath. No other leg rises to take
up the slack: CR5, our coherence measure, is minus 0.06, which is basically zero. Within 75
minutes new bids arrive, and trades are back at 69 to 80%.

[right] On the right, on 6 February, Google falls from 83 to 51% on 4,600 dollars of
trading. At the same time a 1,600-dollar buy lifts Anthropic from 7 to 36%, and to 40% five
minutes later. The other legs make up the whole move, so CR5 is 1.02. That's what news looks
like, and six hours later Google is still at 51.

One caution about the left-hand case: right after the sweep the ask was still near 80, so
you could never actually have bought at 59. That's the cost problem we come back to at the
end.

## 5. Research findings (75 s)

Before building strategies we had to pick a market. We took seven sectors, 200 events each
from 2024 to 2026, and ran two studies on each: a *simple-fade study*, which fades every big
jump, and a *coherence study*, which uses the signal you just saw.

[table] Each row is a market. The main columns are strategy E, the one that fades only the
jumps the other legs ignored. We'll define it properly in a minute. Broad comes first: 330
trades, a 55% hit rate, and a gain of 1.83 cents a trade before costs. That's almost double
the next market. It also stays first when we strip out thin moves, at 1.55 cents.

The simple-fade study on the right points the same way: of these six markets, broad has the
biggest bounce and one of the tightest spreads. The two studies measure differently, so
compare markets within a column, not across columns.

[weather box] Weather actually bounced the most. But almost all of its trading happens in
the last two days before an event ends, which our shock rule deliberately skips. Only 11 of
its 236 shocks were usable, too few to test.

So we take broad forward into the strategy tests.

**Hand-off**

## 6. Data (60 s)

Broad is 200 general multi-outcome events from 2024 to 2026: mostly politics, culture and
crypto, with no sports and no weather. Everything comes from Polymarket's public APIs. The
event list comes from the Gamma API, and every single trade from the Data API, with its
price, size, side and wallet.

One important limitation: Polymarket keeps no order-book history. So our minute prices are
built from trades, as the volume-weighted trade price in each minute.

Everything after 5 June 2026, about 30% of the shocks, is sealed as a test period that we
haven't looked at. Before that date we have 160 events, about 1,200 legs, 736,000 trades and
69 million dollars traded.

[chart] The detector finds 3,157 shocks, but most of them have a data problem. 90% are thin
moves made of a few small trades, half come after an hour with no trading, and half are at
extreme prices. We keep the thin moves and drop everything else, which leaves 557 usable
shocks. Those are what the strategies trade.

## 7. Signal (60 s)

A shock is a big one-hour move on one leg: more than 0.4 in log-odds, which is about 10
points around 50% and less near the edges, and at least 3 points. We skip prices below 3% or
above 97%, and the last 48 hours before an event's scheduled end. Each leg gets at most one
shock every six hours.

Tau is the minute the jump really started, meaning the biggest one-minute move. We measure
every change from the minute before it.

[formula] Five minutes after tau we compute CR5: how much of the jump the other legs have
offset. It's minus the change in the other legs, divided by the change in the jumped leg. A
value of one means they fully offset it, as news would. Zero means nobody followed, as with
a single order. Below 0.3 we call the jump incoherent.

[chart] In broad, 72% of shocks are incoherent. Note that 39% have a CR5 of exactly zero.
That's almost always because no other leg traded at a new price in those five minutes, so a
zero partly means "quiet", not only "ignored".

## 8. Control strategies (60 s)

To test the idea we first need a baseline. These four control strategies fade every shock,
whatever the other legs did. They differ only in when they enter:

- A enters at detection.
- A5 enters five minutes after the onset, which is when CR5 becomes known.
- B enters half an hour after detection.
- C enters once trading calms down: volume back, price flat.

[shared box] Everything else is the same for all six strategies. After a jump up we buy NO,
after a drop we buy YES. We fill 60 seconds after the signal, at that minute's trade price.
We exit at whichever comes first:

- half the jump is given back, which is our target;
- the jump extends another 50%, which is our stop;
- the other legs move 5 points in the way news would push them;
- six hours pass;
- the event resolves.

Costs are a 2-cent bid-ask spread plus Polymarket's taker fees, about 2.07 cents a trade in
total.

[table] Before costs, all four make money: 0.7 to 1.2 cents a trade, with A5 best at 1.19.
After costs they all lose about a cent. Fading blindly doesn't pay.

## 9. New strategies (75 s)

Our two new strategies add exactly one condition: only fade if the other legs didn't
follow, that is, if CR5 is below 0.3. E is A5 with that filter, and F is C with it. Side,
fills, exits and costs stay the same.

[top right] Compared with A, the simplest fade, E wins on every count. Its hit rate is 55%
against 53%. It gains 1.83 cents before costs against 0.93, almost double. After costs it
loses only 0.24 cents instead of 1.14.

[bottom right] The cleanest test compares shocks at the same entry time. At A5's entry, the
coherent shocks that E skips make only 0.22 cents a trade, and the incoherent ones it keeps
make 1.83. So the filter is doing the work. F shows the same pattern at the exhaustion
entry: from 0.86 up to 1.24.

[cost bar] After the 2-cent spread and 0.07 cents of fees, E sits at minus 0.24 cents. It
would break even with a spread under 1.76 cents.

**Hand-off**

## 10. Evaluation and risks (90 s)

E made the most of the six strategies, so we stress-tested it.

[left table] It holds without thin moves, at 1.55 cents with a t-statistic of 3.5, clustered
by event. It's positive in every year and strongest in 2025, although the 2024 and 2026
numbers aren't significant on their own. If we drop the five best events the gain roughly
halves, to 0.88 cents, but it's still positive.

Because our prices come from trades, part of any reversion could just be bid-ask bounce. On
a measure that removes the bounce, incoherent shocks still drift back by about 0.7 cents,
while coherent ones keep going. That's the direction our idea predicts, though on its own it
isn't significant.

There are two honest caveats. First, the gain is concentrated: five events give 59% of it,
and politics events give 55%. Second, we picked broad after seeing every market, so the real
check is its sealed test period, which we haven't opened yet.

[right table] These are the risks we couldn't test:

- We charged a fixed 2-cent spread because there's no order-book history. Above 1.76 cents,
  E loses money.
- We assumed a fill at the trade price a minute later, when books are thin right after a
  jump.
- We don't know how much size the trade can take.
- Bots or other faders could take the edge first, and fees can change.

So before costs, coherence does pick out the jumps that come back. Whether that survives live
costs and the sealed test period is the open question.

## 11. Thank you (5 s)

Thank you. We're happy to take questions.
