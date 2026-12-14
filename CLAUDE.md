# BoJ Forecast System: Project Context and Design Decisions

Owner: Aarush (first-year Economics, Fitzwilliam College, Cambridge). Macro analyst at CamSIF, covering the Bank of Japan, co-writing the weekly BoJ brief with a pod colleague.
Status as of 14 Dec 2026: design agreed, build not started.

---

## 1. Why this project exists

- Each week the CamSIF macro team makes probability-weighted calls on BoJ meeting outcomes against OIS-implied odds. The calls are expressed as FX trades with entries, stops and risk-reward, and graded the following week.
- Those probabilities are currently set by judgement and feel arbitrary. The goal is to make them systematic and build a public, timestamped, scored track record.
- Career purpose: to stand out for summer 2028 internships (macro hedge funds especially) and the remaining spring weeks (trading firms such as IMC; banks such as Barclays). Interviewers will probe the method, so it must be **defensible, not flashy**.
- Constraints: winter break, shared with online-assessment prep and Tripos work. Python (pandas, NumPy, SciPy, statsmodels). Free or student-accessible data only.

## 2. The core framing (decided)

**The product is a market-anchored, scenario-based forecasting system with a live, timestamped, scored log.** It is not mainly a trading tool and not a purely historical research paper.

The research question that runs through it:
> Do pre-specified signals move my probability-weighted BoJ rate path away from the OIS-implied path in a direction the market later follows?

A "no" is an acceptable, defensible result.

### The unit of forecast is a rate path

This follows advice from a BlueCrest contact. Don't forecast "P(hike at the next meeting)" in isolation. Forecast a **probability-weighted path for the BoJ policy rate over the next 12–18 months**, plus a distribution over rate levels at each meeting. Compare it with the OIS-implied path meeting by meeting, and find which segment of the curve looks most mispriced, which suggests trades like "pay the 2nd meeting, receive the 5th".

His framing, to keep in mind: no model is foolproof. A good model gives an anchor inside your framework. The job is to skew risk-reward in your favour (convexity), not to predict.

Refinement on convexity: convexity is about the *shape* of the payoff, not the win rate. A convex trade can lose small most of the time and win big occasionally, so it can have a win probability below 50% and still positive expected value. If your mean path matches the market's but your distribution differs (for example bimodal), the edge is in volatility or optionality, not in a linear OIS trade.

### Facts that shape the whole design

- The BoJ meets 8 times a year. Most meetings are near-certain holds, and the BoJ usually prepares the ground through domestic press leaks (Nikkei, Jiji, NHK) before acting. The market the day before a decision is almost always right.
- Any edge is therefore likely to be **2–6 weeks before a meeting** (anticipating the leak cycle, timing and size of moves), not the day before.
- There are only about 2–4 genuinely contested BoJ meetings a year, so samples are small. Be honest about this everywhere.

## 3. Architecture (7 layers)

| Layer | What it does |
|---|---|
| 1. Market baseline | Daily snapshot of the OIS-implied path (plus Kalshi and Polymarket for the next meeting), at a fixed time each day |
| 2. Scenarios | 4–5 **frozen, versioned**, BoJ-specific conditional rate paths, each with a sentence of reasoning. Must include a central scenario close to market pricing |
| 3. Implied weights | Each day, fit the scenario weights that best reproduce the market path (constrained least squares on the simplex: w ≥ 0, Σw = 1) |
| 4. Your weights | Implied weights updated by pre-registered signal likelihood ratios, with a cap on the total adjustment |
| 5. Gap | Your probability-weighted path and per-meeting distribution minus the OIS path |
| 6. Expression | Paper meeting-dated OIS spreads or outrights, sized by gap ÷ uncertainty, with a check on whether the view is linear or convex |
| 7. Evaluation | Curve convergence, paper P&L, ranked probability score, Brier and log score vs the market and vs economist consensus |

### Layer 2 rules for scenarios
- Example candidates (Aarush to decide): central/market-like; recession or global downturn (does the BoJ pause or cut from ~1.25%?); severe market drawdown (e.g. an AI blow-up); oil shock extending into 2027 forcing faster tightening.
- Each scenario must be distinct. If two produce near-identical paths, merge them, otherwise the implied weights become unstable.
- Paths must be BoJ-specific: what does the BoJ actually do in this world?
- Revise rarely, with a version number and a changelog entry.

