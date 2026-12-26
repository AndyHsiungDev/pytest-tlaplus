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
jar or timeout cannot. An invariant rejection names the rules that excluded the candidates.
The application cause still requires investigation. A control and its challenges run independently, so never
depend on their execution order.

If the model has a [`CONSTRAINT`](runtime.md#choosing-bounds), a fault can also be rejected
because the trace leaves the bounds. The model may allow that step, so the rejection does not
show that the test catches a defect. The summary and the report name the constraints next to
the `PASS` of such a fault, for example `(Small may be the reason for the rejection)`. Raise
the bound until the control and the fault both stay well inside it.

## Variable-length faults and known violations

If retries move a defect to a different position, use a synchronous predicate
for `observation`. It must return a boolean for the **first rejected row**.
The evidence predicate still checks the entire trace. The checker never
looks ahead for a more convenient rejection.

```python
drop = Fault("drop_write",
             observation=lambda row: row["status"] == "approved" and not row["decided"],
             evidence=lost_decision)
```

For an existing application gap, use a scenario that requires a violation.
For the [Gate model](runtime.md#choosing-bounds), the following passes
only while the application can make a third entry.

```python
gap = Scenario("third_entry", activated=lambda rows: rows[-1]["visits"] == 3,
               violates="FewVisits")
contract = Contract(Path("Gate.tla"), ("visits",), config=Path("Gate.cfg"),
                    invariants=("FewVisits",), scenarios=(gap,))
contract.check([{"visits": n} for n in range(4)], scenario="third_entry")
```

For this case, the checker monitors `FewVisits` even if it is normally
required. At least one path must match all rows, labels and other rules.
Every matching path must violate the monitored rule somewhere. The position
can differ across paths. A healthy path defeats the claim and
`--tla-explain` can show it. Combining faults and `violates` is invalid.
Name the rule in the contract or the trace table, not under `INVARIANT` in the `.cfg`.
There it would apply to [the whole model](existing-project.md#when-the-model-breaks-its-own-rule),
and every check would fail.
A known violation counts only for its own obligation and cannot supply
healthy coverage, mutation baselines or Git evidence.

## Selection and reporting

- Use the same contract object across tests for its scenarios. Selecting any
  test bound to it activates all declared scenarios. Mark each test with its
  scenario name. A scenario with no selected test appears as `NOT SELECTED`.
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
  in CI even if individual selected tests passed. Runs with `--collect-only`,
  `--setup-only` or `--setup-plan` do not require evidence. After an early stop,
  for example with `-x`, the summary only counts the checks that never ran. The
  JSON report names each one under `errors`. The controller collects worker results and checks each group once.
- A contract absent from all selected tests is undiscoverable. The plugin
  cannot detect deletion of its last binding or an entirely filtered-out
  input combination. Run the complete contract suite in CI.
- For offline traces, `approval.check(rows, scenario="approve")` evaluates
  one control and `approval.check(rows, scenario="approve", fault="drop_write")`
  evaluates one challenge. Only the pytest plugin groups cases and enforces
  completeness. Ordinary contracts without scenarios retain `check(rows)`.

The summary gives each required case one status after teardown.

| Status | Meaning |
| --- | --- |
| PASS | Verified control or detected fault |
| KNOWN VIOLATION | The named rule fails on every matching path |
| FAILED | Test, subtest, setup, teardown, verification or input pairing failed |
| SKIPPED | Pytest skip or expected failure, with its reason |
| NOT SELECTED | Required sibling or scenario outside the selection |
| MISSING | Unfinished or untrusted execution, including non-strict XPASS |

If a plugin reruns a failed test in the same process, the last attempt decides
its status. The same node run by two workers is a duplicate and earns nothing.

For local work, `pytest -k control --tla-partial` waives only unselected
cases. To work without Java or a jar, use `--tla-skip-missing-tools` or set
`tla_skip_missing_tools = true` in pytest's ini options. This applies at
verification time. Application assertions, invalid models, corrupt jars
and timeouts still fail. Hypothesis finishes the application examples before
the plugin issues a skip. Offline checks and doctor stay strict. In CI,
`-o tla_skip_missing_tools=false` overrides a local ini default.

Both options default off and can be combined. Waived cases remain in the
denominator and the report stays incomplete. Neither option waives a
`--tla-base` gap. Ordinary marked tests without scenarios follow pytest's
normal skip policy and receive no evidence for a skip.
