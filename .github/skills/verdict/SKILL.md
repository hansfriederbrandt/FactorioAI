---
name: verdict
description: Review the latest or a named completed FactorioAI run directly from its artifacts and source code. Use for run post-mortems, end-of-run diagnoses, and watchdog-style verdicts without starting or invoking the watchdog.
---

# Verdict

Produce an evidence-grounded post-mortem for a stopped or completed FactorioAI run.

Do not start, stop, import, or invoke the watchdog. Do not use `stream/watchdog.py`,
`start_watchdog.py`, `stop_watchdog.py`, or any watchdog review command as the data
source or to generate the verdict.

## 1. Select the run

- If the user names a run ID, find `runs/local/<run-id>/`.
- Otherwise select the latest completed or stopped run under `runs/local/`.
- Confirm selection from `meta.json` and `result.json`.
- Prefer the artifact directory whose `meta.json` has the newest `created_at` or
  `started_at` among finished runs.
- If the latest run is still active and the user asks for a live verdict, say so and
  use the latest snapshot as `recent_window` evidence rather than claiming a complete
  post-mortem.

## 2. Build the review packet locally

Read only the evidence needed for a complete judgement:

- `meta.json`: run ID, task, map, seed, launch, effective task configuration, backend,
  clock settings, and stop budget.
- `result.json`: status, end reason, score, milestone state, wall time, idle tail,
  budget use, and anomalies.
- `bot_live.json`: final snapshot, score, roadmap, milestones, research, rates,
  watchdog state, alerts, upkeep needs, doctrine, and queue.
- `bot.json`: complete goal results, plans, base/site state, fuel fixes, hand packs,
  assessor/supervisor/overseer notes, and stopped-for-resume state.
- `bot_events.jsonl`: complete timeline of asks, plans, goal starts and ends,
  assessments, overseer decisions, dropped goals, milestones, saves, and watchdog
  events.
- `actions.jsonl`: raw actions only when goal timing or placement claims need
  confirmation.
- `.log` files: process tails only when a run-event or final-snapshot detail needs
  corroboration.

Do not call the watchdog's `packet()` function or copy a live packet through its CLI.
Reproduce only the fields needed for the review.

For a named run, preserve these base fields:

- run ID, task, map, seed
- review scope: `entire_game`
- playing, status, finished, and end reason
- wall/game time and final snapshot state
- score and all reached milestones
- roadmap and research state
- rates, alerts, foreman problems, hints, and upkeep needs
- doctrine and latest supervisor/assessor/overseer notes
- goal successes, failures, repeats, recent failures, and time by goal kind
- longest goals and bot watchdog events

## 3. Separate facts, causes, and hypotheses

Trace every important finding to:

- run evidence: exact packet fields or run-event numbers/minutes
- artifact evidence: exact values in `result.json`, `bot.json`, or `bot_events.jsonl`
- code evidence: the exact branch or helper that generated or rejected the goal
- source-location evidence: file and 1-based line number

Use four classifications:

- **Confirmed fact**: directly established by run artifacts.
- **Confirmed code behavior**: the responsible source branch is identified and
  executed by the run evidence.
- **Hypothesis**: the likely upstream cause but not proven by packet-only evidence.
- **Residual risk**: cannot be established from the available artifacts.

Never turn a low-level result string into a root cause without locating the producer.
Never infer that a run failed from watchdog activity alone.

## 4. Trace relevant code

Follow the producer and downstream guard:

1. Find the goal or state emitter.
2. Follow the crew/scheduler/foreman branch that executes or rejects it.
3. Check health verification and fallback behavior.
4. Find existing tests for the same behavior.

Search the smallest relevant set of files. Use `rg` or semantic/code search before
reading broad files. Do not import or call `stream/watchdog.py`.

For a repository architecture question, use `graphify query`, `graphify path`, or
`graphify explain` when `graphify-out/graph.json` exists.

## 5. Produce the verdict

Return:

```json
{
  "verdict": "problems|stuck|unsure|ok",
  "certain": true,
  "title": "<= 60 characters",
  "summary": "<= 200 characters",
  "analysis": "markdown",
  "improvements": ["1-3 ordered bot-side changes"]
}
```

Use these verdict meanings:

- `ok`: no code-worthy systemic problem was found.
- `problems`: one or more confirmed or likely code-side issues affected progress.
- `stuck`: the run remained at one bottleneck or loop for a sustained period.
- `unsure`: evidence is incomplete or multiple plausible causes remain.

Set `certain: false` when source-level or run-level evidence is insufficient.

In `analysis`, use these headings:

1. Executive summary
2. Timeline and major phases
3. Findings ordered by game-time cost
4. Root causes in code
5. Ranked improvements
6. Reproduction and validation plan
7. Residual risks

For each finding include:

- symptom
- evidence with exact run fields or event numbers and game minutes
- exact code root cause or explicit "not identified"
- why the issue is systemic
- exact bot-side fix
- smallest test that proves or disproves it
- confirmed fact/hypothesis classification

Include failed approaches and misleading symptoms where relevant.

## 6. Write the post-mortem

Write `<run-dir>/postmortem.md` unless the user asks for a console-only verdict.

Use this structure:

```markdown
# <title>

- Run: `<run-id>`
- Task: `<task>`
- Map: `<map>`
- End reason: `<end_reason>`
- Verdict: `<verdict>`
- Certain: `<true|false>`

## Summary

<summary>

<analysis>

## Ranked improvements

1. <bot-side change>

## Reproduction and validation

<smallest reproducible setup and assertions>

## Residual risks

<unknowns>

## Machine evidence

Reviewed directly from `<run-dir>` and linked source artifacts.
The watchdog was not invoked.
```

Keep the report factual and ordered. Do not propose game, server, scenario, or
balance changes. Propose only bot-side behavior, scheduling, goal emission, recovery,
or test changes.
