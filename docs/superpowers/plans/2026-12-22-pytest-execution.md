# Pytest Execution and Obligation Reporting Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make serial and parallel pytest produce consistent verification outcomes, preserve diagnostics on application failures and allow explicit local exceptions without weakening CI (#7, #8, #12, #22, #23).

**Architecture:** Collect a deterministic manifest before execution, then evaluate each selected node after its full pytest lifecycle. Use a single session reducer for serial results and worker payloads. The owner applies policy once, emits diagnostics and writes the report.

**Tech Stack:** Python, pytester, pytest-xdist 3.8.0, Hypothesis, Java and TLC.

**Spec:** [Pytest execution and obligation reporting](../specs/2026-12-22-pytest-execution-design.md)

## Global Constraints

- Python 3.11+, pytest 8+, TLA+ tools 1.7.4. No new required runtime dependency.
- Keep xdist and Hypothesis optional. Test with pytest-xdist 3.8.0.
- No custom scheduler or mandatory worker grouping.
- Preserve explicit control and fault pairing, known-violation semantics, strict defaults, one final report and independent standalone checking.
- A partial run never converts a nonzero pytest exit code to zero.
- Never publish generated inputs, session keys or pairing digests. Keep hidden values behind `--tla-explain`.
- Start after the [bounded trace plan](2026-12-22-bounded-trace-diagnostics.md) is implemented. It supplies `Match`, labeled recordings, `_diagnostics`, known violations and per-example reporting. This plan does not implement the graph engine.

## Review Focus

1. A passing call followed by teardown failure loses verification credit (Task 1).
2. Opposite halves of repeated parameter values must remain two incomplete groups (Task 2).
3. A missing jar on the first generated example cannot hide a later assertion (Task 3).
4. A secondary trace error must leave the primary exception and shrink result intact (Task 4).
5. A lost worker or conflicting duplicate must never turn partial evidence into a successful run (Tasks 5 and 6).

---

## File map and verification conventions

- `src/pytest_tlaplus/_obligations.py` binds cases and captures stable identities. New `_session.py` holds the manifest, lifecycle results, pairing and final policy. `plugin.py` adapts pytest hooks and owns output.
- `_evidence.py` validates report imports. `_tlc.py` and `_graph.py` distinguish missing tools from other failures.
- `_recorder.py`, `_generated.py`, `contract.py` and `_diagnostics.py` preserve the failing execution and render its trace. New `_distributed.py` handles xdist transport only.
- Use the contributor environment, absolute `TLA2TOOLS_JAR` and example and generation extras. Record `BASE=$(git rev-parse HEAD)` before Task 1. Work from the repo root. Run each new public pytester subprocess case before editing production code. Inspect the actual outcome before implementing its fix.
- In test blocks, comments name individual tests and assertions specify their oracles. Follow `tests/test_obligations.py` for the `suite` fixture and `FAULT_TEST`, `tests/test_generated.py` for deterministic explicit examples. Use `pytester.runpytest_subprocess("-q", "--tla-report=run.json", *args)` and decode that temporary report as `report`. Keep all injected faults in temporary copies.

### Task 1: Classify each required case after teardown (#23)

**Files:**
- Create: `src/pytest_tlaplus/_session.py`
- Modify: `src/pytest_tlaplus/plugin.py`, `src/pytest_tlaplus/_obligations.py`, `docs/obligations.md`
- Test: `tests/test_obligations.py`, `tests/test_generated.py`, `tests/test_session.py`

**Interfaces:**
- Consumes: `_obligations.bind(items)`, `required(items)`, `case_for(item, marker, contract)`, `Match.kind` and the first plan's evidence, diagnostic and action facts.
- Produces: `_session.collect(items: Sequence[pytest.Item]) -> Manifest`, `record(run: Run, item: pytest.Item, report: pytest.TestReport) -> None`, `finish(run: Run, *, exitstatus: int) -> Verdict`. `Run` holds a `Manifest` and a list of `Outcome` records. `Verdict` exposes `exitstatus: int`, `report: dict` and `lines: list[str]`.

- [ ] **Step 1** **Write failing tests.** In one module select an application failure, a rejected trace, a user skip and a healthy scenario, deselect a fifth. Separately inject setup and teardown failures, expected failure, both XPASS modes and a known violation. Use plain and named skipped traces to check the boundary of the obligation counts.

