# Ordinary TLC models in trace checks Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let a trace check use a project's own TLC configuration, and fail it when the model breaks its own invariant.

**Architecture:** Python splits a configuration into sections and TLC judges their content. The graph build receives the sections that shape the state graph. The graph then answers two questions: does a path explain the trace, and does any reachable state break an invariant of the configuration.

**Tech Stack:** Python 3.11+, pytest 8+, TLA+ tools 1.7.4.

**Spec:** [Ordinary models design](../specs/2026-12-25-ordinary-models-design.md)

## Global Constraints

- No new runtime dependency. No new pytest option, marker or project file setting.
- `--tla-model-check` keeps using the original configuration bytes.
- Predicates that only a contract or trace table names keep filtering along a trace.
- A result that is not fully understood stays a `ToolError`.
- Existing tests change only where they state a limit that the spec removes.

## Review Focus

- A keyword inside a comment, a nested comment or a string must not start a section.
- A character that makes TLC ignore the rest of the file must be refused, not passed on.
- A trace that leaves a `CONSTRAINT` must name the bound in its rejection.
- A field that holds a model value and a string of the same name must give no verdict.
- A broken model must fail fault challenges, known violations and Hypothesis tests too, and be reported once under xdist.

---

### Task 1: Read a view that TLC renames

**Files:**
- Modify: `src/pytest_tlaplus/_graph.py`
- Test: `tests/test_graph.py`

**Interfaces:**
- Produces: `view_source` defines `PTview == {<<...>>}`. `_node_reader` reads labels of that shape.

- [ ] **Step 1** **Write the failing test.** One variable, one constant, one derived field.

```python
def test_a_view_as_long_as_its_parameters_is_read(tmp_path):
    # Seats: CONSTANT Limit, VARIABLE sold, free == Limit - sold
    contract.check([{"free": 2}, {"free": 1}])
    with pytest.raises(TraceMismatch):
        contract.check([{"free": 2}, {"free": 0}])
```

- [ ] **Step 2** **Confirm the failure.** `python -m pytest -q tests/test_graph.py -k as_long_as`. Expect `expected a VIEW tuple`.
- [ ] **Step 3** **Put the tuple in a set** in `view_source` and strip the braces in `_node_reader`.
- [ ] **Step 4** **Run** `tests/test_graph.py tests/test_graph_cache.py tests/test_model_failures.py`. Expect all to pass.
- [ ] **Step 5** **Commit** "Read graphs whose view TLC prints under variable names".

### Task 2: Give TLC the project's configuration

**Files:**
- Modify: `src/pytest_tlaplus/_config.py`, `_graph.py`, `_reuse.py`, `_tlc.py`, `_tools.py`, `contract.py`, `__main__.py`
- Test: `tests/test_ordinary_models.py` (new), `tests/test_declarations.py`, `tests/test_models.py`, `tests/test_setup.py`, `tests/test_graph.py`

**Interfaces:**
- Produces: `TraceConfig(behavior: str, bounds: tuple[str, ...], operators: tuple[str, ...], invariants: tuple[str, ...], digest: str | None)`. `behavior` is the text for TLC. `operators` are the names that INIT, NEXT, SPECIFICATION and the constraints refer to. The default is `INIT Init` and `NEXT Next`.
- Produces: `decode(dump, fields, rules, *, bounded: bool = False)`. `Key.behavior: str` and `Key.bounds: tuple[str, ...]` replace `Key.settings`.

- [ ] **Step 1** **Write failing tests** with this model and configuration, through a named marker in a real pytest session.

```text
SPECIFICATION Spec
CONSTANTS Procs = {p1, p2}  None = None  Max <- Two
CONSTRAINT Small
SYMMETRY Perms
INVARIANT Free
PROPERTY Released
```

```python
def test_a_trace_check_uses_the_configuration_of_the_model(): ...   # legal trace passes, illegal step fails at observation 2
def test_comments_and_strings_do_not_start_a_section(): ...         # nested (* *), \* and "PROPERTY"
def test_tlc_reports_the_line_of_the_original_file(): ...           # unfinished set: "line 7"
def test_a_character_that_hides_the_rest_is_refused(): ...          # "NEXT Next $ CONSTRAINT Small" is a ValueError
def test_a_missing_constant_names_itself(): ...                     # ToolError message holds "constant parameter Max"
def test_a_false_assumption_names_itself(): ...                     # ToolError message holds "Assumption"
```

- [ ] **Step 2** **Confirm the failures.** Expect "unsupported or malformed SPECIFICATION".
- [ ] **Step 3** **Split the configuration** in `read_config`. Refuse a repeated or incomplete single-valued section, a value that is a keyword, `ALIAS`, `POSTCONDITION`, `TYPE`, `TYPE_CONSTRAINT`, an unfinished comment and any token outside names, numbers, strings and `<- = { } ( ) [ ] , !`. Require `SPECIFICATION`, or `INIT` and `NEXT`.
- [ ] **Step 4** **Use the text** in `export`, `identify`, `_model_workspace` and doctor's syntax probe. Relax the edge count in `decode` only for bounded graphs.
- [ ] **Step 5** **Explain TLC's refusals** in `_tools.tlc`: errors that mention the configuration file, and false assumptions. Keep the transcript.
- [ ] **Step 6** **Run** the new tests and every file in this task. Expect all to pass.
- [ ] **Step 7** **Commit** "Give TLC the project's own configuration in trace checks".

