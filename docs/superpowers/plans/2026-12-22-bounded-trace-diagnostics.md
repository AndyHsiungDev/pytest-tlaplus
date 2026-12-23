# Bounded Trace Diagnostics Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Explain passing and rejected traces, verify fault locations and known violations, and report action coverage from a complete finite graph (#4, #5, #6, #9, #10, #20, #21).

**Architecture:** Read state variable declarations with SANY, then ask TLC to export the full state, projection and rule truths together on every node. Match traces in layers of that graph and reuse the surviving edges for explanations and coverage. Publish verified evidence independently of diagnostics.

**Tech Stack:** Python 3.11+, pytest 8+, TLA+ tools 1.7.4, Java, standard-library XML and JSON, pytester and optional Hypothesis.

**Spec:** [Bounded trace verification and diagnostics](../specs/2026-12-22-bounded-trace-diagnostics-design.md)

## Global Constraints

- Python 3.11+, pytest 8+, TLA+ tools 1.7.4. No new runtime dependency.
- No Python bounds API or implicit cutoff. Model guards and TLC constants define bounds.
- No automatic fallback. Incomplete graphs and unreliable tool results raise `ToolError` and grant zero credit.
- Preserve the supported trace configuration subset, standalone checking, mutation property checks and source revision validation.
- At least two observations, one edge per step, one-based rejection index. No implicit stuttering or persistent graph cache.
- Only explicit `--tla-explain` includes hidden values, their alternatives and a complete example path.
- Use fresh temporary copies for fault exercises. Never change generated files or the changelog by hand.

## Review Focus

1. Two named actions with the same endpoints and a self-loop must survive the dump (Task 1).
2. A hidden choice that dies later must disappear from earlier explanations (Task 2).
3. A missing or shifted label must never silently weaken imported evidence (Task 4).
4. Two paths can violate the same rule at different times and then merge (Task 6).
5. A later failing generated example must invalidate all evidence for its node (Task 7).

---

## File map and test conventions

- `src/pytest_tlaplus/_graph.py` owns variable discovery, the generated view, graph decoding and validation. `_tlc.py` retains process execution, dependency checks and standalone verdicts.
- `_matching.py` owns layered matching and path facts. `contract.py` owns public validation and verdicts. `coverage.py` owns rule-filtered inventories.
- `_labels.py`, `_models.py`, `_recorder.py`, `_evidence.py` and `impact.py` carry labels from declaration to replay. `mutations.py` records actual rejection positions.
- `_diagnostics.py` serializes and renders outcomes. `plugin.py` owns pytest lifecycle and session aggregation. `__main__.py` checks operator references.
- Run commands at the repo root in the contributor environment with `TLA2TOOLS_JAR` set and the docs requirements installed. The wheel checks below use uv. For a uv-managed checkout without scripts on PATH, activate the environment first and install the docs tools with `uv pip install -r docs/requirements.txt`. Before Task 1 run `BASE=$(git rev-parse HEAD)` and `work=$(mktemp -d)` and retain both values for final verification.
- The XML discovery process adds a JVM startup per extraction. The benchmark counts actual TLC searches and includes discovery in end-to-end time.
- Each test block lists the test name and the decisive assertions inside it. Build the named inputs as described in that step, following existing pytester subprocess tests in `tests/test_obligations.py`. For each issue run the public example first and retain its failing output before editing production files.
- Share a bounded Gate fixture in `tests/gate.py`. Use `gate(tmp_path: Path, **options) -> Contract` and `visits(*values: int) -> list[dict[str, int]]`. Write the following module plus `INIT Init`, `NEXT Next`, `CONSTANT MaxVisits = 3` in Gate.cfg. Pass `fields=("visits",)`, the config path and the options to Contract. Keep the rule optional.

```tla
---- MODULE Gate ----
EXTENDS Naturals
CONSTANT MaxVisits
VARIABLES visits, banned
Init == visits = 0 /\ banned = FALSE
Enter == visits < MaxVisits /\ visits' = visits + 1 /\ banned' \in BOOLEAN
Reset == banned /\ visits' = 0 /\ UNCHANGED banned
Next == Enter \/ Reset
FewVisits == visits < 3
====
```

### Task 1: Extract a complete annotated TLC graph

**Files:**
- Create: `src/pytest_tlaplus/_graph.py`
- Modify: `src/pytest_tlaplus/_tlc.py`
- Test: `tests/gate.py`, `tests/test_graph.py`

**Interfaces:**
- Consumes: `_tlc._run(module, work, name, invariant, *options) -> Search`, `TraceConfig`, `Projection`.
- Produces: `_graph.load(module: Path, settings: TraceConfig, fields: tuple[str, ...], rules: tuple[str, ...]) -> Graph` and `view_source(module: Path, settings: TraceConfig, variables: tuple[str, ...], fields: tuple[str, ...], rules: tuple[str, ...]) -> str`. `Graph` has `nodes: dict[str, Node]`, `initial: frozenset[str]`, `edges: dict[str, tuple[tuple[str, str], ...]]` (action, destination) and `dependencies: dict[str, str]`. `Node` has `values` for the full state, `row` for scalar projections and `failed: frozenset[str]`.

