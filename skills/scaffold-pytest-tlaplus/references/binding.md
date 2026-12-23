# Bind the driver to the application

The generated tests decide what to call, in which order, and what must be stored after
each call. The driver only knows how to do it. This example is complete, and the skill's
own tests run it.

## The model and the code

```tla
\* specs/Refund.tla
---- MODULE Refund ----
EXTENDS Naturals
VARIABLES status, sent

Init == status = "requested" /\ sent = 0

Start == status = "requested" /\ status' = "sending" /\ UNCHANGED sent
Send == status = "sending" /\ sent = 0 /\ sent' = 1 /\ UNCHANGED status
Finish == status = "sending" /\ sent = 1 /\ status' = "done" /\ UNCHANGED sent
Cancel == status = "requested" /\ status' = "cancelled" /\ UNCHANGED sent
Next == Start \/ Send \/ Finish \/ Cancel

SentAtMostOnce == sent <= 1
DoneMeansSent == status = "done" => sent = 1
====
```

```text
\* specs/Refund.cfg
INIT Init
NEXT Next
INVARIANT SentAtMostOnce
INVARIANT DoneMeansSent
CHECK_DEADLOCK FALSE
```

`process` commits, calls a payment provider and commits again, so one function takes
three steps of the model.

```python
# refunds.py
import sqlite3
from contextlib import closing


class NotAllowed(Exception):
    pass


class Refunds:
    def __init__(self, path, provider):
        self.path, self.provider = path, provider
        self._write("CREATE TABLE refunds (id TEXT PRIMARY KEY, status TEXT)")

    def _write(self, sql, *values):
        with closing(sqlite3.connect(self.path)) as db, db:
            return db.execute(sql, values).rowcount

    def _set(self, refund_id, status):
        self._write("UPDATE refunds SET status = ? WHERE id = ?", status, refund_id)

    def status(self, refund_id):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute("SELECT status FROM refunds WHERE id = ?", (refund_id,)).fetchone()[0]

    def key(self, refund_id):
        return refund_id

    def request(self, refund_id):
        self._write("INSERT INTO refunds VALUES (?, 'requested')", refund_id)

    def process(self, refund_id):
        if self.status(refund_id) == "done":
            raise NotAllowed
        self._set(refund_id, "sending")
        self.provider.send(self.key(refund_id))
        self._set(refund_id, "done")

    def cancel(self, refund_id):
        if not self._write("UPDATE refunds SET status = 'cancelled' WHERE id = ? AND status = 'requested'", refund_id):
            raise NotAllowed
```

## The bound driver

```python
# verification/formal/tests/tla_refund_driver.py
import sqlite3
from contextlib import closing
from threading import Semaphore, Thread, local

import pytest

from refunds import NotAllowed, Refunds

REFUSES_WITH = (NotAllowed,)
INTERNAL = ("Send", "Finish")
KNOWN_GAPS = {
    # process ignores a cancelled refund, <issue link>
    "Start when status=cancelled sent=0": {"status": "sending", "sent": 0},
}


current = local()


def pause():
    """Stop until the driver takes the next step. Outside a Paused call it does nothing."""
    call = getattr(current, "call", None)
    if call and not call.abandoned:
        call.stopped.release()
        call.turn.acquire()


class Paused:
    """A call that each resume takes to its next pause, or to its end."""

    def __init__(self, function, *args):
        self.turn, self.stopped = Semaphore(0), Semaphore(0)
        self.done, self.abandoned, self.error = False, False, None
        self.thread = Thread(target=self._run, args=(function, *args), daemon=True)
        self.thread.start()

    def _run(self, function, *args):
        current.call = self
        self.turn.acquire()
        try:
            function(*args)
        except Exception as exc:
            self.error = exc
        self.done = True
        self.stopped.release()

    def resume(self):
        if self.done:
            return
        self.turn.release()
        if not self.stopped.acquire(timeout=10):
            raise RuntimeError("no pause within 10 seconds")
        if self.error:
            raise self.error

    def finish(self):
        self.abandoned = True
        self.turn.release()
        self.thread.join(10)


class Provider:
    """Accepts each key once, as the real provider does."""

    def __init__(self):
        self.accepted, self.time_out = [], False

    def send(self, key):
        pause()
        if key not in self.accepted:
            self.accepted.append(key)
        pause()
        if self.time_out:
            self.time_out = False
            raise TimeoutError


class Driver:
    def __init__(self, path):
        self.calls = []
        self.provider = Provider()
        self.refunds = Refunds(path, self.provider)

    def Init(self, state):
        self.refunds.request("r1")

    def observe(self):
        with closing(sqlite3.connect(self.refunds.path)) as db:
            (status,) = db.execute("SELECT status FROM refunds WHERE id = 'r1'").fetchone()
        return {"status": status, "sent": len(self.provider.accepted)}

    def Start(self):
        self.calls.append(Paused(self.refunds.process, "r1"))
        self.calls[-1].resume()

    def Send(self):
        self.calls[-1].resume()

    def Finish(self):
        self.calls[-1].resume()

    def Cancel(self):
        self.refunds.cancel("r1")


@pytest.fixture
def driver(tmp_path):
    driver = Driver(tmp_path / "refunds.sqlite")
    yield driver
    for call in driver.calls:
        call.finish()
```

The suite found the bug in `KNOWN_GAPS`: nothing in `process` checks for a cancelled refund.