```python
# test_distinct_reasons_in_order
assert [o["status"] for o in report["obligations"]] == [
    "FAILED", "FAILED", "SKIPPED", "PASS", "NOT SELECTED"]
assert report["obligations"][-1]["nodeid"] is None
assert (report["verified"], report["required"], report["complete"]) == (1, 5, False)
# test_teardown_failure_revokes_credit
assert report["obligations"][0]["status"] == "FAILED"
assert node not in report["evidence"] and report["exitstatus"] == 1
# test_known_violation_is_credit_only_for_its_scenario
assert known["obligations"][0]["status"] == "KNOWN VIOLATION"
assert known["verified"] == 1 and not known["evidence"]
# test_xfail_cases (expected, strict XPASS, non-strict XPASS)
assert statuses == ["SKIPPED", "FAILED", "MISSING"]
# test_plain_skip_is_not_an_obligation
assert report["obligations"] == [] and report["exitstatus"] == 0
```

- [ ] **Step 2** **Confirm the failure.** Run `python -m pytest -q tests/test_session.py`. Expect absent `obligations` or undifferentiated MISSING output.

- [ ] **Step 3** **Capture the manifest.** In `_obligations.bind` stash each original pytest node ID before group suffixes, plus its invocation-relative evidence key. Include plain marked nodes, named models and standalone profiles in selected work. In `collect` after filtering, group selected IDs by local contract identity, then serialize each group as its sorted original IDs. Use the ordered sibling ID tuple, scenario and variant index for case identity. Retain known IDs on unselected siblings and null IDs for synthetic absent scenarios. Keep manifest order and skip collection-only accounting. Capture original IDs for all marked items at the start of `pytest_collection_modifyitems` before xdist rewrites them, retaining the IDs already recorded during binding for deselected siblings.

- [ ] **Step 4** **Record lifecycle outcomes.** Accumulate setup, call and teardown from finalized `pytest_runtest_makereport` results. Keep status, reason, `wasxfail`, original ID, verification kind, normalized profile, staged evidence, failure diagnostics, action facts and standalone results. Defer all credit until teardown succeeds. Preserve serial generated input comparisons until Task 5. A skipped setup needs no call. Do not include observations from teardown.

- [ ] **Step 5** **Finalize once.** In `finish` use FAILED before SKIPPED before a verified PASS or KNOWN VIOLATION. Treat unselected entries as NOT SELECTED, untrusted results or non-strict XPASS as MISSING, and interrupted cases as incomplete. Only successful healthy controls contribute action coverage. Export only eligible verified control or fault records. Count only scenario cases, credit known violations to their own case and preserve their rule name. Before Task 5 keep generated counters on provisional cases only for local comparison, independent of final credit. Upgrade exit 0 to 1 for unmet obligations. Preserve the original status for ordinary skips and an empty obligation set. Keep other pytest exits, independent standalone scope, Git gaps and the final report exit status consistent. For standalone runs use the same three-phase accounting for final `models`, without creating scenario obligations. Leave `complete` false for failed or unverified selected work, including a skipped plain trace.

- [ ] **Step 6** **Replace old summaries.** Render `obligations` as ordered objects with `nodeid`, `model`, `scenario`, `fault`, `status`, `reason`. Add `verified`, `required` and `complete`. Print `Verification incomplete: 1 of 5 obligations verified` for the example. Update old MISSING assertions to distinguish failed challenges, user skips and deselection, preserving node IDs, reasons and exact success counts. Document these statuses.

- [ ] **Step 7** **Verify.** Run `python -m pytest -q -W error tests/test_session.py tests/test_obligations.py tests/test_generated.py tests/test_impact.py tests/test_models.py tests/test_known_violations.py`. Expect all tests to pass.

- [ ] **Step 8** **Commit the tested change.**

```sh
git add -- src/pytest_tlaplus/_session.py src/pytest_tlaplus/plugin.py src/pytest_tlaplus/_obligations.py docs/obligations.md tests/test_obligations.py tests/test_generated.py tests/test_session.py
git commit -m "Classify verification outcomes across all pytest phases" -- src/pytest_tlaplus/_session.py src/pytest_tlaplus/plugin.py src/pytest_tlaplus/_obligations.py docs/obligations.md tests/test_obligations.py tests/test_generated.py tests/test_session.py
```

