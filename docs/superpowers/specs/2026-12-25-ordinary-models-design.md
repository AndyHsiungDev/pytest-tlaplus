# Ordinary TLC models in trace checks

A Python developer who already has a TLA+ model should be able to point a trace
check at it without rewriting it. Two things prevent that today.

1. Trace checks read a small subset of the TLC configuration. `SPECIFICATION`, sets,
   model values, overrides and constraints are refused. Most real models use at least
   one of them.
2. A trace check can pass against a model that breaks its own invariant. The graph
   already marks the bad state, and nobody is told.

Models are written and maintained in another project. This plugin consumes them, so
the interface is what TLC itself accepts: a `.tla` file, a `.cfg` file and a
`[models.<name>]` table with the observed fields. There is no new format.

## Approaches

1. Widen the parser one setting at a time. Each addition repeats a part of TLC's own
   semantics, and the next model needs another one.
2. **Selected by Andy.** Hand TLC the project's own configuration and leave out only
   what a trace cannot decide.
3. Generate a wrapper module for each model, as the scaffolding skill does. It works,
   but it goes stale when the model changes.

Andy also agreed that a broken model fails the trace tests. Some suites that pass
today will fail after the upgrade, so the release needs a note.

## Evidence

Measured on every third of the 242 configurations in
[tlaplus/Examples](https://github.com/tlaplus/Examples), with TLC 1.7.4.

| Outcome | Configurations |
| --- | --- |
| Accepted by the current trace parser | 2 of 81 |
| Graph passes the plugin's completeness checks when TLC gets the configuration | 31 of 81 |
| Also readable after the view fix below | 4 more |
| No module of the same name | 11 |
| Need a newer TLC, for `ALIAS` or `POSTCONDITION` | 5 |
| Did not finish within 20 seconds | 9 |

The rest mostly import modules that are neither beside the model nor in the TLA+ tools.
This measures loading. Whether the observed fields are scalars depends on the model.

## Configuration

| Section | Trace check |
| --- | --- |
| `SPECIFICATION`, or `INIT` and `NEXT` | Given to TLC |
| `CONSTANT(S)`: scalars, sets, model values, `<-` overrides | Given to TLC |
| `CONSTRAINT(S)`, `ACTION_CONSTRAINT(S)` | Given to TLC. See bounds below |
| `INVARIANT(S)` | Required on every observed state and on every reachable state of the model |
| `PROPERTY`, `PROPERTIES`, `CHECK_DEADLOCK` | Left to `--tla-model-check`. A finite trace cannot decide them |
| `SYMMETRY`, `VIEW` | Left out, because both merge states that an observation can tell apart |
| Anything else | Refused by name, because TLC 1.7.4 does not know it either |

- Only the split into sections happens in Python. It follows TLC's own rule: a section
  ends at the next keyword outside comments and strings. The content is TLC's to judge.
- Refuse what TLC would misread silently. TLC stops at the first character it cannot
  tokenize and ignores the rest of the file, which can drop a bound or a constant.
- Keep each kept token on its original line, so a TLC error names the right line.
- `SPECIFICATION` contributes its initial predicate and next-state action. Fairness does
  not affect a finite trace. Stuttering steps still do not match an observation.
- A TLC error about the configuration or an `ASSUME` becomes the message of the
  `ToolError`. Today it reads "Unexpected TLC result (exit 151)".
- The kept text and the names of the constraints become part of a graph's identity.
  Configurations with one and the same meaning may then build separate graphs, which
  costs one TLC run.

## Bounds

TLC checks the states just outside a `CONSTRAINT` but neither explores nor exports them.
It still counts them as generated.

- For a constrained model, require the exported edges not to exceed the generated
  states. All other completeness checks stay exact. Without a constraint the count
  must still match exactly.
- A step that leaves the bounds is a `TraceMismatch`, as for a bound that is written in
  the model. The rejection then names the constraints, because the model may allow the
  step in principle.

- A fault challenge can pass because of a bound alone. The plugin cannot tell without
  another run, so it keeps the credit and names the constraints next to it.

The alternative is to explore one step beyond the bounds, so that a rejection could say
for certain which case it is. That makes TLC evaluate the next-state action on states
where the model never promised it is defined, so a model that TLC accepts could fail.

## Model values

An observation can only hold a Python value. Match a model value such as `p1` with the
string `"p1"`, as the scaffolding skill already does. If one field holds both `p1` and
`"p1"` in the same model, raise `ToolError` instead of merging them.

Records, sets, functions and sequences stay unsupported as observed fields. Expose the
part to observe as an operator.

## The view

TLC prints a view tuple under variable names whenever its length equals the number of
constants and variables that it depends on. The plugin then fails with "expected a VIEW
tuple". A model with one variable, one constant and one observed field is enough, so
this affects the released version too. Put the tuple in a set, which TLC always prints
as it is.

## Broken models

If any reachable state breaks an invariant that the `.cfg` names, no trace check against
that model passes. A passing trace would otherwise vouch for behavior that the model's
own author ruled out.

- The graph already holds the answer, so there is no further TLC run. Reuse the result
  with the graph.
- TLC also checks the states just outside a constraint, which the graph lacks. For a
  constrained model, let TLC check the invariants of the `.cfg` while it builds the graph.
  A healthy model still needs one run. If TLC finds a violation, keep its path and run it
  again without the invariants, because the trace still needs a verdict.
- Judge the trace first. A mismatch, a missed scenario or a failed test body keeps its
  own message. Only a check that would have passed, including a fault challenge and a
  known violation, fails with `PropertyViolation`, the name that `--tla-model-check`
  already uses.
- Report the path once. Each affected test fails with one line. A "TLA+ models" section
  in the summary, once per model and xdist run, holds the shortest path from an initial
  state in TLA+ syntax. A direct `Contract.check` has no summary, so its exception
  carries the path. The JSON report lists it too.
- The path shows all model variables without `--tla-explain`, as a standalone
  counterexample does. It holds no application data.
- Choose the path by state contents, not by TLC fingerprints, so that workers agree.
- Coverage inventories refuse a broken model for the same reason.

Predicates that only the contract or the `[models.<name>.trace]` table names keep their
meaning. They filter states along a trace, and the model may break them. Documented
examples such as `FewVisits` rely on that. Moving a predicate from the `.cfg` to the trace
table is therefore the way to keep a known violation.

## Not included

- Models whose reachable states cannot be enumerated within the timeout.
- Imported modules that are neither beside the model nor in the TLA+ tools.
- Walking the model to generate tests. That is the next step and gets its own design.
- New features of the scaffolding skill. It writes an adapter only if a trace check cannot
  read the model itself, so it now needs one for structured variables only. Adapters from
  earlier runs remain valid. `--check` reports the tests that used one as stale once.

## Acceptance

- Python 3.11+, pytest 8+, TLA+ tools 1.7.4. No new runtime dependency.
- A project with `SPECIFICATION`, a set of model values, an override and a `CONSTRAINT`
  passes a legal trace and rejects an illegal one at a known observation.
- Every existing test passes unchanged, except those that state the old limits.
- The same broken model fails under one process and under xdist, with one path each.
- Trace checks on the benchmark suite take no longer than before.
- README, the guides and the skill references describe the new behavior.
