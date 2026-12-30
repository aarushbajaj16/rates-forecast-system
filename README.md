# rates-forecast-system

A market-anchored, scenario-based forecasting system for the Bank of Japan's policy
rate path, with a public, server-timestamped, scored forecast log.
Design and reasoning: [CLAUDE.md](CLAUDE.md). Data columns: [docs/data_schema.md](docs/data_schema.md).

## What runs today (slice 1)

| Piece | Where | What it does |
|---|---|---|
| Daily snapshot | `.github/workflows/snapshot.yml`, `boj/snapshot.py` | 08:17 UTC daily: raw Kalshi and Polymarket prices for every open BoJ meeting market, committed by the Actions bot |
| Market path | `boj/futures.py`, `boj/curve.py` | In the same daily run: saves TONA futures prices (JPX) and TONA fixings (source: Bank of Japan), and works out the BoJ rate path they imply. Maths: [docs/curve_maths.md](docs/curve_maths.md). After every BoJ meeting, update `config/boj_policy_rates.yaml` |
| Scenario weights | `config/scenarios_v1.yaml`, `boj/scenarios.py`, `boj/scenario_log.py` | Also daily: the mix of your scenarios that best matches futures prices. Printed as DRAFT until the file is frozen, then saved. Maths: [docs/scenarios_maths.md](docs/scenarios_maths.md) |
| Weekly page | `boj/weekly_page.py`, `boj/view_log.py` | [data/reports/latest.md](data/reports/latest.md): market path, scenario weights, your view, the biggest gap and how the last view did. Log a view with the **View** issue form |
| Forecast log | `.github/ISSUE_TEMPLATE/forecast.yml`, `.github/workflows/forecast.yml`, `boj/forecast_log.py` | Open a **Forecast** issue; a bot validates it, takes a market snapshot, appends to `data/forecasts.csv`, and replies |
| Model forecasts | `boj/model_forecast.py`, `boj/market_prior.py`, `boj/update.py` | After each daily snapshot, logs version A (market only) and, once `config/rulebook_v1.yaml` is frozen, version B (market moved by pre-registered signal likelihood ratios). Maths: [docs/update_maths.md](docs/update_maths.md) |
| Signal log | `.github/ISSUE_TEMPLATE/signal_*.yml`, `.github/workflows/signal.yml`, `boj/signal_log.py` | Leak stories, tone scores and other signals: open (or let the news agent draft) an issue, add the label `confirmed`, and a bot appends it to `data/signals.csv` |
| Automatic grades | `.github/workflows/grade.yml`, `boj/grading.py`, `boj/documents.py` | Claude compares each BoJ document with the previous one of its type; a bot checks every quote, scores it by a fixed rule and logs it. Board votes are scored by rule. How: [docs/tone_grading.md](docs/tone_grading.md) |
| Meeting calendar | `config/boj_meetings.yaml` | Copied from the BoJ's official schedule |

## Logging a forecast

1. Issues → New issue → **Forecast**.
2. Pick the meeting, type probabilities in percent (they must sum to 100), add a one-line reason.
3. Submit. The issue's creation time is the forecast time. Don't edit afterwards: open a new issue to correct.

Forecasts must be opened before 00:00 Tokyo time on decision day.
Only GitHub users listed in `config/forecasters.yaml` are logged.

## Logging a signal

1. Tone and board votes are graded and logged automatically. Only leak stories need you.
   The daily news agent ([docs/agents/news_agent_v2.md](docs/agents/news_agent_v2.md)) opens leak drafts labelled `draft`. You can also open one: Issues → New issue → **Leak story**, **Tone score** or **Other signal**.
2. Check every field against the link. To overrule an automatic tone grade, follow [docs/tone_scoring_guide.md](docs/tone_scoring_guide.md).
3. Add the label `confirmed`. The bot adds one row to `data/signals.csv`, replies and closes the issue. To discard a draft, close it with the label `rejected`.

## Why timestamps are trustworthy

Git commit dates can be backdated. These can't: the issue's `created_at` is set by GitHub,
and data commits are made by GitHub Actions on GitHub's servers.

## Running locally

```
pip install -e ".[dev]"
pytest
python -m boj.snapshot --trigger manual --out-dir /tmp/snap --print
python -m boj.model_forecast --snapshot-file data/snapshots/2026/<file>.csv   # print A and B
```

RateProbability is **not** used: its terms forbid automated access and redistribution.
