# Adopting existing TLA+ models in pytest

**Release target** — pytest-tlaplus 0.2.0

**Review baseline** — [upstream revision 2d2b3c3](https://github.com/AndyHsiungDev/pytest-tlaplus/tree/2d2b3c334e7c2198d3bae0c7356a8511e915099b) and the published 0.1.2 wheel

An engineer with an existing Python application, pytest suite and TLA+ model
should be able to verify the model before writing any integration code. Then
they should be able to reuse a fixture, observe one real operation and prove
that the new test catches a known defect. A coding agent should be able to
repeat that workflow from the same documentation and examples.

This plan expands the [roadmap](roadmap.md) for downstream projects. Apply
the verification gates in the [implementation plan](implementation-plan.md)
to each change. The [existing-project guide](existing-project.md) describes the implemented
commands and the supported configuration subset. The milestones at the end
remain separate follow-up work.

## Starting evidence

The review used a fresh project with separate `specs/` and `tests/`
directories. With Java 23 and TLC from TLA+ tools 1.7.4, the approval trace
passed and a missing decision write failed at observation 2. Moving the
initial status to a constant assigned in the adjacent configuration exposed
the main adoption problem. Standalone TLC passed, but the trace checker
generated a configuration without the assignment. A small TLA+ wrapper
binding the constant restored the passing trace.

The existing [runtime](runtime.md) checks whether one model path explains
the recorded observations. A passing trace says nothing about unobserved
writes or untested schedules. Keep this distinction visible in every report.

## Target workflow

Start with an existing `specs/Order.tla`, `specs/Order.cfg`, Python order
service and pytest fixture. Assume Java and a supported JAR are available.

```sh
uv add --dev pytest-tlaplus
uv run pytest-tlaplus init --model specs/Order.tla
uv run pytest-tlaplus doctor
uv run pytest --tla-model-check
uv run pytest -m tla
```

The first pytest command runs only configured model checks. The second runs
marked implementation tests after the engineer or agent adds the observer.
An ordinary pytest invocation keeps its current behavior.

### pytest-tlaplus.toml

```toml
[models.order]
module = "specs/Order.tla"
config = "specs/Order.cfg"

[models.order.trace]
fields = ["status", "paid", "shipped"]
invariants = ["PaymentBeforeShipping"]
```

### Integration with an existing test

```python
import pytest


@pytest.mark.tla("order")
def test_shipping_requires_payment(tla, order):
    tla.watch(order, "pay", order.snapshot)
    tla.watch(order, "ship", order.snapshot)
    order.pay()
    order.ship()
    assert order.status == "shipped"
```

The application supplies the snapshot. In a persistence-backed example,
read committed state from an independent connection. Verify that two watched
methods produce exactly one initial observation and one per completed
operation. Use explicit transaction observations if method return and commit
occur at different times.

## Release work in dependency order

### 1. Capture the downstream failure

- [x] Confirm the target branch uses the published `pytest_tlaplus` namespace.
  Build a wheel and install it outside the source tree.
- [x] Create an independent example with one existing test, a local module
  dependency and a finite model with a constant assigned in its configuration.
  Keep the original application and model files available for comparison.
- [x] Record direct TLC outcomes for a valid configuration, a violated
  invariant and an unbound constant. Reproduce the trace failure and wrapper
  workaround before changing the package.

**Exit check** — The example runs without repository imports, shared
conftest files or an editable installation. Capture versions and commands.

### 2. Resolve named models

- [x] Extend `pytest-tlaplus.toml` with `[models.<name>]`. Preserve the existing
  `[contracts.*]` change-impact inventory and Python `Contract` markers.
- [x] Resolve paths relative to the configuration file. Prefer an explicit
  config path, then a matching sibling `.cfg`. Require a choice for ambiguous
  profiles. Never choose an arbitrary file.
- [x] Resolve string markers to contracts through the existing checker.
  Allow model-only entries without trace fields. Diagnose missing fields
  when a test requests trace validation.
- [x] Include effective configuration and imported modules in regression
  evidence so a changed bound cannot reuse stale verification results.

**Exit check** — Root and nested invocations select the same model. Unknown
names, missing files and invalid settings identify the offending entry.
Existing contract and impact tests still pass.

### 3. Separate standalone and trace configuration

- [x] Add opt-in pytest collection of one standalone TLC check per configured
  profile. Run its original configuration unchanged. Report model name,
  violated property, counterexample and available state counts.
- [x] For trace checks, support a documented subset of constant assignments
  starting with scalar literals. Preserve the generated trace constraints.
  Validate supported operator mappings and local imports.
- [x] Detect unsupported overrides, constraints and other directives that
  affect behavior. Explain which setting prevents trace validation and
  provide a tested wrapper example. Keep standalone checking available.
- [x] Distinguish a property violation, trace mismatch and unresolved tool
  execution. Fail explicit checks on zero selected models, timeout, malformed
  output or an incomplete search.

**Exit check** — Compare standalone results to direct TLC. Changing the
initial status in the configuration changes the accepted initial observation.
An unsupported configuration cannot produce a misleading passing trace.

### 4. Guide setup and diagnosis

- [x] Add `init --model PATH` to preview or add a model entry. Preserve
  comments, inventory entries and existing configuration. Repeated runs
  produce no duplicate entries or application edits.
- [x] Add read-only `doctor` checks for pytest plugin registration, Java,
  `TLA2TOOLS_JAR`, supported TLC version, model paths and dependencies.
  Show standalone and trace readiness separately. Give a concrete repair
  for each failure.
- [x] Document pip and uv installation, CI setup and the wrapper fallback.
  Keep ordinary pytest collection free of downloads and JVM startup.

**Exit check** — Test a clean installation, missing Java, missing JAR,
unsupported version, ambiguous configuration and a missing imported module.
Unrelated Python tests still run without Java.

### 5. Ship a shared Claude Code and Codex skill

- [x] Maintain one `skills/pytest-tlaplus/SKILL.md` with installation and
  invocation examples for both clients. Link focused guides for model
  compatibility, observation, fault injection and troubleshooting.
- [x] Teach the agent to inspect fixtures and writers, run the baseline,
  map model actions to application calls, identify commit boundaries and
  record unmapped behavior. Require explicit disclosure of guessed mappings.
- [x] Generate a deterministic regression first. Reuse application fixtures,
  retain existing assertions and observe actual effects independently.
  Use a reversible test-local fault and verify the expected failure reason.
- [x] Preserve the original specification, bounds, invariants and regression
  cases during setup. Report conflicts for review. Never derive snapshots
  from expected outcomes or treat a tool error as a detected defect.
- [x] Demonstrate maintenance on a second change that introduces a retry
  writer. Identify the coverage gap, add a witness and replay prior cases.

**Exit check** — Run the same task in fresh copies of the example with each
client. Compare generated behavior against the following release checks.

> Use pytest-tlaplus to verify Order.tla, reuse our order fixture, and add a
> regression that catches a missing payment write. Explain what remains
> unobserved.

## Release acceptance tests

| Case | Required evidence |
| --- | --- |
| Model only | Direct TLC and pytest agree on the valid model and a known invariant violation |
| Existing project | Original tests pass unchanged before integration and still pass afterward |
| Healthy trace | Initial, paid and shipped observations match one legal path |
| Missing payment write | Original status assertion passes while the trace fails at the first illegal observation |
| Faulty observer | A separate observer challenge detects the hidden write and identifies the responsible layer |
| Configuration drift | Changing a bound or imported module invalidates prior evidence |
| Missing tools | A requested verification fails with repair instructions and ordinary unrelated tests run |
| Agent maintenance | Both clients preserve the model and detect the seeded regression using the installed wheel |

- [x] Run the [downstream suite in CI](https://github.com/AndyHsiungDev/pytest-tlaplus/actions/runs/50752597060/job/156612701648)
  against a built wheel. Keep generated reports free of application secrets
  and use synthetic data in examples.
- [x] Publish the [existing-project quickstart](existing-project.md) and link the working example,
  expected failures, skill installation and [regression workflow](regression.md).

## Local verification on 2026-12-18

The starting checkout was `5ccab44` with a pending navigation edit and this
plan. The baseline wheel came from `2d2b3c3`. The implementation uses its
`pytest_tlaplus` namespace and pytest entry point. With Python 3.15.2,
pytest 9.2.0, Java 23.0.1 and TLA+ tools 1.7.4, all 257 baseline tests passed.
The JAR matched the checksum pinned in the workflow. Local runs used
`JAVA_TOOL_OPTIONS="-XX:TieredStopAtLevel=1 -Xmx512m"`.

The [order example](https://github.com/AndyHsiungDev/pytest-tlaplus/tree/main/examples/order)
has a finite three-state profile, a local import, one initial status constant
and the ordered projection `status, paid, shipped`. Run the following from
a disposable copy of its `project` directory with the baseline wheel installed.

```sh
python -m pytest -q
(cd specs && java -cp "$TLA2TOOLS_JAR" tlc2.TLC -config Order.cfg Order)
```

Direct TLC returned 0 with three distinct states. Replacing the invariant
with `NeverShip` returned 12 and a counterexample at state 3. Removing the
constant assignment returned 151. With the original files restored, the
0.1.2 Python contract below raised `ToolError` for the unbound constant.
Copying `integration/BoundOrder.tla` into `specs/` and replacing the filename
in the contract with `BoundOrder.tla` passed.

```python
from pathlib import Path
from pytest_tlaplus import Contract

Contract(Path("specs/Order.tla"), ("status", "paid", "shipped"),
         ("PaymentBeforeShipping",)).check([
    dict(status="new", paid=False, shipped=False),
    dict(status="paid", paid=True, shipped=False),
    dict(status="shipped", paid=True, shipped=True),
])
```

The first ten named-model cases failed against the baseline string marker
check. The standalone and CLI tests separately reproduced the missing option
and command. To repeat verification from the implementation checkout in an
activated, clean virtual environment with the JAR configured, run

```sh
uv build --wheel
uv pip install dist/pytest_tlaplus-0.2.0-py3-none-any.whl
python examples/order/verify.py
uv pip install 'dist/pytest_tlaplus-0.2.0-py3-none-any.whl[examples,generation]'
python -m pytest -q -W error --tb=short
```

The installed 0.2.0 wheel passed 291 tests with warnings treated as errors.
Running with `--tla-base HEAD^ --tla-report impact.json` in a disposable
Git copy of the implementation produced 25 evidence entries and no gaps.
The root Approval check explored two distinct states.
The 34 adoption tests also passed with Python 3.13.5 and pytest 8.4.2.
The installed wheel reproduced the original model verdicts, rejected both
faults at observation 2 and replayed them on the retry writer. The separate
pay-after-shipping example exposes an unmodeled operation at observation 4.

## Hosted verification

The [regression workflow](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/.github/workflows/regression.yml)
builds the wheel and installs it on Ubuntu with Python 3.13 and Java 25.
It checks the configured Approval model, then runs the Order example in a
temporary directory. The example uses synthetic SQLite data and keeps its
reports in that directory.

### Client comparison

Claude Code 2.1.352 and Codex CLI 0.178.0 each received an independent
copy of `examples/order/project`, the shared skill and the task above.
After the first regression, each received `maintenance/retry.py` and a
request to identify the gap, exercise the writer after a rolled-back payment
and replay both challenges on both paths. Original application, fixture,
test and spec files matched the source copy byte for byte.

| Independent replay on the installed wheel | Claude Code | Codex |
| --- | --- | --- |
| Standalone check | 3 states, pass | 3 states, pass |
| Direct and retry controls | 3 rows each | 3 rows each |
| Missing payment write | Both rejected at observation 2 | Both rejected at observation 2 |
| Faulty observer | Both rejected at observation 2 | Both rejected at observation 2 |
| Normal suite after replay | 9 passed, 4 opt-in cases skipped | 3 passed |

Claude Code wrapped the negative cases in subprocess assertions. Codex
switched faults inside the marked tests. All four opt-in cases were run
explicitly during independent replay. Neither generated suite recorded
writer filenames automatically. The checked-in example calls `tla.writer`
for this purpose. Already-paid retries, concurrent writers and unobserved
columns remain outside the verified traces.

## Follow-up milestones

| Priority | Deliverable | Completion criterion |
| --- | --- | --- |
| P1 | Optional TLC installer | Verify a pinned checksum, cache the JAR, respect an explicit path and support offline reuse |
| P1 | Stateful Hypothesis adapter | Map actions to real calls, isolate examples, shrink a failing sequence and replay it deterministically |
| P1 | TLC-derived schedules | Exercise distinct orders that share a final state and report unmapped actions |
| P1 | Counterexample replay | Translate mapped steps into a pytest case and independently confirm whether the implementation reproduces the defect |
| P1 | Progressive examples | Extend the independent example pattern to retries, concurrent withdrawals, Django and FastAPI |
| P2 | Repeated trace performance | Benchmark JVM startup and shrinking, then compare optimized verdicts against direct trace checks including incomplete searches |
| P2 | Independent reviewer subagent | Flag weakened invariants, removed observations and new writers without editing application code |
| P2 | Optional symbolic checks | Run a bounded Apalache example, report solver and bounds, and distinguish a counterexample from an inconclusive result |

Keep TLC as the explicit-state checker. The existing [Z3 example](bounded-search.md)
generates inputs. Symbolic model checking through Apalache would be a
separate optional workflow. Revisit a second configuration location in
`pyproject.toml` after defining how conflicting declarations would be handled.
