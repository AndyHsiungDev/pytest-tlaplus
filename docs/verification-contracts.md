# Verification contracts

A contract records what a test must observe and what evidence would convince
a reviewer that the test protects a property. Start with one failure a user
would care about. Keep the model, observation code and known failures reviewable
independently so a mistake in one can be caught by another.

## Worked example

An approval looks successful, but the audit trail has no decision.

| Review question | Decision for this example |
| --- | --- |
| What property must hold? | `DecisionRecorded` requires every approved request to have a decision. |
| Which facts must be observed? | Read `status` and the presence of the stored decision separately. Deriving `decided` from `status` hides the defect. |
| Which paths can affect those facts? | Today the example watches `approve`. A real service may also have callback, retry, import and admin writers. |
| What activates the property? | Require a pending request to become approved. A suite of pending requests satisfies the implication vacuously. |
| What defect must be caught? | Complete the status change while dropping the decision write. |
| How can we tell the test caught it? | The original test succeeds on healthy code. On the faulty copy the status assertion still passes and TLC rejects observation 2. |
| When does that evidence expire? | Revisit it after changes to the model, bounds, writers, snapshot, transaction scope, fixtures or fault injection. |

The [approval audit](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/examples/test_decision_audit.py) implements activation,
an omitted write and a faulty observer as [executable obligations](obligations.md).
The [pytest integration tests](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/tests/test_obligations.py) cover missing controls,
surviving faults and incorrect failures. The
[pull request check](regression.md#require-evidence-on-a-pull-request) loads a
versioned inventory, flags unregistered writers and compares model revisions.

## Options for expressing a contract

| Option | What the author supplies | Main advantage | Main risk |
| --- | --- | --- | --- |
| Python contract and fixture, implemented | Module, fields, predicates and a snapshot callable | Fits existing pytest fixtures and arbitrary object graphs | A fixture can inadvertently mirror the implementation's bug |
| Declarative manifest, implemented as `pytest-tlaplus.toml` | Stable property IDs, model profiles, entry points, protected fields and test IDs in TOML | A PR tool can inspect changes without importing the app | Paths drift as functions move |
| Action bindings, implemented as [action labels](runtime.md#labeling-an-action) | Map recorded labels to named TLA+ actions. A wrapper variable can record parameters | Distinguishes two actions with the same state change | One request may span several transactions |
| State ownership rules | Declare permitted writers and observation points for each protected field | Finds new paths outside the known tests | ORM bulk updates, raw SQL and other processes can evade discovery |
| Scenario and fault obligations, implemented for ordered traces | Activation predicates and named faults with a specific rejection point | Makes regression-test quality measurable | A faulty or unreachable mutant can mislead reviewers |

**Recommendation**  Keep the executable projection in a Python fixture. Add
one stable property ID and a small data manifest when change analysis needs it.
Use action bindings where identity or ordering matters. Introduce ownership
rules selectively for high-impact writes. Avoid maintaining a second Python
copy of the transition rules.

## Proposed review record

This sketch is a design option. The plugin does not parse it.

```toml
[property.decision_recorded]
model = "Approval.tla"
predicate = "DecisionRecorded"
observe = ["status", "decided"]
activate = "status becomes approved"
writers = ["Request.approve"]
scenarios = ["direct_approval", "callback_after_rollback"]
faults = ["skip_decision_write"]
expected_failure = "TraceMismatch"
```

A later implementation should resolve writers and test IDs at collection,
reject unresolved references and distinguish manually reviewed claims from
machine-checked obligations. Treat activation prose as a review note until
there is an executable predicate.

## Verifying the verifier

For each defect, run a positive control and three independent challenges.

1. **Model.** Weaken `Next` to permit approval without a decision. Check that
   ordinary TLC model checking finds a `DecisionRecorded` counterexample.
   Keep the same initial state and bounds.
2. **Implementation.** Suppress the decision write in an isolated copy. The
   test must exercise the faulty path and report the expected divergence.
   A setup crash or a missing jar earns no credit.
3. **Observation.** Flip `decided` in a valid sample and expect a mismatch.
   Delete the field and expect an evidence error. Repeat with an impossible
   initial state and a history with inconsistent hidden choices.

| Model catches the defect | Python suite catches it | Investigate |
| --- | --- | --- |
| Yes | Yes | Confirm the two failures represent the same defect |
| Yes | No | Unexercised path, weak projection or faulty observation point |
| No | Yes | Missing model behavior, weak property or unrelated assertion |
| No | No | Reachability, equivalent mutants and blind spots in both layers |

A passing mutation challenge supports a specific claim. It cannot establish
that every way of breaking the invariant is covered.