- [ ] **Step 1** **Write failing tests.** Add the Gate helpers above. Run live TLC on a Boolean door, initially closed, with Open and AlsoOpen both setting true from false, Close reversing that and Wait preserving state. Preserve an unchanged record containing a quoted string and a set. Project `IsClosed == ~door` and monitor `Closed == ~door`. Also test inherited variables through EXTENDS, a negative integer, a string with quotes and backslashes, and a variable sharing its name with a projection.

```python
# test_parallel_edges_and_self_loop
assert len(graph.nodes) == 2
assert set(graph.edges[start]) == {("Open", end), ("AlsoOpen", end), ("Wait", start)}
assert graph.nodes[end].row == {"IsClosed": False}
assert graph.nodes[end].failed == {"Closed"}
assert "memo" in graph.nodes[start].values
# test_complete_view_includes_hidden_variables
assert len(gate_graph.nodes) == 8  # visits 0..3, each with both banned values
assert sum(map(len, gate_graph.edges.values())) == 16
assert sum('FewVisits' in n.failed for n in gate_graph.nodes.values()) == 2
# test_corrupt_graph_is_unresolved (parameterize truncated view, missing edge,
# dangling endpoint, invalid rule value, unreachable node and zero initials)
with pytest.raises(ToolError):
    load(module, settings, fields, rules)
```

- [ ] **Step 2** **Confirm the failure.** Run `python -m pytest -q tests/test_graph.py`. Expect collection failure for the new `_graph` module.

- [ ] **Step 3** **Discover variables.** Implement `_graph.variables(module: Path) -> tuple[str, ...]` with the installed jar's `tla2sany.xml.XMLExporter -o -I <absolute parent> <module.name>` in an isolated directory. Parse stdout separately from stderr with ElementTree. Resolve the unique root ModuleNode by RootModule, follow direct OpDeclNodeRef UIDs in context, select kind 3 declarations, sort names. Reject empty, unresolved, duplicate or malformed metadata. Share jar resolution, Java errors and the existing 30-second process limit with `_tlc.py`. Keep stderr separate even with JAVA_TOOL_OPTIONS. Run XML discovery in its own temp directory to avoid shadowing TLC's library files.

- [ ] **Step 4** **Export annotations.** Generate temporary PytestTrace extending the original. Use `PTview == <<all variables in sorted order, projected expressions in field order, rule expressions in rule order>>` with actual names. Use the original operator names directly in the configuration so action names survive. For Gate the exact view is `PTview == <<banned, visits, visits, FewVisits>>`. The view participates in state identity, so include every variable. Keep the configured INIT, NEXT and constants, add `VIEW PTview`, omit INVARIANT and call `_run` with `None, '-view', '-dump', 'dot,actionlabels', 'graph.dot'`. Snapshot sibling revision metadata before discovery and verify the root, config at the caller and actual local dependencies through completion. Keep unrelated modules out of evidence.

- [ ] **Step 5** **Decode and validate.** Decode DOT escaping once, scan the outer tuple respecting quoted escapes, nested tuples, records, sets and functions. Store unsupported hidden values as tagged `{'tla': text}`. Validate exact tuple arity, scalar projections and Boolean rules. Check the footer, distinct nodes, initial counts, endpoint integrity, reachability and `generated_initial + raw_edge_count == generated` before deduplicating triples. Preserve TLC's action strings and allow duplicate initial choices. Convert unsupported or contradictory results to `ToolError`. Keep the existing dump reader until Task 3. Keep resource limits independent of model semantics and suggest checking the bounds and search size on timeout.

- [ ] **Step 6** **Verify.** Run `python -m pytest -q -W error tests/test_graph.py tests/test_models.py tests/test_tlc_evidence.py`. Expect all tests to pass.

- [ ] **Step 7** **Commit the tested change.**

```sh
git add -- src/pytest_tlaplus/_graph.py src/pytest_tlaplus/_tlc.py tests/gate.py tests/test_graph.py
git commit -m "Extract annotated finite graphs with full TLC state identity" -- src/pytest_tlaplus/_graph.py src/pytest_tlaplus/_tlc.py tests/gate.py tests/test_graph.py
```

### Task 2: Match whole histories and explain rejected rows (#4, #5)

**Files:**
- Create: `src/pytest_tlaplus/_matching.py`
- Modify: `src/pytest_tlaplus/contract.py`, `src/pytest_tlaplus/_tlc.py`, `src/pytest_tlaplus/__main__.py`, `src/pytest_tlaplus/_evidence.py`, `src/pytest_tlaplus/plugin.py`
- Test: `tests/test_matching.py`, `tests/test_contract.py`, `tests/test_tlc_evidence.py`, `tests/test_provenance.py`

