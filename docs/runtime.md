# What a passing trace means

Given samples `o[1] ... o[n]`, TLC must find states `s[1] ... s[n]` where

1. `Init(s[1])` holds.
2. Every state agrees with its sample on all declared fields and satisfies each named state predicate.
3. `Next(s[i], s[i+1])` holds for every consecutive pair.

Consider a model that chooses a bit at startup, hides it for one step, then
reveals it again. The visible sequences `0, 2, 0` and `1, 2, 1` are legal.
Both adjacent pairs of `0, 2, 1` appear somewhere, but no single choice of the
bit explains the history. The [hidden-choice test](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/tests/test_contract.py)
requires rejection at sample 3.

## How TLC is used

For each model, the plugin asks SANY for the variables, then runs TLC on
a generated module in an isolated directory. TLC evaluates a view containing
the complete state, scalar projections and required predicates. The adapter
checks the exported states, initial choices, action labels, edges and search
summary before using the graph. An empty initial set, a truncated graph
or an inconsistent summary gives a `ToolError`.

Start with the initial states. For each later sample, take one outgoing
edge from a surviving state. Filter by the observed values, any incoming
action label and then the required predicates. The first empty set identifies
the rejection. For a match, walk backward to discard prefixes that cannot
reach the last sample. This keeps earlier hidden choices consistent even
when paths later merge. A complete history includes the actions taken.
Two different actions with the same endpoints can explain the same rows.

## When a graph is reused

TLC does not run for every test. A marked test reuses the graph that TLC has
already built for the same inputs:

- the module's file name and the text of every `.tla` file in its directory
- the behavior, constants and constraints in the configuration, the fields and the required predicates
- the Java executable, `JAVA_HOME`, `JAVA_TOOL_OPTIONS`, `JDK_JAVA_OPTIONS`,
  `_JAVA_OPTIONS` and the locale

Every check reads the model files again, so an edit takes effect in the next
test. If a file or a tool changes while a check looks at them, it looks again or
runs TLC, so that it does not mix two versions.

To build such a graph, SANY and TLC read a copy of the model's `.tla` files and run
from a copy of `tla2tools.jar`, so the graph comes from exactly the inputs that
identify it. Java cannot be copied. If it or its options change during the run, TLC
runs again on the original files and the graph is not kept. The check gives a
`ToolError` instead of a verdict if a module that TLC read changed in the meantime,
or if a module or a Java override appeared that TLC would have loaded. Failed builds
are never kept, and tests cannot change a graph that they share. The
[benchmarks](benchmarks.md) show what reuse saves.

### Where graphs are kept

