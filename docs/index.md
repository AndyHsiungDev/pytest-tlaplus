# pytest-tlaplus

Lightweight formal verification for pytest. Check whether a test's **observed
behavior is allowed by a TLA+ model**, and check the safety and liveness properties
of the model itself from pytest. Start with one fixture and one marked
test. The plugin depends only on pytest and runs the TLC model checker through Java.

Suppose an approval endpoint returns success but never saves the decision.
An assertion on the response still passes. With pytest-tlaplus, a fixture also
observes the stored decision. If the model requires a decision for every
approval, pytest reports the first observation it cannot explain.

[Run the quickstart](quickstart.md) to check one passing trace and one failing trace.

[Test API endpoints](api-endpoints.md) to catch a missing write behind a successful
FastAPI response, then check payment and shipping together.

Already have a model and tests? [Check the model and reuse a fixture](existing-project.md).
Trace checks read the `.cfg` that you already run in TLC.

## How it works

![From a pytest test to a trace verdict. The recorder captures application state. TLC checks whether one model path explains all observations.](images/how-it-works.png)

You supply a model, a mapping from application state to model fields and
the operations to exercise. The plugin keeps your normal assertions. When
the test body ends, it explores the model with TLC and looks for **one
consistent path** through all snapshots. If the body failed, its traceback
stays and the trace result follows it. A checker error fails the test
separately from a mismatch.

Running TLC on the standalone model with `pytest --tla-model-check` answers a
different question. It checks whether a rule can fail anywhere within the model's
configured bounds. A passing pytest trace covers the execution you actually observed.

| Check | What it covers | Safety | Liveness |
| --- | --- | --- | --- |
| `@pytest.mark.tla(...)` | The states that one test observed in your application | The model must allow every step and the named invariants must hold. The model must also keep the invariants of its own `.cfg` | Not checked |
| `pytest --tla-model-check` | Every reachable state of the model, without your Python code | Invariants and deadlock | Temporal properties |

A trace is finite, so it can show that something bad happened but not that something
good never will. To check that every paid order ships in the end, add a
[temporal property to the model](existing-project.md#check-that-something-happens-in-the-end).

- [Runtime and limitations](runtime.md) explains what a passing trace means and how to read failures.
- [Verification contracts](verification-contracts.md) explains how to specify model fields and predicates.
- [Regression workflow](regression.md) covers fault obligations, coverage, replay, and pull request checks.
- [Trace verification glossary](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/CONTEXT.md) defines the terms used in these guides.
- [Changelog](release-notes.md) lists what each version changed and what to do before you upgrade.
