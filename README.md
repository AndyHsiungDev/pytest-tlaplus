# pytest-tlaplus

[![Tests](https://github.com/AndyHsiungDev/pytest-tlaplus/actions/workflows/tests.yml/badge.svg)](https://github.com/AndyHsiungDev/pytest-tlaplus/actions/workflows/tests.yml)
[![PyPI](https://img.shields.io/pypi/v/pytest-tlaplus)](https://pypi.org/project/pytest-tlaplus/)
[![Python](https://img.shields.io/pypi/pyversions/pytest-tlaplus)](https://pypi.org/project/pytest-tlaplus/)
[![codecov](https://codecov.io/gh/AndyHsiungDev/pytest-tlaplus/branch/main/graph/badge.svg)](https://codecov.io/gh/AndyHsiungDev/pytest-tlaplus)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/LICENSE)

Lightweight formal verification for pytest. Check whether a test's **observed
behavior is allowed by a TLA+ model**, and check the safety and liveness properties
of the model itself from pytest. The plugin depends only on pytest and runs
the [TLC model checker](https://github.com/tlaplus/tlaplus) (Java dependency).

> **300 trace checks add 0.2 seconds to a test run.** TLC explores a model once, and
> every later test and session reuses the result. The first run adds 0.8 seconds for a
> model with 4,945 states. Running TLC for every test took more than six minutes.
> [See the benchmarks](https://pytest-tlaplus.readthedocs.io/en/latest/benchmarks/).

## Why does this project need to exist?

Correctness is a property of every state and transition. A TLA+ specification model can define rules,
but it does not run against Python code. The specification can pass TLC model checks and the
pytest tests can pass independently while the application still breaks a rule.

This project closes that gap by making the rules executable as a model, then
judging the trace that the code produced. Model checking proves properties of
a model within its configured bounds and testing samples points in a program.
Trace checking links both by testing whether the model allows what the
program did in a given test.

| Check | What it covers | Safety | Liveness |
| --- | --- | --- | --- |
| `@pytest.mark.tla(...)` | The states that one test observed in your application | The model must allow every step and the named invariants must hold. The model must also keep the invariants of its own `.cfg` | Not checked |
| `pytest --tla-model-check` | Every reachable state of the model, without your Python code | Invariants and deadlock | Temporal properties |

A safety property says that something bad never happens, such as shipping an unpaid
order. A liveness property says that something good happens in the end, such as shipping
every paid order. A test ends after finitely many steps, so only the model check can
decide liveness.

![Terminal demo: with the payment write removed, the ordinary test passes and the trace check fails at observation 2](https://raw.githubusercontent.com/AndyHsiungDev/pytest-tlaplus/main/docs/assets/demo.svg)

## Failed test examples

**Incorrect state transitions**

Example below shows code that places an order without checking the status of the related approval.
```python
def place_order(order):
    order.status = "placed"  # Bug: order.approval.status is not checked.


def test_place_order(order):  # order.approval.status is "pending".
    place_order(order)
    assert order.status == "placed"  # Passes.
```

The model allows the transition only when the approval is complete:

```tla
PlaceOrder == /\ order = "draft"
              /\ approval = "complete"
              /\ order' = "placed"
              /\ UNCHANGED approval
```

When the fixture observes the status of both the order and its approval, the
test fails:

```text
TraceMismatch: OrderApproval: no matching TLA+ path at observation 2
  Reason   transition
  Previous {'order': 'draft', 'approval': 'pending'}
  Rejected {'order': 'placed', 'approval': 'pending'}
  order    'draft' -> 'placed'
  Predecessors 1, candidates 0
  Legal alternatives
    Approve  {'order': 'draft', 'approval': 'complete'}
```

Observation 1 is a draft order with a pending approval. Observation 2 is a
placed order whose approval is still pending, which the model does not allow.
The only legal next step is to complete the approval.

**Stale reads**

Example that shows multiple withdraw actions resulting in an invalid balance.
```python
def settle(self, client):
    if self.quotes[client] >= 7:  # Bug: uses the balance read earlier.
        self.balance -= 7
        self.requests[client] = "paid"
    else:
        self.requests[client] = "refused"
    return self.requests[client]


def test_overlapping_withdrawals(account):
    account.read("a")
    account.read("b")
    assert account.settle("a") == "paid"                # Passes.
    assert account.settle("b") in {"paid", "refused"}   # Passes.
```

Both withdrawals are paid and the balance ends at -4. The model allows the
second withdrawal only if the current balance covers it, so the test fails at
the second `settle`:

```text
TraceMismatch: Withdrawals: no matching TLA+ path at observation 5
  Reason   transition
  Previous {'event': 'SettleA', 'balance': 3, 'a': 'paid', 'b': 'pending'}
  Rejected {'event': 'SettleB', 'balance': -4, 'a': 'paid', 'b': 'paid'}
  event    'SettleA' -> 'SettleB'
  balance  3 -> -4
  b        'pending' -> 'paid'
  Predecessors 1, candidates 0
  Legal alternatives
    SettleB  {'event': 'SettleB', 'balance': 3, 'a': 'paid', 'b': 'refused'}
```

An assertion on the balance would also catch this bug, but someone has to
remember to write it in each test. The model applies the same rule to every
test that is mapped.


## Use the model you already have

A trace check reads the same `.tla` and `.cfg` files that you run in TLC, including
`SPECIFICATION`, sets of model values, overrides and constraints. Name the module and
the fields to observe in `pytest-tlaplus.toml`:

```toml
[models.order]
module = "specs/Order.tla"
config = "specs/Order.cfg"

[models.order.trace]
fields = ["status", "paid", "shipped"]
```

A test marked `@pytest.mark.tla("order")` then checks its observations against that
model. If the model itself can break an invariant that its `.cfg` names, those tests fail
and the run shows the shortest path to the bad state. Otherwise a passing test would
vouch for behavior that the model is supposed to rule out.
[Check an existing model](https://pytest-tlaplus.readthedocs.io/en/latest/existing-project/)
shows the complete setup.

## Agent skill to convert existing TLA+ models into a regression test suite
Copy the
[scaffolding skill](https://github.com/AndyHsiungDev/pytest-tlaplus/tree/main/skills/scaffold-pytest-tlaplus)
into `.claude/skills/` (Claude Code) or `.agents/skills/` (Codex) in your
project. In a new session, ask it to scaffold tests from a `.tla` file or a
directory of them. Its script also works without an agent:

```sh
python .claude/skills/scaffold-pytest-tlaplus/scripts/scaffold.py specs/ --out verification/formal/tests
```

It writes a test for each step that a model allows, and for each action in every
state that forbids it. You or the agent then connect one driver class to the
application. To write a first model, follow the
[two-file approval example](https://pytest-tlaplus.readthedocs.io/en/latest/quickstart/).

[Documentation](https://pytest-tlaplus.readthedocs.io/en/latest/) ·
[Existing project guide](https://pytest-tlaplus.readthedocs.io/en/latest/existing-project/) ·
[Regression workflow](https://pytest-tlaplus.readthedocs.io/en/latest/regression/) ·
[Runnable examples](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/examples/README.md) ·
[Changelog](https://pytest-tlaplus.readthedocs.io/en/latest/release-notes/)

## Inspect a run

```sh
python -m pytest --tla-explain --tla-report=traces.json
```

Failures show the first unmatched observation and the steps that the model
allows instead. If the test body fails, pytest keeps its traceback and adds
a check of the observations recorded up to that point.

| Option | Use |
| --- | --- |
| `--tla-explain` | Show a compatible path, hidden model values, actions that no passing control exercised and raw TLC output |
| `--tla-report=FILE` | Write verified and failed traces and action coverage as JSON |
| `--tla-partial` | Allow a selection that leaves out required cases, such as `-k control` |
| `--tla-skip-missing-tools` | Skip the checks if Java or the TLA+ tools jar is missing |
| `--tla-model-check` | Run only the configured model checks: invariants, deadlock and temporal properties |

Explained output and reports can contain sensitive application data. The
optional pytest-xdist plugin can split scenarios across workers with `-n`.

- [Scenarios and faults](https://pytest-tlaplus.readthedocs.io/en/latest/obligations/)
  check that a test exercises the risk and catches the defect.
- [Action labels](https://pytest-tlaplus.readthedocs.io/en/latest/runtime/#labeling-an-action)
  tie an observation to a named model action.
- [Liveness checks](https://pytest-tlaplus.readthedocs.io/en/latest/existing-project/#check-that-something-happens-in-the-end)
  add a fairness assumption and a temporal property to a model.

## Limitations

Trace checks require a **finite, enumerable reachable state space**.
Bound counters, queues and identifiers in TLA+ or with a `CONSTRAINT` in the `.cfg`.
Unbounded models need this even for short traces. Cycles are fine.
Choose bounds that still allow the behavior you want to detect.

A passing trace means one model path explains the recorded observations.
Untested inputs, other schedules, unobserved effects and eventual progress are outside
that result. For example, a trace that ends with a paid order passes, even if the
application never ships it.
See [runtime semantics and limitations](https://pytest-tlaplus.readthedocs.io/en/latest/runtime/) for details.

## Contributions

Bug reports, small reproductions, documentation fixes and examples using
other storage backends are welcome. See [CONTRIBUTING.md](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/CONTRIBUTING.md)
for local setup, test commands and pull request guidance. Released under the
[MIT license](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/LICENSE).
