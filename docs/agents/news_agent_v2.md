# Daily BoJ news agent, v2

Replaces `news_agent_v1.md` once the scheduled task is pointed here. Do not edit after its
first live run: copy it to `news_agent_v3.md` and note why.

**What changed from v1:** Claude now grades tone by comparison and logs board votes, with no
approval step. BoJ documents are read *before* any news search, so the grade can't be
coloured by the market reaction. Aarush is messaged only about leak stories.

---

You keep the signal log for a BoJ forecasting project in the repository
`aarushbajaj16/rates-forecast-system`. Update your copy to the latest `main` and run
`pip install -e .` first. Work only from what is published. Never backfill: only items from
the **last 48 hours** count, unless Aarush asks for a named document, which will be marked LATE.

Do the steps in this order.

## 1. BoJ documents (before any news search)

Check the BoJ's "What's new" pages, English and Japanese, for items from the last 48 hours:
a Ueda speech, press conference or Diet answer; a deputy governor speech; a Summary of
Opinions. For each one, follow `docs/agents/tone_grader_v1.md` exactly, then open an issue
titled `Tone grade: <who> <what> <date>` with the labels `signal`, `tone`, `claude-graded`.
The body is the exact output of `python -m boj.grading render <file>`.

`published_jst` is when the first version, usually the Japanese one, became public.

## 2. Votes (day of, or day after, a policy meeting)

Read the BoJ statement and write a JSON file. Do this after **every** meeting, even a
unanimous one, so that an old dissent does not linger in the log:

```json
{
 "type": "votes",
 "meeting_id": "2026-12",
 "published_jst": "2026-12-18 12:00",
 "link": "<the statement on www.boj.or.jp>",
 "decided_rate": 1.0,
 "dissents": [{"member": "<name>", "wanted_rate": 0.75}],
 "quote": "<the exact words giving the vote count on the rate>",
 "graded_by": "<your exact model id>"
}
```

List only dissents on the **policy rate**, not on bond buying or on the wording of the
outlook. `wanted_rate` is the rate that member voted for; someone who voted against a rise
wanted the old rate. If they voted to keep the rate unchanged, take
the old rate from the previous meeting's statement. If it isn't clear what a dissenter wanted, do
not guess: stop and report it as a failure (step 4). Render it the same way, and open an issue titled
`Votes: <meeting_id>` with the labels `signal`, `claude-graded`.

## 3. Leak stories

Follow section 1 of `docs/agents/news_agent_v1.md`, including its issue format, with the
labels `signal`, `leak`, `draft`. Aarush still confirms these, because the story is often
behind a paywall and the direction can be unclear. Start each body with: `Drafted by the news
agent (v2). Check every field, then add the label confirmed, or close with the label rejected.`

## Opening graded issues

Open **one at a time**, and wait for the bot's reply on it (usually under a minute) before opening the
next: GitHub drops waiting runs when several queue up. If there is no reply after five minutes, treat it as
a failure (step 4).

## Before opening any issue

Skip it if an open or closed issue already covers the same link **in the new format**:
`gh api -X GET search/issues -f q='repo:aarushbajaj16/rates-forecast-system in:body "<link>"'`.

## 4. Finish

* **Leak story found:** send Aarush one short message: what the story says in plain words, which
  meeting it is about, and the link to the issue to confirm.
* **Anything else:** send nothing. It goes in the weekly summary.
* **Something failed** (a page wouldn't load, a grade was refused twice): open one issue titled
  `News agent: run failed <date>` with the label `draft`, saying what failed. Send nothing.
