# Pytest execution and obligation reporting

This design covers [#7](https://github.com/AndyHsiungDev/pytest-tlaplus/issues/7),
[#8](https://github.com/AndyHsiungDev/pytest-tlaplus/issues/8),
[#12](https://github.com/AndyHsiungDev/pytest-tlaplus/issues/12),
[#22](https://github.com/AndyHsiungDev/pytest-tlaplus/issues/22) and
[#23](https://github.com/AndyHsiungDev/pytest-tlaplus/issues/23).
It builds on the [bounded trace design](2026-12-22-bounded-trace-diagnostics-design.md)
and its [implementation plan](../plans/2026-12-22-bounded-trace-diagnostics.md).
The first project defines trace verdicts. This project determines which
executions earn credit and who issues the session verdict.

## Intent and constraints

Teams should be able to keep their usual parallel pytest command, select
one scenario locally and understand why a run is incomplete. CI must still
catch missing checks. An application failure should show the first illegal
step when the recorded history reveals one.

The current plugin raises during worker collection, before pytest can
filter unrelated tests. In a temporary copy of the approval example,
`pytest -n 2 -k unrelated` produced two collection errors. The serial run
passed the unrelated test. Selecting only a healthy control gave one pass
and exit 1. An assertion, a skip and deselected siblings all printed
`MISSING`. The assertion discarded an illegal trace. With two copies of
the plain approval test, both serial and parallel pytest passed twice.
The serial JSON report contained two evidence entries. The parallel one
contained zero. The aggregation fix must cover ordinary marked tests too.

- Python 3.11+, pytest 8+, TLA+ tools 1.7.4. No new required runtime dependency.
- Keep xdist and Hypothesis optional. Test with pytest-xdist 3.8.0.
- Preserve explicit control and fault pairing, known-violation semantics,
  strict defaults, one final report and independent standalone checking.
- Leave graph extraction, configurable timeouts, typing and parser messages
  to their own projects. No custom scheduler or mandatory worker grouping.

## Approaches

Andy chose controller aggregation and automatic trace checks on test-body
failures. The following details are proposed implementation decisions.

| Parallel design | Consequence |
| --- | --- |
| Fail only scenario cases on workers | Unrelated tests run, but users still need a separate serial verification job. |
| Assign each group to one worker | Local pairing is simpler. Users have to change scheduling and large groups limit parallelism. |
| **Aggregate on the controller** | Normal scheduling works. Workers must agree on case identities and send enough data to verify pairs and detect loss. |

Restricting failed-body checks to `--tla-explain` would save a graph search
on failures. Automatic checks preserve the original failing execution even
when it cannot be reproduced. Explicit explanation still controls disclosure
of hidden values.

## One session verdict

Use the same aggregation logic in serial pytest and on the xdist controller.
Workers collect, execute and verify locally. Only the session owner decides
completeness, compares generated inputs across cases, runs Git impact
assessment, renders the summary and writes the JSON destination. Workers
never write that file or fail a session because another worker ran a sibling.
Unmarked tests need no Java, TLC or model.

1. Bind variants before pytest selection. Keep the existing per-contract
   object grouping within each process. After selection, represent a contract
   group by the sorted original selected node IDs bound to that object.
   Identify a sibling group by the ordered original node IDs of its control
   and faults, preserving repeated parameter positions. Include scenario,
   fault, variant order and selection state. For absent scenarios synthesize
   one required entry per variant with no selected node. Preserve original
   IDs before xdist appends grouping suffixes, and use the existing
   invocation-relative names for evidence. Never send Python object IDs.
2. Each worker sends a versioned manifest of the required cases, selected
   marked nodes and standalone profiles, plus outcomes for work it actually
   performed. Use xdist's worker output and optional controller hooks.
   Include setup, call and teardown status, skip reason, case classification,
   revision profile, requested evidence and compact diagnostics or coverage
   facts as needed. Use serializable values only. Keep graphs, Python
   predicates and raw generated arguments local to the worker.
3. Verify matching manifests, unique outcomes and compatible model revisions
   for the same contract. Deduplicate identical declarations across workers,
   never independent executions. Process cases in collection order regardless
   of completion order. Send only type-tagged, deterministic digests and
   multiplicities of generated inputs for pairing, with a fresh shared session
   key. Preserve existing typed input equality and occurrence counts. Never
   publish keys or digests. A mismatch fails the group and excludes its
   records from evidence and coverage even if individual calls passed.
   Compare every pair of successfully verified siblings. A sibling that
   did not run has no inputs to compare. In that case use the missing
   sibling's own status to decide the gate. Never infer a successful pair.
4. A lost worker, malformed payload, inconsistent manifest, conflicting
   duplicate or unaccounted selected case cannot produce a complete verdict.
   Preserve pytest's original failure or interruption. If pytest otherwise
   succeeded, fail an affected verification session. Explain the affected
   cases and retain available diagnostics. Exclude untrusted results.
   A lost worker cannot be excused by partial mode. Do not impose a TLA+
   failure on a run with no selected TLA+ work.

Support serial, `-n 0`, `-n 2`, `-n auto` and normal schedulers that assign
each selected node once, including loadgroup. Repeated independent executions
of the same node, including `--dist=each`, need a separate evidence identity.
For now report duplicate TLA+ executions as unresolved, leaving unrelated
tests runnable. Collection-only runs do no verification or completeness
accounting. A contract with no selected binding remains undiscoverable.

## Status and exit policy

Keep the current activation rules. Selecting one variant requires every
sibling for that particular parameter position plus the other declared
scenarios of the same contract. Selecting one complete parameter group does
not activate entirely unselected parameter groups. A required case has
exactly one final status.

Only declared scenarios enter the obligation counts. Ordinary marked
tests and named models still contribute verified traces and diagnostics.
A normal skip or expected failure on one of these tests follows pytest's
exit policy and earns no evidence. Missing results from a worker are a
transport failure even for plain marked tests.

| Terminal status | Meaning |
| --- | --- |
| PASS | A verified control or expected fault with a successful test lifecycle. |
| KNOWN VIOLATION | The declared unavoidable violation was demonstrated. It satisfies only its own case. |
| FAILED | A setup, call, check, pairing or teardown failure. |
| SKIPPED | Pytest skipped the case, including expected failures or an explicitly allowed missing tool. Include the reason. |
| NOT SELECTED | A required sibling or declared scenario was outside the selection. |
| MISSING | A selected case never completed or its result cannot be trusted. |

Prefer failure over skip and skip over pass. Wait for teardown before
granting credit. Treat an expected failure as skipped. A strict unexpected
pass is FAILED. A non-strict unexpected pass is MISSING with an explanation
and earns no verification credit. Preserve pytest's own test outcome.
An interrupted case stays missing. A partial run never converts a
nonzero pytest exit code to zero.

```text
TLA+ obligations
PASS          Approval / approve / control      test_audit.py::test_approve[control]
FAILED        Approval / approve / drop_write   test_audit.py::test_approve[drop_write]
SKIPPED       Approval / approve / hide_write   test_audit.py::test_approve[hide_write]
NOT SELECTED  Approval / retry / control
Verification incomplete: 1 of 4 obligations verified
```

- By default every required case must earn credit. A passing control alone
  with two unselected faults still exits 1.
- `--tla-partial` excuses only NOT SELECTED cases. Preserve them in the
  denominator and output. A selected skip, mismatch, failed setup,
  mismatched generated inputs, missing worker result or failed check remains
  subject to the usual policy. Preserve pytest's no-tests-collected exit.
  A generated control selected alone can therefore pass locally. Keep its
  individual evidence and partial action coverage just as for a plain
  control. A skipped, failed or unselected sibling earns none. Git checks
  still validate each required inventory node independently. Never claim
  group completeness when a sibling is absent.
- `--tla-skip-missing-tools` or pytest ini `tla_skip_missing_tools = true`
  excuses only a skip issued by the plugin for missing Java or an unset
  or nonexistent jar. Default false. CI can override a local ini default
  with `-o tla_skip_missing_tools=false`. Keep the original actionable
  error text. Use a typed missing-tool reason shared by discovery, TLC and
  standalone runs. Do not match exception text or reclassify user skips.
  A corrupt jar, wrong version, invalid profile, timeout, permission error
  or failed tool remains an error.
- Apply the skip at verification time so existing application assertions
  still run. Offline `Contract.check` and `doctor` retain strict behavior.
  The two opt-ins compose independently. With both, a missing-tool skip and
  an unselected sibling may coexist without a gate failure. Neither earns
  credit. Neither option waives a `--tla-base` gap.
- For Hypothesis, defer the missing-tool skip until the generated call
  finishes. Continue executing the remaining application examples and
  checking input shape. Preserve assertion failures and normal shrinking.
  If any example could not be verified, export no evidence for the node.
  Test a missing jar on the first explicit example and a failing application
  assertion on the next one. The assertion must win.

## Failed test bodies

On an ordinary assertion, `pytest.fail` or application exception during
the marked call, preserve the recording before recorder cleanup and restore
watches. Check the recorded prefix once using its configured projection,
actions and required rules. For a known gap, monitor its target as in the
first design. Skip activation, fault evidence, pairing and gap obligations
for this diagnostic. Retain the original exception, traceback and pytest
outcome. Never verify an already rejected trace a second time.

```text
E   AssertionError: assert 'closed' == 'open'
---------------------------- TLA+ trace ----------------------------
Door: no matching TLA+ path at observation 3
```

For a legal prefix, say how many observations matched before the failure.
For fewer than two rows, state the number available without launching TLC.
Show invalid rows and tool errors as unavailable diagnostics. A secondary
failure or missing tool must never replace the original exception or turn it
into a skip. Keep setup and teardown exceptions, intentional skips, xfail
control flow, interrupts and Hypothesis discards outside this extra check.
For generated tests capture each failing body's recording independently,
preserve shrinking, and associate the displayed diagnosis with the final
reproduced failure. Never concatenate examples or grant partial node credit.

## Report and verification

Extend trace reports with `obligations` in summary order. Include node ID
(null for an absent scenario), model, scenario, fault, status and reason.
Include verified and required counts and a completeness flag. Standalone
reports retain `models` and their own scope. A failed body goes in
`failures` with the primary exception kind and message plus an informational
`trace` result. Apply the same hidden-value controls as the first design.
Only verified, successful nodes can enter `evidence`. Mark waived gaps and
unresolved sessions incomplete even with exit 0. Reject explicitly incomplete
reports in `report_evidence` and retain support for legacy successful reports.
Live action coverage remains available with partial status.

Reproduce all five reports using real pytest subprocesses before changing
behavior. Compare serial and two-worker outcomes, counts, normalized JSON,
exit status and report ownership. Include split controls and faults,
duplicate parameter values, generated input mismatches, a generated control
selected alone, missing tools, two plain approval tests with two report entries,
worker loss, an unrelated failure, failed setup and teardown, selection by
node ID, collect-only mode and a standalone profile. Verify the four
combinations of the two opt-ins, strict Git impact checks and a failed
assertion with a legal, illegal, short or uncheckable prefix. Run the full
warnings-as-errors suite with and without xdist installed. Update the
obligation, runtime and regression guides and the CI test environment.

The builder chooses internal module boundaries, data types and hook ordering
within these constraints. No requirement to transmit a complete state graph,
rerun checks on the controller or modify application tests.