**Interfaces:**
- Consumes: Task 1 `load` and `view_source`, `Projection.trace(rows)` and `model_profile(contract, root)`.
- Produces: `_matching.match(graph: Graph, projection: Projection, rows: Trace, required: frozenset[str], allowed: tuple[frozenset[str] | None, ...] = ()) -> Match`. `Match` stores `graph`, `layers` of state IDs, per-gap `edges` of (source, action, target), `path_count: int`, `witness` of state IDs and actions, `rejection: dict | None`. `Contract._verify` returns `Match` on success. `TraceMismatch.details` holds the rejection dictionary.

- [ ] **Step 1** **Write failing tests.** Run a marked Gate trace with `--tla-report` and a direct check requiring FewVisits. For rejection checks capture `exc.value` as `error`. Include hidden bit paths 0,2,0 and 0,2,1 with a step guard of `step < 2`, a cycle of 100 self-loops with two action names, and two candidates failing different rules. Assert exact first lines, one-based positions, no previous row on the first observation and an omitted count when six alternatives exist.

```python
# test_gate_prunes_dead_prefixes (matches for 0,1 and 0,1,0)
assert (short.path_count, long.path_count) == (2, 1)
assert {long.graph.nodes[k].values["banned"] for k in long.layers[1]} == {True}
# test_transition_rejection (0,1,5)
assert (error.observation, error.details["reason"]) == (3, "transition")
assert error.details["previous"] == {"visits": 1}
assert error.details["changed"] == ["visits"]
# test_rule_rejection (0,1,2,3)
assert (error.observation, error.details["universal_rules"]) == (4, ["FewVisits"])
# test_joint_exclusion
assert error.details["reason"] == "invariant" and error.details["universal_rules"] == []
# test_cycles_do_not_expand_histories
assert result.path_count == 2**100 and len(result.layers) == 101
# test_initial_rejection
assert error.details["reason"] == "initial" and error.details.get("previous") is None
# test_terminal_alternative_limit
assert len(error.details["alternatives"]) == 6 and "1 omitted" in str(error)
```

- [ ] **Step 2** **Confirm the failure.** Run `python -m pytest -q tests/test_matching.py`. Expect missing matcher or exception details.

- [ ] **Step 3** **Implement layered matching.** Validate all rows before launching Java. Use typed `Projection.state` keys, preserve `ToolError` for incompatible scalar kinds (retain `equality of integer` for the Boolean/integer regression) and normalize IntEnum as int. Filter initials then successors by row, allowed incoming action and required rules in that order. On first empty filter return `initial`, `transition`, `action` or `invariant`, with position, previous and rejected rows, changed fields, label, predecessor count, all legal alternatives grouped by action, candidate rule failures and their intersection. Store the label in the calling contract using the failing position. Show five distinct alternatives at most plus the omitted count in `TraceMismatch.__str__`. Preserve its first line and allow legacy construction without details.

- [ ] **Step 4** **Compute facts.** Trim edges backward from the last layer. Sum predecessor counts once per distinct edge from unit initial counts. Choose a reproducible witness by sorted serialized state contents then action, independent of TLC fingerprints. Retain all surviving alternatives for Task 7. Empty matches have count zero and no witness.

- [ ] **Step 5** **Switch contracts and CLI.** Replace `_check_trace` with `_graph.load` plus `match` under revision guards. Move `_evidence` runtime Contract imports behind `TYPE_CHECKING` with postponed annotations and import `ToolError` from `_tlc` to avoid cycles. Preserve `Contract._check_config` before and after extraction. Keep public `check` returning `None`. Update `plugin._check` to read `match.graph.dependencies`. Replace doctor’s sample wrapper with `view_source` plus parse-only references to configured Init and Next. Keep existing reserved names and reserve PTview. Remove the sample-index path and `first_mismatch`.

- [ ] **Step 6** **Migrate regression oracles.** Bound only the hidden fixture's counter. Retarget PTindex corruption to missing view data and depth corruption to the actual full graph depth. Restrict TLC subprocess monkeypatches to `tlc2.TLC` for transcript edits and to the graph-producing command for DOT edits. Preserve independent assertions for invalid summaries, missing parsing records, changed imports, tool failures and successful initial duplicates. Test that changed inputs between discovery and graph generation grant no credit.

- [ ] **Step 7** **Verify.** Run `python -m pytest -q -W error tests/test_matching.py tests/test_contract.py tests/test_delivery.py tests/test_tlc_evidence.py tests/test_provenance.py tests/test_setup.py tests/test_models.py tests/test_plugin.py`. Expect all tests to pass, including all 80 Delivery histories with exactly four legal ones.

- [ ] **Step 8** **Commit the tested change.**

```sh
git add -- src/pytest_tlaplus/_matching.py src/pytest_tlaplus/contract.py src/pytest_tlaplus/_tlc.py src/pytest_tlaplus/__main__.py src/pytest_tlaplus/_evidence.py src/pytest_tlaplus/plugin.py tests/test_matching.py tests/test_contract.py tests/test_tlc_evidence.py tests/test_provenance.py
git commit -m "Match bounded histories and diagnose the first rejected observation" -- src/pytest_tlaplus/_matching.py src/pytest_tlaplus/contract.py src/pytest_tlaplus/_tlc.py src/pytest_tlaplus/__main__.py src/pytest_tlaplus/_evidence.py src/pytest_tlaplus/plugin.py tests/test_matching.py tests/test_contract.py tests/test_tlc_evidence.py tests/test_provenance.py
```

