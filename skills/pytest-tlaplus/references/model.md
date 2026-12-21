# Model compatibility

Use the project's active environment with pytest-tlaplus 0.2.0 or later, Java and a trusted TLA+ tools 1.7.4 JAR at `TLA2TOOLS_JAR`. Check for an installed wheel before installing with pip or `uv add --dev pytest-tlaplus`.

```sh
pytest-tlaplus init --model specs/Order.tla --dry-run
pytest-tlaplus init --model specs/Order.tla
pytest-tlaplus doctor
python -m pytest --tla-model-check
```

Prefer a declared configuration, then the matching sibling. Resolve uncertainty with the project owner. Keep `[contracts.*]` intact. Add only reviewed fields to the generated entry after the model check.

```toml
[models.order.trace]
fields = ["status", "paid", "shipped"]
invariants = ["PaymentBeforeShipping"]
```

Trace checks support named INIT and NEXT operators, simple scalar constants and state invariants. For overrides, constraints or SPECIFICATION, preserve standalone checking. Review a separate wrapper with equivalent semantics before using it. Never delete a directive to obtain a passing check.
