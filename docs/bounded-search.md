# Bounded search for pytest regressions

**Recommendation**  Use TLC as the initial reference for model safety and trace
matching. Start with a finite inventory of required schedules. Generate inputs
offline, replay them through the application and retain a small deterministic
suite. Add symbolic search where it finds useful cases the simpler generator
misses or reduces the cost of finding them. This is a design experiment.
The package has no Z3 or Apalache dependency.

## Three different searches

| Question | Search | Meaning of success |
| --- | --- | --- |
| Can the design break a rule? | Look for a reachable state violating the invariant | A counterexample identifies a possible design defect or incorrect assumption |
| Can this implementation history occur? | Constrain the model with every observation | One path explains the entire execution under the projection |
| Which cases should pytest execute? | Look for paths reaching a named scenario, then vary controllable inputs | Each replayable witness supplies a candidate test |

The [current checker](runtime.md) does the second search. Enumerating ten
different hidden explanations of **one** observed history still tests one
Python execution. To increase regression coverage, change what drives Python.

## Where each tool fits

- **TLC.** Explore reachable states of a finite model. A graph can contain
  distinct paths into the same state. A state count or a single predecessor
  trace does not count all schedules. For small models, enumerate action-labelled
  walks in a bounded graph, or give each target its own reachability query with
  a small history variable. Preserve parameters and parallel edges. A graph
  rendering alone can lose action identities. See the [TLC options](https://docs.tlapl.us/using%3Atlc%3Astart).
- **Apalache.** For a supported typed TLA+ model, run bounded symbolic search
  over `Init` and `Next`. To request witnesses for `Goal`, check the auxiliary
  invariant `~Goal` in a separate generation run. A violation of this auxiliary
  property is a candidate. Real safety checks run independently. Use a finite
  step limit, a result cap and a view of relevant event identities. The view
  can suppress extensions of previously seen prefixes, so a capped run does
  not certify enumeration of every schedule. See the [bounded checker](https://apalache-mc.org/docs/apalache/running.html),
  [counterexample enumeration](https://apalache-mc.org/docs/apalache/principles/enumeration.html)
  and [solver configuration](https://apalache-mc.org/docs/apalache/config.html).
- **Direct Z3.** Solve narrowly scoped constraints over schedule positions,
  actor identities, values or fault locations. Z3 needs an encoding. In the
  example below it knows only the event order. TLC retains the state semantics.
  Avoid duplicating the full TLA+ transition relation in Python. See
  [Programming Z3, blocking evaluations](https://theory.stanford.edu/~nikolaj/programmingz3.html).

## How to find many useful cases

For a target at exactly `k` transitions, a symbolic encoding can ask for

```text
Init(s0)
AND Next(s0, s1) AND ... AND Next(s[k-1], sk)
AND environment_constraints
AND Goal(s0, ..., sk)
```

For a target within the bound, consider lengths 0 through `k` or use equivalent
prefix semantics. A reachable terminal state may have no legal continuation.
Bound data domains, retries, identities and fault positions as well as steps.
A finite state graph with cycles can have infinitely many walks.

1. Choose a key for a concrete test, such as the sequence of commands,
   normalized actor roles, retry keys and failure points. Include length for
   variable-length traces. Exclude irrelevant solver choices.
2. Ask for a satisfying assignment. Translate it into commands. Check that
   every action is controllable, or arrange a barrier and record its outcome.
3. Exclude the chosen key by requiring **at least one** key term to change.
   For `(callback, retry)` this means `first != callback OR second != retry`.
   Repeat until the projected search is exhausted or the budget is reached.
4. Treat `unsat` after blocking as exhaustion only for that encoding, projection
   and bounds. A timeout, `unknown`, unsupported input or result cap is incomplete.
   An unsatisfiable goal does not prove a required scenario was tested.
5. Execute each case on fresh state, record actual observations and use the
   full model for validation. Accept any legal nondeterministic outcome.
   Confirm separately that the intended scenario was reached. Persist the
   command sequence, actual trace, model profile and tool versions for replay.

## Reproduced example

One callback and one retry each process the same decision once. Either event
can arrive first. Both legal orders end with a single write.

![Two schedules for one decision. Either event can go first. Both healthy paths merge after one write. A faulty retry after a callback writes twice.](images/event-order.png)

On 2026-12-13, TLC generated five states counting the repeated destination
and found four distinct states. A separate Z3 check enumerated four full
assignments with a spare binary choice. Projecting onto the two event positions
gave exactly two orders. The code below checks that projected set against
plain Python permutations.

| Order | Healthy write counts | Faulty write counts | Faulty pytest verdict |
| --- | --- | --- | --- |
| Callback then retry | 0, 1, 1 | 0, 1, 2 | Rejected at observation 3 |
| Retry then callback | 0, 1, 1 | 0, 1, 1 | Accepted |

The test's ordinary assertion passed throughout. The faulty retry always
writes, so it duplicates a decision only when the callback already ran.
Keep both healthy schedules. Attach the duplicate-write fault obligation to
the callback-first scenario only. The reverse order is a useful control.
The [current obligation gate](obligations.md) requires every declared fault
on every selected input of its scenario.

The [delivery model](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/examples/Delivery.tla) has four reachable states.
The [reference tests](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/tests/test_delivery.py) check every sequence of two
or three snapshots drawn from those states. Four of the 80 sequences are
legal. The two-write outcome comes from a separate injected
defect outside that four-state set.

### Reproduce outside the package

From the repository root with Java on `PATH` and an absolute `TLA2TOOLS_JAR`,
save the three blocks in the same temporary directory. The names matter.
The tiny Python implementation stands in for a real application. The solver
does not calculate its observed outputs.

**Delivery.tla**

```tla
------------------- MODULE Delivery -------------------
VARIABLES callbackDone, retryDone, writes
Init == /\ callbackDone = FALSE
        /\ retryDone = FALSE
        /\ writes = 0
Callback == /\ ~callbackDone
            /\ callbackDone' = TRUE
            /\ UNCHANGED retryDone
            /\ writes' = 1
Retry == /\ ~retryDone
         /\ retryDone' = TRUE
         /\ UNCHANGED callbackDone
         /\ writes' = 1
Next == Callback \/ Retry
WriteOnce == writes \in {0, 1}
========================================================
```

**Delivery.cfg**

```text
INIT Init
NEXT Next
CHECK_DEADLOCK FALSE
INVARIANT WriteOnce
```

**test_delivery.py**

```python
import os
from itertools import permutations
from pathlib import Path

import pytest
import z3

from pytest_tlaplus import Contract


def schedules():
    first, second, hidden = z3.Ints("first second hidden")
    solver = z3.Solver()
    for term in (first, second, hidden):
        solver.add(term >= 0, term <= 1)
    solver.add(first != second)
    orders = set()
    while True:
        result = solver.check()
        if result == z3.unsat:
            break
        if result != z3.sat:
            raise RuntimeError(solver.reason_unknown())
        model = solver.model()
        a, b = model[first].as_long(), model[second].as_long()
        orders.add((a, b))
        solver.add(z3.Or(first != a, second != b))
    assert orders == set(permutations([0, 1]))
    return sorted(orders)


delivery = Contract(
    Path(__file__).with_name("Delivery.tla"),
    fields=("callbackDone", "retryDone", "writes"),
    invariants=("WriteOnce",),
)


@pytest.mark.tla(delivery)
@pytest.mark.parametrize("order", schedules(), ids=["callback-first", "retry-first"])
def test_delivery(tla, order):
    done = set()
    writes = 0
    tla.observe(callbackDone=False, retryDone=False, writes=0)
    for event in order:
        if not done or (os.getenv("DOUBLE_WRITE") == "1" and event == 1):
            writes += 1
        done.add(event)
        tla.observe(callbackDone=0 in done, retryDone=1 in done, writes=writes)
    assert done == {0, 1}
```

**Commands** (set `demo` to the directory containing the files)

```sh
repo="$PWD"
cd "$demo"
java -cp "$TLA2TOOLS_JAR" tlc2.TLC -dump dot,actionlabels graph.dot Delivery
DOUBLE_WRITE=0 uv run --no-project --with z3-solver --with pytest --with "$repo" pytest -q test_delivery.py
DOUBLE_WRITE=1 uv run --no-project --with z3-solver --with pytest --with "$repo" pytest -q test_delivery.py
```

Expect two passing tests followed by one intentional failure and one pass.
This example uses solver calls at collection for clarity. For larger suites,
generate a reviewed corpus ahead of collection. Two permutations alone do
not justify an SMT dependency.

## Decision gate for phase 5

Compare plain enumeration, TLC-directed witnesses and optional symbolic search
on the same finite corpus and then a realistic retry model. Record unique
replayable schedules, activated obligations, detected mutants, time to first
new witness, total runtime, peak memory and incomplete searches. Require
agreement on the tiny exhaustive reference and replay every candidate through
the trusted checker. Adopt an optional backend only if it improves coverage
or cost under the same limits. Apalache was researched, not run in this experiment.

## Reproducing the comparison

Use the repository root, `TLA2TOOLS_JAR` and Java from the quickstart. Put
Apalache 0.63.0's `apalache-mc` on `PATH`. The comparison uses the typed
[Delivery model](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/examples/Delivery.tla), two actions and two steps.

```sh
uv pip install -e . --group generation --group comparison
.venv/bin/python -m examples.compare
.venv/bin/pytest -q tests/test_replay.py
```

On 2026-12-15 the [comparison](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/examples/compare.py) measured the following
local generation wall times, in seconds. The timer excludes imports and replay.
It includes the subprocess startup for TLC and Apalache. These are single
runs on a tiny example. They give no scaling or memory-cost estimate.

| Method | First order | Both orders | Detected fault |
| --- | ---: | ---: | --- |
| Permutations | 0.000001 | 0.000002 | Callback first, observation 3 |
| TLC 1.7.4 | 0.527415 | 0.527417 | Callback first, observation 3 |
| Apalache 0.63.0 | 1.468285 | 1.469605 | Callback first, observation 3 |
| Z3 5.5.0 | 0.007089 | 0.009382 | Callback first, observation 3 |

TLC supplies a graph. Apalache searches for counterexamples to `NotDone`,
using a state view and an error cap of three. The two counterexamples are
the desired schedules. Z3 solves a hand-written constraint over the two
positions and blocks each returned assignment. This encoding only generates
candidate orders. It does not translate arbitrary TLA+ specifications.

Each generator had to agree with the two permutations. Both controls passed
and only the callback-first mutant failed. Hypothesis 6.174.0 reduced its
payload to 7. [The replay corpus](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/examples/replay.json) stores that case.
Keep symbolic generation optional until it helps with a larger coverage gap.

## Timing isolated and batched checks

Run the [benchmark](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/examples/benchmark.py) from the checkout with the
same Java and TLC setup as the tests. It takes 81 JVM launches. The
[tests](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/tests/test_benchmark.py) also include a smaller timing check
and a deliberately broken retry transition.

```sh
export JAVA_TOOL_OPTIONS='-XX:TieredStopAtLevel=1 -Xmx512m'
.venv/bin/python -m examples.benchmark > benchmark.json
```

The corpus contains every pair and triple of the four projected Delivery
states. The isolated pass runs `Contract.check` separately for each input.
The batch pass uses one complete two-step inventory and matches each
history against its path prefixes with `inventory.checkpoints(rows)`.
Both compare the full projection `callbackDone, retryDone, writes` with
`WriteOnce`. The JSON contains each history's first mismatch position or
`null` for a match. Independently verify both maps from the repository root.

```python
import json
from pathlib import Path
from tests.test_delivery import HISTORIES, LEGAL_PREFIXES

report = json.loads(Path("benchmark.json").read_text())
expected = {
    name: next((i for i in range(1, len(name) + 1) if name[:i] not in LEGAL_PREFIXES), None)
    for name in HISTORIES
}
for mode, launches in [("isolated", 80), ("batch", 1)]:
    assert report[mode]["verdicts"] == expected
    assert len(report[mode]["runs"]) == launches
```

On 2026-12-15 both passes matched all 80 verdicts. Four histories matched.
The remaining 60, 10 and 6 histories first diverged at observations 1, 2
and 3 respectively. This single local run used Python 3.15.2, Temurin
25.0.5 under x86 emulation on macOS and TLC 1.7.4. Times below are sums
in milliseconds, rounded to two decimal places.

| Measure | 80 isolated processes | One graph and 80 matches |
| --- | ---: | ---: |
| JVM creation | 2,152.90 | 24.18 |
| Launch to search, including JVM creation | 39,882.53 | 421.23 |
| Search | 371.46 | 7.65 |
| Total process time, including shutdown | 65,565.90 | 748.46 |
| End to end, including Python checking | 65,886.62 | 753.97 |

The recorder experiment alternates 21 plain and watched passes over the
same 224 observations without TLC. Median times were 0.071 ms plain and
0.321 ms watched. The difference includes installing and undoing watches,
snapshot calls and recording. This synthetic player has no database or
network latency.

To measure a particular local check, use the optional timing context.

```python
from pytest_tlaplus.timing import measure_tlc
from pytest_tlaplus.coverage import explore
from examples.delivery import DELIVERY

with measure_tlc() as runs:
    inventory = explore(DELIVERY, steps=2)
print(runs[0])
```

The context reads HotSpot's `Create VM` duration from `-Xlog:startuptime`.
A monotonic clock measures from process launch to TLC announcing initial
state computation, from there to its completion or invariant violation
message, and overall process time. Output buffering and thread scheduling
affect these wall times. The measurements overlap as shown in the table.
Missing metrics raise `ToolError`. Outside the context the normal checker
uses its original subprocess path.

The batch approach pays for the entire reachable graph and bounded paths.
It can be unsuitable for a large graph or many hidden choices. A capped
inventory cannot verify checkpoints. Rebuild it after a model change.
The table records an earlier implementation. The current checker builds a
complete graph per isolated trace. The batch run shares a graph across the
corpus. Both include SANY variable discovery in end-to-end time. The TLC
process measurements exclude the separate SANY JVM.
