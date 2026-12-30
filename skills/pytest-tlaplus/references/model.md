# Model compatibility

Use the project's active environment with pytest-tlaplus 0.3.0 or later, Java and a trusted TLA+ tools 1.7.4 JAR at `TLA2TOOLS_JAR`. Check for an installed wheel before installing with pip or `uv add --dev pytest-tlaplus`.

```sh
pytest-tlaplus init --model specs/Order.tla --dry-run
pytest-tlaplus init --model specs/Order.tla
pytest-tlaplus doctor
python -m pytest --tla-model-check
```

Prefer a declared configuration, then the matching sibling. Resolve uncertainty with the project owner. Keep `[contracts.*]` intact. Without a trace table, doctor prints one with every variable that can be a field. Remove the ones that the tests cannot read from the application, and add only reviewed fields to the generated entry after the model check.

```toml
[models.order.trace]
fields = ["status", "paid", "shipped"]
invariants = ["PaymentBeforeShipping"]
```

If doctor reports `No field reads`, a trace check can miss a wrong value in the variables that follow. Add each one that the application exposes, or name an operator that shows one value of it. Report the rest as unobserved.

Trace checks use the project's own `.cfg`: SPECIFICATION or INIT and NEXT, constants with sets, model values and overrides, constraints and invariants. They leave PROPERTY and CHECK_DEADLOCK to the standalone check and ignore SYMMETRY and VIEW. Versions up to 0.3.0 refuse most of these sections, so update the plugin before you write a wrapper. Observe a model value as the string of its name. Never delete a directive to obtain a passing check.

If a reachable state breaks an invariant in the `.cfg`, every trace check of the model fails with `PropertyViolation`. Report the path to the project owner. Do not remove the invariant yourself. If the owner accepts the violation, move the predicate from the `.cfg` to `invariants` in the trace table, where it applies to the observed states only.

Trace checks enumerate every reachable state, even for a two-row trace, so the reachable state space must be finite. If a counter, queue or identifier grows without limit, add a `CONSTRAINT` in a separate `.cfg` or instantiate the model in a TLA+ wrapper that bounds it, and use that profile for traces. Choose bounds that still allow the behavior under test, and keep the original module, constants and bounds for standalone checking. Doctor checks syntax only. `trace ready` does not show that the model is finite.