### Task 2: Allow local selection without granting missing credit (#8)

**Files:**
- Modify: `src/pytest_tlaplus/_session.py`, `src/pytest_tlaplus/plugin.py`, `src/pytest_tlaplus/_evidence.py`, `docs/obligations.md`, `docs/regression.md`
- Test: `tests/test_obligations.py`, `tests/test_generated.py`, `tests/test_provenance.py`, `tests/test_impact.py`

**Interfaces:**
- Consumes: Task 1 `finish`, the existing `_evidence.controls(run, profile)` and `impact.assess(root, base, head, evidence)`.
- Produces: `_session.Policy(partial: bool = False, skip_missing_tools: bool = False)` and `finish(run: Run, *, exitstatus: int, policy: Policy) -> Verdict`. `--tla-partial` sets `partial`.

- [ ] **Step 1** **Write failing tests.** Run a selected control alone under both policies. Repeat with a generated control, a genuine skip, an assertion failure, no tests, `--collect-only` and a Git inventory requiring the missing fault. Use DUPLICATE_INPUTS with the first control and second fault by node ID.

```python
# test_control_only_policy
assert (strict.ret, partial.ret) == (1, 0)
assert report["verified"] == 1 and report["required"] == 2
assert not report["complete"] and list(report["evidence"]) == [control]
# test_opposite_halves_remain_incomplete
assert {o["nodeid"] for o in report["obligations"] if o["status"] == "NOT SELECTED"} == {
    "test_obligations.py::test_approve[control-second]",
    "test_obligations.py::test_approve[lose_decision-first]"}
# test_partial_import_is_rejected
with pytest.raises(ValueError, match="incomplete"):
    inventory.report_evidence(report)
# test_partial_does_not_waive_impact
assert report["decision"] == "review" and report["exitstatus"] == 1
# test_empty_and_collection_only_selection
assert (empty.ret, collection.ret) == (5, 0)
assert "TLA+ obligations" not in collection.stdout.str()
# test_generated_control_alone
assert generated.ret == 0 and len(generated_report["evidence"][control]["examples"]) == 2
```

- [ ] **Step 2** **Confirm the failure.** Run `python -m pytest -q tests/test_obligations.py -k control_only_policy`. Expect unrecognized `--tla-partial`.

- [ ] **Step 3** **Apply selection policy.** Register the flag in `pytest_addoption`. Excuse only NOT SELECTED when calculating exit status. Keep those cases visible, retain individual valid results and mark coverage partial. A complete selected parameter group requires no other parameter groups. Always pass the actual trusted evidence to `assess` and retain every gap. Do not suppress pytest exit 5 or create obligations on collection-only runs.

- [ ] **Step 4** **Guard imports.** In `controls` check the existing successful-exit requirement first, then reject explicit `complete` values other than `True`. Accept legacy successful reports lacking the field. Distinguish the completeness of activated cases from coverage of unselected code. Document local and CI invocations.

- [ ] **Step 5** **Verify.** Run `python -m pytest -q -W error tests/test_obligations.py tests/test_generated.py tests/test_provenance.py tests/test_impact.py tests/test_session.py`. Expect all tests to pass.

- [ ] **Step 6** **Commit the tested change.**

```sh
git add -- src/pytest_tlaplus/_session.py src/pytest_tlaplus/plugin.py src/pytest_tlaplus/_evidence.py docs/obligations.md docs/regression.md tests/test_obligations.py tests/test_generated.py tests/test_provenance.py tests/test_impact.py
git commit -m "Allow partial selection while preserving strict evidence requirements" -- src/pytest_tlaplus/_session.py src/pytest_tlaplus/plugin.py src/pytest_tlaplus/_evidence.py docs/obligations.md docs/regression.md tests/test_obligations.py tests/test_generated.py tests/test_provenance.py tests/test_impact.py
```

### Task 3: Opt into missing-tool skips without masking failures (#12)

