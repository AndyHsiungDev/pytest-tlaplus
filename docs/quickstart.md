# Quickstart

For an existing model and configuration, follow [the adoption guide](existing-project.md).

## Install

pytest-tlaplus needs Python 3.11+, pytest 8+, Java on `PATH` and a local
[`tla2tools.jar`](https://github.com/tlaplus/tlaplus/releases/tag/v1.7.4).
Use TLA+ tools 1.7.4 to match the output parser. CI uses Java 25.
Download the jar from the linked release and set its absolute path in the
shell where you run pytest.

```sh
export TLA2TOOLS_JAR=/absolute/path/to/tla2tools.jar
java -version
```

From the repository root, create a virtual environment and install the plugin.
On macOS or Linux, run

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
```

For a released package use
`python -m pip install pytest-tlaplus` instead, or `uv add --dev pytest-tlaplus`. Pytest discovers the plugin
automatically. Unmarked tests need no Java process.

## Run your first trace check

Save the following two files in the same directory. No web framework or
database is needed. The model starts with a pending request. Its only action
approves the request and records a decision in the same step.

**`Approval.tla`**

```tla
-------------------------- MODULE Approval --------------------------
VARIABLES status, decided

Init == /\ status = "pending"
        /\ decided = FALSE

Approve == /\ status = "pending"
           /\ status' = "approved"
           /\ decided' = TRUE

Next == Approve

DecisionRecorded == status = "approved" => decided
=====================================================================
```

**`test_approval.py`**

```python
from pathlib import Path

import pytest

from pytest_tlaplus import Contract

approval = Contract(
    Path(__file__).with_name("Approval.tla"),
    fields=("status", "decided"),
    invariants=("DecisionRecorded",),
)


class Request:
    def __init__(self):
        self.status = "pending"
        self.decision = None

    def approve(self, actor):
        self.decision = actor
        self.status = "approved"


@pytest.fixture
def pending_request(tla):
    item = Request()

    def snapshot():
        return {"status": item.status, "decided": item.decision is not None}

    tla.watch(item, "approve", snapshot)
    return item


@pytest.mark.tla(approval)
def test_approve(pending_request):
    pending_request.approve("alice")
    assert pending_request.status == "approved"
```

Run `python -m pytest -q test_approval.py`. Expect one passing test.
Now remove `self.decision = actor` and rerun. The status assertion still passes,
but observation 2 has `status="approved"` and `decided=False`. Expect this
failure.

```text
Approval does not allow approve() at observation 2, after the initial state
  Called from test_approval.py:36

     step       status    decided
  1  start      pending   False
  2  approve()  approved  False    <- not allowed
     Approve    approved  True     <- the only step allowed

  The model never allows this state
```

The last row of the table shows the step that the model allows. It approves the request
and records the decision. Restore the line to make the test pass again.

## Add observations to an existing fixture

See [the complete unit test](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/examples/test_approval.py) and
[its model](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/examples/Approval.tla). The same contract works with a
[Django ORM transaction](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/examples/test_django.py) and an
[async FastAPI request](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/examples/test_fastapi.py).

`tla.watch` captures the initial snapshot once and another after each successful
return, including an awaited coroutine. The patch lasts for the test. For
explicit checkpoints, use `tla.observe(status="pending", decided=False)` and
repeat after each modeled step. For a previously collected sequence, call
`approval.check(rows)` directly.

The plugin checks one contract when the test call ends, before teardown.
If the test itself fails, its traceback stays and a TLA+ section
[checks the observations so far](runtime.md#reading-a-rejection).
For a [Hypothesis test](regression.md#check-generated-examples), it
checks each example before returning control to Hypothesis.

## Framework examples

From the repository root with the jar configured, run

```sh
python -m pip install --upgrade pip  # --group needs pip 25.1 or later
python -m pip install -e . --group examples --group generation
python -m pytest -q examples/test_fastapi.py examples/test_django.py
```

Both tests use the same model. FastAPI reads in-memory state after an HTTP
request. Django reloads a row after an atomic operation. The snapshot function
keeps database details out of the contract. See the [example guide](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/examples/README.md)
for adapting this pattern and checking the model independently.

Next, [test API endpoints](api-endpoints.md) by dropping a write in a copy
of the FastAPI example and checking a two-request workflow against SQLite.
