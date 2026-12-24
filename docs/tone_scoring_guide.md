# Tone scoring guide (v1)

You score each BoJ communication **relative to the previous comparable one**: this
Ueda press conference against the last Ueda press conference, this Summary of Opinions
against the last one. You do not need an absolute sense of what "hawkish" means. You
only need to spot what changed.

* **Hawkish** = leaning towards raising rates sooner or further.
* **Dovish** = leaning against raising rates, or towards waiting longer.

The score goes into `data/signals.csv` as +1 (more hawkish), 0 (no change) or -1 (more dovish).
**"No change" is the normal answer.** Most items repeat the last one. Only move off 0
when you can point to a specific phrase.

## Procedure

1. Open the new item and the previous comparable one (the BoJ site lists both).
2. Before looking at any market move, paste both into a Claude chat with the fixed prompt in
   `docs/agents/tone_prompt_v1.md`. Read Claude's comparison and check each quoted phrase is
   really in the text.
3. Decide the score yourself. Claude's suggestion is a reading aid, not the score.
4. Fill in the issue ("Tone: ..."), with the phrase that decided it as the reason, then add
   the label `confirmed`.

## What to compare (five things)

| Dimension | More hawkish looks like | More dovish looks like |
|---|---|---|
| Guidance on the rate path | Firmer commitment to keep raising if the outlook holds; mention of a specific meeting or "the next opportunity" | Adds conditions, "no preset schedule", "take time to judge" |
| Underlying inflation | Closer to or at 2%, more confident it is sustained | Still below 2%, more doubt it will last |
| Wages | Strong wage momentum, confidence in the next shunto | Wage gains uncertain or concentrated in big firms only |
| Risks | Upside risks to prices emphasised; worry about falling behind | Overseas, trade or market risks emphasised; "watch carefully" |
| Yen | Concern that a weak yen is pushing up prices | Yen moves described as not a policy target, or effects fading |

These are illustrations of the kind of wording to look for, not a fixed word list. If one
dimension moves hawkish and another dovish, score the one the speaker spent more time on, or
score 0 if it is genuinely balanced.

## Rules that keep the track record clean

* Score before you look at how the yen, OIS or prediction markets moved. Tick the box on the
  form only if this is true. Unticked scores are still logged, with a note.
* Use the same fixed prompt every time. If you want to change it, make `tone_prompt_v2.md` and
  note the date: scores before and after are then not quite comparable.
* Use the Japanese original's publication time (English versions come out later).
* Don't re-score old items after you know the outcome. That is hindsight.