**Files:**
- Modify: `src/pytest_tlaplus/_tlc.py`, `src/pytest_tlaplus/_graph.py`, `src/pytest_tlaplus/_session.py`, `src/pytest_tlaplus/plugin.py`, `docs/runtime.md`
- Test: `tests/test_missing_tools.py`, `tests/test_generated.py`, `tests/test_models.py`

**Interfaces:**
- Consumes: Task 2 `Policy`, `_tlc.ToolError`, the shared Java and jar resolver, `ModelCheck.runtest` and the per-recording pytest check.
- Produces: `_tlc.MissingTool(ToolError)`, `_session.policy(config: pytest.Config) -> Policy` and `Outcome.missing_tool: bool` set only for plugin-issued skips.

- [ ] **Step 1** **Write failing tests.** Remove TLA2TOOLS_JAR, use a nonexistent jar and remove Java from PATH. Run one selected control with a deselected sibling in all four flag combinations. Test an ini default and its CI override. In explicit Hypothesis order, have a missing tool on the first execution and an assertion on the second. Check a user skip with identical text, a broken jar, invalid model, permission error and timeout.

```python
# test_independent_flags (partial, skip_missing_tools)
assert exits == {(False, False): 1, (True, False): 1, (False, True): 1, (True, True): 0}
assert not report["complete"] and not report["evidence"]
# test_skip_ini_and_override (all variants selected)
assert (ini_run.ret, override.ret, user_skip.ret) == (0, 1, 1)
# test_later_generated_assertion_wins
result.assert_outcomes(failed=1)
assert "later assertion" in result.stdout.str() and not report["evidence"]
# test_standalone_missing_java
assert report["models"]["order"]["status"] == "skipped"
# test_other_tool_failures_stay_failures
assert result.ret == 1 and "ToolError" in result.stdout.str()
```

- [ ] **Step 2** **Confirm the failure.** Run `python -m pytest -q tests/test_missing_tools.py`. Expect unknown flag or missing-tool failure instead of a skip.

- [ ] **Step 3** **Classify absence precisely.** Raise `MissingTool` for an unset or absent jar and an absent Java executable in discovery, graph and standalone searches. Use filesystem exceptions to distinguish missing paths from denied access. Preserve actionable text and public `ToolError` behavior for strict mode. Keep present but invalid jars, unsupported versions, invalid configs, timeouts and non-executable Java as hard errors. Leave `doctor` and `Contract.check` strict.

- [ ] **Step 4** **Defer the skip.** Register `--tla-skip-missing-tools` and Boolean ini `tla_skip_missing_tools` default false. Use CLI OR ini, with `-o tla_skip_missing_tools=false` overriding the ini setting. On eligible absence, remember the tool reason after input validation. Let all remaining application examples run, validate their shapes and propagate failures normally. Only after a successful body or generated call issue `pytest.skip` with the reason. Discard all evidence for that node. Mark skipped standalone models explicitly. Preserve the `ToolError` name on strict pytest failures for compatibility.

- [ ] **Step 5** **Apply the skip policy.** Excuse SKIPPED only with the typed plugin marker and enabled option. Mark missing-tool skips incomplete, including plain traces and standalone profiles. Do not waive Git gaps or other required skips. Document both local opt-ins and CI overrides.

- [ ] **Step 6** **Verify.** Run `python -m pytest -q -W error tests/test_missing_tools.py tests/test_generated.py tests/test_models.py tests/test_setup.py tests/test_contract.py tests/test_impact.py`. Expect all tests to pass.

- [ ] **Step 7** **Commit the tested change.**

```sh
git add -- src/pytest_tlaplus/_tlc.py src/pytest_tlaplus/_graph.py src/pytest_tlaplus/_session.py src/pytest_tlaplus/plugin.py docs/runtime.md tests/test_missing_tools.py tests/test_generated.py tests/test_models.py
git commit -m "Defer optional missing-tool skips until application checks finish" -- src/pytest_tlaplus/_tlc.py src/pytest_tlaplus/_graph.py src/pytest_tlaplus/_session.py src/pytest_tlaplus/plugin.py docs/runtime.md tests/test_missing_tools.py tests/test_generated.py tests/test_models.py
```

### Task 4: Diagnose the failing application execution (#22)

