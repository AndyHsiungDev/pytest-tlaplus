---
name: pytest-tlaplus
description: Verify an existing TLA+ model with TLC and connect it to real pytest fixtures. Use for trace regressions, missing writes, observer challenges and coverage after a writer changes in a project that already has a model. To generate a new test suite from specifications, use scaffold-pytest-tlaplus.
---

# Verify an existing project

1. Locate the active Python environment, tests, fixtures, writers, model, local imports, profiles and existing `pytest-tlaplus.toml`. Run the original tests first. Preserve application code, tests, regression cases, specification, constants, bounds and invariants. Report conflicts for review.
2. Follow [model compatibility](references/model.md). Run the original standalone profile before writing integration code. A failed or incomplete search is unresolved until diagnosed.
3. Map actions to real calls and each observed field to an independent read. Identify commit, rollback, asynchronous completion and retry boundaries. Label every guessed mapping and list unmapped behavior. Follow [observation](references/observation.md).
4. Add a deterministic marked regression using the existing fixture. Keep the business assertions. Confirm the exact initial and post-operation observations with synthetic data. Never construct snapshots from expected outcomes.
5. Run [fault challenges](references/faults.md) on fresh fixture instances. Check the precise failure category and first illegal observation. Restore the healthy path and replay all previous cases. Use [troubleshooting](references/troubleshooting.md) for unresolved checks.
6. On maintenance, diff every writer against the observed calls. For a new retry writer, demonstrate the gap, add a separate witness and repeat the controls and challenges. Report model and configuration, commands, observed effects, faults, gaps and assumptions. A trace proves only that one path fits the observations. Untested schedules and hidden writes remain unknown.

## Install and invoke

From the source checkout, copy this entire directory to the desired project. For Claude Code use `mkdir -p .claude/skills && cp -R /path/to/skills/pytest-tlaplus .claude/skills/` and invoke `/pytest-tlaplus verify Order.tla and reuse our order fixture`. For Codex use `mkdir -p .agents/skills && cp -R /path/to/skills/pytest-tlaplus .agents/skills/` and invoke `$pytest-tlaplus verify Order.tla and reuse our order fixture`. Restart the client if necessary.
