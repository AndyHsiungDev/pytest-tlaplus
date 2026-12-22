---
name: onboard-pytest-tlaplus
description: Add pytest-tlaplus to a Python repository that has no TLA+ model yet and build its first suite of regression tests. Covers choosing a workflow, writing a small model, searching the orders of operations for bugs, scenarios with faults, proving that each test can fail, and CI. Use when someone wants to adopt or try pytest-tlaplus, add TLA+ or formal verification to an existing Python project, turn a state machine or business rule into regression tests, or catch retry, double-processing, late-callback, rollback and race bugs that a green test suite misses, even if they do not name the package. If the project already has a trusted TLA+ model, use the pytest-tlaplus skill instead.
---

# Onboard a Python repository to pytest-tlaplus

The result is a small TLA+ model of one workflow, and pytest tests that run the
real code and check what it stored against that model. There are two checks, and
neither replaces the other.

| Check | Question | Finds |
| --- | --- | --- |
| `pytest --tla-model-check` | Can the model break its own rules, in any order of steps? | A design that is wrong |
| `pytest tests/tla` | Is what the code stored a path through the model? | Code that does not follow the design |

Work on one workflow until its suite can fail for the right reasons. Then offer the next one.

## 1. Choose one workflow

Good candidates keep state in a store that a test can read, change it in several
steps, and have more than one writer: a request and a callback, a job and an admin
action, a call and its retry. Pure functions and simple create or read endpoints
gain nothing here, so say so if that is all the repository has.

Read every writer of that state, including jobs, callbacks, admin actions, bulk
updates and raw SQL. Record two short tables before writing any TLA+.

- **Steps:** the function, what it commits, and the effects outside the database.
  A function that commits, calls a service and commits again is three steps.
- **Rules:** one sentence each, with its source, such as a docstring, a ticket, an
  existing test or the owner. Mark a rule that you inferred as a guess.

Rules come from what the business needs, never from what the code does today. A model
copied from the code agrees with its bugs. Show the user both tables and ask about
the guesses, because every later verdict depends on them. If nobody can answer,
continue and carry the guesses into the final report.

## 2. Set up

Run the existing tests first, so that you know what was already failing. Then find
the test environment and how it installs development dependencies.

This adds a development dependency, a Java runtime at test time and one JAR file. If
the repository belongs to an organization, show the user that list and suggest their
usual dependency review before you install.

```sh
python -m pip install 'pytest-tlaplus>=0.2.1'    # or: uv add --dev, poetry add --group dev
java -version
export TLA2TOOLS_JAR=/absolute/path/to/tla2tools.jar
```

The JAR must be [TLA+ tools 1.7.4](https://github.com/tlaplus/tlaplus/releases/tag/v1.7.4),
SHA-256 `936a262061c914694dfd669a543be24573c45d5aa0ff20a8b96b23d01e050e88`. Keep it out of the repository.

## 3. Write the model and check it alone

Follow [references/model.md](references/model.md). Then run

```sh
pytest-tlaplus init --model specs/Refund.tla
pytest-tlaplus doctor
python -m pytest --tla-model-check
```

If `doctor` says that the model is unavailable and gives no line number, the model check prints it.

Show that every rule can fail before you rely on it. Remove the guard that protects
it, see the violation, and put the guard back. A rule that holds with its guard
removed checks nothing.

## 4. Build the suite

Follow [references/suite.md](references/suite.md), which has a complete example with two bugs
in it. Build the three parts in this order.

1. **Driver.** One class that runs the real operations, with a strict double for each
   outside service, and records what was committed. Include the awkward operations: a
   duplicate request, a retry after a timeout, a callback that arrives twice or late, and one
   operation that overtakes another between its read and its write.
2. **Search.** One test that tries every operation from every state that the code can
   reach, against the steps that the model allows. It finds the bugs, so run it as
   soon as the driver works, and settle what it finds (step 5) before you write more tests.
3. **Scenarios.** One named story for each rule. Give each at least one fault, which is a
   defect that the test injects and must catch. A scenario without a fault shows that a
   test passes and not that it can fail.

Stop there. Do not write a separate test for each order that the search already covers.

## 5. When the code and the model disagree

Expect this. It is usually the most valuable result of the work. Do not change the
model, the rules or the observed fields to get a green run.

For a rejected scenario, load the plugin in `scripts` to see the cause.

```sh
PYTHONPATH=<this skill>/scripts python -m pytest tests/tla -p tla_insight
```

```text
Refund: no matching TLA+ path at observation 4
  1  status='requested', sent=0
  2  status: 'requested' -> 'sending'
  3  sent: 0 -> 1
x 4  sent: 1 -> 2
Cause: no action of the model makes this step.
The model allows here:
  Finish: status: 'sending' -> 'done'
```

| What you find | What to do |
| --- | --- |
| The test read a value that is not what the code stored | Fix the driver |
| Two commits happened between two observations | Add an observation point |
| The model lacks a step that the business wants | Ask the user, then add it and repeat step 3 |
| The model allows the step but it breaks a rule | The design is wrong. Repeat step 3 |
| The code does something that no rule allows | You found a bug. Reproduce it without the plugin and report it |

Do not fix application code unless the user asked for that. Record the bug in `KNOWN_GAPS`,
so that the suite stays green, and fails when the bug is fixed or a new one appears.

## 6. Prove the suite

Injected faults show only the defects that you thought of. Break the real code by
hand, one edit at a time: remove a guard, drop a write, swap two commits, use a new
key on a retry. Five or six edits are enough. Run the suite after each one and restore the file.

- If an edit passes, find the field that is not observed or the operation that is missing, and
  add it. An edit that breaks no rule may pass. Say so in the report.
- Check that the search or a control failed. A fault case can also fail because the edit
  removed the code that the fault patches, which proves nothing.
- If you found a bug, try a throwaway fix. Its gaps must disappear and everything else must still
  pass. That catches a model that is too strict and a fault that breaks with the fix. Then revert it.

Then read the `TLA+ suite gaps` section that `tla_insight` prints.

- **Actions no passing control exercises:** add a scenario, or say in the report why not.
- **Variables not observed:** TLC may choose any value for them, including one that
  excuses a bug. Observe them. Who did something matters as much as that it was done.
- **Actions the fields cannot tell apart:** observe a field that differs between them.

## 7. Keep it running

- Run `pytest-tlaplus doctor`, `pytest --tla-model-check` and `pytest tests/tla` as separate
  CI steps, so that a failure says which check broke. Check the JAR checksum. The
  [regression workflow](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/.github/workflows/regression.yml) is a working example.
- Run tests with scenarios in one process. They do not support pytest-xdist.
- Developers without Java can run `pytest --ignore=tests/tla`.
- Add a line to the contributor guide: a change to a writer of this state needs a
  scenario, and a change to a rule starts in the model.
- To fail a pull request that adds an unknown writer, see
  [evidence on a pull request](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/docs/regression.md#require-evidence-on-a-pull-request).

## Report

End with these parts, in this order.

1. **Bugs found**, each with its steps, the rule that it breaks and the reproduction.
2. **Suite:** a table of rule, scenario, fault, and the manual edits that it caught.
3. **Guesses** that the user must confirm.
4. **Not covered:** writers, actions and variables that stay outside the model.
5. **Commands** to run each check.

Say that the suite covers only the orders that it ran and the fields that it observed. Do not call the workflow verified.
