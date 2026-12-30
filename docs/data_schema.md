# Data schema

All files are append-only. Corrections are new rows, never edits.

## data/snapshots/YYYY/<timestamp>_<trigger>.csv

One file per run, one row per (venue, meeting, outcome). Raw prices only.

| column | meaning |
|---|---|
| fetched_at_utc | runner clock (UTC) at the start of the run; use this, not the cron time |
| trigger | `scheduled`, `manual`, `forecast-<issue number>` |
| venue | `kalshi` or `polymarket` |
| meeting_id | `YYYY-MM` of the decision day, from config/boj_meetings.yaml; blank if the market's date matches no official meeting |
| meeting_decision_date | decision (second) day of the meeting |
| calendar_match | `False` means the venue's market could not be tied to an official meeting date. It is kept, not guessed |
| venue_event_id / venue_event_title | Kalshi event ticker / Polymarket event slug and title |
| venue_market_id | Kalshi market ticker / Polymarket market id |
| outcome_label_raw | the venue's own label |
| outcome | shared code from config/outcomes.yaml, or `unmapped` |
| yes_bid, yes_ask, last_price | YES side, dollars per $1 payout |
| quoted_price | Polymarket's displayed YES price; blank for Kalshi |
| volume, open_interest | as reported by the venue (open interest Kalshi only) |
| venue_status | venue's market status |

### Prices are not probabilities (yet)

Kalshi names events by the meeting's **first** day (e.g. `-26DEC17` for the 17–18 Dec 2026 meeting).
YES prices across outcomes need not sum to 1, there is a bid-ask spread, thin markets have stale
last prices, and prices are risk-neutral. Converting prices to probabilities is a later, explicit step.

`data/snapshots/fetch_log.csv` has one line per venue per run: status, rows, error.

## data/futures/

