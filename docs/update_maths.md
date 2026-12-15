# How version B moves away from the market

Code: `boj/market_prior.py` (version A) and `boj/update.py` (version B).
Your inputs: `config/rulebook_v1.yaml` and `data/signals.csv`.

## The idea in one line

> Start from the market's probabilities. Move them only by amounts written down in
> advance, for signals written down in advance. Log the result automatically.

That is the difference from "read the news and pick 70%": the number comes out of a
rule you can show an interviewer, and every move away from the market has a named
cause and a size you committed to before seeing the outcome.

## Step 1: the market prior (version A)

For one meeting, each venue quotes a YES price for each outcome. We take the
mid of bid and ask, add Kalshi's two cut contracts into one `cut_any`, check the
prices add to roughly 1, divide by their sum so they add to exactly 1, and average
the venues. A small floor stops any outcome being exactly 0.

Example (14 Dec 2026 snapshot, March 2027 meeting, Polymarket only):

| | cut_any | hold | hike25 | hike_gt25 |
|---|---|---|---|---|
| mid prices | 0.027 | 0.505 | 0.435 | 0.022 |
| version A | 0.027 | 0.511 | 0.440 | 0.022 |

## Step 2: Bayes' rule in log-odds form

Use `hold` as the reference. For any other outcome k, Bayes' rule says

    P(k | E) / P(hold | E)  =  P(k) / P(hold)  ×  P(E | k) / P(E | hold)
       posterior odds       =    prior odds    ×   likelihood ratio (LR)

Take logs and the multiplication becomes addition:

    log posterior odds_k = log prior odds_k + s_k,       s_k = log LR_k

Then turn odds back into probabilities by normalising:

    p'_k = p_k · e^{s_k} / Σ_j p_j · e^{s_j}         (s_hold = 0)

**Check it on a whiteboard.** Two outcomes, prior 50/50, a signal with LR = 3 for
hike: prior odds 1, posterior odds 3, so P(hike) = 3/4 = 0.75. In logs:
0 + ln 3 = 1.10, and 1/(1 + e^{-1.10}) = 0.75.

## Step 3: where s_k comes from

Each signal i has a number β_ik for each outcome k (in the YAML as `log_lr`): the
log-LR **per unit** of the signal. Each observation in `signals.csv` has a value x_i
(+1 for a hawkish leak, or +0.2 for a CPI print 0.2pp above consensus). Then

    s_k = Σ_i  x_i · β_ik

and s_k is clipped to [−cap, +cap].

Worked example. March 2027 meeting, A gives P(hike25) = 0.440, P(hold) = 0.511.
Suppose (purely hypothetically) β_hike25 = 0.3 for a press leak, and a Nikkei story
says the BoJ is leaning to hike (x = +1):

    prior log-odds (hike25 vs hold) = ln(0.440 / 0.511) = −0.150
    + 0.3                                               = +0.150
    hike25 odds rise by e^{0.3} = 1.35

With the other outcomes unchanged, P(hike25) goes from 0.440 to about 0.51 and
P(hold) from 0.511 to about 0.44. That is the "market 44%, rules say 51%, because of
this leak" sentence, with every step auditable.

## The most important subtlety: β is a *residual* likelihood ratio

By the time we snapshot, the market has usually already reacted to a public leak.
If β measured how informative leaks are **in general**, we would count the leak twice:
once in the market price and again in our update. So β must measure **how far the
market under-reacts (β > 0) or over-reacts (β < 0)** to the signal.

That is exactly what the later estimation slice does: a logistic regression of
past decisions on logit(market probability) with its coefficient fixed at 1 (an
*offset*), plus signal terms. The signal coefficients are then the residual log-LRs.
A ridge penalty shrinks them towards 0, i.e. towards "the market is right". If you
cannot estimate a β, 0 is the honest value, not a guess.

## Rules that stop double counting

| Rule | Why |
|---|---|
| only observations with `observed_at_utc` ≤ snapshot time | no hindsight |
| `expires_after_days` | old news is in the price |
| latest observation of each signal wins | a new leak supersedes the old one |
| one signal per **cluster** (the largest effect) | Ueda, a deputy and a source story often reflect one board view; adding them is naive-Bayes double counting |
| `meetings_ahead` | a leak about January says little directly about April |
| `cap_log_odds` | bounds the damage from a wrong rulebook |

What the cap means: a cap of c lets odds move by at most a factor e^c.

| cap | max odds factor | from 50% | from 10% |
|---|---|---|---|
| 0.25 | 1.28 | 56% | 12% |
| 0.5 | 1.65 | 62% | 15% |
| 1.0 | 2.72 | 73% | 23% |

## Honest limits (say these before an interviewer does)

* **Small sample.** The BoJ moved rates only a handful of times between 2006 and
  2026, and only 2–4 meetings a year are genuinely contested. A β estimated on BoJ
  data alone will have a confidence interval wider than the β itself. That is why:
  generic signals (CPI surprise) are pooled across the Fed, ECB, BoE and BoJ; β is
  shrunk hard to 0; and the cap is small.
* **Hindsight in calibration.** When β is estimated, every signal value must be what
  was known at the time: the first-release CPI and the consensus of the day, not
  revised data; the story's publication timestamp, not the date you remember it.
  Choosing *which* signals to include after living through 2024–26 is itself
  hindsight; design on 2024–25, freeze, test on 2026 once.
* **Live vs reconstructed.** Version B rows logged by the daily bot cannot be changed
  by signals added later. Anything recomputed from `signals.csv` after the fact is a
  reconstruction and must be labelled pseudo-out-of-sample.
* **Each meeting is updated on its own**, so the path need not be consistent (more
  chance of a January hike should mean less of a March one). The scenario layer fixes
  this later.
* **Market probabilities are risk-neutral prices** from thin markets. Version A is a
  benchmark, not the truth.

## How you test whether this works

Versions A and B are logged side by side, with your typed version C. If B does not
beat A (Brier/log score, curve convergence), the signals carry nothing the market
lacks, which is a fine and defensible result. If C does not beat B, drop the overlay.
