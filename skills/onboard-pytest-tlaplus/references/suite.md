# Build the regression suite

The example refunds an order. `process` commits `sending`, asks a payment provider to
send the money, and commits `done`. The [model](model.md) has one action for each of the
three. The code has two bugs that its own tests do not show.

```python
# refunds.py
import sqlite3
from contextlib import closing


class NotAllowed(Exception):
    pass


class Refunds:
    def __init__(self, path, provider):
        self.path, self.provider = path, provider
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE refunds (id TEXT PRIMARY KEY, status TEXT)")

    def request(self, refund_id):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO refunds VALUES (?, 'requested')", (refund_id,))

    def status(self, refund_id):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute("SELECT status FROM refunds WHERE id = ?", (refund_id,)).fetchone()[0]

    def _set(self, refund_id, status):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE refunds SET status = ? WHERE id = ?", (status, refund_id))

    def key(self, refund_id):
        return refund_id

    def process(self, refund_id):
        if self.status(refund_id) == "done":
            raise NotAllowed
        self._set(refund_id, "sending")
        self.provider.send(self.key(refund_id))
        self._set(refund_id, "done")

    def cancel(self, refund_id):
        if self.status(refund_id) != "requested":
            raise NotAllowed
        self._set(refund_id, "cancelled")
```

## 1. Drive the real code

Put the model tests in their own directory, so that one path selects them all. Reuse the
fixtures and factories of the repository. Each method of `History` is one thing that can
happen in production. The class keeps its own rows, so that every kind of test can use it.

```python
# tests/tla/refund_history.py
import sqlite3
from contextlib import closing, suppress

import pytest

from refunds import NotAllowed, Refunds


class Provider:
    """Accept each key once, as the real provider does."""

    def __init__(self, observe):
        self.accepted, self.observe, self.time_out = [], observe, False

    def send(self, key):
        self.observe()
        if key not in self.accepted:
            self.accepted.append(key)
        self.observe()
        if self.time_out:
            self.time_out = False
            raise TimeoutError


class History:
    """Run operations on one refund and keep each new state that was committed."""

    def __init__(self, path, report=lambda **row: None):
        self.rows, self.report = [], report
        self.provider = Provider(self.observe)
        self.refunds = Refunds(path, self.provider)
        self.refunds.request("r1")
        self.observe()

    def observe(self):
        with closing(sqlite3.connect(self.refunds.path)) as db:
            (status,) = db.execute("SELECT status FROM refunds WHERE id = 'r1'").fetchone()
        row = {"status": status, "sent": len(self.provider.accepted)}
        if self.rows[-1:] != [row]:
            self.rows.append(row)
            self.report(**row)

    def call(self, function):
        with suppress(NotAllowed, TimeoutError):
            function("r1")
        self.observe()

    def process(self):
        self.call(self.refunds.process)

    def process_times_out(self):
        self.provider.time_out = True
        self.process()
        self.provider.time_out = False

    def cancel(self):
        self.call(self.refunds.cancel)

    def process_during_cancel(self):
        """Run process after cancel has read the status and before it writes."""
        write = self.refunds._set

        def interrupted(*args):
            patch.undo()
            self.process()
            write(*args)

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(self.refunds, "_set", interrupted)
            self.cancel()
```

- **Observe between the commits.** The double runs in the middle of `process`, so it can
  observe there without a change to the application. If no double reaches a gap, wrap the function
  or connection that commits, and observe after it returns.
- **Read what was committed.** Use a new connection, or a fresh query after the transaction
  ends. A read inside an open transaction shows rows that may still roll back. In Django
  that means `@pytest.mark.django_db(transaction=True)`.
- **Never build a row from the expected result.** A row that says `sent=1` because
  `process` returned proves nothing. Count what the double accepted.
- **Make the double as strict as the real service.** It must refuse what the service refuses
  and remember what it accepted. A mock that accepts anything hides invalid calls.
- **Make races without threads.** Code that reads and then writes in a later transaction
  can be overtaken in between. Run the other operation at that point, as
  `process_during_cancel` does. Do this for each pair of a read and a later write.
- **Drop a repeated row.** Each new row must be one model step, and a refused call makes none.
  A write that never happened then leaves no trace, so scenarios must check the final state.

## 2. Search every order

This starts from every state that the code can reach, tries every operation there, and compares
each step with the steps that the model allows. TLC runs once, so it takes seconds. Run it
before you write scenarios, because it finds disagreements that you did not think of.

