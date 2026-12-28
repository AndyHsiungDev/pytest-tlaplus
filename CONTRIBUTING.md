# Contributing to pytest-tlaplus

## Reproduce an issue

Open a [GitHub issue](https://github.com/AndyHsiungDev/pytest-tlaplus/issues)
with the smallest model and pytest test that demonstrate the problem.
Include the command, expected result, actual output, OS and versions of
Python, pytest, pytest-tlaplus, Java and TLC. Remove credentials, customer data
and private paths from traces and logs.

## Set up a checkout

Use Python 3.11+ and Java on PATH. The regression workflow uses Java 25.
Download [tla2tools.jar 1.7.4](https://github.com/tlaplus/tlaplus/releases/tag/v1.7.4)
and run these commands from the repository root on macOS or Linux.

```sh
python3 -m venv .venv
source .venv/bin/activate
export TLA2TOOLS_JAR=/absolute/path/to/tla2tools.jar
python -m pip install --upgrade pip  # --group needs pip 25.1 or later
python -m pip install -e . --group examples --group generation
python -m pytest -q examples/test_approval.py
python -m pytest -q -W error
```

To measure coverage, start it before pytest. `pytest --cov` starts after the plugin
has loaded and reports a figure that is far too low.

```sh
python -m pip install 'coverage>=7.10' pytest-xdist
python -m coverage run -m pytest -q
python -m coverage combine
python -m coverage report
```

The [example guide](examples/README.md) explains the framework fixtures.
For a checker failure, start with the [verdict guide](docs/runtime.md).
See the [implementation plan](docs/implementation-plan.md) for design context.

## Measure performance

For a performance change, [compare both revisions](benchmarks/README.md#compare-two-revisions)
with the benchmarks and put the table in the pull request.

## Preview the documentation

From the repository root in your virtual environment, run

```sh
python -m pip install -r docs/requirements.txt
python -m mkdocs build --strict
python -m mkdocs serve
```

## Submit a pull request

1. Work on a branch. Describe the behavior or documentation gap you want to address.
2. For a behavior change, add a focused regression test first. Derive the
   expected outcome independently of the implementation. For trace changes,
   include a valid history and one that fails at a known observation.
3. Run the focused checks and the full suite. Update examples and docs when
   public behavior changes, and describe the change for users under "Unreleased" in the
   [changelog](docs/release-notes.md). Keep optional framework imports out of the plugin.
4. Include the motivation, commands run and any skipped checks in the PR.
   For changes to protected writers, review the [impact workflow](docs/regression.md)
   and the bindings in `pytest-tlaplus.toml`.

## Check distribution artifacts

In a fresh checkout with an empty dist directory, run

```sh
python -m pip install build twine
python -m build
python -m twine check --strict dist/*
```

The source archive includes the examples. The wheel installs the plugin.
To smoke-test discovery, install the wheel in a fresh virtual environment
and run the two-file [quickstart](docs/quickstart.md#run-your-first-trace-check) outside the checkout.


Run `python -m pytest -n 2 -q -W error` with pytest-xdist installed, then
check a clean environment without xdist. The distributed tests use the
optional plugin. The serial checks must still work without it.

Both archives should include `pytest_tlaplus/py.typed`. Install mypy as
a development tool. Outside the source tree, save this as `consumer.py`.

```python
from pytest_tlaplus import Recorder

def test_visit(tla: Recorder) -> None:
    tla.observe(visits=0)
    tla.observe("entered", visits=1)
```

Run `mypy --strict --python-executable /path/to/venv/bin/python consumer.py`
against the environment containing the wheel. It should pass. Adding
`tla.observe(visits=[])` to the function must produce an argument type error.
