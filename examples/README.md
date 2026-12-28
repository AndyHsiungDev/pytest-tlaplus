# Run a trace check

Run these commands from the repository root in a virtual environment with
Python 3.11+, Java on PATH and the [TLC 1.7.4 jar](https://github.com/tlaplus/tlaplus/releases/tag/v1.7.4).

```sh
export TLA2TOOLS_JAR=/absolute/path/to/tla2tools.jar
python -m pip install --upgrade pip  # --group needs pip 25.1 or later
python -m pip install -e . --group examples --group generation
python -m pytest -q examples/test_approval.py examples/test_fastapi.py examples/test_django.py
```

Expect three passes. Use `-rs` to see why a framework test skipped. Run
Django examples in a fresh process without preconfigured Django settings.
The tests create their own state and need no running server or database.

## One rule, three observation points

[Approval.tla](Approval.tla) permits the transition from pending with no
decision to approved with a decision. Every fixture projects its own state
onto the same two fields, `status` and `decided`.

| Test | What gets watched | What the snapshot reads |
| --- | --- | --- |
| [Python](test_approval.py) | A method call | The request object's attributes |
| [FastAPI](test_fastapi.py) | An awaited HTTP POST through HTTPX | The handler's in-memory state |
| [Django](test_django.py) | An atomic model method | A fresh ORM query against in-memory SQLite |

Try removing `actor=actor` from the FastAPI handler's update. The HTTP
response stays the same, but TLC rejects observation 2. Restore the write
before running the full suite.

To use another database, replace the fixture setup and snapshot query.
Keep the model independent of row IDs and backend-specific types. Read the
stored result instead of inferring it from the response. To test durability,
commit first and use an independent reader. For an async database driver,
await the query yourself and pass its projected fields to `tla.observe`
before and after the operation. Watched snapshot functions are synchronous.

## Check the model separately

```sh
(cd examples && java -cp "$TLA2TOOLS_JAR" tlc2.TLC -config Approval.cfg Approval)
```

Expect two distinct states and no errors. [Approval.cfg](Approval.cfg)
turns off deadlock checking because approval is terminal. This command
checks the invariant on reachable model states without running Python.

## Explore more cases

Run `python -m pytest -q examples` for all example tests.

- [Decision audit](test_decision_audit.py) checks a healthy control, a missing
  write and an observer that hides the decision.
- [FastAPI cancellation](test_fastapi_recovery.py) and [Django rollback](test_django_recovery.py)
  use [Recovery.tla](Recovery.tla) to check callback retries with SQLite.
- [Generated delivery](test_generated_delivery.py) uses Hypothesis to vary
  event order and payload. [Withdrawals](test_withdrawals.py) replays
  competing operations against one balance.