### Task 3: Share rule-filtered reachability with coverage and replay

**Files:**
- Modify: `src/pytest_tlaplus/_graph.py`, `src/pytest_tlaplus/coverage.py`, `src/pytest_tlaplus/_tlc.py`
- Test: `tests/test_coverage.py`, `tests/test_benchmark.py`

**Interfaces:**
- Consumes: Task 1 `Graph` and `load`, existing `Inventory` and `PathWitness`.
- Produces: `_graph.permitted(graph: Graph, required: frozenset[str]) -> Graph` and the existing `explore(contract, *, steps, limit=10000, root=None) -> Inventory`.

- [ ] **Step 1** **Write failing tests.** Use two branches with identical observed rows and distinct actions, one of which violates a required rule. Repeat with no rule and with all initial states failing Healthy. Check the existing limit and replay cases.

```python
# test_filtered_reachability
assert report["actions"]["observed"] == {"Good": ["test"]}
assert report["actions"]["missing"] == []
assert {p.actions for p in unrestricted.checkpoints(rows)} == {("Bad",), ("Good",)}
# test_no_valid_initial_state
with pytest.raises(ToolError, match="Healthy"):
    explore(contract, steps=2)
```

- [ ] **Step 2** **Confirm the failure.** Run `python -m pytest -q tests/test_coverage.py -k 'filtered_reachability or no_valid_initial_state'`. Expect TLC aborting on a reachable rule violation.

- [ ] **Step 3** **Build the legal subgraph.** Traverse from legal initials, excluding every state with a required failed rule. Refuse empty legal initials with the rule names. Preserve terminals, cycles and dependencies. In `explore` use `load` and `permitted`, merging full values and derived fields for `PathWitness.states`. Retain checkpoint and schedule bounds, incomplete-inventory semantics and typed projection keys. Remove the obsolete `_tlc.Graph`, `_state`, `_decode_graph` and `dump_graph` after moving corruption tests to the shared loader. Keep Task 2's graph corruption hooks restricted to the graph-producing command.

- [ ] **Step 4** **Check timing boundaries.** Keep `measure_tlc` counting TLC searches. Assert the existing isolated five-search versus one batch search benchmark, with SANY discovery included in overall elapsed time and excluded from TLC search timing.

- [ ] **Step 5** **Verify.** Run `python -m pytest -q -W error tests/test_coverage.py tests/test_checkpoints.py tests/test_replay.py tests/test_benchmark.py tests/test_tlc_evidence.py`. Expect all tests to pass.

- [ ] **Step 6** **Commit the tested change.**

```sh
git add -- src/pytest_tlaplus/_graph.py src/pytest_tlaplus/coverage.py src/pytest_tlaplus/_tlc.py tests/test_coverage.py tests/test_benchmark.py
git commit -m "Share rule-filtered graphs across coverage checkpoints and replay" -- src/pytest_tlaplus/_graph.py src/pytest_tlaplus/coverage.py src/pytest_tlaplus/_tlc.py tests/test_coverage.py tests/test_benchmark.py
```

### Task 4: Constrain incoming actions and preserve labels in evidence (#10)

**Files:**
- Create: `src/pytest_tlaplus/_labels.py`
- Modify: `src/pytest_tlaplus/contract.py`, `src/pytest_tlaplus/_models.py`, `src/pytest_tlaplus/_recorder.py`, `src/pytest_tlaplus/plugin.py`, `src/pytest_tlaplus/_evidence.py`, `src/pytest_tlaplus/coverage.py`, `src/pytest_tlaplus/impact.py`, `docs/runtime.md`, `docs/existing-project.md`
- Test: `tests/test_labels.py`, `tests/test_impact.py`, `tests/test_provenance.py`

**Interfaces:**
- Consumes: Task 2 `match(..., allowed=...)`, Task 3 `Inventory.report_evidence`, `Recording.as_dict` and `rejection(record, profile, *, fault=None)`.
- Produces: `ActionMap = Mapping[str, Sequence[str]]`, `Labels = Sequence[str | None]`, `_labels.normalize(actions: ActionMap) -> dict[str, tuple[str, ...]]`, `_labels.resolve(actions: ActionMap, labels: Labels | None, size: int) -> tuple[frozenset[str] | None, ...]`. Append `actions` with empty default to Contract and `labels: Labels | None = None` keyword to `check` and `_verify`. `Recorder.observe(self, label: str | None = None, /, **fields: Scalar) -> None`.

- [ ] **Step 1** **Write failing tests.** Use Gate with entered mapped to Enter and reset to Reset. Run the same cases via pytester, named TOML and offline checks. Test an actual projected field called label, async watches, empty maps, unknown names, a label at index one, invalid lengths, tampered evidence and unlabeled legacy records. In the parallel door example label just Open and require imported coverage to exclude AlsoOpen.

