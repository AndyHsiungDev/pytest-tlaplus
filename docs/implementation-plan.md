# pytest-tlaplus implementation plan

**Goal**  Integrate TLA+ models into existing pytest suites so a change to a
state machine or distributed transaction has reproducible regression evidence.
Keep the seven phases in their original order. The current prototype supplies
parts of several phases. A working example counts as evidence for the cases it
exercises, never for a whole phase.

## How to use this checklist

Check a gate only when its evidence is reproducible. A checked prototype item
records a narrower result than a phase exit. Gates A through C precede edits to
the implementation. Gate D must pass before moving on.

## Verification comes first

Apply this sequence to **every phase**, including extensions to existing code.

1. **Verify the starting point.** Reproduce the previous phase's exit checks on
   the current tree. Record the revision, local changes, model, configuration,
   bounds, projection, tool versions and exact commands. Investigate unexpected
   failures first.
2. **Complete the tests before building the feature.** Write the phase's
   acceptance tests at the public interface. Fix expected observations and
   verdicts independently using a hand-worked example, direct TLC or a tiny
   exhaustive reference. Include a healthy control, a deliberate defect and
   missing or invalid evidence. Run the tests against the baseline.
3. **Decide whether to implement.** Save the failing case and confirm it fails
   for the intended reason. A setup failure, skipped example or solver timeout
   cannot establish that. Where behavior already works, demonstrate that the
   tests reject a relevant defect. Keep working behavior and implement only
   uncovered requirements.
4. **Verify the change before advancing.** Run the unchanged acceptance tests,
   prior phase checks and complete library suite. Record the expected failure
   of each negative control separately from the healthy run. Require passing
   controls, every required witness, no unexpected failures and no unresolved
   required checks. If expectations change, return to step 2.

The tests and their independent oracles must be ready before production edits.
A new implementation can only be verified after it exists. Its verified result
is the prerequisite for starting the next phase.

## Starting evidence

Rechecked on 2026-12-13 against the local, uncommitted prototype with the
framework extras installed. From the repository root, with Java on `PATH` and
`TLA2TOOLS_JAR` set to an absolute path for TLA+ tools 1.7.4, run

```sh
.venv/bin/pytest -q -W error --tb=short
(cd examples && java -cp "$TLA2TOOLS_JAR" tlc2.TLC -config Approval.cfg Approval)
```

All 42 tests passed, including Django and FastAPI. Ordinary TLC found two
distinct states and no invariant violation. The [bounded scheduling experiment](bounded-search.md)
also demonstrated an order-sensitive defect. These results establish the
baseline. The checklist below tracks subsequent verification.

## 1. Trace validation core

- [x] TLC subprocess and whole-history validation.
- [x] Partial observations and separate tool error handling.
- [x] **Gate A.** Reproduce the approval model and all 42 baseline tests at `eb4a386`.
- [x] **Gate B.** Check the four independent prefixes against all 80 pairs and triples.
  - [x] Check hidden choices, skipped samples, malformed modules, timeouts, unexpected output and unbound constants.
- [x] **Gate C.** Demonstrate that a broken transition or an incorrect tool verdict fails the reference tests.
- [x] Pin scalar projection rules and strict one-step matching.
- [x] Support explicit constant bindings through model wrappers or reject the profile.
- [x] Keep standalone safety checks independent of observed histories.
- [x] **Gate D.** Match 80/80 classifications and first divergence positions. Reject inconsistent histories and fail closed on checker errors.
- [x] Recheck prior gates and the library suite. Record revision, model, bounds, commands, results and unresolved findings before advancing.

**Evidence**  [Execution plan](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/docs/superpowers/plans/2026-12-14-trace-verification.md). Baseline on 2026-12-14 passed 42 tests. TLC checked two approval states.

The [delivery corpus](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/tests/test_delivery.py) uses `S` for start, `C` and
`R` for the first event, and `B` for both. The legal sequences are `SC`,
`SR`, `SCB` and `SRB`. Of 80 sequences, 60 fail at sample 1, 10 at sample 2
and 6 at sample 3. Deliberately disallowing retry after callback rejected
`SCB` at sample 3. Incomplete output and a spurious invariant message exposed
two classification errors before the parser fix.

On 2026-12-14, revision `ab1e798` passed all 106 focused tests, including
80/80 reference cases. Standalone TLC found four distinct states. Independent
review found that conflicting search depths could earn fault credit. Three
new tests reproduced this before the fix. Revision `334b639` passed all 134
tests with warnings treated as errors, including Django and FastAPI. The
checker requires a single plausible search depth consistent with the initial
state count for a mismatch. Unrecognized results raise `ToolError`.