**Files:**
- Modify: `src/pytest_tlaplus/_recorder.py`, `src/pytest_tlaplus/_generated.py`, `src/pytest_tlaplus/contract.py`, `src/pytest_tlaplus/_diagnostics.py`, `src/pytest_tlaplus/plugin.py`, `docs/runtime.md`
- Test: `tests/test_failed_body.py`, `tests/test_generated.py`, `tests/test_plugin.py`

**Interfaces:**
- Consumes: `Recorder.execution(on_success)`, first plan's `Recording`, `Match`, `_matching.match`, `_diagnostics.describe` and `render`, Task 1 staged outcomes.
- Produces: `Recorder.execution(self, on_success: Callable[[Recording], None], *, on_error: Callable[[Recording, BaseException], None] | None = None) -> Iterator[None]` under `@contextmanager`. `Contract._match(self, observations: Trace, *, labels: Labels | None, monitor: str | None) -> Match`. `_diagnostics.prefix(contract: Contract, recording: Recording, *, scenario: str | None, explain: bool) -> dict`.

- [ ] **Step 1** **Write failing tests.** In pytester define Door with open and locked initially false, Lock setting locked only while closed, and Open requiring unlocked. Observe closed/unlocked, closed/locked, open/locked, then fail `assert 'closed' == 'open'`. Repeat with a legal prefix, zero or one observation, invalid fields, missing Java and a `pytest.fail` inside a fault case. Count TLC searches by wrapping only commands containing `tlc2.TLC`. For the shrinking case use `st.integers(5, 9)` with deadline disabled and a final `assert payload < 7`, observing the payload in a bounded model. For the unavailable case parameterize lengths zero and one.

```python
# test_application_failure_keeps_first_divergence
failure, = report["failures"][node]
assert failure["kind"] == "AssertionError" and failure["trace"]["observation"] == 3
assert "TLA+ trace" in output and "AssertionError" in output
assert node not in report["evidence"] and searches == 1
# test_prefix_without_verdict
assert failure["trace"]["verdict"] == "unavailable" and searches == 0
# test_secondary_tool_error_cannot_skip_assertion
assert failure["kind"] == "AssertionError" and failure["trace"]["kind"] == "ToolError"
assert result.ret == 1
# test_shrunk_application_failure
assert "payload=7" in output and failure["trace"]["rows"] == minimal_rows
# test_existing_mismatch_checked_once
assert searches == 1
# test_legal_prefix_is_information_only
assert failure["trace"]["verdict"] == "matched" and failure["trace"]["count"] == 2
assert result.ret == 1 and not report["evidence"]
```

- [ ] **Step 2** **Confirm the failure.** Run `python -m pytest -q tests/test_failed_body.py`. Expect no secondary trace section or failed-body entry.

- [ ] **Step 3** **Capture the failing call.** Snapshot rows, labels and writers at the body boundary before `close`, restore watches on all paths and re-raise unchanged. Keep the normal verification callback outside the body exception handler. Pass the new keyword-only `on_error` callback through `_generated.examples(item, recorder, check, *, pair, on_error=None)` into each generated execution and the plain call wrapper. Associate snapshots with the actual exception object, including exception-group leaves, in process memory only. Do not invoke Java during shrinking of application exceptions.

- [ ] **Step 4** **Separate matching from obligations.** Extract `_match` from `_verify` without changing its successful path. A monitor removes only the named known-gap rule from mandatory filters. In `prefix`, skip verification for fewer than two rows, report the number recorded and return `unavailable`. For other rows call `_match` once and return `matched` with count, `rejected` with first divergence or `unavailable` with error kind and reason. Never evaluate activation, pairing or fault evidence here.

- [ ] **Step 5** **Attach the final diagnostic.** On a genuinely failed call report, associate the final exception with its snapshot and append `('TLA+ trace', text)` to `report.sections`. Handle `pytest.fail`, final shrunk examples and multiple distinct final exceptions in report order. Ignore discarded examples, skips, xfail control flow, interrupts and setup or teardown failures. A diagnostic exception must leave pytest’s original traceback intact. Add the primary `kind` and `message` and nested `trace` in `failures`. No evidence, duplicate checks or hidden-value disclosure. Document automatic failed-body checks. Release exception references once the report is finalized and never serialize exception objects.