Graphs are files in [pytest's cache directory](https://docs.pytest.org/en/stable/how-to/cache.html),
by default `.pytest_cache/d/pytest-tlaplus`. Later sessions and other xdist
workers read them there. If several workers need the same graph, one builds it
while the others wait. On Windows, each worker builds its own. The files take
up to 256 MB, and the oldest go first. You can delete them at any time.

| Option | Effect |
| --- | --- |
| `--cache-clear` | Deletes the kept graphs before the session starts |
| `-p no:cacheprovider` | Keeps graphs in memory only, so each worker builds its own |
| `--tla-report`, `--tla-base` | Uses only graphs that this run has built, so the evidence does not depend on an earlier run |

The Java executable is recognized by file identity, size and times. A kept
graph therefore counts only on the machine that built it, and restoring the
directory on a fresh CI machine saves nothing. Protect the directory as you
protect the tests. Whoever can write to either can change a verdict.

`java` can be a launcher that selects a JVM, such as `/usr/bin/java` on macOS
or the shim of a version manager. The JVM behind it can change while the
launcher stays the same. Use `--cache-clear` after you install or switch a JVM.

### When TLC runs for every check

A call to `Contract.check` outside a marked test always runs TLC. A pytest
session that a test starts, as `pytester` does, has a cache of its own. Marked
tests also run TLC each time when:

- the model directory, the configuration, a field or a predicate uses
  `RandomElement`, `TLCGet`, `TLCSet`, `JavaTime` or a similar operator, because the
  graph can differ between runs
- the model extends `Randomization` or `Toolbox`, for the same reason
- the model directory holds a `.class` file or a `tlc2` folder, because Java code
  that replaces an operator can read anything at run time
- there is a `CommunityModules.jar` next to `tla2tools.jar`, because TLC loads such
  overrides from it. Keep `tla2tools.jar` in a directory of its own to reuse graphs
- `tla2tools.jar` is not exactly the released file of TLA+ tools 1.7.4
- the model directory holds a link or a folder that is named like a module, or a module
  with its extension in capitals
- the path of the model directory or of the temporary directory holds the path separator
  or a character outside ASCII
- `PATH` has a relative entry, or a JVM option variable holds anything but heap,
  stack, `-XX` and `-D` options that name no file, such as an `@` argument file,
  an agent or a flags file
- a `.tla` file in the model directory cannot be read

## Choosing bounds

Every reachable state must be enumerable, even for a two-row trace.
This matters for models with growing counters or queues. Bound growth in the model, in a
TLA+ wrapper or with a `CONSTRAINT` in the configuration. Keep the reset enabled at the
bound. For example, save the following as `Gate.tla`.

```tla
---- MODULE Gate ----
EXTENDS Naturals
CONSTANT MaxVisits
VARIABLES visits, banned
Init == visits = 0 /\ banned = FALSE
Enter == visits < MaxVisits /\ visits' = visits + 1 /\ banned' \in BOOLEAN
Reset == banned /\ visits' = 0 /\ UNCHANGED banned
Next == Enter \/ Reset
FewVisits == visits < 3
====
```

Use this `Gate.cfg`.

```text
INIT Init
NEXT Next
CONSTANT MaxVisits = 3
```

With a bound of two, the third entry is outside the model. A bound of
three lets you distinguish an allowed transition that breaks `FewVisits`
from an impossible step. Larger bounds can add alternatives, remove a
mismatch or make an apparent violation avoidable. Rerun at larger bounds
when the distinction matters. Cycles allow arbitrarily long finite traces.
A resource timeout leaves finiteness unknown.

TLC does not explore the states outside a `CONSTRAINT`, so a trace that enters one is
rejected too. The model may still allow the step, so the rejection names the constraint.
For the [lock model](existing-project.md#observe-a-model-value), a third use gives

```text
Lock does not allow observation 6, after Take > Give > Take > Give
  Recorded at tests/test_lock.py:15

     step      owner   uses
  1  start     Nobody  0
  2  Take      w1      1
  3  Give      Nobody  1
  4  Take      w2      2
  5  Give      Nobody  2
  6  observed  w1      3     <- not allowed

  The model has no such state within its bounds
  The model allows no step here
  Bounds: FewUses. TLC does not explore beyond them
```

Shorten the trace or raise the bound. The last line appears whenever a constrained model has no
matching step, so it does not prove that the bound is the reason.

## Labeling an action

```python
from pathlib import Path
from pytest_tlaplus import Contract, Recorder

gate = Contract(Path("Gate.tla"), ("visits",), config=Path("Gate.cfg"),
                actions={"entered": ("Enter",), "reset": ("Reset",)})
rows = [{"visits": n} for n in (0, 1, 0)]
gate.check(rows)
gate.check(rows, labels=[None, "entered", "reset"])
```

In a marked test, record the same steps with `tla.observe(visits=0)`,
`tla.observe("entered", visits=1)` and `tla.observe("reset", visits=0)`.
The optional first argument is positional only. A keyword called `label`
is still an observed field. Watches and transaction snapshots are unlabeled.
Each declared name must occur on a reachable edge. The first row has no
incoming edge. Substituting `"entered"` for `"reset"` fails at observation
3. The observed count alone allows the reset. It implies that `banned`
was true at observation 2, while the shorter trace allows either value.

For parameters or actions that share a TLC name, record the distinction
in a wrapper variable. Save this as `TaggedGate.tla` next to Gate. Here
the wrapper binds the constant, so omit `config=`.

```tla
---- MODULE TaggedGate ----
VARIABLES visits, banned, at
G == INSTANCE Gate WITH MaxVisits <- 3
Init == G!Init /\ at = "start"
Next == \/ G!Enter /\ at' = "entered"
        \/ G!Reset /\ at' = "reset"
====
```

```python
tagged = Contract(Path("TaggedGate.tla"), ("visits", "at"))
tagged.check([dict(visits=0, at="start"), dict(visits=1, at="entered"),
              dict(visits=0, at="reset")])
```

## Reading a rejection

A missing field in a supplied snapshot gives a validation error. Losing an
entire snapshot may be indistinguishable from an illegal jump. In the
[delivery corpus](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/tests/test_delivery.py), jumping from start straight
to both events handled is rejected at sample 2. No checkpoint identity or
timestamp is available to tell us why the intermediate state is missing.

| Outcome | Meaning | First thing to inspect |
| --- | --- | --- |
| Passing control | At least one matching history and any required activation | Did the test exercise the intended risk? |
| Passing fault | Expected rejection with matching fault evidence | Check the injection and [its scope](obligations.md) |
| `ObligationError` | Missed activation, survived fault or incorrect rejection | Check predicate, injection and observation number |
| `TraceMismatch` | No path fits the samples and required predicates | First unmatched sample, projection, model and code |
| `PropertyViolation` | The model breaks an invariant of its own `.cfg` | The [path](existing-project.md#when-the-model-breaks-its-own-rule) under "TLA+ models", then the model or the invariant |
| `ValueError` | Invalid or incomplete evidence or configuration | Missing fields, unsupported values, fewer than two samples, the named section of the `.cfg` |
| `ToolError` | No reliable verdict | Java, jar, model syntax, constants, time limit or TLC output. If the message starts with an observation, [its value](#observations-that-cannot-be-compared) |

A rejection starts with the step that the model does not allow and the path before it.
The next line is the place in the test that made the call or recorded the observation. If a
helper in the same file did it, you get the line of the test and then the line of the helper,
as in `tests/test_order.py:38, through line 27`.

The table shows

- the last eight observations before the rejected one. Each has the name of the model action
  that explains it, such as `Pay`. If several fit, it reads `Pay or Refund` or `Pay or 3 others`
- the rejected observation. It has the name of the watched method that returned just before
  it, such as `settle()`, or its [label](#labeling-an-action). Otherwise it reads `observed`
- up to five steps that the model allows instead. The ones that differ in the fewest fields
  come first

A table wider than 80 characters turns on its side, with a line for each field. There
`<- not allowed` marks each field whose value no allowed step gives.

```text
Checkout does not allow ship() at observation 6, after AddItem > AddItem > Reserve > Capture
  Called from tests/test_checkout.py:16

  observation      4         5         6           allowed
  step             Reserve   Capture   ship()      Ship
  cart_status      reserved  reserved  complete    complete
  items_in_cart    2         2         2           2
  stock_reserved   2         2         2           0           <- not allowed
  stock_available  3         3         3           3
  payment_status   none      captured  captured    captured
  amount_captured  0         20        20          20
  shipment_status  none      none      dispatched  dispatched

  The model never allows this state
```

The line below the table says how the model could get to the rejected state

| Line | What to look at first |
| --- | --- |
| `The model needs 2 steps to get here: Reserve > Capture` | One call did the work of several steps, or an observation between them is missing |
| `The model needs 1 step from the start to get here: Acquire` | The first observation came too late, or the fixture starts in the wrong state |
| `No observed value changed, but every step allowed here changes one` | The call had no effect, or no field shows its effect |
| `The model has this state, but cannot get to it from here` | An earlier step rules this one out |
| `The model never allows this state` | The values themselves. Compare them with the allowed steps |
| `The model has no such state within its bounds` | The same, or the [bounds](#choosing-bounds) are too small |

The steps are the shortest way. They keep every required invariant.

If an action leads to the rejected state but breaks a required invariant, or is not one that
the label stands for, a line below the table says so.

The table holds only what the test observes. Two steps can then look alike, or a step that
you expect can be missing, because of a variable that the test does not observe. Run pytest
with `--tla-explain` to see what the model infers for those variables. Here the test observes
only `status`

```text
Payment does not allow observation 2, after the initial state
  Recorded at tests/test_payment.py:13

     step      status
  1  start     pending
  2  observed  refunded  <- not allowed
     Fail      pending   <- allowed
     Pay       paid      <- allowed

  The model needs 2 steps to get here: Pay > Refund

  Not observed by the test, inferred from the model:

     step   attempts  gateway
  1  start  0         down or up
     Fail   0 -> 1    down -> down or up
     Pay    0         up
```

`down or up` means that both fit the observations so far. An arrow shows the value before and
after a step that changes it, so `Fail` needs `down` and `Pay` needs `up`. Values too wide for
a table get a list for each variable. Each variable stands alone: the text does not say which
values occur together. These are values of the model, not facts about the application.

There is no line of the test for a direct `Contract.check`, or if the application makes the
call in a thread of its own. On Python 3.11, a call that runs in an `asyncio` task has no
line either, or only that of `asyncio.run`.

`TraceMismatch.observation` and `TraceMismatch.details` hold the same facts for code, with
every alternative, the changed fields, the predecessor count and all actions that may
explain each earlier step.

An assertion or exception in the test body keeps its original traceback.
The additional TLA+ section checks the recorded prefix, even on a failed
fault challenge. Fewer than two observations give an unavailable diagnosis.
No failed body earns evidence.

A trace check already requires the invariants in the `.cfg` of **every reachable state**
of the model. A direct `Contract.check` and `coverage.explore` raise `PropertyViolation`
with the complete path. To check deadlock or a temporal property, run
`pytest --tla-model-check` over the [configured profiles](existing-project.md#set-up-the-project).
For the included example, from the repository root, run

```sh
python -m pytest --tla-model-check -k approval
```

A `ToolError` message names the problem without the raw tool output, which can
contain complete model states. For a syntax or name error it gives the module,
line and column. Run pytest with `--tla-explain` to see the output, or read
`ToolError.transcript` after a direct `Contract.check`. Standalone checks
always print it.

### Observations that cannot be compared

Some observations cannot be compared with the model at all, so there is no verdict. The
error then names the observation, the field and the line of the test. SQLite, for example,
stores a boolean as `0` or `1`. Without `bool()`, the test of the
[order fixture](existing-project.md#observe-the-existing-order-fixture) fails with

```text
ToolError: Observation 1, field paid: got the integer 0, but the model has a boolean here. Convert it with bool()
  Recorded at tests/test_trace.py:16
```

| Message | What to do |
| --- | --- |
| `got the integer 0, but the model has a boolean here` | Convert the value in the snapshot. The message names `bool()` or `int()` if that is safe |
| `the model has an integer or a string here, which TLA+ cannot compare` | The observation may be right. Put a field that has different values in the two cases, such as a status, before this one in `fields` |
| `missing field paid and unknown field is_paid` | Give every observation exactly the fields of the contract |
| `unsupported character 'é' in 'José'` | Record a name in printable ASCII that the model uses, such as `customer1` |
| `unsupported type Decimal` or `unsupported value None` | Record a string, an integer or a boolean, such as `"none"` or the `.value` of an enum |

## Limitations

A passing trace establishes that one model path
explains the observations. It cannot prove correctness for untested inputs,
other schedules, hidden side effects or eventual progress. An incomplete
model or an observer that misses a write can hide a defect.

A trace that stops early is legal, so a test whose order is paid and never shipped
passes. Use a [scenario](obligations.md) to require that a test reaches a given state.
Use a [temporal property](existing-project.md#check-that-something-happens-in-the-end)
to check that the model always reaches it. Neither one shows that the application
makes progress outside the test.

A graph needs memory for all reachable states and transitions, once per xdist worker
that uses it. A timeout or unexpected TLC output raises `ToolError` and leaves
the trace unresolved.

## Supported input

- Supply a trusted `.tla` file. [Named models](existing-project.md) and contracts with
  `config=` use the
  [sections of the project's `.cfg`](existing-project.md#configuration-compatibility) that
  apply to a trace. A Python `Contract` without `config=` uses the operators `Init` and
  `Next`. Use simple identifiers for fields and predicates.
  Reserve `PytestTrace` and the wrapper's `PT` names. Use a small TLA+ wrapper to
  define an alternative initial condition or project a record onto named scalar operators.
- Each sample must supply exactly the declared fields. Use booleans, small
  integers or printable ASCII strings. Contract checks, checkpoints and
  coverage compare fields in contract order. An `IntEnum` matches its integer
  value. Booleans remain distinct from integers, even for `False` and `0`.
  A contract check stops at the first field that differs. It raises `ToolError`
  if the sample and the model have [incompatible types](#observations-that-cannot-be-compared)
  for that field. A
  [model value](existing-project.md#observe-a-model-value) matches the string of its name.
  A field that holds one in some state can have any type, so a wrong type there is a
  mismatch. Prefer stable aliases over database IDs.
  Keep sensitive values out of traces and TLC diagnostics.
- Use one marker per test and one ordered stream per execution. Each
  [Hypothesis example](regression.md#check-generated-examples) has its own
  stream. No implicit stuttering,
  hidden intermediate steps, arbitrary starting states or automatic reordering.
  The default timeout is 30 seconds per process. Set `Contract(..., timeout=120)`
  for more time, including coverage and mutation checks. The adapter recognizes TLC 1.7.4 output.
  Trace matching, mutation checks and coverage require a complete run with a
  consistent search summary. A missing completion line, conflicting verdict or
  incomplete graph raises `ToolError`. Preserve the full TLC output when
  using a custom launcher.
- A watched method must be patchable on the target. Calls through references
  captured earlier can bypass the patch. Raised exceptions produce no automatic
  post-call snapshot. Use `tla.transaction(snapshot)` outside the atomic block to observe rollback.
  Only use synchronous snapshot functions. Join background work before the test
  returns. Teardown and work in other processes are outside the observation window.

## Choosing an observation point

A method return is useful only when it corresponds to the modeled transition.
The Django example reads a fresh row after the outer atomic block exits. Inside
a test-wide transaction a fresh query on the same connection can still see
uncommitted writes. Use real commits and an independent reader when claiming
durability. The FastAPI example observes application state once the awaited
request returns. It makes no claim about separate workers.

For an external call followed by a local rollback, track external acceptance
and the database outcome separately. Replaying a callback may change neither
one. Specify when such a no-op is legal. If the model represents multiple
internal steps per checkpoint, the current strict checker needs a suitable
abstraction before it can be used. For offline histories, the
[withdrawal example](regression.md#competing-withdrawals) shows bounded
internal actions and explicitly declared stutter positions.