Environment for this run was Python 3.15.2, pytest 9.2.0, TLA+ tools 1.7.4
and Java 25. The JVM used `-XX:TieredStopAtLevel=1 -Xmx512m`. No required
phase 1 checks remain unresolved.

```sh
.venv/bin/pytest -q -W error --tb=short tests/test_contract.py tests/test_delivery.py
(cd examples && java -cp "$TLA2TOOLS_JAR" tlc2.TLC -config Delivery.cfg Delivery)
```

**Existing evidence.** [Contract tests](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/tests/test_contract.py) cover
initial and successor mismatches, hidden choices across a history, required
predicates, incomplete samples and an unavailable checker.

**Tests first.** Build a small branching model with two paths that merge.
Enumerate legal prefixes by hand. Check every observed sequence through two
steps over the fixture's finite alphabet, including impossible prefixes.
Test an illegal start, a missing middle sample, bad module syntax, timeout and
unrecognized TLC output. Assert a distinct verdict for incomplete evidence.
Exercise a model requiring constants so an ignored profile cannot silently pass.

**Implement after verification.** Define the supported model profile and
observation mapping. Preserve the current strict one-step semantics. Bind a
supported constant profile explicitly or reject it. Keep full-model checks
separate from constrained trace matching.

**Exit.** Match all independent verdicts and first divergence indices. Tool
failures cannot pass. A collection of individually possible transitions with
no consistent full history must fail.

## Reproducing phases 2 through 7

Local runs on 2026-12-15 used Python 3.15.2, pytest 9.2.0, Java 25,
TLC 1.7.4 and the phase 1 JVM settings. Each phase started with the previous
green suite. See [the task plan](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/docs/superpowers/plans/2026-12-15-regression-workflow.md)
for targeted commands. Use `uv pip install -e '.[examples,generation]'` with
the dependencies at the revision you are checking. The suite at each
revision used the following commands, with the second command replacing the
first from phase 6 onward.

```sh
.venv/bin/pytest -q -W error --tb=short
.venv/bin/pytest -q -W error --tb=short --tla-base d1af608 --tla-report impact.json
```

These results apply to the finite profiles and fixtures in this repository.
Read the [scope and blind spots](regression.md) before enabling enforcement.

## 2. Django and pytest adapters

- [x] Pytest marker, fixture and sync/async observation.
- [x] Django ORM example.
- [x] **Gate A.** Reproduce the phase 1 corpus and checker failure cases.
- [x] **Gate B.** Test separate database connections and visibility before commit.
  - [x] Test remote acceptance, local rollback, callback recovery and duplicate delivery.
  - [x] Run marked and unmarked tests together to check isolation.
- [x] **Gate C.** Show the database check detects a missing decision despite a successful business assertion.
- [x] Observe acceptance, commit, rollback and callback application at the modeled boundaries.
- [x] Keep application assertions and confirm test patches are restored.
- [x] **Gate D.** Independent reads show durable state and exactly one repair. No test leaks observation state.
- [x] Recheck prior gates and the library suite. Record revision, model, bounds, commands, results and unresolved findings before advancing.

**Evidence**  At `54ec8a1` all 138 tests passed. Recovery has six reachable states. The independent reader saw 0, 0, 0, 1, 1 durable decisions and the dropped write failed at observation 4. See [Django recovery](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/examples/test_django_recovery.py).

**Existing evidence.** The [Django example](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/examples/test_django.py) reads
a fresh SQLite row following a method return. The plugin observes sync and
async calls. Durability and callback recovery need separate evidence.

**Tests first.** Use a real transaction-capable test database, a second
connection and a controllable external service. Accept an answer remotely,
roll back locally, then deliver the callback. Verify the pre-commit view,
rollback, recovery and duplicate delivery. Repeat with a missing decision.
Run an unmarked test beside the marked one to detect instrumentation leaks.

**Implement after verification.** Add only the observation points needed for
external acceptance, commit, rollback and callback application. Keep the test
body's business assertions. Choose a model with matching step boundaries.

**Exit.** Independent reads confirm committed state. The callback repairs the
missing local result once. A deliberately dropped write is detected even
when the HTTP or business assertion passes.

## 3. Mutation verification

- [x] Activation predicates, injected faults and healthy controls.
- [x] Missing-control, surviving-fault and wrong-step detection per pytest input.
- [x] **Gate A.** Rerun transaction and recovery checks and verify the healthy model with standalone TLC.
- [x] **Gate B.** Pair a model mutation, a Python mutation and a corrupted sample for the same property.
  - [x] Exercise wrong rejection points, crashes, missing evidence, surviving faults and missing controls.