```python
# tests/tla/test_refund_orders.py
from itertools import count, pairwise
from pathlib import Path

from pytest_tlaplus import Contract
from pytest_tlaplus.coverage import explore

from refund_history import History

SPECS = Path(__file__).parents[2] / "specs"
MODEL = Contract(SPECS / "Refund.tla", ("status", "sent"), config=SPECS / "Refund.cfg")
OPERATIONS = ("process", "process_times_out", "cancel", "process_during_cancel")

# Steps that the code takes and the model forbids. Remove a line when its bug is fixed.
KNOWN_GAPS = {
    ("process", ("cancelled", 0), ("sending", 0)): "ignores a cancelled refund, <issue link>",
    ("process_times_out", ("cancelled", 0), ("sending", 0)): "the same bug",
    ("process_during_cancel", ("done", 1), ("cancelled", 1)): "cancel overwrites done, <issue link>",
}


def key(row):
    return tuple(row[field] for field in MODEL.fields)


def test_every_order_follows_the_model(tmp_path):
    model = explore(MODEL, steps=6)
    assert model.complete
    assert model.paths[0].states[0].keys() == set(MODEL.fields)
    allowed = {step for path in model.paths for step in pairwise(map(key, path.states))}
    number, seen, found = count(), set(), {}
    orders = [()]
    for order in orders:  # Grows during the loop, shortest orders first.
        for operation in OPERATIONS:
            history = History(tmp_path / f"{next(number)}.sqlite")
            for name in (*order, operation):
                getattr(history, name)()
            wrong = [step for step in pairwise(map(key, history.rows)) if step not in allowed]
            state = key(history.rows[-1])
            if wrong:
                found.setdefault((operation, *wrong[0]), (*order, operation))
            elif state not in seen:
                seen.add(state)
                orders.append((*order, operation))
    assert found.keys() == KNOWN_GAPS.keys(), found
```

`found` holds each forbidden step once for each operation, with the shortest order that leads to
it. Run with `-vv` to see it in full. Start with an empty `KNOWN_GAPS`, and decide about each entry
with the table in step 5 of the skill.

- If the driver remembers something that is not in the row, such as which workers still think that
  they own a job, add it to `state`. Otherwise the search skips orders that differ only in that.
- The comparison looks at one step at a time, which is exact only if every model variable is
  observed. The second assertion checks that. If a variable cannot be observed, use scenarios.
- `steps` must cover the longest path of the model. If `model.complete` is false, raise `limit`,
  or make the model smaller.
- The test fails when a new gap appears, and also when a listed one is gone, so the list stays true.
  A new bug that takes a listed step in the same operation goes unnoticed until the first is fixed.
- Do not use a bare `xfail` for a gap. It also accepts a missing JAR, a typing mistake and a different bug.

## 3. Pin the important stories as scenarios

The search shows that no unexpected step happened. A scenario shows that a named story ran to
its end, and that the test catches a named defect. Write one for each rule.

```python
# tests/tla/test_refund_scenarios.py
from pathlib import Path
from uuid import uuid4

import pytest
from pytest_tlaplus import Contract, Fault, Scenario

from refund_history import History

SPECS = Path(__file__).parents[2] / "specs"


def finished(rows):
    return rows[-1] == {"status": "done", "sent": 1}


CONTRACT = Contract(
    SPECS / "Refund.tla",
    fields=("status", "sent"),
    config=SPECS / "Refund.cfg",
    scenarios=(
        Scenario("normal", finished, (
            Fault("skips_provider", 2, lambda rows: rows[1] == {"status": "done", "sent": 0}),
        )),
        Scenario("retry_after_timeout", finished, (
            Fault("new_key_on_retry", 4, lambda rows: rows[-1]["sent"] == 2),
        )),
    ),
)


@pytest.fixture
def history(tla, tla_fault, tmp_path, monkeypatch):
    history = History(tmp_path / "refunds.sqlite", tla.observe)
    if tla_fault == "skips_provider":
        monkeypatch.setattr(history.refunds.provider, "send", lambda key: None)
    if tla_fault == "new_key_on_retry":
        monkeypatch.setattr(history.refunds, "key", lambda refund_id: str(uuid4()))
    return history


@pytest.mark.tla(CONTRACT, scenario="normal")
def test_refund_is_sent(history):
    history.process()


@pytest.mark.tla(CONTRACT, scenario="retry_after_timeout")
def test_retry_does_not_send_twice(history):
    history.process_times_out()
    history.process()
```

A fault run executes the same test with one defect. It passes only if the test body
succeeds, TLC rejects the trace at the declared observation, and the evidence predicate is true.

- Inject into the application or the double with `monkeypatch`. Do not edit the rows.
- The trace is checked only after the test body succeeds. An assertion that the defect
  breaks fails first and hides the trace, so put it under `if tla_fault is None:` or
  leave it to `activated`.
- Count observations from 1, and count only rows that changed. If the number is wrong,
  `tla_insight` prints the rows.
- Write the evidence about the consequence, such as `sent == 2`, and not about the injection.
  It also runs on the control, where it must be false. `rows[4]` raises an error on a shorter trace.
- Inject by changing one call or one write. A fault that copies the current code stops working when that code is fixed.
- `SurvivedFault` means that the model can explain the defect. `tla_insight` prints that
  explanation. Usually a field is not observed.
- Stopping early is legal in a trace. `activated` must catch a missing last step.