| file | one row per | columns |
|---|---|---|
| `tona_settlements.csv` | settlement date and contract | `settlement_date` (JPX's date), `contract_month` (YYYYMM), `settlement_price`, `fetched_at_utc` |
| `tona_fixings.csv` | business day | `date`, `tona` (final average overnight rate, %; source: Bank of Japan), `fetched_at_utc` |

## data/paths.csv

The market's rate path, one row per (settlement date, meeting). Maths: [curve_maths.md](curve_maths.md).

| column | meaning |
|---|---|
| settlement_date | the day of the futures prices |
| computed_at_utc | when it was worked out |
| path_version | version of config/path_v1.yaml |
| meeting_id, effective | the meeting, and the first day a new rate would apply |
| rate_before | policy rate before the first meeting in the path, % |
| implied_rate | expected policy rate after the meeting, % |
| change_bp | expected move at the meeting, in bp, with prediction markets helping to split contracts |
| change_bp_futures_only | the same without prediction markets. A big difference means the split is a guess |
| tona_spread_bp | TONA minus the policy rate |
| max_price_error_bp | worst mismatch between the path and the futures prices |
| market_snapshot_file | the prediction-market snapshot used. Taken some hours after the futures settled |

## data/scenario_weights.csv

One row per (settlement date, scenario). Written only when the scenarios file is `frozen`, and only
for settlement dates on or after `frozen_on`. Maths: [scenarios_maths.md](scenarios_maths.md).

| column | meaning |
|---|---|
| settlement_date, computed_at_utc | day of the futures prices, and when this was worked out |
| scenarios_version, scenario | which scenarios file, and the scenario's key in it |
| weight | the share of the market price this scenario explains (0 to 1; they sum to 1) |
| wobble | how much the weight typically moves for 1bp of price noise. Smaller changes are noise |
| max_price_error_bp | worst mismatch between the mix and a futures price |
| warnings | poor fit, unstable weights or an overtaken scenario |
| market_snapshot_file | the prediction-market snapshot used |

## data/views.csv

Your weekly path view (version C for the path): one row per (view, scenario). Written by
`boj/view_log.py` from a "View" issue. Rejected while the scenarios file is a draft.

| column | meaning |
|---|---|
| view_id, created_at_utc, logged_at_utc | `issue-<n>`, GitHub's creation time (the time of the view), and when the bot wrote it |
| github_user, forecaster | issue author, and the name typed |
| scenarios_version, settlement_date | the scenarios file, and the market weights the view started from (the latest saved before the issue was opened) |
| scenario, market_weight, points, weight | your weight = market weight + points / 100 |
| reason, wrong_if | why you moved, and what would prove you wrong |
| issue_url | link to the issue |

`data/reports/latest.md` is the weekly page, rewritten each day; `data/reports/<date>-issue-<n>.md` is
the copy made when a view is logged, and is never rewritten.

## data/forecasts.csv (long format)

One row per (forecast, meeting, outcome). A one-meeting forecast is 4 rows; a path forecast
later is simply more rows with the same `forecast_id`. No migration needed.

| column | meaning |
|---|---|
| forecast_id | `issue-<n>` for typed forecasts; `A-<snapshot time>` / `B-<snapshot time>` for code-generated ones |
| created_at_utc | the issue's server-side creation time = the forecast time |
| logged_at_utc | when the bot wrote the row |
| github_user / forecaster | issue author / name typed in the form |
| version | `C` for every typed forecast (judgement). `A` market only and `B` rules are written by `boj/model_forecast.py` after each daily snapshot (B only once the rulebook is frozen); for A/B, `created_at_utc` is the snapshot time, `forecaster` is `model`, and `reason` names the venues or the rulebook and signals used |
| independent | ticked "wrote this before seeing anyone else's forecast" |
| meeting_id, meeting_decision_date | from the official calendar |
| outcome | `cut_any`, `hold`, `hike25`, `hike_gt25` |
| prob | typed percent / 100, not renormalised (sum must be 100 ± 0.1 to be accepted) |
| reason | one line |
| market_snapshot_file | the snapshot taken when this forecast was logged |
| issue_url | link to the issue |

### Corrected version A rows

If our own code misread a snapshot, `boj/correct.py` recomputes the forecast from the saved raw
prices and appends it as `A-<snapshot time>-c1` (`-c2` for a second correction, and so on). The
original rows stay. `created_at_utc` is still the snapshot time, because that is the market being
described, but `logged_at_utc` shows when the correction was written. Only meetings whose numbers
changed get new rows. Scoring must use the latest correction, and say how many rows were corrected.

First use: from 16 to 29 Dec 2026 Kalshi's renamed "Hike 1-25bps" label was not recognised, so
Kalshi's chance of a January 2027 hike was read as 0 and version A's was too low.

## data/signals.csv

One row per observed signal. Append-only. Read by `boj/update.py` for version B.

| column | meaning |
|---|---|
| observed_at_utc | when the information became **public** (the story's or release's own timestamp), not when you typed it. Only rows at or before a snapshot's time are used for it |
| signal_id | a key under `signals:` in the rulebook; anything else is rejected |
| value | number on the scale the rulebook gives for that signal (e.g. +1 / -1, or a surprise in pp) |
| source_url | link to the story or release, so the timestamp can be checked |
| note | one line. Rows written from a confirmed issue end with an audit trail: issue number, when it was opened (and how many hours after publication), when it was confirmed and by whom. Automatic grades start with `LATE` if graded more than 48 hours after publication |
| graded_by | `human:<login>` (a person confirmed it), `claude:<model id>` (automatic tone grade, not approved by anyone) or `rule:votes, read by <model id>` |
| method | `issue form`, or the versions of the grading prompt and rules |
| logged_at_utc | when the bot wrote the row |

### How rows get into data/signals.csv

Never by hand-editing the file. Open an issue from one of three forms (or let the daily
news agent draft one, see `docs/agents/news_agent_v1.md`), check it, and add the label
`confirmed`. The "Log signal" workflow (`boj/signal_log.py`) then appends one row and closes
the issue. A link already logged for the same signal is not logged twice, except that a
person's score is added after an automatic one and is then the row used.

Tone grades and board votes skip the approval step: the news agent opens the issue with the label `claude-graded`, and
`boj/grading.py` logs it only if every quote is found in the BoJ documents. See [tone_grading.md](tone_grading.md).
The full grade is saved in `data/grades/issue-<n>.json`.

| form | title starts | becomes |
|---|---|---|
| Leak story | `Leak:` | `press_leak`: +1 leaning to hike, -1 leaning to hold or cut |
| Tone score | `Tone:` | `ueda_speech`, `deputy_governor_speech` or `summary_of_opinions`: +1 / 0 / -1 against the previous comparable item (guide: `docs/tone_scoring_guide.md`) |
| Other signal | `Signal:` | any other rulebook signal, value on its own scale |