- [ ] **Step 6** **Verify.** Run `python -m pytest -q -W error tests/test_failed_body.py tests/test_generated.py tests/test_plugin.py tests/test_diagnostics.py tests/test_missing_tools.py`. Expect all tests to pass.

- [ ] **Step 7** **Commit the tested change.**

```sh
git add -- src/pytest_tlaplus/_recorder.py src/pytest_tlaplus/_generated.py src/pytest_tlaplus/contract.py src/pytest_tlaplus/_diagnostics.py src/pytest_tlaplus/plugin.py docs/runtime.md tests/test_failed_body.py tests/test_generated.py tests/test_plugin.py
git commit -m "Preserve the application failure and diagnose its recorded prefix" -- src/pytest_tlaplus/_recorder.py src/pytest_tlaplus/_generated.py src/pytest_tlaplus/contract.py src/pytest_tlaplus/_diagnostics.py src/pytest_tlaplus/plugin.py docs/runtime.md tests/test_failed_body.py tests/test_generated.py tests/test_plugin.py
```

### Task 5: Aggregate complete manifests and pair generated inputs independently of worker order

**Files:**
- Modify: `src/pytest_tlaplus/_session.py`, `src/pytest_tlaplus/_generated.py`, `src/pytest_tlaplus/_obligations.py`, `src/pytest_tlaplus/plugin.py`
- Test: `tests/test_session.py`, `tests/test_generated.py`

**Interfaces:**
- Consumes: Tasks 1-4 `Manifest`, `Run`, `Outcome`, `Verdict`, `Policy` and existing `_generated._key(value)` typed equality.
- Produces: `_generated.input_digest(key: bytes, arguments: dict) -> str`, `_session.encode(run: Run) -> str`, `_session.merge(payloads: Sequence[str], *, lost: Sequence[str]) -> Run`. `Outcome.inputs: dict[str, int] | None` holds ephemeral per-node counts. `Run.errors: list[str]` holds integrity failures.

- [ ] **Step 1** **Write failing tests.** Split actual serial fixtures into two simulated worker payloads sharing the manifest, then swap arrival order. Repeat with different generated multisets, repeated typed values, different revisions, lost worker, bad version, malformed data, extra node, duplicate execution and missing selected node. Compare report output against serial. Include an empty manifest and one selected generated control under partial policy.

```python
# test_collection_order_wins
assert finish(forward, exitstatus=0, policy=strict).report == finish(reverse, exitstatus=0, policy=strict).report
# test_typed_inputs_are_distinct
assert len({input_digest(key, {"x": x}) for x in (True, 1, "1", b"1")}) == 4
# test_mismatched_draws_with_same_set (7,7,8 versus 7,8,8)
assert verdict.exitstatus == 1 and not verdict.report["evidence"]
assert all(o["status"] == "FAILED" for o in verdict.report["obligations"])
# test_untrusted_transport (including partial mode)
assert verdict.exitstatus == 1 and not verdict.report["complete"]
assert suspect_node not in verdict.report["evidence"]
# test_interruption_wins
assert finish(lost_run, exitstatus=2, policy=partial).exitstatus == 2
# test_ordinary_missing_worker_result
assert plain_lost.exitstatus == 1 and not plain_lost.report["evidence"]
# test_no_tla_work
assert empty_run.exitstatus == 0
```

- [ ] **Step 2** **Confirm the failure.** Run `python -m pytest -q tests/test_session.py -k 'collection_order_wins or untrusted_transport'`. Expect missing merge or payload interfaces.

- [ ] **Step 3** **Replace local comparison.** Create a fresh 32-byte session secret with `secrets.token_bytes(32)` on the owner. Workers must reuse the supplied session key. Serialize `_key` recursively with explicit type names, bytes as hex and ordered pairs for dictionaries, using compact JSON bytes. Use standard-library `hmac.digest(key, data, 'sha256').hex()` on the argument snapshot taken before mutation. Retain multiplicity only for completed verified examples. Do not include fixtures, self or discarded attempts. Replace `_obligations.pair_inputs` with a comparison in `finish` shared by serial and distributed runs.

