# pytest-tlaplus

[![Tests](https://github.com/AndyHsiungDev/pytest-tlaplus/actions/workflows/tests.yml/badge.svg)](https://github.com/AndyHsiungDev/pytest-tlaplus/actions/workflows/tests.yml)
[![PyPI](https://img.shields.io/pypi/v/pytest-tlaplus)](https://pypi.org/project/pytest-tlaplus/)
[![Python](https://img.shields.io/pypi/pyversions/pytest-tlaplus)](https://pypi.org/project/pytest-tlaplus/)
[![codecov](https://codecov.io/gh/AndyHsiungDev/pytest-tlaplus/branch/main/graph/badge.svg)](https://codecov.io/gh/AndyHsiungDev/pytest-tlaplus)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

Lightweight formal verification for pytest. Check whether a test's **observed
behavior is allowed by a TLA+ model**. The plugin depends only on pytest and runs
the [TLC model checker](https://github.com/tlaplus/tlaplus) (Java dependency).

A newly introduced API endpoint returns success even though it updates the
database record incorrectly. A test case that asserts on the response alone
would still pass. Business logic layers are altered at a faster pace than
business logic merges can happen via technical refactors. Agents work around
the application layer and tests to accommodate business logic changes, and you
need to maintain the intended state machine and business logic models to stay sane.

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

**Migration from 0.1.1:** Starting with 0.1.2, import from `pytest_tlaplus` instead of `pytest_tla`. The old import namespace is not retained. Starting with 0.2.1, the inventory file is `pytest-tlaplus.toml` (renamed from `pytest-tla.toml`); rename existing files accordingly.

## Quickstart

Already have a model? [Check an existing project](https://pytest-tlaplus.readthedocs.io/en/latest/existing-project/) with
`pytest-tlaplus init --model specs/Order.tla`, `pytest-tlaplus doctor` and
`pytest --tla-model-check`. The [order example](https://github.com/AndyHsiungDev/pytest-tlaplus/tree/main/examples/order) and
[Claude Code and Codex skill](https://github.com/AndyHsiungDev/pytest-tlaplus/tree/main/skills/pytest-tlaplus) show how to
add a trace regression after the standalone check.

Follow the [two-file approval example](https://pytest-tlaplus.readthedocs.io/en/latest/quickstart/) to write a TLA+
model and check an observed pytest trace. The guide also shows how to apply
the same model to plain Python, Django, and FastAPI.

See the [regression workflow](https://pytest-tlaplus.readthedocs.io/en/latest/regression/) for coverage, replay, and PR checks.

## Limitations

A passing trace means one model path explains the recorded observations.
Untested inputs, other schedules, and unobserved effects are outside that result.
See [runtime semantics and limitations](https://pytest-tlaplus.readthedocs.io/en/latest/runtime/) for details.

## Contributions

Bug reports, small reproductions, documentation fixes and examples using
other storage backends are welcome. See [CONTRIBUTING.md](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/CONTRIBUTING.md)
for local setup, test commands and pull request guidance. Released under the
[MIT license](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/LICENSE).
