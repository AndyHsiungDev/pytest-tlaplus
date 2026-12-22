# pytest-tlaplus

[![Tests](https://github.com/AndyHsiungDev/pytest-tlaplus/actions/workflows/tests.yml/badge.svg)](https://github.com/AndyHsiungDev/pytest-tlaplus/actions/workflows/tests.yml)
[![PyPI](https://img.shields.io/pypi/v/pytest-tlaplus)](https://pypi.org/project/pytest-tlaplus/)
[![Python](https://img.shields.io/pypi/pyversions/pytest-tlaplus)](https://pypi.org/project/pytest-tlaplus/)
[![codecov](https://codecov.io/gh/AndyHsiungDev/pytest-tlaplus/branch/main/graph/badge.svg)](https://codecov.io/gh/AndyHsiungDev/pytest-tlaplus)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

Lightweight formal verification for pytest. Check whether a test's **observed
behavior is allowed by a TLA+ model**. The plugin depends only on pytest and runs
the [TLC model checker](https://github.com/tlaplus/tlaplus) (Java dependency).

Assertions check the values you remembered to assert. They say nothing about
the states your system passed through to get there. A test can therefore pass
while the database ends up in a state your domain rules forbid. An order might
ship before it was paid. An approval might be recorded twice. A refund might
be issued against a cancelled charge. pytest-tlaplus closes that gap. Your
fixtures record what the system actually did during a test. A small TLA+ model
of your state machine then checks whether that observed trace is one the model
allows. If the trace is not allowed, the test fails at the first observation
the model cannot explain. This happens even when every assertion in the test
passed.

For an approval endpoint, a pytest-tlaplus fixture can also observe the stored
decision. If the model requires a decision for every approval, pytest reports
the first observation it cannot explain.

![Terminal demo: ordinary tests pass, then pytest-tlaplus rejects a trace the TLA+ model cannot explain](docs/assets/demo.svg)

[Documentation](https://pytest-tlaplus.readthedocs.io/en/latest/) · [Runnable examples](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/examples/README.md)

## Install

You need Python 3.11+, pytest 8+, Java on `PATH` and a local
[`tla2tools.jar`](https://github.com/tlaplus/tlaplus/releases/tag/v1.7.4) from TLA+ tools 1.7.4.
Set the path to the TLC jar, then install the plugin in an activated virtual environment:

```sh
export TLA2TOOLS_JAR=/absolute/path/to/tla2tools.jar
python -m pip install pytest-tlaplus
```

For a uv-managed project, use `uv add --dev pytest-tlaplus` instead.
To install directly from a source checkout, run `python -m pip install .` from the repository root.

## Quickstart

1. Point the plugin at the TLC jar and install it.

   ```sh
   export TLA2TOOLS_JAR=/absolute/path/to/tla2tools.jar
   python -m pip install pytest-tlaplus
   ```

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