- [ ] **Step 4** **Validate and merge.** Encode version 1 JSON containing the full manifest and only the worker's own outcomes. Require well-formed IDs, phase records, classifications, revision profiles and positive counts. Reject incompatible versions, inconsistent declarations, conflicting model or import hashes, unexpected nodes and duplicate outcomes. Preserve collected order. With no trustworthy manifest, grant no evidence and surface the reason. With a trustworthy manifest, mark unaccounted selected nodes MISSING, report loss and remove untrusted records. If all available manifests are empty and no TLA+ work is indicated, leave pytest's verdict alone. For serialized phase data use only JSON primitives. Validate `run.errors` before consuming evidence, keep each rejected payload's diagnostics separate from trusted rows and do not include internal pairing counts in the public report.

- [ ] **Step 5** **Enforce group integrity.** Compare counters across all successfully verified generated siblings before emitting any credit. If two differ mark the group FAILED, print `Control and fault covered different generated inputs`, exclude its evidence and coverage, and retain other diagnostics. For a single successful sibling apply only the actual absent sibling statuses. Fail affected sessions on transport errors even in partial mode. Test that no key, digest, or raw input distinct from the recorded projection occurs in public output.

- [ ] **Step 6** **Verify.** Run `python -m pytest -q -W error tests/test_session.py tests/test_generated.py tests/test_obligations.py tests/test_provenance.py`. Expect all tests to pass.

- [ ] **Step 7** **Commit the tested change.**

```sh
git add -- src/pytest_tlaplus/_session.py src/pytest_tlaplus/_generated.py src/pytest_tlaplus/_obligations.py src/pytest_tlaplus/plugin.py tests/test_session.py tests/test_generated.py
git commit -m "Validate distributed results and compare generated cases at session finish" -- src/pytest_tlaplus/_session.py src/pytest_tlaplus/_generated.py src/pytest_tlaplus/_obligations.py src/pytest_tlaplus/plugin.py tests/test_session.py tests/test_generated.py
```

### Task 6: Run xdist with one controller-owned report (#7)

**Files:**
- Create: `src/pytest_tlaplus/_distributed.py`
- Modify: `src/pytest_tlaplus/plugin.py`, `src/pytest_tlaplus/_obligations.py`, `docs/obligations.md`, `docs/regression.md`, `.github/workflows/tests.yml`
- Test: `tests/test_xdist.py`

**Interfaces:**
- Consumes: Task 5 `encode`, `merge`, `Run.errors`, the session key and `finish`, plus `assess` and `_diagnostics.summarize`.
- Produces: `_distributed.is_worker(config: pytest.Config) -> bool`, `is_controller(config: pytest.Config) -> bool`, `publish(config: pytest.Config, run: Run) -> None`, `receive(config: pytest.Config) -> Run`. Optional `pytest_configure_node(node)` and `pytest_testnodedown(node, error)` hooks.

- [ ] **Step 1** **Write failing tests.** Install `pytest-xdist==3.8.0` in an isolated contributor test environment, then use `pytest.importorskip('xdist')` in the dedicated module. Copy `test_decision_audit.py` and Approval.tla plus an unrelated test. Run `-n 2 -k unrelated` without Java. Separately copy `test_approval.py` twice as `test_approval.py` and `test_second.py`. Verify two entries with real TLC. Use per-worker ID logs in temporary fixtures to prove a control and fault were actually split. Compare serial against `-n 0`, `-n 2`, capped `-n auto`, and `--dist=loadgroup` including suffixes. Set `PYTEST_XDIST_AUTO_NUM_WORKERS=2` before `-n auto`. Keep the plain-test report comparison separate from the three-case scenario fixture. Exercise `--dist=each` with two workers and a plain trace as the duplicate case.

```python
# test_scenarios_do_not_block_unrelated
unrelated.assert_outcomes(passed=1)
assert unrelated.ret == 0
# test_plain_and_scenario_evidence
assert set(plain["evidence"]) == {"test_approval.py::test_approve", "test_second.py::test_approve"}
assert parallel == serial and parallel["verified"] == parallel["required"] == 3
assert len(writer_pids) == 1 and writer_pids == {controller_pid}
# test_distributed_failure_and_selection
assert mismatch["exitstatus"] == 1 and not mismatch["evidence"]
assert partial["exitstatus"] == 0 and partial["complete"] is False
# test_worker_loss_and_duplicate_execution
assert crashed.ret != 0 and duplicate.ret != 0
assert not duplicate_report["complete"] and not duplicate_report["evidence"]
# test_standalone_report
assert standalone["models"]["approval"]["distinct"] == 2 and not standalone["evidence"]
# test_verified_cases_split_across_workers
assert len(set(worker_by_variant.values())) == 2
assert parallel["complete"] and parallel["exitstatus"] == 0
# test_git_assessment_runs_only_on_controller
assert assess_pids == [controller_pid] and git_report["decision"] == "review"
```