- [x] **Gate C.** Demonstrate the expected divergence on each layer and reject unrelated failures.
- [x] Bind every fault to an invariant, activation, applicable inputs, rejection step and healthy control.
- [x] Run each challenge on fresh state and record results per layer, including surviving faults.
- [x] **Gate D.** TLC names the broken rule. Python rejects the intended observation. Missing fields and unrelated errors earn no credit.
- [x] Recheck prior gates and the library suite. Record revision, model, bounds, commands, results and unresolved findings before advancing.

**Evidence**  At `89eeb49` all 141 tests passed. The approval mutant violated `DecisionRecorded`. Both trace challenges failed at observation 2. The unchanged model and unmodified driver survived. See [audit controls](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/tests/test_mutations.py).

**Existing evidence.** [Scenario and fault obligations](obligations.md)
exercise a dropped write and a faulty observer with a healthy control.

**Tests first.** Pair a weakened model transition, a suppressed Python write
and a corrupted observation for the same decision rule. Test an unrelated
exception, a wrong rejection point, a missing observation, a surviving mutant
and a missing control. Require the healthy model to pass ordinary TLC before
changing the transition.

**Implement after verification.** Link each fault to its property, activation,
applicable inputs, expected rejection and control. Record model, implementation
and observer results separately. Run each challenge from fresh state.

**Exit.** Ordinary TLC identifies the named rule on the broken model. The
Python challenge fails at the intended observation. Removing an observed
field is classified as incomplete evidence. An unrelated failure earns no
credit. Preserve surviving mutants for review.

## 4. Model coverage and runtime reporting

- [x] **Gate A.** Reproduce the mutation results and retain surviving mutants.
- [x] **Gate B.** Hand-count the four delivery states and two complete schedules.
  - [x] Test one missing order, ambiguous actions and an invariant that never activates.
- [x] **Gate C.** Remove a witness and confirm exactly the expected gap appears.
- [x] Inventory bounded reachable targets per profile.
- [x] Report states, actions, transitions, guards, activations, schedules and mutations separately.
- [x] Export machine-readable results with test IDs and distinguish possible, missing, bounded-unreachable and unresolved targets.
- [x] **Gate D.** One order reports 1/2. Ambiguity earns no definite credit. Capped searches remain unresolved. Account for every required target.
- [x] Recheck prior gates and the library suite. Record revision, model, bounds, commands, results and unresolved findings before advancing.

**Evidence**  At `2cd2ac7` all 144 tests passed. Two steps reached four states, four transitions and two schedules. Hiding the event identity removed definite order credit. A cap of one path left unresolved targets. See [coverage checks](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/tests/test_coverage.py).

**Tests first.** Use the [two-order example](bounded-search.md) as a golden
case. Four reachable states and two complete schedules are distinct targets.
A run exercising only one order must show one of two schedules. Add a case
where two model actions produce identical observations and a suite in which
the property never activates.

**Implement after verification.** Derive a finite target inventory per model
profile. Report observed states, transitions, guard outcomes, activations,
schedule classes and mutation results separately. Link each witnessed target
to a test ID. Distinguish possible, missing, proven unreachable within bounds
and unresolved targets. Preserve the identity of actions when projecting traces.

**Exit.** Removing a witness opens the expected gap. Ambiguous histories
earn no definite action credit. A timeout or search cap leaves an unresolved
target. Every required target has a witness or an explicitly reviewed disposition.

## 5. Hypothesis integration, generation and replay

- [x] Experimental Z3 schedule enumeration outside the library.
- [x] **Gate A.** Verify the coverage counts and classifications from phase 4.
- [x] **Gate B.** Pin both legal orders, the defective order, an infeasible input and duplicate solver assignments.
  - [x] Test nondeterminism, an unexecutable candidate, reset between examples and replay without regeneration.
- [x] **Gate C.** Confirm that only callback-first exposes the duplicate write.
- [x] Translate deterministic TLC witnesses into public commands and synchronization points.
- [x] Vary inputs with Hypothesis, shrink without breaking causality and save independent replay cases.
- [x] Compare TLC, Apalache and Z3 on identical bounds for coverage, cost and mutant detection. Keep generation optional.
- [x] **Gate D.** Match the exhaustive schedules, pass both controls, reproduce the defect twice at the same step and report scheduling or search gaps.
- [x] Recheck prior gates and the library suite. Record revision, model, bounds, commands, results and unresolved findings before advancing.

