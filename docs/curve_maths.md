# How the market's rate path is read from TONA futures

Code: `boj/curve.py`. Settings: `config/path_v1.yaml`. Data: JPX settlement prices, BoJ fixings.

## The idea in one line

> Each futures price is an average of the overnight rate over three months. Find the BoJ path whose averages match all the prices.

## Step 1: one price, by hand

The March 2027 contract covers 17 March to 15 June 2027 (91 days). On 29 December 2026 it settled at 98.315.

    expected average TONA  = 100 − 98.315            = 1.685%
    if the BoJ does nothing: TONA stays at 1.477,
    compounded daily over 91 days                    = 1.480%
    gap                                              = 20.5bp

A 25bp hike in March applies from 19 March, so it counts for 89 of the 91 days. A hike in
April applies from 30 April and counts for 47. So

    20.5 ≈ (89/91)·x_March + (47/91)·x_April + (a move before the contract starts counts in full) 1·x_January

where x is the expected move at each meeting in bp. (The code's shares are about 0.4% higher, because of compounding.)

## Step 2: the spread

The futures pay on TONA, but we want the policy rate. TONA is 1.477 when the policy rate is
1.50, so the spread is −2.3bp. Ignore it and every rate is 2.3bp too low, which is
2.3/25 = 9 percentage points of hike probability. That is bigger than any edge we could
hope for, so the spread is measured each day from recent fixings and saved with the path.

## Step 3: too many paths fit

Five contracts, eight meetings. Five equations cannot pin down eight unknowns. For example, Step 1
is solved by a big March move and no April move, or by a smaller move at each.

So we ask for the path that makes one total as small as possible:

    Σ (futures miss / 0.25)²  +  Σ (x_j − prediction-market move / 2.5)²  +  Σ ((x_{j+1} − x_j) / 25)²

The numbers underneath are how far off, in bp, each source may be. Futures get 0.25, so they
are matched almost exactly. Prediction markets get 2.5: they decide the split where they exist (January to
April now). Smoothness gets 25: it only fills in what nothing else says.

**On a whiteboard.** Write each term as a row "left side = right side", divide by its number, and
stack the rows into M x = b. The answer is ordinary least squares, x = (MᵀM)⁻¹Mᵀb.

**The two-meeting toy version.** One contract says x₁ + ½x₂ = 20. Smoothness alone says x₁ = x₂,
so x₁ = x₂ = 13.3. If prediction markets say x₁ = 19 and x₂ = 4, the closest point on the line is
x₁ = 18.2, x₂ = 3.6. Same price, very different March odds. This is why the path is saved both
ways (`change_bp` and `change_bp_futures_only`).

## From a move to a probability

If the only choices are hold and +25bp, P(hike) = x/25. That breaks if a cut or a 50bp move is
possible, because x is only an average. So we store the move, not a probability.

## Honest limits

* Meetings that share a contract are split by assumption. The rate a few months out is solid; the
  odds for one meeting are not. Never quote those without saying how they were split.
* Prediction-market prices are saved hours after futures settle, so news in between can cause a small mismatch.
* Prices include a risk premium, which grows with distance.
* The last contract runs into 2028. No 2028 meeting is modelled (dates are not published), so late 2027 absorbs any 2028 move.
* The settings were chosen after looking at 29 December 2026 prices. They must not be tuned later to make forecasts score better.