```python
# test_only_the_labeled_step_is_restricted
rows = visits(0, 1, 0)
assert gate_model.check(rows, labels=[None, "entered", "reset"]) is None
with pytest.raises(TraceMismatch) as exc:
    gate_model.check(rows, labels=[None, "entered", "entered"])
assert (exc.value.observation, exc.value.details["reason"]) == (3, "action")
# test_labeled_import
assert coverage["actions"]["observed"] == {"Open": ["test"]}
# test_missing_or_shifted_labels (delete, shorten, move to initial, unknown)
assert assess(root, base, head, records)["decision"] == "review"
assert node in inventory.report_evidence(report)["excluded"]
# test_label_is_still_a_field
recordings = []
with recorder.execution(recordings.append):
    recorder.observe(label="start")
recording, = recordings
assert recording.rows == [{"label": "start"}] and recording.labels == [None]
```

- [ ] **Step 2** **Confirm the failure.** Run `python -m pytest -q tests/test_labels.py`. Expect unexpected `actions` argument.

- [ ] **Step 3** **Declare and capture labels.** Normalize maps to sorted unique names, rejecting empty names, empty bindings and bare strings as sequences. Resolve `None` to unconstrained positions, reject misalignment and unknown labels, then validate every declared action against the full graph before matching. Accept `[models.<name>.trace.actions]`. Reject named model configuration errors before verification. Store an aligned labels list on `_Execution` and `Recording`, resetting it with each example. Keep labels out of predicate rows and pass them through both pytest verification paths.

- [ ] **Step 4** **Bind evidence.** Add canonical action lists to model profiles and matching `[contracts.<name>.actions]` impact declarations. Export aligned labels for profiles with actions. Validate shape and membership in `_evidence.rejection` before granting Git credit, without running TLC. Preserve records lacking both when the profile has no actions. Return `(traces, excluded, labels_by_node)` from `_evidence.controls(run, profile)` and pass `labels_by_node: Mapping[str, Labels] | None = None` as a new keyword to `Inventory.report`. Filter each candidate path by its aligned action sequence before computing intersections, including short prefixes. Raise `TraceMismatch` on a validly formed sequence with no matching path in a complete inventory.

- [ ] **Step 5** **Document and exercise both entry points.** Add the native Gate example and a runnable bounded module using `INSTANCE Gate`, `at = "start"`, and separate branches for Enter and Reset assigning the next `at`. Check the same acceptance and rejection through this wrapper. Include the named TOML equivalent.

- [ ] **Step 6** **Verify.** Run `python -m pytest -q -W error tests/test_labels.py tests/test_models.py tests/test_plugin.py tests/test_impact.py tests/test_provenance.py tests/test_generated.py tests/test_coverage.py`. Expect all tests to pass.

- [ ] **Step 7** **Commit the tested change.**

```sh
git add -- src/pytest_tlaplus/_labels.py src/pytest_tlaplus/contract.py src/pytest_tlaplus/_models.py src/pytest_tlaplus/_recorder.py src/pytest_tlaplus/plugin.py src/pytest_tlaplus/_evidence.py src/pytest_tlaplus/coverage.py src/pytest_tlaplus/impact.py docs/runtime.md docs/existing-project.md tests/test_labels.py tests/test_impact.py tests/test_provenance.py
git commit -m "Bind observations to incoming actions through verification and evidence replay" -- src/pytest_tlaplus/_labels.py src/pytest_tlaplus/contract.py src/pytest_tlaplus/_models.py src/pytest_tlaplus/_recorder.py src/pytest_tlaplus/plugin.py src/pytest_tlaplus/_evidence.py src/pytest_tlaplus/coverage.py src/pytest_tlaplus/impact.py docs/runtime.md docs/existing-project.md tests/test_labels.py tests/test_impact.py tests/test_provenance.py
```

### Task 5: Match faults at the first rejected row (#6)

**Files:**
- Modify: `src/pytest_tlaplus/contract.py`, `src/pytest_tlaplus/mutations.py`, `docs/obligations.md`
- Test: `tests/test_obligations.py`, `tests/test_mutations.py`

**Interfaces:**
- Consumes: `Match.rejection`, `TraceMismatch.observation` and existing full-trace fault evidence.
- Produces: `Fault.observation: int | Callable[[Mapping[str, Scalar]], bool]` and `Fault.matches(self, index: int, rows: Trace) -> bool`. Successful fault verification returns the rejected `Match`.

- [ ] **Step 1** **Write failing tests.** Use Gate with no rule and predicate `lambda row: row['visits'] == 3`. Pair controls 0,1 and 0,1,2 with challenges 0,3 and 0,1,3. Also reject 0,5,3 even though the last row matches the predicate. Keep evidence independent. Exercise an integer beyond the trace length, a false evidence predicate, and an async or integer-returning matcher.

