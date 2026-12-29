# Running regression checks on a change

Start with the [quickstart](quickstart.md). Install the `examples` and
`generation` dependency groups for the full suite. Keep application data out of
snapshots. Reports contain the actual projected values and may become CI artifacts.

## Regression workflow

1. **Check the model.** Choose finite bounds and run standalone TLC.
2. **Choose cases.** Turn model actions into test inputs. Keep distinct event
   orders even when they reach the same final state.
3. **Exercise the implementation.** Start each case with fresh state and
   observe actual effects at the boundaries defined by the contract.
4. **Check the trace.** Confirm the entire history is legal and the intended
   scenario occurred.
5. **Challenge the test.** Inject one applicable fault at a time. Keep each
   revealing input and event order as a deterministic regression case.

## Verify a regression test

Run `python -m pytest -q examples/test_decision_audit.py` to exercise one
[approval test](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/examples/test_decision_audit.py) three ways. The healthy
control must reach approval. Two separate runs suppress the decision write
and hide the decision from the observer. The original status assertion still
passes in all three runs.

```text
PASS     Approval / approve / control        test_approve[control]
PASS     Approval / approve / drop_write     test_approve[drop_write]
PASS     Approval / approve / hide_decision  test_approve[hide_decision]
```

A control passes when TLC accepts the history, the scenario activates and
every fault predicate is false.
A fault earns a pass only when its evidence predicate matches and TLC rejects
the trace at the declared observation. A missed, skipped or surviving obligation
fails the session. See [scenario and fault obligations](obligations.md)
for the interface, selection rules and expected failures.

## Reports and parallel runs

```sh
python -m pytest -n 2 --tla-explain --tla-report=run.json
```

Install pytest-xdist for `-n`. Workers check their observations locally.
One controller combines the lifecycle results, compares generated inputs
and writes the final report. Use a scheduler that runs each node once.
A lost worker, conflicting model revision or duplicate execution such as
`--dist=each` leaves affected verification unresolved. Evidence uses the
original node IDs, including when xdist adds group suffixes.

- `diagnostics` and `failures` contain ordered lists by node ID. Look for
  the first rejection, changed fields and all distinct legal alternatives.
  A failed application assertion includes its prefix check under `trace`.
  `path_count` is an integer unless it exceeds Python’s decimal conversion
  limit. In that case it is an exact hexadecimal string starting with `0x`.
