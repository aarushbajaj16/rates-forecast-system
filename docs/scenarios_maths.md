# How the market's scenario weights are worked out

Code: `boj/scenarios.py`. Your inputs: `config/scenarios_v1.yaml`.

## The idea in one line

> If the market believed in a mix of your scenarios, what mix would produce today's futures prices?

## Step 1: price each scenario

In each scenario the BoJ's path is known, so each futures contract has a known average rate.
On 29 December 2026 prices, using the drafts (rates in %):

| Contract | Central | Fast | Late and done | Downturn | Market |
|---|---|---|---|---|---|
| March 2027 | 1.725 | 1.855 | 1.485 | 1.474 | 1.685 |
| June 2027 | 1.880 | 2.131 | 1.731 | 1.229 | 1.855 |
| September 2027 | 1.982 | 2.355 | 1.731 | 1.003 | 1.925 |
| December 2027 | 1.982 | 2.485 | 1.731 | 0.978 | 1.968 |

## Step 2: the market is a weighted average

With weights w (at least 0, adding to 1), each row should satisfy

    w_C·1.725 + w_F·1.855 + w_L·1.485 + w_D·1.474 ≈ 1.685      (and so on)

Why an average of prices is right: a futures price is an expected value, and the expected value over
several worlds is the average over the worlds, weighted by how likely each is.

## Step 3: a two-scenario version for the whiteboard

Take only Central (1.982) and Downturn (0.978) and the December contract at 1.968:

    w·1.982 + (1 − w)·0.978 = 1.968
    w = (1.968 − 0.978) / (1.982 − 0.978) = 0.99 / 1.004 = 98.6%

One price, one unknown. The full version has several prices and several weights, so nothing
fits perfectly and we minimise the squared misses:

    minimise  Σ_contracts (miss in bp / 1)²  +  Σ_meetings (miss vs prediction markets in bp / 2)²
    subject to  w_k ≥ 0  and  Σ w_k = 1

## Step 4: solving it without a black box

To build in "adds to 1", write the last weight as 1 minus the others. Then it is ordinary least squares:

    w = (XᵀX)⁻¹ Xᵀz,   X = scenario prices minus the last scenario's,   z = market minus the last scenario's

The only difficulty is "at least 0". If a weight comes out negative, that scenario should be exactly 0, but
which ones? With four scenarios there are just 15 possible sets of non-zero weights. Try each, throw away
answers with a negative weight, and keep the one with the smallest total miss.

## How much to trust a weight

Move each futures price up and down by 1bp, solve again, and see how far each weight moves. Combine the
moves by adding squares, as for independent errors. That is the `wobble`. On 29 December:

| | Central | Fast | Late and done | Downturn |
|---|---|---|---|---|
| Futures only | 33% ± 17 | 33% ± 11 | 22% ± 6 | 12% ± 5 |
| With Kalshi and Polymarket | 41% ± 5 | 29% ± 3 | 19% ± 5 | 11% ± 2 |

Central is wobbly on futures alone because it is close to a blend of Fast and Late: swapping one for the
other barely changes prices. This is why near-identical scenarios are refused.

## What a gap means

Move 10 points from Central to Downturn. The expected rate on the December contract falls by
0.10 × (1.982 − 0.978) = 10bp, but on the March contract by only 0.10 × (1.725 − 1.474) = 2.5bp. The view
belongs in late-2027 pricing, not in the next meeting.

## Honest limits

* The weights answer "which mix of MY scenarios fits", not "how likely is a recession". Other scenarios, other weights.
* Futures reveal averages only. The market could hold a very different spread of views with the same average.
* Prices include a risk premium, so the weights are not pure beliefs.
* The drafts were written after the December 2026 decision and after seeing these prices. Only days after
  `frozen_on` count towards any track record.
* When a meeting goes differently from a scenario, that scenario is out of date. The code warns, and you write a new version.
