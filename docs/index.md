# pytest-tlaplus

Lightweight formal verification for pytest. Check whether a test's **observed
behavior is allowed by a TLA+ model**. Start with one fixture and one marked
test. The plugin depends only on pytest and runs the TLC model checker through Java.

Suppose an approval endpoint returns success but never saves the decision.
An assertion on the response still passes. With pytest-tlaplus, a fixture also
observes the stored decision. If the model requires a decision for every
approval, pytest reports the first observation it cannot explain.

[Run the quickstart](quickstart.md) to check one passing trace and one failing trace.

[Test API endpoints](api-endpoints.md) to catch a missing write behind a successful
FastAPI response, then check payment and shipping together.

Already have a model and tests? [Check the model and reuse a fixture](existing-project.md).

## How it works

![From a pytest test to a trace verdict. The recorder captures application state. TLC checks whether one model path explains all observations.](images/how-it-works.png)

You supply a model, a mapping from application state to model fields and
the operations to exercise. The plugin keeps your normal assertions. When
the test body ends, it explores the model with TLC and looks for **one
consistent path** through all snapshots. If the body failed, its traceback
stays and the trace result follows it. A checker error fails the test
separately from a mismatch.

Running TLC on the standalone model answers a different question. It checks
whether a rule can fail anywhere within the model's configured bounds.
A passing pytest trace covers the execution you actually observed.

- [Runtime and limitations](runtime.md) explains what a passing trace means and how to read failures.
- [Verification contracts](verification-contracts.md) explains how to specify model fields and predicates.
- [Regression workflow](regression.md) covers fault obligations, coverage, replay, and pull request checks.
- [Trace verification glossary](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/CONTEXT.md) defines the terms used in these guides.
