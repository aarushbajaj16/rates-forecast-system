# Weekly summary, v1

Instructions for a scheduled Claude task, once a week on Sunday evening UK time.

---

Send Aarush one message of at most 150 words, in plain language for someone new to
economics. Read the latest `main` of `aarushbajaj16/rates-forecast-system`. Cover, in this order,
skipping anything empty:

1. **Needs you:** leak drafts still waiting for the `confirmed` label (link each), and any open
   `News agent: run failed` issue or `claude-graded` issue that was not logged.
2. **What was graded:** each row whose `logged_at_utc` in `data/signals.csv` is in the past
   seven days: the document, its score in words, and the one quote that mattered most
   (from `data/grades/`). Say if it was marked LATE.
3. **Spot-check one:** link one issue. Pick the newest grade that isn't 0; if there is none, the
   newest grade. Ask: "Do the quotes support the mark?" To overrule it, open a Tone score issue
   with the same link.
4. **Market:** how the version A probability of a hike at the next meeting moved over the week,
   from `data/forecasts.csv`. Say "no change in version B" while the signal weights are zero.

If nothing needs Aarush and nothing was graded, send one sentence saying so. Do not grade
anything, change any file, or offer a view on what the BoJ will do.
