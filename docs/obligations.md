# Scenario and fault obligations

A trace can be legal without exercising the property you care about. A test
that reads pending requests never has to show that approval records a decision.
Use `Scenario` to require an activating history and `Fault` to specify what
the test must catch.

## Attach a scenario

This example uses the [approval model](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/examples/Approval.tla). The
[complete pytest example](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/examples/test_decision_audit.py) also challenges
the observer.

```python
from pathlib import Path

from pytest_tlaplus import Contract, Fault, Scenario


def approved(rows):
    return rows[0]["status"] == "pending" and rows[1]["status"] == "approved"


def lost_decision(rows):
    return approved(rows) and rows[1]["decided"] is False


approval = Contract(
    Path(__file__).with_name("Approval.tla"),
    fields=("status", "decided"),
    invariants=("DecisionRecorded",),
    scenarios=(
        Scenario(
            "approve",
            activated=approved,
            faults=(Fault("drop_write", observation=2, evidence=lost_decision),),
        ),
    ),
)
```

Predicates receive the full ordered sequence of observed mappings and must
return a boolean. Keep them synchronous, deterministic and free of side effects.
Activation describes an event a healthy execution must reach. Fault evidence
describes the specific bad outcome. Include the relevant identity, transition
or other distinguishing facts. A fault may prevent the healthy outcome entirely.

## Inject at a chosen point

```python
import pytest


@pytest.fixture
def pending_request(tla, tla_fault, monkeypatch):
    item = Request()
    if tla_fault == "drop_write":
        monkeypatch.setattr(item, "record_decision", lambda actor: None)

    def snapshot():
        return {"status": item.status, "decided": item.decision is not None}

    tla.watch(item, "approve", snapshot)
    return item


@pytest.mark.tla(approval, scenario="approve")
def test_approve(pending_request):
    pending_request.approve("alice")
    assert pending_request.status == "approved"
```

For a scenario with faults, request `tla_fault` in the test or any fixture
it uses. Pytest parametrizes the same test with `None` for the control and
each fault name in turn. Names must be unique within a scenario and `control`
is reserved. A scenario without faults only requires the control.

The application fixture owns injection. Use fresh function-scoped state and
reset external resources on every execution. Broader-scoped fixtures and
remote services can retain effects across runs. The plugin neither edits source
files nor infers the location of a write. A passing challenge shows that the
observed consequence was detected. Distinct causes can yield identical traces.

## How a run earns credit

| Case | Required evidence |
| --- | --- |
| Control | The test succeeds, TLC accepts the trace, activation holds and all fault predicates are false. |
| Fault | The test succeeds, TLC first rejects the trace at the declared one-based observation and the fault predicate is true. |
| Surviving fault | TLC accepts the trace. Check the injection, model and projection. This fails the test. |
| Unexpected divergence | The first rejected observation differs, its index is unknown or the evidence predicate is false. This fails the test. |
| Missing evidence | A skipped or deselected required case has no passing witness. The session exits unsuccessfully. |

Only a `TraceMismatch` raised during the internal TLC check can discharge a
fault. An application assertion, setup error, malformed observation, missing
jar or timeout cannot. A rejection point does not establish which TLA+ rule
caused the mismatch. A control and its challenges run independently, so never
depend on their execution order.

## Selection and reporting

- Use the same contract object across tests for its scenarios. Selecting any
  test bound to it activates all declared scenarios. Mark each test with its
  scenario name. A scenario with no selected test appears as `MISSING`.
- The plugin requires a control and all faults for **each selected test and
  combination of other pytest parameters**. For example, Alice's control
  cannot cover Bob's fault. Equal values in two parameter positions also
  count as separate inputs. The plugin pairs cases in pytest's original
  parameter order, before selection or reordering. Give repeated values
  distinct pytest IDs to make the terminal summary easier to read.
- Selecting a control or any of its faults requires the whole group for
  that input. Selecting just `-k drop_write` fails the gate. Selecting one
  input with its control and every fault satisfies that input's obligations.
  The [selection tests](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/tests/test_obligations.py) exercise both keyword
  filtering and selection by node ID.
- The terminal summary names the pytest node for each passing, skipped or
  deselected case in a required group. Check the process exit code
  in CI even if individual selected tests passed. Collection-only runs do not
  require evidence. Use a single pytest process for scenario contracts. With
  pytest-xdist, selected scenario tests report an error before their fixtures
  run, while unrelated tests in the same module still run.
- A contract absent from all selected tests is undiscoverable. The plugin
  cannot detect deletion of its last binding or an entirely filtered-out
  input combination. Run the complete contract suite in CI.
- For offline traces, `approval.check(rows, scenario="approve")` evaluates
  one control and `approval.check(rows, scenario="approve", fault="drop_write")`
  evaluates one challenge. Only the pytest plugin groups cases and enforces
  completeness. Ordinary contracts without scenarios retain `check(rows)`.