### Task 3: Observe model values and name the bounds

**Files:**
- Modify: `src/pytest_tlaplus/_graph.py`, `_matching.py`, `contract.py`
- Test: `tests/test_ordinary_models.py`

**Interfaces:**
- Produces: `rejection["bounds"]: list[str]`, present only for a bounded model and the reasons `transition` and `initial`. `rejection_text` prints it.

- [ ] **Step 1** **Write failing tests.**

```python
def test_a_model_value_is_observed_as_its_name(): ...                    # owner="p1" passes, owner="p3" fails
def test_a_model_value_and_an_equal_string_give_no_verdict(): ...        # ToolError names the field
def test_a_step_beyond_a_constraint_names_the_bound(): ...               # message holds "CONSTRAINT" name, details["bounds"] == ["Small"]
def test_a_model_whose_initial_states_are_out_of_bounds_gives_no_verdict(): ...
```

- [ ] **Step 2** **Confirm the failures**, then implement. A projected bare name becomes the literal of the string with its name. Remember the source text of each literal per field to detect a clash.
- [ ] **Step 3** **Run** `tests/test_ordinary_models.py tests/test_matching.py tests/test_diagnostics.py`. Expect all to pass.
- [ ] **Step 4** **Commit** "Observe model values and name the bounds of a rejected step".

### Task 4: Fail trace checks of a broken model

**Files:**
- Modify: `src/pytest_tlaplus/_graph.py`, `_matching.py`, `contract.py`, `_diagnostics.py`, `_verification.py`, `_session.py`, `plugin.py`, `coverage.py`, `__init__.py`
- Test: `tests/test_broken_models.py` (new)

**Interfaces:**
- Consumes: `TraceConfig.invariants`.
- Produces: `_graph.counterexample(graph, required) -> tuple[tuple[str | None, Node], ...] | None`, the shortest path to a state that breaks one of `required`, cached per graph. `Match.violation: str | None` holds the rendered path. `pytest_tlaplus.PropertyViolation` is public. The report gains `model_violations: list[str]` when there are any.

- [ ] **Step 1** **Write failing tests** on the Order project, with `NeverShip` in its `.cfg`.

```python
def test_a_passing_trace_cannot_hide_a_broken_model(): ...      # 2-row trace that never ships fails with PropertyViolation
def test_the_path_is_reported_once(workers): ...                # three tests, 0 and 2 workers, path printed once
def test_a_rejected_trace_keeps_its_own_message(): ...          # TraceMismatch at observation 3, and the model section
def test_a_failed_body_still_reports_the_model(): ...
def test_no_kind_of_check_passes(kind): ...                     # fault, known violation, Hypothesis
def test_a_predicate_of_the_trace_table_may_be_broken(): ...    # the same predicate outside the .cfg passes
def test_a_direct_check_and_an_inventory_carry_the_path(): ...
```

- [ ] **Step 2** **Confirm the failures.** Expect passing sessions.
- [ ] **Step 3** **Find the path** breadth first over states sorted by their text, so that every process picks the same one.
- [ ] **Step 4** **Raise after the trace's own verdict** in `Contract._verify` and before the inventory in `explore`. In a marked test, shorten the message to one line and collect the path in the failure record.
- [ ] **Step 5** **Print the section** "TLA+ models" and add the report field.
- [ ] **Step 6** **Run** the new tests and `tests/test_models.py tests/test_obligations.py tests/test_distributed.py tests/test_generated.py tests/test_diagnostics.py`. Expect all to pass, including the unchanged `NeverShip` test at observation 3.
- [ ] **Step 7** **Commit** "Fail trace checks when the model breaks its own invariant".

### Task 5: Documentation and verification

**Files:**
- Modify: `README.md`, `docs/index.md`, `docs/existing-project.md`, `docs/runtime.md`, `CONTEXT.md`, `skills/pytest-tlaplus/references/model.md`, `skills/pytest-tlaplus/references/troubleshooting.md`

- [ ] **Step 1** **Describe** the accepted sections, model values, bounds, the "TLA+ models" section and how to keep a known violation. Remove the statements that only simple configurations work.
- [ ] **Step 2** **Run every documented example** that changed, from a copy of the order project.
- [ ] **Step 3** **Repeat the corpus measurement** with the real code. Expect at least 31 of 81.
- [ ] **Step 4** **Run** the full suite with `-W error`, serially installed and with xdist, `--tla-model-check`, `examples/order/verify.py`, `mkdocs build --strict` and the benchmark comparison against `main`.
- [ ] **Step 5** **Commit** "Document trace checks of ordinary TLC models".