```python
# test_shifted_fault (both challenge positions)
assert contract.check(rows, scenario="visit", fault="jump") is None
# test_never_scan_past_first_rejection
with pytest.raises(ObligationError, match="5"):
    contract.check(visits(0, 5, 3), scenario="visit", fault="jump")
# test_wrong_numeric_index
assert "expected rejection at observation 2, got 3" in message
assert "'visits': 1" in message and "'visits': 3" in message
# test_serializable_predicate_audit (Approval drop_write)
assert (json.loads(json.dumps(record))["expected"], record["observation"]) == ("predicate", 2)
# test_absent_expected_position
assert "<absent>" in message
# test_non_boolean_matcher
with pytest.raises(ValueError, match="bool"):
    contract.check(rows, scenario="visit", fault="jump")
```

- [ ] **Step 2** **Confirm the failure.** Run `python -m pytest -q tests/test_obligations.py -k shifted_fault`. Expect positive observation number validation.

- [ ] **Step 3** **Validate the first divergence.** Keep positive non-Boolean integers. Invoke a synchronous callable once on a copy of the rejected row and require a Boolean. Reject async callables and non-Boolean results with `ValueError`. Report expected and actual rows or `<absent>` for out-of-range indices. For a false predicate include the actual row. Then require the original evidence predicate and preserve the survived-fault path.

- [ ] **Step 4** **Record mutation verdicts.** Use `_verify` once per challenge in `audit_mutations`. Record the actual first index on kills and the expected integer or literal `predicate`. Keep unsupported inputs and tool errors out of kills. Document the distinction between rejected-row selection and full-history evidence.

- [ ] **Step 5** **Verify.** Run `python -m pytest -q -W error tests/test_obligations.py tests/test_mutations.py tests/test_contract.py tests/test_generated.py`. Expect all tests to pass.

- [ ] **Step 6** **Commit the tested change.**

```sh
git add -- src/pytest_tlaplus/contract.py src/pytest_tlaplus/mutations.py docs/obligations.md tests/test_obligations.py tests/test_mutations.py
git commit -m "Support fault predicates on the first rejected row" -- src/pytest_tlaplus/contract.py src/pytest_tlaplus/mutations.py docs/obligations.md tests/test_obligations.py tests/test_mutations.py
```

### Task 6: Verify unavoidable known violations (#9)

**Files:**
- Modify: `src/pytest_tlaplus/_matching.py`, `src/pytest_tlaplus/contract.py`, `src/pytest_tlaplus/plugin.py`, `src/pytest_tlaplus/_obligations.py`, `src/pytest_tlaplus/_evidence.py`, `docs/obligations.md`
- Test: `tests/test_known_violations.py`, `tests/test_impact.py`

**Interfaces:**
- Consumes: Task 2 `Match.layers` and `Match.edges`, Task 4 aligned labels and the existing pytest `Case`.
- Produces: `Scenario.violates: str | None = None` appended after faults. `_matching.avoiding(match: Match, *, rule: str | None = None, action: str | None = None) -> tuple[str, ...] | None` returns a surviving state-ID path or `None`. `Match.kind` is `control`, `fault` or `known_violation` for successful obligations.

- [ ] **Step 1** **Write failing tests.** Run 0,1,2,3 with and without FewVisits already configured, then 0,1,2 with activation still true, invalid 0,5, false activation and a second required rule. Build a branching model with hidden histories of rule truths F,T,T and T,F,T merging at the final state. Add a T,T,T branch for the repaired case. Reject an invalid operator and a scenario declaring faults and a violation together.

```python
# test_disjoint_violation_times
assert unavoidable.check(rows, scenario="gap") is None
with pytest.raises(ObligationError, match="not unavoidable"):
    avoidable.check(rows, scenario="gap")
# test_missing_path_never_proves_a_violation
with pytest.raises(TraceMismatch):
    gate_model.check(visits(0, 5), scenario="gap")
# test_known_gap_is_not_healthy_evidence
assert "KNOWN VIOLATION" in output and "FewVisits" in output
assert result.ret == 0 and node not in report["evidence"]
assert assess(root, base, head, forged_gap)["decision"] == "review"
```

- [ ] **Step 2** **Confirm the failure.** Run `python -m pytest -q tests/test_known_violations.py`. Expect unexpected `violates` argument.

- [ ] **Step 3** **Monitor the exception.** Validate the identifier, reject faults combined with `violates`, annotate the named rule once and exclude only that rule from this scenario’s mandatory set. Require a full path and activation. In `avoiding` propagate reachable nodes through the retained edges, eliminating rule-failing nodes from the initial layer onward or excluding the named action on every edge. Keep one predecessor for reconstruction. A healthy survivor raises `ObligationError` with a counterexample available for explicit explanation.

- [ ] **Step 4** **Separate credit.** Mark only that case witnessed after a passed call and print `KNOWN VIOLATION` with scenario and rule. Never export it as verified evidence, a mutation baseline or healthy coverage. Reject incoming records declaring a violation in `_evidence.rejection`. Exercise generated cases and document that the test fails when repaired. For this task use `contract.scenario(case.scenario).violates` to classify the case in the summary. Preserve the label in Task 7's diagnostics.

- [ ] **Step 5** **Verify.** Run `python -m pytest -q -W error tests/test_known_violations.py tests/test_obligations.py tests/test_impact.py tests/test_generated.py`. Expect all tests to pass.