**Evidence**  At `d1af608` all 148 tests passed. Enumeration, TLC, Apalache and Z3 agreed on both schedules. Hypothesis shrank the callback-first failure to 7. Two separate runs rejected observation 3. See the [commands and timings](bounded-search.md#reproducing-the-comparison).

**Tests first.** Pin the two legal event orders and the defective order in
a corpus before writing a generator. Include an infeasible order, two solver
assignments for the same command sequence, nondeterministic legal outcomes
and a candidate the driver cannot execute. Verify reset between examples.
A minimized failure must replay without a solver generating a fresh input.

**Implement after verification.** Start with deterministic TLC witnesses and
pytest parameters. Map actions to public commands and controlled barriers.
Let Hypothesis vary payloads and shrink while preserving causality and the
failure category. Check each generated history separately. Trial Apalache or
Z3 for specific coverage gaps using the [solver selection criteria](bounded-search.md).
Keep generation optional.

**Exit.** The tiny exhaustive reference and generated schedule sets agree.
Both healthy orders pass. Only callback-first exposes the duplicate write.
Two clean replays reproduce the same failing step. Record coverage lost to
unsupported actions, incomplete searches or unsuccessful scheduling.

## 6. PR enforcement

- [x] **Gate A.** Replay the minimized phase 5 failures and verify the reference schedule set.
- [x] **Gate B.** Create a repository fixture with a known writer.
  - [x] Specify expected checks for an edit, new bulk writer, deleted binding, weaker bounds and docs-only diff.
- [x] **Gate C.** Show that a bypassing writer escapes existing tests and must still trigger review.
- [x] Inventory contracts outside pytest collection and compare base and head.
- [x] Combine static and observed writes, widen uncertain selections and report unknown writers.
- [x] Persist bounds, hashes, node IDs, gaps and replay inputs in CI. Describe blind spots.
- [x] **Gate D.** Every prepared diff gets the expected decision. Fail on a lost last binding or empty impacted selection. Flag new writers.
- [x] Recheck prior gates and the library suite. Record revision, model, bounds, commands, results and unresolved findings before advancing.

**Evidence**  At `3dd9dda` all 158 tests passed with the PR gate enabled. The three approval bindings supplied evidence and no gaps remained. The [fixture repository](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/tests/test_impact.py) caught a new bulk writer, a missing binding, a weakened step bound and a missing writer witness.

**Tests first.** Build a fixture repository with a known writer. Prepare
diffs that edit it, add an unregistered bulk update elsewhere, delete the
last marked test, weaken the bounds or change only unrelated documentation.
Specify the required checks for each diff before building the selector.

**Implement after verification.** Keep an inventory independent of pytest
collection. Compare base and head, map changes to affected contracts, and
widen selection when dependencies are uncertain. Combine static writer
discovery with observed writes. Report unknown paths for review. Save the
bounds, hashes, selected node IDs, missed obligations and replay inputs.

**Exit.** Every prepared diff gets its expected decision. Deleting the final
binding or selecting zero tests for an impacted property fails the check.
A new bypassing writer is flagged even when the original tests pass.
Document blind spots such as dynamic SQL and external writers.

## 7. FastAPI adapter and portability

- [x] FastAPI in-memory request example.
- [x] **Gate A.** Reproduce PR selection and the Django recovery corpus.
- [x] **Gate B.** Run the same normalized histories through async persistence.
  - [x] Test cancellation after acceptance, background completion, duplicate callbacks and leaked state.
- [x] **Gate C.** Inject the shared lost decision and demonstrate its detection on both frameworks.
- [x] Bind async storage and request lifecycles to the shared observer.
- [x] Await explicit completion barriers and reset state. Keep framework imports outside the core.
- [x] **Gate D.** Both frameworks agree on every shared verdict and detect the same fault. A clean wheel install runs plain Python tests without framework extras.
- [x] Recheck prior gates and the library suite. Record revision, model, bounds, commands, results and unresolved findings before advancing.

**Evidence**  At `7f774f1` all 162 tests passed with the PR gate enabled. Both frameworks agreed on commit, rollback, recovery and duplicate delivery. A dropped write failed at observation 4 in both. See [async recovery](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/examples/test_fastapi_recovery.py).

**Existing evidence.** The [FastAPI example](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/examples/test_fastapi.py)
observes one async request against in-memory state.

**Tests first.** Reuse the Django contract, schedules and normalized expected
traces. Test async persistence, cancellation after external acceptance,
background completion and duplicate callbacks. Check for leaked tasks or
shared state across requests.

**Implement after verification.** Bind the async client and persistence
lifecycle to the same observation interface. Await explicit completion
barriers and isolate per-test state. Keep framework imports out of the core.

**Exit.** Both frameworks yield equivalent verdicts on the shared corpus and
detect the same injected defect. A fresh installation of the wheel runs the
plain Python suite without either optional framework.

## Final artifact for open source developers

- [x] Publish a [diagram](index.md#how-it-works) tracing an application test through the recorder, TLC and pytest verdict.
- [x] Show how callback-first and retry-first reach the same state and expose different failures.
- [x] Provide a text explanation, reproducible quickstart, expected failure and links to working examples.
- [x] Verify both diagrams and local links. Run the documented checks and record the evidence.
- [x] After phase 7, repeat the walkthrough from a clean install and update capability labels for release.

On 2026-12-14, both diagrams rendered with Mermaid 11 and included accessible
titles and descriptions. Local README links resolved. The standalone approval
check and all three audit cases passed. The README Python example passed in a
clean environment with the built wheel and neither optional framework.

On 2026-12-15 both README diagrams rendered again with accessible descriptions.
All local README links resolved. After `uv build --wheel --no-build-isolation`,
an isolated wheel install passed the README test, the Python approval test
and all three audit cases. Django, FastAPI, aiosqlite, Hypothesis and Z3 were
absent. Standalone Approval explored two states with no errors.

## Independent review and final verification

The review of phases 2 through 7 found six issues. Revision `354dcf4`
addresses all six with regression tests. Short traces retain every matching
prefix, unknown predicates stay unresolved, and exported rows stop at the
verified boundary. Mutation audits reject incomplete TLC transcripts. The
writer scan now includes explicit bulk creation, get-or-create and field-limited
saves. The replay tests read the committed case twice and require two writes
at observation 3. Changing its payload from 7 to 6 failed the regression test
in a temporary checkout.

Both the source checkout on Python 3.15.2 and an installed wheel on Python
3.13.5 passed 172 tests with warnings treated as errors. Both local reports
contained 12 marked histories and no gaps for the three required approval
bindings. With the Phase 1 baseline available locally, reproduce the check
from the repository root.

```sh
python -m pytest -q -W error --tb=short --tla-base 5933afe --tla-report=impact.json
```

## After the seven phases

The original gates are complete for the documented examples. The
[TLC verdict review](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/docs/superpowers/plans/2026-12-15-tlc-verdict-integrity.md)
adds regression checks for incomplete output, repeated initial choices
and contradictory evidence.

[Evidence provenance](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/docs/superpowers/plans/2026-12-15-evidence-provenance.md)
now links each exported history to the checked model bytes, local imports
and ordered projection. The [walkthrough](regression.md#count-verified-histories-from-pytest)
shows how to count healthy controls from a pytest report. The
[regression tests](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/tests/test_provenance.py) exercise identical rows from
two model revisions. Only the matching control earns credit. The
[PR tests](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/tests/test_impact.py) independently check Git head contents
and keep the deletion and required writer checks.

[Scenario obligations](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/docs/superpowers/plans/2026-12-15-scenario-obligations.md)
now pair each control and its faults before pytest filters the inputs.
Verification, the terminal summary and the session gate use the same cases.
The [selection tests](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/tests/test_obligations.py) cover equal parameter
values and partially selected groups. The independent Git inventory still
detects deleted bindings.

## Roadmap extensions

All three extensions passed the verification sequence above. The
[execution record](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/docs/superpowers/plans/2026-12-15-roadmap-exits.md) contains
the independent expectations, failures before implementation, environment,
commands and exit results.

- [x] **Per-example recording.** Check each [Hypothesis example](regression.md#check-generated-examples)
  before shrinking. Keep writer paths and rows separate, check matching
  control and fault inputs and withhold failed calls from reports.
  The duplicate write shrank to payload 7 at observation 3. The exit
  passed 220 tests.
- [x] **Distributed effects.** Run all six [withdrawal schedules](regression.md#competing-withdrawals)
  and detect all four overlapping stale authorizations at observation 5.
  Check bounded internal reads, explicit stutters and negative controls.
  The exit passed 241 tests.
- [x] **Scale.** [Measure JVM creation, search and instrumentation](bounded-search.md#timing-isolated-and-batched-checks).
  Compare isolated TLC checks with one finite graph. Both modes matched
  the independent verdict and first divergence on all 80 histories. The
  exit passed 246 tests.

The seven original phases and these extensions are complete for the
documented profiles. The [existing-project guide](existing-project.md) describes
how to adopt these checks in another application. Each application supplies its
own models, writers and persistence boundaries.
