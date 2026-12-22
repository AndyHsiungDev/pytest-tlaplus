# Bounded trace verification and diagnostics

This design covers [#4](https://github.com/AndyHsiungDev/pytest-tlaplus/issues/4),
[#5](https://github.com/AndyHsiungDev/pytest-tlaplus/issues/5),
[#6](https://github.com/AndyHsiungDev/pytest-tlaplus/issues/6),
[#9](https://github.com/AndyHsiungDev/pytest-tlaplus/issues/9),
[#10](https://github.com/AndyHsiungDev/pytest-tlaplus/issues/10),
[#20](https://github.com/AndyHsiungDev/pytest-tlaplus/issues/20) and
[#21](https://github.com/AndyHsiungDev/pytest-tlaplus/issues/21).
People and coding agents need to see what a passing trace assumes, why a
rejected row failed and which observations would distinguish alternatives.
An explanation must distinguish what the application observed from what
the model inferred. It cannot identify a defect in application code by itself.

## Approaches

1. Extra TLC searches after rejection preserve the current trace-directed
   search. They can answer specific questions but repeat work and give little
   insight into ambiguity on a passing run.
2. **Selected by Andy.** Explore the complete reachable graph of a bounded
   model. Match observations against that graph and explain choices across
   every compatible path. This costs time and memory up front, even for a
   two-row trace. The richer diagnostics justify requiring finite models.
3. A hybrid retains trace-directed matching for some models and uses graphs
   for bounded coverage. It supports more models but makes the available
   explanations depend on the engine.

Andy chose TLA+ as the sole place to define bounds, native observation labels
plus a wrapper recipe, and unavoidable violations for known gaps. A wrapper
alone requires extra TLA+ for common cases. Native labels alone cannot express
every parameterized or derived action. The remaining details are proposed
design choices for review.

## Model boundary and migration

- Python 3.11+, pytest 8+, TLA+ tools 1.7.4. No new runtime dependency.
- Require a finite, completely enumerable reachable graph for trace checks.
  Cycles and arbitrarily long finite traces through that graph are valid.
  Preserve the supported trace configuration subset, including constant
  bindings, custom initial and next operators and configured invariants.
  A model author can write a guard or a bounded TLA+ wrapper and bind a
  constant in the TLC configuration. No Python bounds API or implicit cutoff.
- For the issues' Gate example, guard Enter with `visits < MaxVisits` and
  bind `MaxVisits = 3`. That permits the counterexample to `FewVisits ==
  visits < 3`. A bound of 2 removes it, so the trace would fail to match
  before it could demonstrate the violation. Keep Reset enabled at the bound.
  A transition beyond the configured model is a mismatch within those bounds.
  Never describe it as proof that the real application is wrong.
- This breaks compatibility for unbounded models, including the hidden-bit
  fixture in `tests/test_contract.py`. Bound its step counter at two while
  retaining both original assertions. Audit the other fixtures and published
  examples. Document the change in the README, runtime guide and adoption
  instructions. Explain how to choose bounds that include the defect and
  rerun with larger bounds. If a larger bound only adds paths, existing
  witnesses still work. Earlier mismatches may disappear, and a violation
  that looked unavoidable may become only one of several possibilities.
- Resource limits protect the process. They do not define the model. Timeout,
  malformed or incomplete graph, missing dependencies, changing inputs and
  unsupported TLC output produce `ToolError` and zero verification credit.
  Suggest checking model bounds and search size on exhaustion. A timeout
  alone cannot establish that a model is infinite. No automatic fallback.
  Standalone `--tla-model-check` and independent model mutation checks retain
  their own property-checking semantics.

## One graph, multiple questions

Replace `Contract._wrapper`'s sample-index search and `first_mismatch` with
complete graph extraction shared with `coverage.explore`. Keep `Contract.check`
returning `None` on success. Use a single internal result for Python exceptions,
pytest, fault verification and reports. Preserve module, config and imported
module revision checks for the whole extraction. Update `doctor` to parse the
new trace operators without claiming it proved finiteness.

The graph must contain initial states, full state identities, projected scalar
values, action-labeled edges and TLC-evaluated truth values for the relevant
state predicates. Retain all reachable states, including ones that fail rules.
Asking TLC to halt on the first invariant failure would prevent diagnosis.
Evaluate derived scalar operators and predicates in TLA+. Never reimplement
TLA+ expression evaluation in Python. Keep auxiliary annotations out of user
state, action names, counts and coverage. Preserve parallel actions, self-loops,
duplicate initial choices and terminal states. Deduplicate identical triples
of source, action and destination.

Use the validated TLC dump and summary machinery as the starting point.
Validate completion, initial and distinct counts, edge accounting before
deduplication, endpoints, reachability and annotation completeness. Fail
closed on contradictions or no initial states. Support existing scalar
projections including escaped printable ASCII, negative integers and booleans.
Keep hidden values opaque when they cannot be represented as scalars, retaining
their distinct TLC state identities and display text. Avoid splitting complex
TLC values on punctuation. Reject undecodable structure explicitly.

For a trace of at least two rows, start with all initial states. For each
later row follow exactly one edge from each surviving predecessor. At each
layer retain matches by projected field values, then optional action label,
then every required invariant. Use the existing typed projection semantics,
including the distinction between `False` and `0`. Preserve input validation
and the tool-error behavior for incompatible TLC scalar types. Keep predecessor
links across consecutive layers, including through merges and cycles.

On acceptance, work backward from the last layer to discard dead prefixes.
Count distinct compatible state/action histories by dynamic programming.
Choose a deterministic example by stable state content and action names.
At each observation, distinguish hidden values and actions shared by all
complete histories from possibilities. A single chosen witness cannot
establish necessity. Work in layers of states and edges without materializing
all histories. Retain existing explicit schedule limits for coverage and
checkpoint analysis only. Incomplete schedule inventories cannot earn credit.

For coverage, checkpoints and replay schedules, traverse only the subgraph
reachable from rule-satisfying initial states through rule-satisfying states.
A branch stops when it has no permitted successor. If no initial state
satisfies the rules, refuse to build a coverage inventory and name the
failed predicates. Keep excluded branches available for trace diagnostics.
Test two paths with identical projections and different actions where one
breaks a required rule. Only the other may count as reachable or witnessed
under the contract. Use the standalone profile to check the model globally.

## Observation labels

```python
gate = Contract(
    MODEL, ("visits",),
    actions={"entered": ("Enter",), "reset": ("Reset",)},
)
tla.observe(visits=0)
tla.observe("entered", visits=1)
tla.observe("reset", visits=0)
```

The optional positional-only label constrains the incoming edge. An unlabeled
row permits any action, and the initial row cannot have an incoming label.
Keep `label` available as an observed field. Keep labels separate from rows
so existing activation and evidence predicates receive the same data.
Support an aligned optional `labels=` sequence on offline `Contract.check`.
Watch and transaction snapshots remain unlabeled. Expose the same action
map under `[models.<name>.trace.actions]` for named contracts.

Map nonempty labels to nonempty sets of exact TLC action names. Validate
against the complete graph. Bad labels, absent action names and misaligned
sequences are configuration or input errors and cannot discharge a fault.
An existing action that cannot explain this step is a trace mismatch. Keep
the model's Next relation authoritative. Document a runnable wrapper with
an observed `at` variable for complex actions or indistinguishable edge names.
Show the same visits 0, 1, 0 passing without labels and failing at observation
3 when labeled entered twice.

## Explanations for people and agents

Default failures retain the existing first line and one-based
`TraceMismatch.observation`. Attach structured details to the exception.
For example, with `FewVisits` required and the bound set to 3,

```text
Gate: no matching TLA+ path at observation 4
  visits   2 -> 3
  Action   Enter
  Failed   FewVisits
```

Show previous and rejected observations, changed field names, label if set,
predecessor count and legal next projections grouped by action. At row one
show initial alternatives and omit the previous row. Report the first empty
filter as `initial`, `transition`, `action` or `invariant`. Identify which
required rules exclude which candidates. If different candidates fail
different rules, distinguish joint exclusion from a universally false rule.
Show at most five distinct alternatives in the terminal with the omitted count.

`--tla-explain` adds accepted witnesses and hidden-state details. With
`--tla-report` write successful explanations under `diagnostics` and failed
checks under `failures`, separate from verified `evidence`. Key both by
node ID and preserve generated example order. Include scenario and fault,
plus the error kind (`TraceMismatch`, `ObligationError`, `ToolError` or
`ValueError`) and message for failures. Use null for unknown rejection
positions and replace unserializable field values with a type marker.
An expected rejection in a passing fault challenge remains a successful
challenge. Even if one example passes, a failing node earns no evidence.
Warn users that reports can contain application data, including on failure.
Include verdict, first rejection, reason, rows, changed fields, labels,
candidate counts, rule failures and all distinct next alternatives on failure.
On acceptance include path count, possible and necessary actions per step and
hidden variable names. Only explicit `--tla-explain` includes hidden values,
their alternatives and a complete example path. Warn that they may be
sensitive. Mark the graph scope and model revision. Never infer observed
application state from a model assignment.

For Gate, visits 0, 1, 0 force `banned = TRUE` at observation 2 because
Reset requires it. There is one complete path in the issue's model. The
shorter prefix 0, 1 permits both values. Include both as acceptance tests.

## Action coverage in pytest

Use the complete graph already obtained for each selected contract. Show
one concise line per profile with `--tla-explain` and include structured
`action_coverage` in `--tla-report` even when unrelated tests fail.
Group by model and dependency revisions, configuration, field order, rules
and action declarations. Only passing healthy controls supply observations.
Report an incomplete session as partial and never relax the successful-run
requirement for importing evidence through `report_evidence`.

For each reachable action, a test earns credit if every compatible path
contains that action somewhere. Test this by checking for a complete path
that avoids the action, including when it could occur at different positions.
Aggregate by strongest result across controls. Distinguish observed, possible
only and missing. Include the names of unobserved variables. If the graph
is unavailable or unsupported, explain why coverage is unresolved and omit
counts. Do not infer missing actions from an incomplete graph.

An Open-only control against the cyclic Door model in #20 should produce
`Door  1 of 3 actions exercised. Never: Close, Lock`. A failing second test
must leave that diagnostic available without adding credit. Include a test
where multiple actions lead to the same projected result and neither earns
credit, and a case with an opaque hidden record.

## Faults and known violations

- `Fault.observation` accepts a positive one-based integer or a synchronous
  predicate on the first rejected row. Require a real boolean. Retain the
  full-trace evidence check. Never search later rows for a better match.
  For a wrong index print expected and actual rows, marking an absent
  expected row explicitly. For a false predicate show the rejected row.
  Mutation reports serialize the actual index and a predicate indicator
  in place of callable objects.
- `Scenario(..., violates="FewVisits")` requires activation and at least one
  matching path satisfying every other required invariant. For this scenario
  alone monitor the named predicate even if already required by the contract
  or configuration. Every compatible path must violate it at least once.
  Violations need not happen at the same observation. Track a second set of
  paths that have always satisfied the predicate, including at initialization.
  A surviving healthy path fails the obligation and supplies a counterexample
  to inevitability. No compatible path raises `TraceMismatch`. Never pass by
  vacuous truth. Reject combining `violates` and faults in the same scenario
  until their interaction is explicitly designed.
- Display `KNOWN VIOLATION`, the rule and scenario in the summary on success.
  Count it toward that scenario alone. Keep it separate from healthy controls,
  mutation baselines, coverage and Git impact evidence. Preserve that distinction
  through generated examples. A repaired implementation should fail this test.
- Bind action declarations and aligned labels to evidence. Coverage must
  reapply the labels to its own inventory before granting credit. Git impact
  assessment keeps its existing trust boundary. It trusts the pytest verdict
  after checking the committed profile, action map, model and dependency
  hashes, label sequence length, initial position and membership, and case
  classification. It does not launch TLC or authenticate arbitrary external
  reports. Reject stale or malformed records. Preserve unlabeled legacy
  evidence for matching profiles without actions. Continue to require
  successful pytest calls and matched control/fault inputs.

## Verification and remaining scope

Reproduce issues through public pytest examples before changing behavior.
Check Gate's legal reset, wrong label, missing transition, named invariant,
shifted fault and repaired gap. Exercise merged paths, disjoint violation
times, cyclic graphs, multiple initial states, invalid tools and corrupt graph
exports. Compare all 80 Delivery histories with the independent oracle,
including first rejection positions. Run the full warnings-as-errors suite,
standalone check, downstream installed-wheel example, impact check and strict
docs build. Preserve the benchmark's isolated versus batch distinction.

The builder chooses internal data structures, TLC annotation transport and
module boundaries. Verify action names and parallel edges against real TLC
before depending on a dump format. No new solver, automatic model rewriting,
implicit stuttering or persistent graph cache. Other projects cover pytest
execution (#7, #8, #12, #22 failed test bodies, #23 obligation statuses)
and tooling (#11, #13, #24 parser locations in doctor).