- [ ] **Step 6** **Commit the tested change.**

```sh
git add -- src/pytest_tlaplus/_matching.py src/pytest_tlaplus/contract.py src/pytest_tlaplus/plugin.py src/pytest_tlaplus/_obligations.py src/pytest_tlaplus/_evidence.py docs/obligations.md tests/test_known_violations.py tests/test_impact.py
git commit -m "Require every compatible execution to exhibit a declared known violation" -- src/pytest_tlaplus/_matching.py src/pytest_tlaplus/contract.py src/pytest_tlaplus/plugin.py src/pytest_tlaplus/_obligations.py src/pytest_tlaplus/_evidence.py docs/obligations.md tests/test_known_violations.py tests/test_impact.py
```

### Task 7: Publish trace explanations and failed checks (#4, #5, #21)

**Files:**
- Create: `src/pytest_tlaplus/_diagnostics.py`
- Modify: `src/pytest_tlaplus/plugin.py`, `src/pytest_tlaplus/contract.py`, `docs/runtime.md`, `docs/regression.md`
- Test: `tests/test_diagnostics.py`, `tests/test_generated.py`

**Interfaces:**
- Consumes: Tasks 2-6 `Match`, `Recording`, scenario classification, model revision profile and exception details.
- Produces: `_diagnostics.describe(result: Match | None, recording: Recording, profile: dict, *, scenario: str | None, fault: str | None, error: Exception | None, explain: bool) -> dict` and `render(record: dict) -> str`. `--tla-explain` defaults off. Report keys `diagnostics` and `failures` map node IDs to ordered lists of records.

- [ ] **Step 1** **Write failing tests.** Reproduce #21 via pytester with Door going from unlocked to locked to illegally open. Capture Gate with and without explanation, one passing challenge, a known violation and a disproving healthy witness. Parameterize malformed row values including a non-JSON object, missing jar, false activation and mismatch. Extend the shrinking test with an earlier passing example.

```python
# test_failed_check_in_report
failure, = report["failures"][node]
assert (failure["kind"], failure["observation"]) == ("TraceMismatch", 3)
assert failure["rows"] == rows and failure["changed"] == ["open"]
assert node not in report["evidence"] and report["exitstatus"] == 1
# test_opt_in_hidden_state
assert plain["path_count"] == 1 and plain["hidden_names"] == ["banned"]
assert "witness" not in plain and "hidden_values" not in plain
assert detailed["witness"]["states"][1]["banned"] is True
# test_generated_failure_drops_earlier_credit
assert NODE not in report["evidence"] and report["failures"][NODE]
# test_failure_kinds
assert failure["kind"] == expected_kind and failure["observation"] == expected_index
```

- [ ] **Step 2** **Confirm the failure.** Run `python -m pytest -q tests/test_diagnostics.py`. Expect missing `failures` key or unknown `--tla-explain`.

- [ ] **Step 3** **Serialize facts.** Implement `describe` with `verdict`, `scenario`, `fault`, `profile`, `scope`, `rows`, `labels` and the Task 2 rejection fields. Failures include `kind`, `message` and nullable `observation`. Tag unsupported values by type without calling user repr. Preserve every distinct legal alternative in JSON. On acceptance include `path_count`, `hidden_names`, sorted `possible_actions` per gap and `necessary_actions` from singleton sets. Only with explicit explanation include `witness` states and actions, per-layer `hidden_values` alternatives and their unanimous subset. Keep inferred values separate from recorded rows. Sanitize raw TLC output and exception details in ordinary diagnostics to avoid leaking hidden state. When an index or profile is unavailable use null, and give every generated attempt its one-based ordinal.

- [ ] **Step 4** **Capture both outcomes.** Snapshot recording data before callbacks. Reuse `_verify` once including the report and non-report paths. Attach the partial `Match` to mismatch and obligation errors when available. Accumulate per-item attempts in invocation order, record failures before `pytest.fail` or Hypothesis re-raise, and preserve successful fault challenges under diagnostics. Do not swallow test exceptions or credit discarded examples. Keep diagnostics outside the passed-call guard in `pytest_runtest_makereport`. Emit evidence only after the whole node passes, using the current normalized node key.

- [ ] **Step 5** **Render and export.** Render default failures with the existing first line and Task 2 detail limits. Under `--tla-explain` add successful examples, hidden choices and healthy counterexamples. Merge diagnostics and failures alongside Git assessment results in `pytest_sessionfinish` for trace reports only. Retain report exit status and scope. Document the opt-in and application-data warning.

- [ ] **Step 6** **Verify.** Run `python -m pytest -q -W error tests/test_diagnostics.py tests/test_generated.py tests/test_plugin.py tests/test_models.py tests/test_provenance.py tests/test_known_violations.py`. Expect all tests to pass.

- [ ] **Step 7** **Commit the tested change.**