## Rules for a driver

- **`Init`** creates the record through the application or its factories. A model with several
  initial states passes each of them in `state`.
- **`observe`** reads what was committed, through a new connection or a fresh query after the
  transaction. In Django that needs `@pytest.mark.django_db(transaction=True)`, which a `driver`
  fixture gets by requesting `transactional_db`. Return exactly the listed fields, with their types: `True` is not `1`.
- **Never derive a stored value from what the test expects.** `sent` counts what the double
  accepted. `state` and `outcome` are inputs, and `observe` must not see them.
- **An action method** makes one real call and lets every exception out. List the exceptions
  that mean "refused" in `REFUSES_WITH`. Any other exception is a failure worth reading.
- **Arguments** are the values of the model. For `Release(c)` with the customers `ann` and `bob`, the stub is
  `Release(self, c)` and `c` is `"ann"` or `"bob"`. Map each value to one real record, and always call
  for the one that you were given, even if the call looks pointless in that state.
- **`outcome`** appears where the model allows several results of the same call, such as an accepted or a
  declined payment. Use it to tell the double how to answer. It is `None` in a forbidden case.
- **Doubles** are as strict as the real service. They refuse what it refuses and remember what
  they accepted. Replace only services outside the application.
- **A variable that records which action ran**, such as `event`, has no stored value. Let each
  method set it on the driver.
- **Async code:** call `asyncio.run` in the method, or share one `asyncio.Runner` in the driver.

## One function that takes several steps

If a function commits more than once, or commits and calls a service, do not merge its steps in the
model. The crash between them is where retry bugs live. Copy `Paused` and `pause` from above, and
call `pause()` in the double, or in a wrapper around the call that commits. Each action
method is then one `resume`. List the inner steps in `INTERNAL`, because no caller can attempt them.

The call runs in its own thread, but never at the same time as the test. A database session that is bound
to one thread needs a session of its own there.

## Beyond the generated cases

The generated suite treats each action as atomic and never crashes. Write a named test for the rest, in
a file of your own beside it. Two cases are worth it for most workflows.

- **A crash and a retry.** The example below lets the provider accept the money and then time out.
- **A race inside one action.** If a function reads and then writes in a later statement, wrap the write
  with `pause()`, run the other action there, and resume. If the two calls cannot have a connection each,
  as in a class that owns its only one, report the race and do not simulate it.

The fault proves that the test can fail: the same test runs again with a new key on each
attempt. `Fault(name, observation, evidence)` passes only if `observation` is the first one that TLC rejects,
counted from 1 over the calls of `tla.observe`, and `evidence` is true for the list of all recorded rows.

```python
# verification/formal/tests/test_tla_refund_scenarios.py
from contextlib import suppress
from dataclasses import replace
from uuid import uuid4

import pytest
from pytest_tlaplus import Fault, Scenario

from test_tla_refund import MODEL
from tla_refund_driver import driver  # noqa: F401

RETRY = replace(MODEL, scenarios=(
    Scenario(
        "retry_after_timeout",
        lambda rows: rows[-1] == {"status": "done", "sent": 1},
        (Fault("new_key", 4, lambda rows: rows[-1]["sent"] == 2),),
    ),
))


@pytest.mark.tla(RETRY, scenario="retry_after_timeout")
def test_retry_after_timeout(tla, tla_fault, driver, monkeypatch):  # noqa: F811
    if tla_fault == "new_key":
        monkeypatch.setattr(driver.refunds, "key", lambda refund_id: str(uuid4()))
    rows = []

    def observe():
        # A retry repeats steps without effect, and each new row must be one step of the model.
        row = driver.observe()
        if rows[-1:] != [row]:
            rows.append(row)
            tla.observe(**row)

    driver.Init({})
    observe()
    for action in (driver.Start, driver.Send):
        action()
        observe()
    driver.provider.time_out = True
    with suppress(TimeoutError):
        driver.Finish()
    observe()
    for action in (driver.Start, driver.Send, driver.Finish):
        action()
        observe()
```

## A model that the script refuses

| Message | What to do |
| --- | --- |
| takes a step without a name | Split `Next` into named actions, `Next == Pay \/ Ship`. A step from a set that depends on the state needs one too: `ReceiveAny == \E m \in messages : Receive(m)`. This keeps the behavior, but the model belongs to its owner, so ask first |
| arguments unknown | The script cannot tell which set an argument comes from, so the method gets `outcome` and no argument. Pick the argument that leads to `outcome`. If it is `None`, try each one and suppress `REFUSES_WITH` around each, so that one refusal does not hide the next |
| uses `CONSTRAINT`, `SYMMETRY` or `VIEW`, or overrides an operator | Write a wrapper beside the model that instantiates it with small constants, as in [BoundOrder.tla](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/examples/order/integration/BoundOrder.tla), give it a `.cfg`, and scaffold the wrapper |
| no variable holds a boolean, an integer, a string or a flat record | Define scalar variables in a wrapper, or ask which facts matter |
| a trace check needs plain values | The model compares a model value, such as `Null`, with a number. Copy the `.cfg`, give `Null` a number that nothing else uses, and pass the copy through `--config` |
| TLC stops with an invariant that is violated | The design breaks its own rule. Report it before any test of the code |
| TLC needs more than two minutes | Pass a second configuration with smaller bounds through `--config` |
