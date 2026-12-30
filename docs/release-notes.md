# Changelog

What changed for users in each version, newest first. To upgrade, run
`python -m pip install --upgrade pytest-tlaplus`.

## Unreleased

On `main`, not on PyPI yet · [all changes](https://github.com/AndyHsiungDev/pytest-tlaplus/compare/v0.3.0...main)

**Before you upgrade**

- If a model can reach a state that breaks an invariant from its own `.cfg`, no trace check
  of that model passes any more. The tests fail with a `PropertyViolation`, and the end of
  the run shows the path to that state.
  [Correct the model or move the invariant](existing-project.md#when-the-model-breaks-its-own-rule).
- The `--check` option of the scaffolding skill can report tests as stale once, because
  many models no longer need an adapter. Run the script again.
- The `examples`, `generation`, `comparison` and `benchmark` extras are gone. They held
  tools for working on this project, and a plain install never included them. If your
  requirement names one, remove it and list the packages that you use, such as `hypothesis`.
- The text of a rejected trace is new and no longer contains `TraceMismatch` or
  "no matching TLA+ path". Change scripts that search the output for them. The exception
  and its attributes are the same.

**New**

- A [rejected trace](runtime.md#reading-a-rejection) names the call that the model does not
  allow and its line in the test. A table shows the steps before it, next to what the model
  allows instead. The line below says whether the model needs several steps to get there,
  nothing changed or the model never allows the state.
- For a rejected trace, `--tla-explain` shows
  [what the model infers](runtime.md#reading-a-rejection) for the variables that the test does
  not observe: before the rejected step, and what each allowed step needs and changes.
- Trace checks read the `.cfg` that you run in TLC, with `SPECIFICATION`, sets, overrides and
  constraints. The guide lists [how they treat each section](existing-project.md#configuration-compatibility).
- `pytest-tlaplus doctor` [suggests the `fields`](existing-project.md#choose-the-fields) of a
  model that has none, ready to paste. For a model that has some, it names the variables that
  no field reads, because a trace check can miss a wrong value there.
- An observation can hold a [model value](existing-project.md#observe-a-model-value) as the
  string of its name.
- If a trace may have left a `CONSTRAINT`, the failure [names it](runtime.md#choosing-bounds).

**Fixed**

- In 0.3.0, the check of some small models ended in a `ToolError` with the text "expected a
  VIEW tuple". The same models work in 0.2.1.
- `--tla-model-check` reports a violation just outside a `CONSTRAINT`. Before, it ended in a
  `ToolError`.
- The error for an observation that [cannot be compared](runtime.md#observations-that-cannot-be-compared)
  with the model names the observation, the field, the problem and the line of the test.
  Before, `"José"` gave "Unsupported TLA+ scalar: str", and the `0` that SQLite returns for
  `False` gave "Cannot check equality of boolean and integer".
- The traceback of a failed Hypothesis test no longer prints states of the model. They held
  hidden values even without `--tla-explain`.

## 0.3.0

25 December 2026 · [all changes](https://github.com/AndyHsiungDev/pytest-tlaplus/compare/v0.2.1...v0.3.0)

**Before you upgrade**

- A trace check now explores the whole model, so the model needs a finite number of
  states. One that can grow forever, such as a counter without a limit, passed in
  0.2.1 and now ends in a `ToolError` after 30 seconds. [Add a bound](runtime.md#choosing-bounds).
- The message of a `ToolError` from a trace check no longer contains the output of TLC,
  which can hold hidden model values. Read `ToolError.transcript`, or run pytest with
  `--tla-explain`.
- `--tla-report` no longer lists a test as evidence if one of its subtests failed.

**Faster**

- TLC explores a model once. Later tests, other pytest-xdist workers and later sessions
  [reuse the result](runtime.md#when-a-graph-is-reused), which takes up to 256 MB in
  `.pytest_cache`. In the [benchmarks](benchmarks.md), 300 tests take
  1 second instead of 4 minutes.

**New**

- A failure shows what changed at the rejected observation and which steps the model
  allows instead. `--tla-explain` adds a compatible path, hidden values and the actions
  that no test exercised.
- If the body of a test fails, the observations up to that point are still checked.
- Scenarios and faults run with pytest-xdist. In 0.2.1 they stopped the collection of
  their module.
- [Action labels](runtime.md#labeling-an-action) tie an observation to a named action of the model.
- The observation of a `Fault` can be a function, for a defect whose position differs
  between traces.
- [Known violations](obligations.md#variable-length-faults-and-known-violations) describe
  a rule that the application still breaks. The test fails once it no longer does.
- `--tla-partial` and `--tla-skip-missing-tools` relax the checks for
  [local runs](obligations.md#selection-and-reporting).
- Each model can have its own [time limit and TLC worker count](existing-project.md#trace-bounds-and-model-settings).
- `Recorder`, the type of the `tla` fixture, can be imported for annotations, and the
  package includes its type hints.
- `pytest-tlaplus doctor` gives the module, line and column of a syntax error.
- A [skill for coding agents](https://github.com/AndyHsiungDev/pytest-tlaplus/tree/main/skills/scaffold-pytest-tlaplus)
  writes a regression suite from existing models.

## 0.2.1

22 December 2026 · [all changes](https://github.com/AndyHsiungDev/pytest-tlaplus/compare/v0.2.0...v0.2.1)

**Before you upgrade**

- Rename `pytest-tla.toml` to `pytest-tlaplus.toml`. The plugin no longer reads the old name.

The documentation moved to `pytest-tlaplus.readthedocs.io`.

## 0.2.0

22 December 2026 · [all changes](https://github.com/AndyHsiungDev/pytest-tlaplus/compare/v0.1.2...v0.2.0)

**New**

- Support for [projects that already have a model](existing-project.md).
  `pytest-tlaplus init` adds the model to a configuration file, and
  `pytest-tlaplus doctor` checks the setup.
- A test can name a configured model, as in `@pytest.mark.tla("order")`.
- `Contract(config=...)` reads the constants, the invariants and the initial and
  next-state predicates from a TLC configuration file.
- `--tla-model-check` runs TLC on each configured model by itself.
- A [skill for coding agents](https://github.com/AndyHsiungDev/pytest-tlaplus/tree/main/skills/pytest-tlaplus)
  that connects a model to existing tests.

## 0.1.2

17 December 2026 · [all changes](https://github.com/AndyHsiungDev/pytest-tlaplus/compare/v0.1.1...v0.1.2)

**Before you upgrade**

- Import `pytest_tlaplus` instead of `pytest_tla`. The old module name is gone.

## 0.1.1

17 December 2026 · [all changes](https://github.com/AndyHsiungDev/pytest-tlaplus/compare/v0.1.0...v0.1.1)

The first version on PyPI, under the name `pytest-tlaplus`.

## 0.1.0

16 December 2026 · [source](https://github.com/AndyHsiungDev/pytest-tlaplus/tree/v0.1.0)

The first version, which is not on PyPI.

- The `tla` marker and fixture check what a test observed against a TLA+ model.
- Scenarios and faults prove that a test exercises a risk and catches the defect.
- `--tla-report` writes the evidence as JSON, and `--tla-base`
  [requires evidence on a pull request](regression.md#require-evidence-on-a-pull-request).