### Layer 3–4: removing arbitrary judgement from the weights
- The starting point is always the **market-implied weights**. With no information, your forecast equals the market's.
- Updates work in log-odds or likelihood-ratio form on the scenario weights, driven by a **pre-registered rulebook** (config/rulebook_vN.yaml).
- **Likelihood ratios should be estimated, not chosen:** fit a logistic regression of decision outcomes on logit(market probability) plus signal dummies, with the market term held at coefficient 1 (an offset). Each signal's coefficient is its *residual* log-likelihood ratio, i.e. how far the market under- or over-reacts to it.
- **Shrink hard towards zero** with a Bayesian prior centred on "the market is right" (a ridge penalty).
- **Pool across central banks** for generic signals such as CPI surprise vs consensus (Fed, ECB, BoE, BoJ). BoJ-specific signals (the press-leak cycle) stay BoJ-only.
- **Cluster correlated signals.** An Ueda speech, a deputy governor's speech and a source story often reflect the same board consensus. Use one likelihood ratio per cluster, to avoid naive-Bayes double counting.
- Freeze the ratios, and re-estimate only on a fixed schedule (e.g. yearly, on data available up to that point).
- Run **three versions side by side** in the live log:
  - A. Market only (implied weights, no changes)
  - B. Rules (A plus estimated, frozen likelihood ratios)
  - C. Rules plus discretionary overlay (B plus any gut adjustment, each with a one-line reason)

  If B doesn't beat A, the signals carry no information the market lacks. If C doesn't beat B, drop the overlay.
- Aarush and his pod colleague each log a number independently before discussing, then average.

## 4. Market-implied data: sources and pitfalls

Sources:
- **BoJ-dated (meeting-dated) OIS**: the right instrument, since each swap covers exactly one window between meetings. Totan Research publishes free probabilities from it (assuming a change takes effect the next business day, in 25bp steps). Check whether Judge Business School or the Marshall Library gives undergraduates Bloomberg or LSEG access for historical data.
- **RateProbability (rateprobability.com/boj)**: bootstraps OIS and computes probability = min(100%, |Δᵢ − Δᵢ₋₁| / step), with a 25bp default step. No full historical archive (only snapshots from 1, 3, 6 or 10 weeks back), so **start snapshotting now**. Check its terms of use before scraping.
- **centralbank.watch**: uses 3-month TONA futures. About two meetings fall in each contract window, so the split between meetings is under-determined and relies on a sparsity penalty. Treat as secondary.
- **Kalshi (KXCBDECISIONJAPAN) and Polymarket**: price each meeting directly and resolve on the official decision. Thin liquidity. Paper comparison only, no real money.
- **Economist consensus** (Bloomberg survey, reported in the news before each meeting): use as a **third benchmark to score against**, not as an input. Survey expectations carry no term premium.

Pitfalls, ranked:
1. **Anchor and spread error.** If TONA trades 2bp away from the policy rate and the wrong anchor is used, a 25bp step gives an 8 percentage-point probability error, bigger than any plausible edge. Make the TONA–policy spread explicit in code.
2. **Step-size assumption.** The linear conversion assumes only hold vs +25bp. It breaks if 50bp is possible or the step size is uncertain.
3. **Cumulative vs per-meeting probabilities.** Some sources quote probabilities cumulative from today.
4. **Term premia.** Negligible one meeting ahead, not further out. Market probabilities are risk-neutral prices. Acceptable as a benchmark, but say so.
5. **Snapshot timing.** Fixed daily time, recorded at the same moment as each forecast.

Historical data is the biggest gap. Options to check: university Bloomberg or LSEG; downloadable historical JPX TONA futures settlements; historical prices for past BoJ markets via Kalshi's API.

## 5. Keeping hindsight out

- Two separate modules that never mix:
  - **Historical reconstruction (2024–26):** only data timestamped at the time (OIS snapshots, publication times of source stories, real-time data vintages). Label it "pseudo-out-of-sample". Acknowledge that rule choices are contaminated by having lived through 2026. Cleaner: design on 2024–25, freeze, then run 2026 once.
  - **Live log:** append-only, with the forecast and the market snapshot taken together. Corrections go in as new rows. Every forecast counts, including dull near-certain meetings.
- **Git commit dates can be backdated, so on their own they prove nothing.** Use server-side timestamps: commits made by GitHub Actions, GitHub issue forms, Google Forms, the dated CamSIF brief, or a publicly posted hash.
- Scenarios and the rulebook are versioned. Changes apply only to future meetings.

## 6. Evaluation

- **Primary: curve convergence.** Regress the change in the market path (from the forecast date to the day before the meeting, per meeting segment) on (your path − market path) at the time of the forecast. A positive slope means the market moved towards you. It has much more statistical power than outcome scoring.
  - Beat dumb benchmarks, not just zero: last week's price, and "shrink 20% towards 50%". This guards against spurious mean-reversion effects.
  - Cluster standard errors by meeting (forecasts overlap).
