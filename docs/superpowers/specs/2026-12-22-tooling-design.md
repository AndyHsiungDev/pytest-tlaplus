# TLC settings, public types and parser diagnostics

This design covers [#11](https://github.com/AndyHsiungDev/pytest-tlaplus/issues/11),
[#13](https://github.com/AndyHsiungDev/pytest-tlaplus/issues/13) and
[#24](https://github.com/AndyHsiungDev/pytest-tlaplus/issues/24).
The goal is to let a project configure a slow model, discover the pytest
fixture's interface from the installed package and locate a broken model
directly from `pytest-tlaplus doctor`.

## Approaches

| Choice | Consequence |
| --- | --- |
| Global pytest options | Easy to change in a test invocation, but every model shares one budget and offline callers lack that setting. |
| **Per-contract and per-model settings** | Each model declares its own budget. Projects with many similar models may repeat a value. |
| Both with overrides | Users can tune a run without editing a file. The effective setting depends on precedence and the invocation environment. |

Andy selected the second approach, keeping the 30-second default and one
worker by default. Only standalone profiles can increase worker count.
The details below are design choices for review.

## Resource settings

```python
contract = Contract(MODEL, fields=("visits",), timeout=120)
```

```toml
[models.approval]
module = "specs/Approval.tla"
timeout = 120
workers = 4

[models.approval.trace]
fields = ["status", "decided"]
```

| Entry point | Seconds per verification subprocess | TLC workers |
| --- | --- | --- |
| Direct Contract, including offline checks | Contract timeout | 1 |
| Named trace | Parent model timeout | 1 |
| Coverage, failed-body diagnostics and mutation audits | Owning contract timeout | 1 |
| Standalone model check | Model timeout | Model workers |

- Add keyword-only `timeout: float = 30` to Contract. Keep existing positional
  arguments valid. Accept positive finite integer or fractional seconds.
  Reject booleans, numeric strings, zero, negatives, nonfinite values and
  numbers outside the supported process timer range. No unlimited sentinel.
- Add optional `timeout` and `workers` only under `[models.<name>]` in
  `pytest-tlaplus.toml`. Validate workers as a positive integer that fits
  Java's signed 32-bit integer. Reject booleans, fractions, strings and
  `auto`. Reject misplaced or unknown settings. Use the same timeout
  validation in Python and TOML. Invalid settings produce a field-specific
  configuration error before launching a search. Validate the parent table
  on model resolution. Validate the trace table only when building a trace
  contract. A misplaced `timeout` or `workers` under `[models.order.trace]`
  makes that trace unavailable while standalone Order can still run with
  the parent settings. Doctor reports the two readiness results separately.
  Unrelated unmarked tests can still run. Keep `init` output minimal and
  preserve existing declarations on repeated initialization.
- Apply the limit separately to each graph discovery and search process,
  including the timed launcher. A 120-second setting can therefore allow
  more than 120 seconds for a trace. The deadline applies per process,
  independent of the number of test cases or Hypothesis examples. Keep
  doctor's environment and syntax probes at 15 seconds each.
- Identify the timed-out operation and actual seconds. Preserve the default
  TLC message, including the suggestion to inspect model bounds and search
  size. Terminate and reap timed-out processes. Never count them as successful
  measurements, missing-tool skips, evidence or fault detections.
- Thread settings through model resolution and calls explicitly. Do not use
  global mutable defaults, environment overrides or new pytest flags.
  Keep resource settings out of projection and model identity. Changing a
  timeout alone does not invalidate a completed verification. Leave existing
  report schemas intact. Keep model bounds exclusively in TLA+.
- A standalone worker count is local to each TLC process. Explain that
  running profiles concurrently under xdist can multiply resource use.
  Preserve existing checks for incomplete or contradictory TLC output.
  Parallel searches need not return the same witness ordering. Do not
  promise a shortest counterexample. Ambiguous results remain `ToolError`.

## Installed Python interface

Ship an empty `src/pytest_tlaplus/py.typed` marker in the wheel and source
distribution. Re-export the real `Recorder` class from `pytest_tlaplus`
and include it in `__all__`. Preserve the fixture's runtime identity and
the existing public names. Keep annotations inline to avoid maintaining
a second copy of the API in stubs.

```python
from pytest_tlaplus import Recorder

def test_visit(tla: Recorder) -> None:
    tla.observe(visits=0)
    tla.observe("entered", visits=1)
```

Use the [bounded trace plan](../plans/2026-12-22-bounded-trace-diagnostics.md)
for positional observation labels and the
[execution plan](../plans/2026-12-22-pytest-execution.md) for the callback
and missing-tool interfaces. Verify the final combined API. Keep mypy as a
test-only tool. Do not add framework imports or require Java just to import
the package. Package-wide strict typing of private internals is outside scope.

## Parser errors in doctor

For a syntax failure, show the affected profile and failing module, the
parser's own error header, expectation if available, encountered token and
line and column. For example, changing the assignment in the repository's
Approval model to `status' = = "approved"` produced this location in SANY.

```text
approval standalone and trace unavailable. Approval.tla
***Parse Error***
Was expecting "==== or more Module body"
Encountered ""approved"" at line 8, column 27 and token "="
```

Preserve the parser's coordinates and token text. Attribute an imported
module error to that file. For example, a broken `Paid == = "paid"`
in OrderStates.tla produces line 2, column 11. SANY's fatal summary names
Order.tla, while its module-specific message identifies OrderStates.tla.
Prefer the module-specific location. Identify generated wrapper errors separately
so users do not edit the same line of the original model. Omit temporary
directory names, JVM startup output and residual parser stacks. If the
position is absent, keep the useful available message and existing repair
advice. Preserve undefined-operator and missing-import details. Continue
checking other profiles and return a nonzero status when any check fails.
Keep doctor read-only and avoid running model exploration.

## Acceptance and limits

- Python 3.11+, pytest 8+, TLA+ tools 1.7.4. No new runtime dependency.
- The current checkout rejects both timeout declarations. Cover direct,
  named and standalone checks with default and custom values, two profiles
  in one session, invalid inputs and simulated timeouts in both launchers.
  Use deterministic process inspection instead of a deliberately slow model.
- Verify standalone Order with four workers. The supplied profile reaches
  three distinct states. Replacing its invariant with NeverShip in a copy
  must report a property violation at Ship. Test truncated output separately.
  The trace graph for that same profile must still use one worker.
- Build clean artifacts and inspect both for the marker. Install the wheel
  in a fresh environment outside the checkout. A mypy consumer must type
  Contract, Scenario, Fault and Recorder without `Any` imports. An invalid
  projection value such as a list passed to `observe` must fail type checking.
  Keep the wheel smoke test and plugin discovery working.
- Run doctor against a syntax error, a broken sibling, an unknown operator
  and a valid profile together. Assert the correct file and location, no
  stack dump, and continued reporting of unaffected profiles.
- Update runtime, adoption and contributing guides. Run the full suite,
  installed-wheel checks and strict docs build. No release or version bump.

The builder chooses internal helper names, parser extraction details,
packaging configuration and test placement. The three changes should be
independently testable and reviewable.