- [ ] **Step 2** **Confirm the failure.** Run `python -m pytest -q tests/test_xdist.py -k 'unrelated or plain_and_scenario'`. Expect worker collection errors and an empty parallel evidence dictionary.

- [ ] **Step 3** **Connect optional hooks.** Register the internal transport plugin once per config with optional hooks. Detect a live controller via `config.pluginmanager.hasplugin('dsession')`, workers via `workerinput`, and treat `-n 0` as serial. Pass the shared secret via `node.workerinput['pytest_tlaplus_key']` before worker collection. Remove the worker UsageError from `_obligations.parametrize`. Let xdist own controller collection, including `--tla-model-check`. Keep file collection and scenario expansion on workers and the serial path.

- [ ] **Step 4** **Transfer outcomes.** On worker session finish publish `encode(run)` under `config.workeroutput['pytest_tlaplus']` before xdist sends it. Return before any local gate, report write, summary or Git assessment. On controller node shutdown collect each payload once, tracking crashes, missing or invalid payloads and restart IDs. Merge at owner session finish. For repeated executions including `--dist=each`, fail affected verification explicitly and retain unrelated test results. Use a temporary subprocess fixture with `--max-worker-restart=0` for the lost-worker case. A worker emits a manifest even if it executes no tests. Bypass workers and missing-result accounting for collection-only runs.

- [ ] **Step 5** **Verify one owner.** Run `finish` once, assess the committed inventory once, render and write exactly one report with final status. Instrument report writes in the test subprocess. Compare selection, setup and teardown failures, generated mismatches, known gaps, skipped tools, Git gaps and standalone profiles across modes. Use `PYTEST_XDIST_AUTO_NUM_WORKERS=2` for auto tests. Assert collection-only runs have no obligation section. Document scheduler limits and partial reports.

- [ ] **Step 6** **Exercise both dependency sets.** In `.github/workflows/tests.yml` keep the main full-suite run without xdist. Add a second full warnings-as-errors run with `pytest-xdist==3.8.0` installed after the coverage run, without overwriting coverage.xml. Install xdist before the second invocation with `python -m pip install pytest-xdist==3.8.0`. Run the suite itself serially so only the integration subprocesses intentionally distribute work. Add `-W error` to both invocations.

- [ ] **Step 7** **Verify.** Run `python -m pytest -q -W error tests/test_xdist.py tests/test_session.py tests/test_generated.py tests/test_models.py tests/test_impact.py`. Expect all tests to pass.

- [ ] **Step 8** **Check both environments.** With an absolute jar path run `python -m pytest -q -W error` in each contributor environment, first without xdist and then with 3.8.0 installed. The dedicated xdist module skips only in the first. Run `python -m mkdocs build --strict` and expect no warnings. In the xdist environment run `python -m pytest -q -n 2 --tla-model-check` and expect approval with two distinct states.

- [ ] **Step 9** **Commit the tested change.**

```sh
git add -- src/pytest_tlaplus/_distributed.py src/pytest_tlaplus/plugin.py src/pytest_tlaplus/_obligations.py docs/obligations.md docs/regression.md .github/workflows/tests.yml tests/test_xdist.py
git commit -m "Aggregate pytest verification on the xdist controller and exercise both environments" -- src/pytest_tlaplus/_distributed.py src/pytest_tlaplus/plugin.py src/pytest_tlaplus/_obligations.py docs/obligations.md docs/regression.md .github/workflows/tests.yml tests/test_xdist.py
```

- [ ] **Step 10** **Verify the committed change.** Run `python -m pytest -q -W error -n 2 examples/test_decision_audit.py --tla-base "$BASE" --tla-report "$(mktemp)"` in the xdist environment. Require exit 0 and three verified obligations. If the committed inventory changes, check its required nodes and retain the impact gate.
