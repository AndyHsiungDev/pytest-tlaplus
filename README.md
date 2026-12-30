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


## Why does this project need to exist?

Correctness is a property of all execution paths. TLA+ specification models can use model checks to find bugs and counterexamples in the rules, but it does not run against Python code (specifically tests).

This project closes that gap by making the rules executable as a data model, then validating the traces from the linked code. This project performs Model Checking (within its configured bounds) and Trace Checking (testing whether the model allows what the
program executed) in a defined regression test.

| Check | What it covers | Safety | Liveness |
| --- | --- | --- | --- |
| `@pytest.mark.tla(...)` | The states that one test observed in your application | The model must allow every step and the named invariants must hold. The model must also keep the invariants of its own `.cfg` | Not checked |
| `pytest --tla-model-check` | Every reachable state of the model, without your Python code | Invariants and deadlock | Temporal properties |

A safety property states what should be disallowed, such as shipping an unpaid
order. A liveness property states what result is considered good, such as shipping
a paid order. Use [liveness checks](https://pytest-tlaplus.readthedocs.io/en/latest/existing-project/#check-that-something-happens-in-the-end)
on your existing TLA+ specifications.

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
OrderApproval does not allow place_order() at observation 2, after the initial state
  Called from tests/test_orders.py:25

     step           order   approval
  1  start          draft   pending
  2  place_order()  placed  pending   <- not allowed
     Approve        draft   complete  <- the only step allowed

  The model never allows this state
```

Observation 1 is a draft order with a pending approval. `place_order()` then
places the order while the approval is still pending, which the model does not
allow. The last row of the table shows the only step that the model allows here, which
is to complete the approval.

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
Withdrawals does not allow settle() at observation 5, after ReadA > ReadB > SettleA
  Called from tests/test_withdrawals.py:36

     step      event    balance  a        b
  1  start     start    10       new      new
  2  ReadA     ReadA    10       pending  new
  3  ReadB     ReadB    10       pending  pending
  4  SettleA   SettleA  3        paid     pending
  5  settle()  SettleB  -4       paid     paid     <- not allowed
     SettleB   SettleB  3        paid     refused  <- the only step allowed

  The model never allows this state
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

`pytest-tlaplus doctor` suggests the `fields` line and names the variables that no field
reads. A test marked `@pytest.mark.tla("order")` then checks its observations against that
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

## Benchmarks

How long a whole pytest run takes if every test checks a trace against a model
with 4,945 states:

| Tests | Command | Baseline: 0.2.1 | 0.3.0, first run | 0.3.0, later runs | Without trace checks |
| ---: | --- | ---: | ---: | ---: | ---: |
| 100 | `pytest` | 80 s | 0.82 s | 0.26 s | 0.14 s |
| 300 | `pytest` | 240 s | 0.99 s | 0.43 s | 0.21 s |
| 500 | `pytest` | 401 s | 1.16 s | 0.61 s | 0.28 s |
| 100 | `pytest -n auto` | 12 s | 1.36 s | 0.78 s | 0.64 s |
| 300 | `pytest -n auto` | 32 s | 1.43 s | 0.84 s | 0.69 s |
| 500 | `pytest -n auto` | 53 s | 1.49 s | 0.91 s | 0.72 s |

Version 0.2.1 started TLC for every test, which took 0.8 seconds each. Version 0.3.0
starts it once, and later runs find the result in `.pytest_cache` until the model
changes. With that result, a trace check takes 0.3 ms.

Measured on an 11-core Apple Silicon Mac with Python 3.13, Java 23 and TLC 1.7.4.
The [benchmarks page](https://pytest-tlaplus.readthedocs.io/en/latest/benchmarks/)
has other model sizes, CPU time and memory, and shows how to run them yourself.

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
