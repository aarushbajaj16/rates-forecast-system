# How automatic grading works

Goal: turn "did the BoJ sound more like raising rates than last time?" into +1, 0 or -1,
without anyone needing a feel for central-bank language.

* **Hawkish** = leaning towards raising rates sooner or further. **Dovish** = the opposite.

## Tone: the maths

1. Put the new document next to the **previous one of the same type**.
2. On five fixed topics (rate path, inflation, wages, risks, yen), Claude marks *more hawkish*,
   *same*, *more dovish* or *not discussed*, and quotes the words that changed.
3. Code, not Claude, does the sum:

   net = hawkish topics − dovish topics

   score = +1 if net ≥ m, −1 if net ≤ −m, otherwise 0

   m is `min_net` in `config/signal_rules_v1.yaml`, currently 1.

**Example.** Rate path more hawkish, inflation more hawkish, risks more dovish, two the same:
net = 2 − 1 = 1, so the score is +1. With m = 2 it would be 0.

Every topic counts equally. That is a simplification: the rate path probably matters most. Equal
weights are easier to defend than weights picked by hand, and there is too little data to estimate five.

## Votes: the maths

For a decided rate r and each dissenter's wanted rate w: count +1 if w > r and −1 if w < r. The score
is the sign of the total.

| The board | Dissenters | Score |
|---|---|---|
| hiked to 1.0% | two wanted to stay at 0.75% | −1 |
| held at 0.75% | one wanted 1.0% | +1 |
| anything | none | 0 |

The first row is a judgement for Aarush to confirm: voting to hold when the board hikes shows
resistance to the *next* hike too, so it counts the same as a vote to cut. A unanimous meeting is
logged as 0 so that an old dissent stops counting.

## What the score does to the forecast

Nothing yet. The score x enters version B as x × β in log-odds (see [update_maths.md](update_maths.md)),
and every β is 0 until the weights are estimated.

## What is checked, and what is not

Before logging, GitHub's server downloads both documents again and refuses the grade unless every quote is
in the right document. It also checks dates, document types and who opened the issue. The full grade is saved in
`data/grades/`. Each row in `data/signals.csv` says who or what graded it.

It cannot check whether a mark is *sensible*, or that Claude picked the right previous document. That is what the weekly spot-check is for. If you
disagree, open a **Tone score** issue with the same link: your row is added after Claude's and is the
one used. Both stay visible. Don't overrule a grade after seeing how the meeting turned out.

## Known limits (say these in an interview)

* **Hindsight.** Claude may have learned what happened after older documents. Grades of past documents can
  therefore look better than they should, and are not evidence of skill. Only documents published after the
  model was trained, graded live, are clean.
* **LATE grades.** Anything graded more than 48 hours after publication is marked LATE. It should be reported
  separately, because the reaction was already public.
* **"Did not see the market reaction" is Claude's own statement.** The daily order (grade first, search news
  second) makes it likely, not certain.
* **It measures change, not level.** After a strongly hawkish speech, an equally hawkish one scores 0, and that 0
  replaces the earlier +1. The weight must be estimated on scores built the same way.
* **Repeatability.** The same model can grade the same text differently twice, and a new model may grade
  differently from the old one. The model is recorded on every row.
* **Small sample.** There are eight Summaries of Opinions a year. This cannot show within a year whether tone helps.
