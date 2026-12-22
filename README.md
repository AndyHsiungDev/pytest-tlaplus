# pytest-tlaplus

[![Tests](https://github.com/AndyHsiungDev/pytest-tlaplus/actions/workflows/tests.yml/badge.svg)](https://github.com/AndyHsiungDev/pytest-tlaplus/actions/workflows/tests.yml)
[![PyPI](https://img.shields.io/pypi/v/pytest-tlaplus)](https://pypi.org/project/pytest-tlaplus/)
[![Python](https://img.shields.io/pypi/pyversions/pytest-tlaplus)](https://pypi.org/project/pytest-tlaplus/)
[![codecov](https://codecov.io/gh/AndyHsiungDev/pytest-tlaplus/branch/main/graph/badge.svg)](https://codecov.io/gh/AndyHsiungDev/pytest-tlaplus)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/LICENSE)

Lightweight formal verification for pytest. Check whether a test's **observed
behavior is allowed by a TLA+ model**. The plugin depends only on pytest and runs
the [TLC model checker](https://github.com/tlaplus/tlaplus) (Java dependency).

## Why does this project need to exist?

A test asserts on the states it is scoped to check, while correctness is a
property of every state and transition. A TLA+ model can define those rules,
but it does not run against Python code. The model can be correct and the
tests can pass while the application still breaks a rule.

This project closes that gap by making the rules executable as a model, then
judging the trace that real code produced. Model checking proves properties of
a model within its configured bounds, and testing samples points in a program.
Trace checking connects the two by asking whether the model allows what the
program did in a given test.

![Terminal demo: with the payment write removed, the ordinary test passes and the trace check fails at observation 2](https://raw.githubusercontent.com/AndyHsiungDev/pytest-tlaplus/main/docs/assets/demo.svg)

## Failed test examples

An incorrect state transition

An order can be placed only after its approval is complete. The code places
the order without checking the status of the related approval.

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
```

Observation 1 is a draft order with a pending approval. Observation 2 is a
placed order whose approval is still pending, which the model does not allow.

A stale read

Two clients each withdraw 7 from a balance of 10. Both read the balance before
either withdrawal settles.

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
```

An assertion on the balance would also catch this bug, but someone has to
remember to write it in each test. The model applies the same rule to every
test that uses it.

## Approach

1. Write the allowed states and transitions as a TLA+ model, and use a pytest fixture to record the application's state after each step.
2. After the test body passes, TLC checks whether one path through the model explains every recorded state, and the test fails at the first one it cannot explain.

[Documentation](https://pytest-tlaplus.readthedocs.io/en/latest/) · [Runnable examples](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/examples/README.md)

## Quickstart

No TLA+ model yet? Let a coding agent start one. The
[onboarding skill](https://github.com/AndyHsiungDev/pytest-tlaplus/tree/main/skills/onboard-pytest-tlaplus)
for Claude Code and Codex picks a workflow with you, writes a small model and
builds a first suite of regression tests. Copy it from a checkout of this
repository into your project, then start a new session.

```sh
mkdir -p .claude/skills    # Codex reads .agents/skills
cp -R /path/to/pytest-tlaplus/skills/onboard-pytest-tlaplus .claude/skills/
```

Ask `/onboard-pytest-tlaplus find the workflow with the most retry bugs and build a suite for it`.

To set it up yourself, start from a model.

1. Install the plugin. You need Python 3.11+, pytest 8+, Java on `PATH`, and
   a local
   [`tla2tools.jar`](https://github.com/tlaplus/tlaplus/releases/tag/v1.7.4)
   from TLA+ tools 1.7.4. Point the plugin at the jar, then install it in an
   activated virtual environment.

   ```sh
   export TLA2TOOLS_JAR=/absolute/path/to/tla2tools.jar
   python -m pip install pytest-tlaplus
   ```

   For a uv-managed project, use `uv add --dev pytest-tlaplus` instead. To
   install directly from a source checkout, run `python -m pip install .`
   from the repository root.

2. Initialize the inventory file from your model. This creates
   `pytest-tlaplus.toml` in the repository root.

   ```sh
   pytest-tlaplus init --model specs/Order.tla
   ```

3. Verify the setup. The doctor command checks the jar, the model, and the
   inventory file.

   ```sh
   pytest-tlaplus doctor
   ```

4. Check the model on its own. This runs TLC against the model without
   running your tests.

   ```sh
   python -m pytest --tla-model-check
   ```

5. Add a trace regression to your test suite. The
   [order example](https://github.com/AndyHsiungDev/pytest-tlaplus/tree/main/examples/order)
   and the
   [Claude Code and Codex skill](https://github.com/AndyHsiungDev/pytest-tlaplus/tree/main/skills/pytest-tlaplus)
   show how to record observations from a fixture and check them against the
   model.

   ```sh
   python -m pytest -q --tla-report=report.json
   ```

The [existing project guide](https://pytest-tlaplus.readthedocs.io/en/latest/existing-project/)
covers adoption step by step. The
[two-file approval example](https://pytest-tlaplus.readthedocs.io/en/latest/quickstart/)
shows how to write a model from scratch and apply it to plain Python, Django,
and FastAPI. The
[regression workflow](https://pytest-tlaplus.readthedocs.io/en/latest/regression/)
covers coverage, replay, and PR checks.

## Limitations

A passing trace means one model path explains the recorded observations.
Untested inputs, other schedules, and unobserved effects are outside that result.
See [runtime semantics and limitations](https://pytest-tlaplus.readthedocs.io/en/latest/runtime/) for details.

## Contributions

Bug reports, small reproductions, documentation fixes and examples using
other storage backends are welcome. See [CONTRIBUTING.md](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/CONTRIBUTING.md)
for local setup, test commands and pull request guidance. Released under the
[MIT license](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/LICENSE).