- **Secondary:** ranked probability score on per-meeting rate distributions; Brier skill vs the market (1 − BS_you/BS_mkt); log score. Score against both the market and economist consensus.
- Define "contested" meetings in advance (market probability between 10% and 90% at T−14) and report them separately.
- Correlated forecasts: average within each meeting first. The effective N is the number of meetings. Use a bootstrap over meetings or a sign test.
- Calibration: with a small N, reliability diagrams are meaningless. Report the average forecast vs the realised frequency, plus a calibration slope with its confidence interval.
- **Other central banks:** run the *mechanical* layer (versions A and B) on the Fed, ECB and BoE for sample size. Keep judgement overlays for the BoJ only. Ideally, other CamSIF analysts log in the same format, giving a team track record.

### What can honestly be claimed
Rough power calculation: a 0.01 Brier advantage per meeting with a standard deviation of 0.05 gives t ≈ 0.6 over 10 meetings. About 100 meetings would be needed for significance. The honest pitch:
> "N live forecasts, BSS = X with a bootstrap CI that includes zero, convergence slope = Y, and this is what would change my mind."

## 7. Trade layer (kept thin)

- **Meeting-dated OIS spreads** are the clean expression: their P&L depends almost entirely on the gap between your path and the market path, so it's attributable. Mark paper positions roughly from the daily implied post-meeting rates.
- FX trades (as required in the CamSIF brief) are a poor test of probability skill, because USDJPY on BoJ day mixes in the Fed, risk sentiment and press-conference tone. Optional: event-study attribution (USDJPY sensitivity per bp of policy surprise) to split FX P&L into the part explained by the decision surprise and the rest.
- Optional: paper-trade prediction-market contracts with expected value = p_you − price and fractional Kelly sizing.

## 8. Tech stack and repo layout

- Python package in a GitHub repo (public from day one preferred: strengthens the timestamp evidence).
- GitHub Actions on a daily schedule: fetch market snapshots and commit them (server-side timestamps).
- Forecasts logged via a GitHub issue form or a commit made by the scheduled job, never by hand-editing a CSV.
- Streamlit dashboard (free hosting on Streamlit Community Cloud from the repo): market vs your path, scenario weights (implied vs yours), per-meeting gap, paper spread trades, running scorecard with confidence intervals.

```
data/          snapshots/ (committed by the scheduled job), forecasts.csv (append-only), signals.csv
config/        scenarios_v1.yaml, rulebook_v1.yaml   ← frozen, versioned, Aarush's judgement
boj/
  curve.py       implied path from per-meeting rates; explicit TONA–policy spread anchor
  scenarios.py   fit market-implied weights (constrained least squares on the simplex)
  update.py      likelihood-ratio updates on weights, cap; versions A/B/C
  mixture.py     per-meeting rate distribution from scenario mixture
  trades.py      meeting-OIS spread gaps, paper P&L marking
  estimate.py    historical logistic regression with market offset + shrinkage
  evaluate.py    convergence regression (clustered by meeting), RPS, Brier/log, bootstrap
app.py           Streamlit dashboard
tests/           synthetic-data tests (e.g. a known mixture → recover its weights)
.github/workflows/snapshot.yml
```

## 9. Build plan

1. **Before the BoJ decision on 18 Dec 2026 (urgent):** repo, daily snapshot workflow running, forecast-log template, and one forecast logged with the current method.
2. **Spec:** data schemas, the maths of each module, what counts as done. Agreed before the engine is built.
3. **Vertical slices, each working end to end on synthetic data first:**
   - curve → implied weights → dashboard
   - updating and the mixture
   - trades
   - evaluation
   - historical estimation
4. Fix data fetchers against live sources in GitHub Actions or locally (Claude's cloud workspace can't reach these sites).

## 10. Working rules for Claude on this project

- **Judgement belongs to Aarush:** scenarios, signal list, priors and the cap live in YAML config that he writes. Code never quietly decides a probability.
- Explain the maths of every core module (`scenarios.py`, `update.py`, `evaluate.py`) so Aarush can derive it on a whiteboard. He will annotate or rewrite these himself. Interviewers will probe them.
- Challenge assumptions, flag hindsight risks, and be honest about what the small sample can and can't support.
- Prefer simple, testable methods over clever ones.

## 11. Open decisions (Aarush to settle)

- Final scenario set (4–5) and the conditional BoJ path for each.
- Initial signal list and clusters for the rulebook.
- Repo public from day one? GitHub connected?
- Data access: does the university offer Bloomberg or LSEG to undergraduates?
- Does CamSIF's brief format allow a curve or timing trade (meeting-OIS spread) in addition to the FX trade?
- Whether to invite other CamSIF analysts (Fed, ECB, BoE) to log in the same format.
