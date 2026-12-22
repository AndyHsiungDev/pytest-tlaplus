# pytest-tlaplus

[![Tests](https://github.com/AndyHsiungDev/pytest-tlaplus/actions/workflows/tests.yml/badge.svg)](https://github.com/AndyHsiungDev/pytest-tlaplus/actions/workflows/tests.yml)
[![PyPI](https://img.shields.io/pypi/v/pytest-tlaplus)](https://pypi.org/project/pytest-tlaplus/)
[![Python](https://img.shields.io/pypi/pyversions/pytest-tlaplus)](https://pypi.org/project/pytest-tlaplus/)
[![codecov](https://codecov.io/gh/AndyHsiungDev/pytest-tlaplus/branch/main/graph/badge.svg)](https://codecov.io/gh/AndyHsiungDev/pytest-tlaplus)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

Lightweight formal verification for pytest. Check whether a test's **observed
behavior is allowed by a TLA+ model**. The plugin depends only on pytest and runs
the [TLC model checker](https://github.com/tlaplus/tlaplus) (Java dependency).

## Why this exists

A test asserts on the states it happens to check. Correctness is a property
of every state the system passes through, including the ones nobody asserted
on. The rules that define those states usually live nowhere executable. They
are scattered across code reviews, tickets, and the heads of the people who
wrote the state machine. An assertion can only encode an example of a rule.
It cannot encode the rule itself. This project makes the rule executable. A
small TLA+ model states which states and transitions are allowed. Your real
test then runs against real code, and the model judges the trace it actually
produced. Model checking alone proves things about a model. Testing alone
samples points in a program. Checking an observed trace against the model
connects the two.

## What a failure looks like

The assertion passes. The order shipped. The payment was never recorded, and
no assertion noticed.

```python
@pytest.mark.tla("order")
def test_shipping(tla, order):
    tla.watch(order, "pay", lambda: {"status": order.status, "paid": order.paid})
    tla.watch(order, "ship", lambda: {"status": order.status, "paid": order.paid})

    order.pay()   # a refactor broke the payment write
    order.ship()

    assert order.status == "shipped"   # passes
    # TraceMismatch: No bounded path at observation 2
    # status="shipped" with paid=False is not a state the model allows.
```

The endpoint returns success. The approval is stored. The decision record the
model requires for every approval is missing.

```python
@pytest.mark.tla(approval)
def test_approve(tla, request):
    tla.watch(request, "approve", lambda: {
        "status": request.status,
        "decided": request.decision is not None,
    })

    request.approve("alice")

    assert request.status == "approved"   # passes
    # TraceMismatch: the model requires a decision for every approval,
    # so status="approved" with decided=False cannot be explained.
```

## Approach

Write the state machine once as a TLA+ model, and let fixtures record what
your code actually did during a test. The plugin checks that observed trace
against the model and fails at the first observation the model cannot explain.

![Terminal demo: ordinary tests pass, then pytest-tlaplus rejects a trace the TLA+ model cannot explain](docs/assets/demo.svg)

[Documentation](https://pytest-tlaplus.readthedocs.io/en/latest/) · [Runnable examples](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/examples/README.md)

## Quickstart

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