```sh
git add -- src/pytest_tlaplus/_diagnostics.py src/pytest_tlaplus/plugin.py src/pytest_tlaplus/contract.py docs/runtime.md docs/regression.md tests/test_diagnostics.py tests/test_generated.py
git commit -m "Report rejected traces separately from verified evidence and explain successful paths" -- src/pytest_tlaplus/_diagnostics.py src/pytest_tlaplus/plugin.py src/pytest_tlaplus/contract.py docs/runtime.md docs/regression.md tests/test_diagnostics.py tests/test_generated.py
```

### Task 8: Summarize action coverage and verify the migration (#20)

**Files:**
- Modify: `src/pytest_tlaplus/_diagnostics.py`, `src/pytest_tlaplus/plugin.py`, `README.md`, `docs/runtime.md`, `docs/existing-project.md`, `docs/bounded-search.md`
- Test: `tests/test_action_summary.py`

**Interfaces:**
- Consumes: Task 3 `permitted`, Task 6 `avoiding` and Task 7 per-example diagnostics.
- Produces: `_diagnostics.actions(result: Match, required: frozenset[str]) -> dict` and `summarize(records: list[dict], *, partial: bool) -> list[dict]`. `action_coverage` is the ordered list of profile summaries.

- [ ] **Step 1** **Write failing tests.** Use Door's Open, Close and Lock actions with a hidden record. Run one Open control alongside an unrelated failure. Repeat with parallel actions, a required action at different positions on two paths, separate revisions, a timeout and an expected fault. Count actual `tlc2.TLC` invocations. Keep imported evidence strict.

```python
# test_door_summary_on_partial_run
assert "Door  1 of 3 actions exercised. Never: Close, Lock" in output
assert summary["observed"] == ["Open"] and summary["missing"] == ["Close", "Lock"]
assert summary["partial"] and searches == 1
with pytest.raises(ValueError, match="successful"):
    inventory.report_evidence(report)
# test_parallel_actions_are_only_possible
assert parallel["possible"] == ["AlsoOpen", "Open"] and not parallel["observed"]
# test_action_required_at_different_steps
assert "Open" in shifted["observed"]
# test_incomplete_graph_has_no_denominator
assert unavailable["status"] == "unresolved" and "total" not in unavailable
```

- [ ] **Step 2** **Confirm the failure.** Run `python -m pytest -q tests/test_action_summary.py`. Expect missing action summary.

- [ ] **Step 3** **Classify actions.** Use the permitted graph for the reachable denominator and retained edges for possible occurrences. An action is observed exactly when `avoiding(result, action=name)` returns `None`. Compute compact facts before discarding each graph. Group by model path and revision, dependencies, config and digest, ordered fields, rules and normalized action map. Aggregate only passing healthy controls with observed taking precedence over possible. List remaining reachable actions as missing and include hidden names.

- [ ] **Step 4** **Report session scope.** Retain profile availability even for rejected checks. Mark incomplete sessions partial on nonzero status, missing obligations, skips, deselection or interruption. Give unavailable graphs an unresolved reason and no counts. Omit healthy credit from failed nodes, known violations and faults. Render with `--tla-explain` and export with `--tla-report` using the same summaries, without another TLC search.

- [ ] **Step 5** **Publish migration guidance.** Explain finite reachability, cycles, an explicit `MaxVisits = 3` versus 2, widening the bound and timeout recovery. Update the graph versus isolated timing description, operator aliases, tool errors, supported hidden values and report examples. Audit the example models and remove obsolete sample-index claims from current guides.

- [ ] **Step 6** **Verify.** Run `python -m pytest -q -W error tests/test_action_summary.py tests/test_diagnostics.py tests/test_coverage.py tests/test_benchmark.py`. Expect all tests to pass.

- [ ] **Step 7** **Check the whole checkout.** Run `python -m pytest -q -W error`, `python -m pytest -q --tla-model-check`, `python -m examples.benchmark` and `python -m mkdocs build --strict`. Expect no failures, approval with two distinct states, identical 80-history verdicts with 80 versus one TLC searches, and no docs warnings.

- [ ] **Step 8** **Commit the tested change.**

```sh
git add -- src/pytest_tlaplus/_diagnostics.py src/pytest_tlaplus/plugin.py README.md docs/runtime.md docs/existing-project.md docs/bounded-search.md tests/test_action_summary.py
git commit -m "Report definite and possible action coverage from verified traces" -- src/pytest_tlaplus/_diagnostics.py src/pytest_tlaplus/plugin.py README.md docs/runtime.md docs/existing-project.md docs/bounded-search.md tests/test_action_summary.py
```

- [ ] **Step 9** **Check the committed revision.** Run `python -m pytest -q -W error --tla-base "$BASE" --tla-report "$work/impact.json"`. Require exit 0, no gaps and three approval witnesses. Run `uv build --wheel --out-dir "$work/dist"`, `uv venv "$work/consumer"`, `uv pip install --python "$work/consumer/bin/python" "$work"/dist/*.whl`, then `PATH="$work/consumer/bin:$PATH" "$work/consumer/bin/python" examples/order/verify.py`. Expect both writers witnessed and the intentional observation-4 rejection. Report exact failures or skips before handoff.
