# Test API endpoints against a TLA+ model

`POST /approve?actor=alice` returns `200 OK` and `{"status": "approved"}`.
What if the handler forgot to record the decision? In this tutorial you'll
make that mistake on purpose, see which observation fails, then check two
requests against committed SQLite state.

You choose the requests in pytest and map application state to model fields.
When the test body ends, pytest-tlaplus uses TLC to check whether **one path
through the model explains the whole trace**.

![A pytest test runs the application and records observations. TLC compares them with the model and reports a match, a mismatch or a tool error.](images/how-it-works.png)

## Run the FastAPI example

Start in the repository root with the [quickstart prerequisites](quickstart.md#install)
and an active virtual environment. Set `TLA2TOOLS_JAR` to the absolute path
of the TLA+ tools 1.7.4 jar. HTTPX runs the FastAPI app in process, so you
don't need a server.

```sh
python -m pip install --upgrade pip  # --group needs pip 25.1 or later
python -m pip install -e . --group examples --group generation
python -m pytest -q examples/test_fastapi.py examples/test_fastapi_recovery.py
```

Expect four passes, including the recovery cases. Make a temporary copy for
the exercises so the original examples stay intact. Run the following commands
in the same shell on macOS or Linux.

```sh
work=$(mktemp -d)
cp examples/Approval.tla examples/test_fastapi.py "$work/"
cp examples/order/project/order.py "$work/"
cp -R examples/order/project/specs "$work/"
cd "$work"
python -m pytest -q test_fastapi.py
```

The copied approval test should pass once.

## Connect a request to a model transition

[Approval.tla](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/examples/Approval.tla)
starts with a pending request. Its only action changes the status and records
a decision in the same step.

```tla
Init == /\ status = "pending"
        /\ decided = FALSE

Approve == /\ status = "pending"
           /\ status' = "approved"
           /\ decided' = TRUE

Next == Approve

DecisionRecorded == status = "approved" => decided
```

In [test_fastapi.py](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/examples/test_fastapi.py),
the contract selects the two fields to observe (the **projection**) and
requires the `DecisionRecorded` predicate at every observation.

```python
approval = Contract(
    Path(__file__).with_name("Approval.tla"),
    fields=("status", "decided"),
    invariants=("DecisionRecorded",),
)
```

The fixture starts with `state = {"status": "pending", "actor": None}`.
It reads the handler's in-memory state independently of the response.
Deriving `decided` from `status` would hide the missing write.

```python
def snapshot():
    return {"status": state["status"], "decided": state["actor"] is not None}

tla.watch(client, "post", snapshot)
```

The watch takes the initial snapshot when registered and another after each
awaited POST returns normally. HTTP error responses also count as returns.
A raised exception produces no automatic post-call snapshot.

```python
@pytest.mark.anyio
@pytest.mark.tla(approval)
async def test_approve(client):
    response = await client.post("/approve", params={"actor": "alice"})
    assert response.json() == {"status": "approved"}
```

## Drop the decision write

In the temporary `test_fastapi.py`, change the handler's
`state.update(status="approved", actor=actor)` to
`state.update(status="approved")`. Leave the response and test unchanged.
Run `python -m pytest -q test_fastapi.py` again.

The status matches at both steps. Compare the model's required value of
`decided` with the value read by the snapshot.

| Step | Status | Required | Observed |
| --- | --- | --- | --- |
| 1. Before POST | pending | False | False |
| 2. After POST | approved | True | **False** |

The JSON assertion still passes. Pytest then reports the first observation
that no model path can explain, and the step that the model allows instead.

```text
TraceMismatch: Approval: no matching TLA+ path at observation 2
  Reason   transition
  Previous {'status': 'pending', 'decided': False}
  Rejected {'status': 'approved', 'decided': False}
  status   'pending' -> 'approved'
  Predecessors 1, candidates 0
  Legal alternatives
    Approve  {'status': 'approved', 'decided': True}
```

Restore `actor=actor` and rerun the test. A passing trace establishes that
an actor was recorded. To check that it was *Alice*, assert the stored
identity separately or include it in the model and projection.

## Check payment and shipping together

The copied [Order model](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/examples/order/project/specs/Order.tla)
allows `Pay` followed by `Ship`. Its configuration sets the initial status
to `"new"` and requires `PaymentBeforeShipping`. The copied
[Order class](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/examples/order/project/order.py)
commits each operation to SQLite. We'll add two HTTP routes around it.

Save the following as `test_order_api.py` in the same temporary directory.

```python
import sqlite3
from contextlib import closing
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI

from order import Order
from pytest_tlaplus import Contract

specs = Path(__file__).parent / "specs"
order_contract = Contract(
    specs / "Order.tla",
    fields=("status", "paid", "shipped"),
    config=specs / "Order.cfg",
)


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
@pytest.mark.tla(order_contract)
async def test_pay_then_ship(tla, tmp_path):
    order = Order(tmp_path / "order.sqlite")
    app = FastAPI()

    @app.post("/orders/123/pay")
    def pay():
        order.pay()
        return {"status": order.status}

    @app.post("/orders/123/ship")
    def ship():
        order.ship()
        return {"status": order.status}

    def snapshot():
        with closing(sqlite3.connect(order.path)) as reader:
            status, paid, shipped = reader.execute(
                "SELECT status, paid, shipped FROM orders"
            ).fetchone()
        return dict(status=status, paid=bool(paid), shipped=bool(shipped))

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        tla.watch(client, "post", snapshot)
        payment = await client.post("/orders/123/pay")
        assert payment.status_code == 200
        assert payment.json() == {"status": "paid"}
        shipment = await client.post("/orders/123/ship")
        assert shipment.status_code == 200
        assert shipment.json() == {"status": "shipped"}
```

Run `python -m pytest -q test_order_api.py`. Expect one pass. Each snapshot
opens a separate connection so the reader sees committed state.

| Step | status | paid | shipped |
| --- | --- | --- | --- |
| 1. Init | new | False | False |
| 2. Pay | paid | True | False |
| 3. Ship | shipped | True | True |

Try removing `self.record_payment(db)` from `Order.pay` in the copied
`order.py`. Both status assertions still pass because this implementation
checks the status when shipping. TLC rejects **observation 2**, before
shipping, because `Pay` already requires `paid=True`. Restore the line and
rerun the test.

## Adapt the test to your application

- **Choose checkpoints that match model steps.** The first snapshot must
  satisfy `Init`. Each later snapshot must follow by exactly one `Next`
  step. Model a retry explicitly if it can leave state unchanged.
- **Read the effect you care about.** For an async database reader, use
  `tla.observe(**await read_order_state())` before the first request and
  after each step. Watched snapshot functions are synchronous.
- **Wait for asynchronous work.** A `202 Accepted` response can precede a
  commit. See [cancellation, rollback and callback retries](regression.md#observe-transaction-boundaries)
  for a test that waits for the worker and checks duplicate delivery.

## What does a pass establish?

| Check | Question it answers |
| --- | --- |
| `python -m pytest --tla-model-check` in a [configured project](existing-project.md) | Do the configured properties hold within the standalone model's bounds? |
| A pytest test marked with `@pytest.mark.tla(...)` | Does one legal model path explain this execution's observations? |

A passing trace leaves untested inputs, other schedules and unobserved effects
open. A mismatch can come from the implementation, the snapshot or the model.
A `ToolError` means TLC couldn't give a reliable verdict.
See [runtime and limitations](runtime.md) for details and
[scenario and fault obligations](obligations.md) to keep the missing-write
exercise as an automated regression check.
