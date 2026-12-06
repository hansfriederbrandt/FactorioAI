---
name: fix-it
description: Investigate and fix a concrete bug or behavior reported in this repository. Use when the user says they noticed a problem, asks why it happened, or asks for a manual upgrade.
---

# Fix It

Use this workflow for repository bugs or behavior the user reports from a run, test, log, or review.

## 1. Establish the observed fact

- Identify the exact run, seed, file, symbol, goal, or time window.
- Read the smallest set of run artifacts and source files needed to support the conclusion.
- Normalize timestamps before comparing Git commits, run starts, or replay results.
- Distinguish standing state, running work, queued work, and completed work.
- Do not treat a symptom as proof of the cause.

## 2. Trace the producer

- Trace the code path that creates the wrong goal or state.
- Inspect both the rule/assessor path and the strategist/fallback path.
- Search for the shared sizing or deduplication helper, not just the final call site.
- Form one concrete hypothesis, then verify it with source and runtime evidence.

## 3. Reproduce before changing code

- Add or run the smallest focused test that would fail for the reported behavior.
- Prefer existing test files and fixtures.
- Use standing, queued, running, and completed variants where state can make work appear duplicate.
- Keep the test centered on the producer; do not test a downstream symptom only.

## 4. Implement a single source of truth

- Fix the shared producer or sizing helper rather than patching one caller.
- Count standing capacity plus pending/running capacity before proposing another build.
- Deduplicate equivalent targets and exclude replacement/removal goals from expansion capacity.
- Preserve preflight, repair, and full-patch replacement behavior.
- Make a surgical change; do not alter unrelated planner behavior.

## 5. Validate

- Run focused syntax checks for changed Python files.
- Run the smallest affected pytest suite.
- Run adjacent planner, supply, assessor, nodes, or agenda suites when the shared path could affect them.
- Review `git diff --check` and the final diff.
- Never call a live run a success unless a completed, post-change run actually exercised the path.

## 6. Commit as a manual upgrade

When the fix is complete and tested:

- Commit as `Manual upgrade: <short outcome>`
- Include the Copilot co-author trailer:

```text
Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>
```

- Leave unrelated worktree changes untouched.

## 7. Replay and compare

For a behavior tied to a real run:

- Replay the run under the same effective settings, not a guessed 21-minute profile:
  - Read `launch.json` for the original CLI arguments and `meta.json` for the effective task, seed, map, budgets, backend setup, and clock configuration.
  - Replay with the original task and seed.
  - Preserve game-minutes (`--game-minutes` or the effective `task_config.budgets.ticks / 3600`) in the replay.
  - Preserve game speed (`--speed` and `--clock-speed`, or the corresponding values in `launch.json`, `task_config.clock_speed`, and setup payloads).
  - Preserve the relevant bot, strategist, overseer, designer, provider/model, and other launch options so the replay exercises the same planning path.
  - For a bot replay, rerun `arena local-run` with the original launch arguments adjusted only for the post-change checkout/commit. For logged-action replay, use `arena replay <run_dir>`; it reconstructs the task and seed from `meta.json` but must not be described as a bot replay.
- Do not add or assume a game-minutes or game-speed value that was not present in or derivable from the original run.
- If the original settings cannot be recovered, mark the replay inconclusive and state exactly which settings remain unknown.
- Compare pre-change and post-change:
  - requested goals
  - successful builds
  - repeated replacement or repair attempts
  - standing mine/site counts
  - run score and final milestone
- Account for seed, commit timestamp, runner state, and run start time in UTC.
- Report whether the replay supports the fix, remains inconclusive, or exposes a new bug.
