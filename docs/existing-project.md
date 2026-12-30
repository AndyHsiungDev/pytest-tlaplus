# Check an existing TLA+ model with pytest

Start with the existing test suite and a trusted model. Without a model, use the
[quickstart](quickstart.md). To generate a suite from the model, use the
[scaffolding skill](https://github.com/AndyHsiungDev/pytest-tlaplus/tree/main/skills/scaffold-pytest-tlaplus).
To write the tests yourself, follow this guide. Verify the model first.
Then observe a real operation through a fixture. The [order project](https://github.com/AndyHsiungDev/pytest-tlaplus/tree/main/examples/order)
provides a complete SQLite example and runnable negative controls.

## Set up the project

You need Python 3.11+, pytest 8+, Java on `PATH` and
[TLA+ tools 1.7.4](https://github.com/tlaplus/tlaplus/releases/tag/v1.7.4).
Install the plugin with `python -m pip install 'pytest-tlaplus>=0.3.0'`
or `uv add --dev 'pytest-tlaplus>=0.3.0'`. In a uv project, prefix the
following Python and plugin commands with `uv run`.

The [latest docs](https://pytest-tlaplus.readthedocs.io/en/latest/existing-project/) follow the
repository, the [stable docs](https://pytest-tlaplus.readthedocs.io/en/stable/existing-project/)
the newest version on PyPI. To use a change that the [changelog](release-notes.md) lists as
unreleased, install from the repository with
`python -m pip install git+https://github.com/AndyHsiungDev/pytest-tlaplus.git@main`.

Run the commands below from the root of your application. To follow along
with the sample, copy [the order project](https://github.com/AndyHsiungDev/pytest-tlaplus/tree/main/examples/order/project)
outside the repository and change into that copy first.

```sh
export TLA2TOOLS_JAR=/absolute/path/to/tla2tools.jar
python -m pytest -q
pytest-tlaplus init --model specs/Order.tla --dry-run
pytest-tlaplus init --model specs/Order.tla
pytest-tlaplus doctor
python -m pytest --tla-model-check
```

Run the first init from the project root. It appends a standalone entry.
Repeated runs keep comments, other models and the `[contracts.*]` inventory.

```toml
[models.order]
module = "specs/Order.tla"
config = "specs/Order.cfg"
```

Commands look for the nearest `pytest-tlaplus.toml` starting in the working
directory. Paths in that file are relative to it. An explicit configuration
takes priority. With no config entry the module must have a matching sibling
`.cfg`. To add another profile use
`pytest-tlaplus init --model specs/Order.tla --name small --config specs/Small.cfg`.

The read-only doctor checks the plugin entry point, Java, the TLC banner,
module parsing and local imports. Once a trace is configured, it checks
compatibility and parses the generated wrapper too. It also helps to
[choose the fields](#choose-the-fields) of a trace. Readiness is a setup
check. TLC must still evaluate the configuration, constants and properties.
For a syntax failure, follow the reported module, line and column, including
when an imported sibling is at fault. A generated wrapper location calls for
checking the configured operator names.

`--tla-model-check` collects only the named profiles. Each uses its original
configuration bytes, including deadlock settings, `SPECIFICATION` and temporal properties. Use `-k small` to narrow
the selection. An empty selection fails. The order model reaches three states.
A standalone violation reports a counterexample. A timeout, missing binding
or incomplete result leaves the check unresolved. Ordinary pytest collection
downloads nothing and starts no JVM.

## Check that something happens in the end

`PaymentBeforeShipping` is a safety property. It holds even if no order ever ships.
To require that every paid order ships in the end, add a fairness assumption and a
temporal property. Save them next to the model as `specs/OrderProgress.tla`.

```tla
---- MODULE OrderProgress ----
EXTENDS Order
vars == <<status, paid, shipped>>
FairSpec == Init /\ [][Next]_vars /\ WF_vars(Ship)
PaidIsShipped == paid ~> shipped
====
```

Save the configuration as `specs/OrderProgress.cfg`.

```text
SPECIFICATION FairSpec
CONSTANT InitialStatus = "new"
PROPERTY PaidIsShipped
CHECK_DEADLOCK FALSE
```

```sh
pytest-tlaplus init --model specs/OrderProgress.tla --name progress
python -m pytest --tla-model-check -k progress
```

`WF_vars(Ship)` says that shipping does not stay possible forever without happening.
Remove it to see the property fail. TLC then reports a paid order that stays as it is.

```text
progress PropertyViolation: Temporal properties were violated. (PaidIsShipped)
```

This is a result about the model. It relies on the fairness assumption, so check that
the application really retries or schedules that step. Trace checks can use the same
profile. They take the initial state and the steps from `FairSpec` and leave the
fairness assumption and the property to `--tla-model-check`.

## Observe the existing order fixture

Map `Pay` to `order.pay()` and `Ship` to `order.ship()`. Each method commits
before returning. The trace table names the fields that a test observes. Without one,
`pytest-tlaplus doctor` prints a table that you can paste.

```text
order standalone ready
order trace disabled. Add [models.order.trace] with fields that a test can observe
  [models.order.trace]
  fields = ["status", "paid", "shipped"]
```

Append it to `pytest-tlaplus.toml` with the invariant.

```toml
[models.order.trace]
fields = ["status", "paid", "shipped"]
invariants = ["PaymentBeforeShipping"]
```

[Choose the fields](#choose-the-fields) says which ones to keep for your own model.

Save this regression in `tests/test_trace.py`. The existing test and fixture
stay in place. The application stores exactly one row in this example.

```python
import sqlite3
from contextlib import closing

import pytest


@pytest.mark.tla("order")
def test_payment(tla, order):
    def snapshot():
        with closing(sqlite3.connect(order.path)) as db:
            status, paid, shipped = db.execute(
                "SELECT status, paid, shipped FROM orders"
            ).fetchone()
        return dict(status=status, paid=bool(paid), shipped=bool(shipped))

    tla.watch(order, "pay", snapshot)
    tla.watch(order, "ship", snapshot)
    order.pay()
    order.ship()
    assert order.status == "shipped"
```

```sh
pytest-tlaplus doctor
python -m pytest -m tla --tla-report=trace.json
python -m pytest -q
```

Both watches share one initial observation. The healthy rows are

| Observation | status | paid | shipped |
| --- | --- | --- | --- |
| 1 | new | false | false |
| 2 | paid | true | false |
| 3 | shipped | true | true |

A passing trace means **one path explains these observations**. Hidden
writes and other schedules remain unverified. If a method returns before
commit, use [transaction observations](regression.md#observe-transaction-boundaries)
around the actual transaction instead. Never infer payment from status.

Try the [fault and retry commands](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/examples/order/README.md).
Suppressing just the payment write leaves the status assertion green.
The first illegal observation is 2. Hiding a committed payment in the
observer yields the same mismatch. A separate read distinguishes the faults.
A tool error earns no detection credit. A separate pay-after-shipping
case exposes a gap in this example service at observation 4. The service
accepts a second payment that the model disallows.

### Choose the fields

Doctor suggests every variable that holds a single value in the first initial state that TLC
finds. Remove the ones that a test cannot read from the application, such as the state of a
remote service. A field that copies its value from the test instead of the application
proves nothing.

Each variable that you leave out makes the check weaker. If the order model had only the
fields `status` and `shipped`, the trace check would pass for an order whose payment was
never saved. So doctor names the variables that no field reads.

```text
order trace ready. No field reads paid
```

An operator counts as reading the variables in its definition. A function, a sequence, a
set or a record cannot be a field itself. Doctor lists such variables separately, and
[an operator](#observe-a-model-value) can show one value of them.

## Trace bounds and model settings

The graph checker needs a finite reachable state space. A short application
history cannot bound an unbounded model. Add guards in TLA+, a `CONSTRAINT` in the
configuration or a [bounded wrapper](runtime.md#choosing-bounds). Keep the original
standalone profile if its assumptions differ. Doctor checks syntax and cannot certify
finiteness.

To change budgets or declare action labels, edit the existing profile.
For example, this is a complete replacement for the Order tables.

```toml
[models.order]
module = "specs/Order.tla"
timeout = 120
workers = 4

[models.order.trace]
fields = ["status", "paid", "shipped"]
invariants = ["PaymentBeforeShipping"]

[models.order.trace.actions]
paid = ["Pay"]
shipped = ["Ship"]
```

Set `timeout` on the model. It accepts positive finite seconds, including
fractions, up to 2147483.647. The default is 30 seconds **per verification
process**. Discovery and exploration get separate budgets. Doctor keeps
15-second probes. `workers` is a positive integer up to 2147483647 and
defaults to one. Only standalone searches apply higher counts. Several
xdist workers running profiles can multiply CPU and memory use. A parallel
counterexample may appear in a different order. Resource settings leave
model identity unchanged.

## Configuration compatibility

A trace check uses the `.cfg` that you run in TLC, so one file can serve both checks.
A Python contract reads it with `Contract(..., config=Path("specs/Order.cfg"))`. A
contract without `config` uses the operators `Init` and `Next`.

| Section | In a trace check |
| --- | --- |
| `SPECIFICATION`, or `INIT` and `NEXT` | Defines the initial states and the steps. Fairness does not matter for a finite trace |
| `CONSTANT`, `CONSTANTS` | Works as in TLC, with numbers, strings, sets, [model values](#observe-a-model-value) and `<-` overrides |
| `CONSTRAINT`, `ACTION_CONSTRAINT` and their plurals | Bounds the model. A rejected step names them, because the model may allow it [beyond the bound](runtime.md#choosing-bounds) |
| `INVARIANT`, `INVARIANTS` | Must hold in every observed state and in [every reachable state of the model](#when-the-model-breaks-its-own-rule) |
| `PROPERTY`, `PROPERTIES`, `CHECK_DEADLOCK` | Left to `--tla-model-check`. A finite trace cannot decide them and may end at its last observation |
| `SYMMETRY`, `VIEW` | Ignored, because they merge states that an observation can tell apart. The trace check may explore more states than TLC reports |
| Anything else, such as `ALIAS` or `POSTCONDITION` | Refused, because TLC 1.7.4 does not know it |

Comments work as in TLC, `\* to the end of the line` and `(* nested *)`. TLC silently
ignores the rest of a file after a character that it does not know, such as `$` or a
no-break space. A trace check refuses such a file and names the character and its line.

Keep imported modules beside the model. That includes add-ons such as the TLA+ Community
Modules, which are not part of `tla2tools.jar`. Do not use the
[reserved names](runtime.md#supported-input). An operator that the `.cfg` names cannot be
`LOCAL`, because the generated module extends yours.

### Observe a model value

An observation holds a model value as a string of the same name. For example, save this
model as `specs/Lock.tla`.

```tla
---- MODULE Lock ----
EXTENDS Naturals
CONSTANTS Workers, Nobody
VARIABLES owner, uses
vars == <<owner, uses>>
Init == owner = Nobody /\ uses = 0
Take(w) == owner = Nobody /\ owner' = w /\ uses' = uses + 1
Give == owner # Nobody /\ owner' = Nobody /\ UNCHANGED uses
Next == (\E w \in Workers : Take(w)) \/ Give
Spec == Init /\ [][Next]_vars
KnownOwner == owner \in Workers \cup {Nobody}
FewUses == uses <= 2
====
```

Save its configuration as `specs/Lock.cfg`.

```text
SPECIFICATION Spec
CONSTANTS
  Workers = {w1, w2}
  Nobody = Nobody
CONSTRAINT FewUses
INVARIANT KnownOwner
CHECK_DEADLOCK FALSE
```

Run `pytest-tlaplus init --model specs/Lock.tla` and add the fields to
`pytest-tlaplus.toml`.

```toml
[models.lock.trace]
fields = ["owner", "uses"]
```

```python
import pytest


@pytest.mark.tla("lock")
def test_two_workers_take_turns(tla):
    tla.observe(owner="Nobody", uses=0)
    tla.observe(owner="w1", uses=1)
    tla.observe(owner="Nobody", uses=1)
    tla.observe(owner="w2", uses=2)
```

If a field holds both the model value `w1` and the string `"w1"` in the same model, the
check raises `ToolError`, because an observation cannot tell them apart. To observe a
part of a record, a set, a function or a sequence, define an operator for that part and
name the operator as a field.

### When the model breaks its own rule

If any reachable state breaks an invariant that the `.cfg` names, no trace check of that
model passes, even if the trace itself never reaches the state. As in TLC, that includes
the states just outside a `CONSTRAINT`. To see it, replace
`INVARIANT PaymentBeforeShipping` with `INVARIANT NeverShip` in `specs/Order.cfg`. A test
that only pays the order then fails.

```text
PropertyViolation: Order: the model can reach a state that breaks NeverShip, which Order.cfg requires
  See "TLA+ models" at the end of the run for the path to this state
```

The end of the run shows the shortest path once, however many tests use the model.

```text
================================= TLA+ models ==================================
Order: the model can reach a state that breaks NeverShip, which Order.cfg requires
  Initial  paid = FALSE, shipped = FALSE, status = "new"
  Pay      paid = TRUE, shipped = FALSE, status = "paid"
  Ship     paid = TRUE, shipped = TRUE, status = "shipped"
  Correct the model or the invariant. Until then no trace check of this model can pass
```

A trace mismatch or a failed assertion in the test keeps its own message, and the path
follows it. The path holds model states only, never application data.

A predicate that only the trace table or a Python contract names works differently. It must
hold in the states that a test observes, but the model may break it elsewhere. To keep a
rule that the model is known to break, move it from the `.cfg` to `invariants` in the
trace table.

### Wrap a model

A wrapper can bind constants or add bounds without a change to the model. Copy
[BoundOrder.tla](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/examples/order/integration/BoundOrder.tla)
beside `Order.tla`. It declares the same variables and uses
`O == INSTANCE Order WITH InitialStatus <- "new"`. It exposes `O!Init`,
`O!Next` and the original invariant. Save the following as `BoundOrder.cfg`.

```text
INIT Init
NEXT Next
INVARIANT PaymentBeforeShipping
CHECK_DEADLOCK FALSE
```

Initialize it with `--model specs/BoundOrder.tla --name bound`, add the
same fields under `[models.bound.trace]` and use `@pytest.mark.tla("bound")`
in a separate test. This example binds one scalar. Review the equivalence
of any more complex wrapper before using it.

## CI and evidence

Install the wheel, expose Java and set `TLA2TOOLS_JAR` to the verified JAR.
Run doctor, the standalone check and the normal suite as separate steps.
The [regression job](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/.github/workflows/regression.yml)
checks the JAR checksum and exercises the independent example.

A standalone JSON report records profile outcomes and successful state
counts. Trace reports include selected rows, model and configuration hashes,
and local import hashes. Use synthetic data and review report contents
before sharing. To bind a configured trace to an existing impact contract,
include its repository-relative `config` path and all effective invariants in
that contract. See the [regression workflow](regression.md) for controls,
coverage and Git checks.

## Claude Code and Codex

Copy the whole [shared skill directory](https://github.com/AndyHsiungDev/pytest-tlaplus/tree/main/skills/pytest-tlaplus)
into the downstream project under `.claude/skills/` for Claude Code or
`.agents/skills/` for Codex. Start a fresh session. Invoke
`/pytest-tlaplus` in Claude Code or `$pytest-tlaplus` in Codex followed by

> Verify Order.tla, reuse our order fixture, and add a regression that catches
> a missing payment write. Explain what remains unobserved.

Review the mapping, counterexample and independent read. When a retry writer
appears, ask for a new witness and replay of the previous cases. Keep the
original model, configuration and regression files for comparison.
