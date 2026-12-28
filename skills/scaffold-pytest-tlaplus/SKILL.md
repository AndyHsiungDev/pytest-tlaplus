---
name: scaffold-pytest-tlaplus
description: Use when a Python repository has TLA+ specifications (one .tla file or a directory of them) and wants pytest regression tests from them, when asked to scaffold, generate or bootstrap tests from a TLA+ or formal model, to check that code follows a spec, to add pytest-tlaplus to a project that already has models, or when generated test_tla_*.py files are stale after a model changed.
---

# Scaffold pytest regression tests from TLA+ specifications

A script turns each model into a test suite. Your work is what a script cannot do: connect the
suite to the application, and judge every disagreement between the two.

| File | Written by | Contains |
| --- | --- | --- |
| `test_tla_<model>.py` | the script, every time | Each step that the model allows, and each action with each argument, tried in every state that forbids it |
| `tla_<model>_driver.py` | the script once, then you | How to call the application and read what it stored |

If the repository has no model yet, stop here and offer the
[quickstart](https://pytest-tlaplus.readthedocs.io/en/latest/quickstart/), which starts from a two-file example.

## 1. Generate

Ask for the specification path if the user gave none. Run from the project root, with the Python that
runs the project's tests.

```sh
python -m pip install 'pytest-tlaplus>=0.2.1'    # or: uv add --dev, poetry add --group dev
export TLA2TOOLS_JAR=/absolute/path/to/tla2tools.jar
python <this skill>/scripts/scaffold.py specs/              # a directory, or one .tla file
python <this skill>/scripts/scaffold.py specs/ --out DIR    # default: verification/formal/tests
```

It needs Java and [TLA+ tools 1.7.4](https://github.com/tlaplus/tlaplus/releases/tag/v1.7.4), SHA-256
`936a262061c914694dfd669a543be24573c45d5aa0ff20a8b96b23d01e050e88`. In a repository of an organization, show
the user these dependencies before you install them.

The script also adds each model to `pytest-tlaplus.toml`. If a variable holds a record or a function, it writes a
small adapter, `<Model>Trace.tla`, beside the model and checks that both allow the same steps. With pytest-tlaplus
0.3.0 or earlier it also does that for a specification formula, sets and model values. It never changes the model.
After an update of the plugin, `--check` can therefore report tests as stale although no model changed. Run the script
again, and delete the adapters that it lists as `unused`.

It exits with status 1 if a model was not scaffolded or an existing driver lacks a method, and says what to do. For
`not scaffolded` and `arguments unknown`, use the table at the end of [references/binding.md](references/binding.md). Never edit a specification to get past a message without asking.

## 2. Bind the driver

Read [references/binding.md](references/binding.md) first. It has a complete example and the rules that keep a
driver honest. Then find the code behind each action, including jobs, callbacks and admin actions, and
replace each `NotImplementedError`. Reuse the fixtures and factories of the project.

Tell the user about every mapping that you guessed. If an action has no code behind it, leave its method unbound and
report it. An unbound suite fails on purpose, so do not skip or delete its tests.

## 3. Run, and judge each failure

```sh
python -m pytest --tla-model-check              # does the model keep its own rules?
python -m pytest verification/formal/tests      # does the code follow the model?
```

| Failure | Meaning | What to do |
| --- | --- | --- |
| `NotImplementedError` | Not bound yet | Bind it |
| `test_allowed_path`, stored state differs | The driver reads or calls the wrong thing, one call takes several steps, or a bug | Check the driver, then `Paused` in the reference, then the code |
| `test_forbidden_action`, an exception | The application refused the call | Add the exception to `REFUSES_WITH` if it means that |
| `test_forbidden_action`, stored state differs | The code does what the model forbids | Usually a bug. Reproduce it without the driver |
| `does not allow observation` | The model changed after the tests were generated | Run the script again |

A forbidden case compares what is stored. Code that ignores a forbidden call and does not refuse it passes, so
assert the refusal in a test of your own if callers rely on it.

When the code and the model disagree, the user decides which is right. Do not change the model, the
generated file or the observed fields to get a green run, and fix application code only if asked. Record a
reported bug in `KNOWN_GAPS` with the wrong state that it stores, and its issue or "no issue yet" in a comment. The test then fails when the bug is fixed or changes.

## 4. Prove that the suite can fail

Break the real code by hand, one edit at a time: remove a guard, drop a write, swap two commits. Run the suite
after each edit and restore the file. If an edit passes, find out why and say so in the report.

- `observe` reads the wrong place, or the driver hides the difference. Fix the driver.
- The bounds are too small to reach the case, such as a stock of 1. Offer a second configuration.
- The model has no rule about it, or the stored state is the same with and without the edit.

Then add the cases that no generator can know, a crash with a retry and a race inside one action, as
[the reference](references/binding.md#beyond-the-generated-cases) shows.

## 5. Keep it running

Add these to CI as separate steps, so that a failure says which check broke. Ask before you add the directory to
`testpaths`, because plain `pytest` then needs Java.

```sh
python <this skill>/scripts/scaffold.py specs/ --check    # are the tests as new as the models?
python -m pytest --tla-model-check
python -m pytest verification/formal/tests
```

For the first one, the skill directory must be in the repository. After a model changes, run the script without `--check`. It
rewrites the tests, keeps the driver and prints a stub for each new action.

## Report

1. **Disagreements:** each with its steps, what the model allows, what the code stored and the reproduction.
2. **Coverage:** the counts that the script printed, and the manual edits that the suite caught.
3. **Guesses** in the driver that the user must confirm.
4. **Not covered:** models not scaffolded, unbound or internal actions, and variables listed as `not observed`.

Say that the suite covers the listed states and steps of a bounded model. Do not call the code verified.
