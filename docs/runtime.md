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

Each check runs a fresh JVM in a temporary directory. A generated module extends
the supplied model and `Integers`. Its state includes a sample index. It
constrains `Init` and `Next` with the observations, advances the index by one
and searches for a state at the last index. Dead ends are allowed.

The generated invariant `PTincomplete` says the last sample has yet to be
reached. TLC falsifying this specific invariant witnesses a complete match.
Exhausting the search with the invariant intact means no path matched.
The plugin requires the expected invariant failure and final sample index
for a match. For a completed search with no witness it uses the breadth-first
search depth to identify the first unmatched sample, starting at 1. An empty
initial state set rejects the first sample. A missing depth or unfamiliar
verdict raises `ToolError`.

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

A mismatch alone cannot identify a specific violated invariant. Required
predicates filter possible histories, including hidden choices. Use `pytest --tla-model-check` for configured standalone profiles. To check an
invariant on **every reachable state** run TLC separately over the unrestricted
model. For the included example, from the repository root, run

```sh
(cd examples && java -cp "$TLA2TOOLS_JAR" tlc2.TLC -config Approval.cfg Approval)
```

## Limitations

A passing trace establishes that one model path
explains the observations. It cannot prove correctness for untested inputs,
other schedules, hidden side effects or eventual progress. An incomplete
model or an observer that misses a write can hide a defect.

Each trace starts a JVM. Large searches and generated cases can slow a suite.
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
  TLC can raise `ToolError` when a sample and a model field have incompatible
  types. Prefer stable aliases over database IDs.
  Keep sensitive values out of traces and TLC diagnostics.
- Use one marker per test and one ordered stream per execution. Each
  [Hypothesis example](regression.md#check-generated-examples) has its own
  stream. No implicit stuttering,
  hidden intermediate steps, arbitrary starting states or automatic reordering.
  The process timeout is 30 seconds. The adapter recognizes TLC 1.7.4 output.
  Trace matching, mutation checks and coverage require a complete run with a
  consistent search summary. A trace witness must show each observation
  index in order. A missing completion line, conflicting verdict or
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