- `--tla-explain` shows possible and required actions, hidden values and
  an example witness. For a rejected trace it shows the
  [hidden values around the rejected step](runtime.md#reading-a-rejection). In the report they are
  in `hidden_values`, for the observations before it, and in `hidden` of each alternative.
  A hidden choice is a model inference. Reports can
  contain application data even on failures. Restrict access to artifacts.
- `action_coverage` groups profiles by revision, fields, rules and action map.
  Only passing controls give credit. An observed action occurs on every
  matching history, possibly at different steps. A possible action occurs
  on some histories. Missing actions were never seen. An unavailable graph
  leaves coverage unresolved. An incomplete run has partial coverage.
- `model_violations` lists the shortest path for each model that breaks an
  [invariant of its own `.cfg`](existing-project.md#when-the-model-breaks-its-own-rule).
  The field is absent if there is none.
- `obligations`, `verified`, `required` and `complete` show the
  [session result](obligations.md#selection-and-reporting). Only trusted,
  passing controls and challenges enter `evidence`. Keep the exit status
  alongside the counts.

## Observe transaction boundaries

Compare [Django](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/examples/test_django_recovery.py) and
[FastAPI](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/examples/test_fastapi_recovery.py) against [Recovery](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/examples/Recovery.tla).
Place `with tla.transaction(snapshot)` **outside** the transaction so its exit
runs after commit or rollback, including an exception or cancellation. Inside,
explicitly sample remote acceptance while another connection still sees no
write. Join the callback before returning. A duplicate callback must leave a
single durable decision. Both adapters use a fresh file per case. The remote
service is controlled in process.

## Competing withdrawals

Two clients each request 7 from a shared balance of 10. The
[SQLite driver](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/examples/withdrawals.py) uses one connection per client
and a third for observing committed state. The test controls the order of
reads and settlements without relying on thread timing. The
[model](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/examples/Withdrawals.tla) tracks both request IDs, the latest
event and the balance.

| Order | Healthy final balance | Using the earlier quote |
| --- | --- | --- |
| One request settles before the other reads, two schedules | 3 | 3 |
| Both requests read 10 before either settles, four schedules | 3 | −4 |

The healthy debit checks funds at update time. The fault predicate requires
two paid requests and the overdrawn balance at observation 5.

```sh
python -m pytest -q examples/test_withdrawals.py --tla-report=withdrawals.json
```

```python
import json
from pathlib import Path
from examples.test_withdrawals import MODEL
from pytest_tlaplus.coverage import explore

run = json.loads(Path("withdrawals.json").read_text())
inventory = explore(MODEL, steps=4)
report = inventory.report_evidence(run)
assert len(report["schedules"]["observed"]) == 6
assert len(report["excluded"]) == 4

for node, history in run["evidence"].items():
    if history["fault"]:
        continue
    checkpoints = [r for r in history["rows"] if not r["event"].startswith("Read")]
    matches = inventory.checkpoints(
        checkpoints, internal_actions=("ReadA", "ReadB"), max_internal_steps=2
    )
    assert any("-".join(path.actions) in node for path in matches)
```

Use `Inventory.checkpoints` for offline matching on a complete finite
inventory. Each gap consumes up to the declared number of internal actions
and exactly one visible action. The inventory's total step bound also
applies. The result contains all compatible path prefixes. For example,
the first settlement can show that both clients read the balance while
leaving their read order unknown. Keep the alternatives when interpreting
coverage. The ordinary pytest contract continues to require every step.

Use `stutter_at=(3,)` to declare that the third sample repeats the second
without advancing the model. A change there fails. A stutter cannot replace
a required settlement or supply the only step. Check the expected final
event in the application test because a matching prefix alone can stop
early. See the [negative controls](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/tests/test_checkpoints.py).

## Check the test itself

[The audit](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/tests/test_mutations.py) calls
`audit_mutations(contract, scenario, invariant, mutant, run)` once per input.
Use a single invariant, a mutated copy with the same module name, and a
driver that creates fresh state for `run(None)` and each `run(fault_name)`.
Keep the invariant definition fixed when mutating behavior. Ordinary TLC
checks the healthy model and the mutant. Use transition mutants with a
normal TLC 1.7.4 counterexample starting from a valid initial state. The Python and observer layers use
the original contract and declared predicates. Inspect every returned record
for `survived`. Raise on survivors in a mandatory audit. Tool failures, invalid
evidence and wrong observation numbers interrupt the audit.

## Count schedules and save a replay

Run from the checkout with the plugin installed.

```python
from examples.delivery import DELIVERY, Driver
from pytest_tlaplus.coverage import explore
from pytest_tlaplus.replay import Case, replay, schedules

inventory = explore(DELIVERY, steps=2)
traces = {
    " ".join(order): replay(DELIVERY, Driver, Case(order, 7))
    for order in schedules(inventory)
}
report = inventory.report(traces)
assert len(report["schedules"]["observed"]) == 2
```

## Count verified histories from pytest

Run this example from the checkout root. It exercises one healthy control,
one implementation fault and one observer fault.

```sh
.venv/bin/pytest -q examples/test_decision_audit.py --tla-report=run.json
```

```python
import json
from pathlib import Path

from examples.test_decision_audit import approval
from pytest_tlaplus.coverage import explore

run = json.loads(Path("run.json").read_text())
coverage = explore(approval, steps=1).report_evidence(run)
assert coverage["schedules"]["observed"] == {
    "Approve": ["examples/test_decision_audit.py::test_approve[control]"]
}
assert len(coverage["excluded"]) == 2
```

Pass the complete decoded report to `report_evidence`. The importer raises
`ValueError` for a failed run, an explicitly incomplete run or a missing report envelope. Each eligible control must
match the inventory's relative model path, SHA-256 of the model bytes,
local imports, ordered fields, invariants and action declarations. The inventory
reapplies incoming labels to matching paths. Only matching healthy rows
go through the usual bounded path checks. A stale model can have identical
observations and still leave a missing schedule. Inspect `excluded` for the
reason each node was skipped, including fault runs and older records that
lack provenance. Regenerate those records using the current plugin.

The model path is relative to the directory where you invoked pytest.
When reading a report from another working directory, use
`explore(approval, steps=1, root=checkout)` with the corresponding checkout
root. The import hashes cover sibling `.tla` files TLC reports loading.
Keep the checker version fixed. The hashes do not identify the JVM, bundled
standard modules, application code or the implementation of a Python observer.
Treat reports as trusted test artifacts. A digest detects model drift but
cannot authenticate an edited report.

For fresh traces from your own driver use `report(traces)` with node IDs as
keys. This path checks the rows directly and has no recorded provenance.

The
[report tests](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/tests/test_coverage.py) show guard and activation predicates,
required targets and mutation records. Name each guard outcome you want to
count. Use predicates on the full model state for guards and full paths for
activations. A target earns credit only if it occurs in every matching path.
A missing target has a known path but no witness. An unreachable target is
absent under the specified bound. A capped path search leaves unresolved targets.

The inventory enumerates maximal paths up to `steps`, including earlier dead
ends. Short histories are checked against every compatible prefix. Only a
complete path can earn a schedule or whole-path activation. Missing guard
or activation predicates are unresolved. It requires a **finite** complete TLC graph first. Steps limit Python
path expansion, independent of the TLC timeout. Use simple models with
scalar fields, unparameterized named actions, distinct labelled edges and
no symmetry reductions. Before exploring paths, the TLC adapter checks
the graph against the search counts and verifies that every edge connects
two declared states. Incomplete graphs, unsupported DOT syntax and checker
failures raise `ToolError`. Treat that run as unresolved. The graph format
is specific to TLC 1.7.4.

Use `Case.load(Path("examples/replay.json"))` for the saved input. A driver
factory must reset state. Each `execute(action, payload)` returns exactly
`True` after its synchronization point. Returning false raises `SchedulingError`.
TLC checks the observed result even if the driver raced and produced another
legal order. Attribute coverage to the observed history. See the
[shrinking example](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/tests/test_replay.py) for a fixed causal order and a
scalar payload shared by the commands.

## Check generated examples

Install the generation extra and run the [Delivery example](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/examples/test_generated_delivery.py).

```sh
python -m pytest -q examples/test_generated_delivery.py --tla-report=generated.json
```

Combine `@pytest.mark.tla(contract)` with Hypothesis `@given` on a
synchronous test. Create fresh application state and attach watches inside
the body for **every** example. The plugin gives each invocation its own
rows, writers and patches, including during shrinking. It checks the trace
before returning to Hypothesis. A mismatch can therefore shrink to a concrete
input. Keep the minimized case for deterministic [replay](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/examples/replay.json).

Set `deadline=None`. The first example may have to wait for TLC, which takes longer than
the 200 ms that Hypothesis allows by default. Later examples
[reuse the result](runtime.md#when-a-graph-is-reused). The example suppresses
`HealthCheck.function_scoped_fixture` specifically for `tla`. Pytest still
creates other function-scoped fixtures only once per test. Use factories
or context managers inside the body to reset storage and other resources.
When an assumption discards an input, the recorder restores its watches
and drops its observations and writer paths before the next example.

For fault challenges, use the same examples for the control and every
fault. Explicit `@example` cases with `phases=[Phase.explicit]` give
reproducible pairings. The plugin compares the generated arguments and
their multiplicities using typed digests with a fresh session key. The
pairing payload omits the raw arguments. The key and digests stay out of
reports. Use scalar values, lists, tuples or
dictionaries for paired inputs. Different draws or filters can fail this
gate even when both pytest calls pass individually.

In the JSON report, `evidence[node]["examples"]` contains each verified
history in execution order. A failing call exports none. Coverage labels
each witness with a one-based `::example[n]` suffix. These indices are local
to one run. Keep the pytest node ID in the PR inventory. The PR gate checks
every example under that node. Ordinary tests retain their single record.

## Require evidence on a pull request

The [sample inventory](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/pytest-tlaplus.toml) protects the approval example's
`decision` attribute. Replace its paths, scenario and exact parametrized node IDs
with your own. `steps` is the minimum number of transitions. List known writer
files and call `tla.writer("relative/path.py")` at writes. A required writer
must appear in a healthy binding. This is explicit instrumentation.

```sh
.venv/bin/pytest -q -W error --tla-base origin/main --tla-report impact.json
```

The PR check compares each required record against model bytes from the Git head.
A mismatched control cannot satisfy a required writer. The versioned inventory
still determines which tests must run, even when a binding was deleted.

Run from the root of a clean Git checkout. Use `--tla-report=/absolute/path`
for reports elsewhere to avoid influencing pytest's configuration discovery. The [workflow](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/.github/workflows/regression.yml)
uses the PR base SHA and the checked-out merge commit. Inspect `exitstatus` as
well as `decision`. The gate compares committed trees and checks the current
test results. Every non-documentation change widens the required set to all
registered bindings. Unrelated Markdown and reStructuredText changes have no
required selection. CI still runs the tests. A missing inventory, lost test,
changed existing profile or model, or unknown writer requires review and exits
unsuccessfully. For an intentional change review the new profile independently
and establish a new approved baseline before relying on it.

The AST scan looks for attribute and subscript assignments and common ORM writes
in unregistered Python files. The unit of registration is a file. New branches
within one file, aliases, dynamic keyword arguments, raw SQL, database triggers
and external writers can evade it. Use independent review for those paths and
protect the workflow and inventory in repository settings. A PR can change
its own tests. This check alone cannot establish that every writer was exercised.

## Use the regression library

| Goal | Start here |
| --- | --- |
| Check durable recovery after rollback or cancellation | [Django](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/examples/test_django_recovery.py) and [FastAPI](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/examples/test_fastapi_recovery.py) share [one model](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/examples/Recovery.tla) |
| Race two withdrawals against one balance | [Replay the six SQLite schedules](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/examples/test_withdrawals.py) and [check sparse observations](regression.md#competing-withdrawals) |
| Check whether a test catches a defect | [Pair model, implementation and observer mutations](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/tests/test_mutations.py) |
| Check a saved pytest report against a model revision | [Match model hashes and projections before counting coverage](regression.md#count-verified-histories-from-pytest) |
| Find a missing schedule | [Count bounded TLC paths and ambiguous projections](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/tests/test_coverage.py) |
| Reproduce an order-sensitive failure | [Replay saved commands and shrink payloads with Hypothesis](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/tests/test_replay.py) |
| Check every Hypothesis example separately | [Generate callback and retry orders](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/examples/test_generated_delivery.py) and [read the report](regression.md#check-generated-examples) |
| Measure the cost of trace verification | [Compare JVM startup, search and recorder costs](bounded-search.md#timing-isolated-and-batched-checks) |
| Require selected tests and flag new writers on PRs | [Inventory](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/pytest-tlaplus.toml) and [GitHub Actions example](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/.github/workflows/regression.yml) |

The sample inventory protects the approval example. Map your own project's
writers and bindings before adopting the workflow.

TLC checks every replay. [The solver comparison](bounded-search.md#reproducing-the-comparison)
uses optional Apalache and Z3 to generate candidate orders. Both found the
same two orders as direct enumeration. You can replay the
[saved failure](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/examples/replay.json) without installing either solver.


For labeled evidence, mirror the trace action map under
`[contracts.<name>.actions]` in the committed inventory. Git assessment checks
the profile, labels and case classification. It trusts the recorded verdict
and does not replay the graph. Legacy unlabeled reports remain usable for
matching profiles without actions.
