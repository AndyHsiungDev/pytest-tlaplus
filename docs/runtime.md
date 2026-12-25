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

Each trace check asks SANY for the model variables, then runs TLC on
a generated module in an isolated directory. TLC evaluates a view containing
the complete state, scalar projections and required predicates. The adapter
checks the exported states, initial choices, action labels, edges and search
summary before using the graph. An empty initial set, a truncated graph
or an inconsistent summary gives a `ToolError`.

Within one pytest session, marked tests reuse a graph that TLC has already
built for the same inputs:

- the module path and the text of every `.tla` file in its directory
- the configuration, fields, required predicates and timeout
- the TLA+ tools jar and the Java executable
- `JAVA_HOME`, `JAVA_TOOL_OPTIONS`, `JDK_JAVA_OPTIONS` and `_JAVA_OPTIONS`

To build a graph that later tests can reuse, SANY and TLC read a copy of the
model's `.tla` files, so the graph comes from exactly the text in its key. Like
a build in place, the check then gives a `ToolError` instead of a verdict if a
module that TLC read changed during the run, or if a module appeared that TLC
would have read instead. Failed builds are never reused, and a shared graph is
read-only. TLC runs in place for every check when:

- the model directory, a field or a predicate uses `RandomElement`, `TLCGet`,
  `TLCSet`, `JavaTime` or a similar operator, because the graph can differ between runs
- the model directory holds a `.class` file, because a Java override of a module
  operator can read anything at run time
- a `.tla` file in the model directory is a link, or the directory's path holds the
  path separator or a character outside ASCII
- `PATH` has a relative entry, or a JVM option variable holds anything but heap,
  stack, `-XX` and `-D` options that name no file, such as an `@` argument file,
  an agent or a flags file
- a file in the model directory cannot be read

Each xdist worker keeps its own graphs. A session that a test starts, as
`pytester` does, does not see that test's graphs. Calls to `Contract.check`
outside a marked test always run TLC. The [benchmarks](benchmarks.md) show the effect.

Start with the initial states. For each later sample, take one outgoing
edge from a surviving state. Filter by the observed values, any incoming
action label and then the required predicates. The first empty set identifies
the rejection. For a match, walk backward to discard prefixes that cannot
reach the last sample. This keeps earlier hidden choices consistent even
when paths later merge. A complete history includes the actions taken.
Two different actions with the same endpoints can explain the same rows.

## Choosing bounds

Every reachable state must be enumerable, even for a two-row trace.
This is a migration requirement for models with growing counters or queues.
Bound growth in the model or a TLA+ wrapper. Keep the reset enabled at the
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
| `ValueError` | Invalid or incomplete evidence | Missing fields, unsupported values, fewer than two samples |
| `ToolError` | No reliable verdict | Java, jar, model syntax, time limit or TLC output |

Inspect `TraceMismatch.observation` and `TraceMismatch.details` for the
one-based location, changed fields, label, predecessor count and legal
alternatives. A rejection can occur at initialization, on a transition,
on an action label or on a required invariant. Different candidates may
fail different predicates. Only a rule that excludes every candidate is
reported as universally failed. The terminal shows up to five alternatives.

An assertion or exception in the test body keeps its original traceback.
The additional TLA+ section checks the recorded prefix, even on a failed
fault challenge. Fewer than two observations give an unavailable diagnosis.
No failed body earns evidence. Use `pytest --tla-model-check` for configured standalone profiles. To check an
invariant on **every reachable state** run TLC separately over the unrestricted
model. For the included example, from the repository root, run

```sh
(cd examples && java -cp "$TLA2TOOLS_JAR" tlc2.TLC -config Approval.cfg Approval)
```

A `ToolError` message names the problem without the raw tool output, which can
contain complete model states. For a syntax or name error it gives the module,
line and column. Run pytest with `--tla-explain` to see the output, or read
`ToolError.transcript` after a direct `Contract.check`. Standalone checks
always print it.

## Limitations

A passing trace establishes that one model path
explains the observations. It cannot prove correctness for untested inputs,
other schedules, hidden side effects or eventual progress. An incomplete
model or an observer that misses a write can hide a defect.

A graph that the session has not built yet launches SANY and TLC separately.
Large graphs require memory for all reachable states and transitions, once per
xdist worker. Generated cases and later tests reuse the graph.
A timeout or unexpected TLC output raises `ToolError` and leaves the trace unresolved.

## Supported input

- Supply a trusted `.tla` file with `Init` and `Next`. Use simple identifiers.
  Reserve `PytestTrace` and the wrapper's `PT` names. A Python `Contract` without
  `config=` generates its own configuration. [Named models](existing-project.md)
  and contracts with an explicit configuration carry supported bindings and
  state predicates into the generated trace check. Use a small TLA+ wrapper to
  instantiate constants, define an alternative initial condition or project
  a record onto named scalar operators.
- Each sample must supply exactly the declared fields. Use booleans, small
  integers or printable ASCII strings. Contract checks, checkpoints and
  coverage compare fields in contract order. An `IntEnum` matches its integer
  value. Booleans remain distinct from integers, even for `False` and `0`.
  A contract check stops at the first field that differs. It raises `ToolError`
  if the sample and the model have incompatible types for that field. Prefer
  stable aliases over database IDs.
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
