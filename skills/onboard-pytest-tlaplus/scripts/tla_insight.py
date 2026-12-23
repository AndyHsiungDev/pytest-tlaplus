"""Say why a trace was rejected and what a suite never exercised.

A temporary pytest plugin for pytest-tlaplus 0.2. It never changes a verdict.

    PYTHONPATH=<this directory> python -m pytest -p tla_insight

Allowed steps and action coverage need a finite model whose variables hold only
booleans, integers and strings. Other models still get the cause of a rejection.
"""

from dataclasses import dataclass, field, replace

import pytest

from pytest_tlaplus import Contract, ToolError, TraceMismatch
from pytest_tlaplus._tlc import dump_graph
from pytest_tlaplus.contract import ObligationError, SurvivedFault


@dataclass
class Suite:
    contract: Contract
    certain: set = field(default_factory=set)
    possible: set = field(default_factory=set)
    unchallenged: set = field(default_factory=set)


_patch = pytest.MonkeyPatch()
_graphs = {}
_suites = {}


def _graph(contract):
    """Return the state graph, or the reason why there is none."""
    key = contract.module, contract._settings
    if key not in _graphs:
        try:
            _graphs[key] = dump_graph(contract.module, (), contract._settings)
        except ToolError as exc:
            _graphs[key] = str(exc).splitlines()[0]
    return _graphs[key]


def _fits(state, row, fields):
    return all(
        state[f] == row[f] and isinstance(state[f], bool) == isinstance(row[f], bool) for f in fields
    )


def _match(graph, fields, rows):
    """Return the edges of every matching path for each step, and the last states reached."""
    states = {key for key in graph.initial if _fits(graph.states[key], rows[0], fields)}
    steps = []
    for row in rows[1:]:
        steps.append({
            (source, action, target)
            for source in states for action, target in graph.edges.get(source, [])
            if _fits(graph.states[target], row, fields)
        })
        states = {target for _, _, target in steps[-1]}
    for i in range(len(steps) - 2, -1, -1):
        used = {source for source, _, _ in steps[i + 1]}
        steps[i] = {edge for edge in steps[i] if edge[2] in used}
    return steps, states


def _rejects(contract, invariants, rows):
    # A config adds its own invariants, so keep only its constants and operators.
    bare = replace(contract, config=None, invariants=invariants, scenarios=())
    object.__setattr__(bare, "_settings", contract._settings)
    return bare._check_trace(rows)[0] is not None


def _changes(before, after, names):
    changed = [f"{n}: {before[n]!r} -> {after[n]!r}" for n in names if before[n] != after[n]]
    return ", ".join(changed) or "no change"


def _rejection(contract, rows, index):
    fields = contract.fields
    lines = [f"  1  {', '.join(f'{f}={rows[0][f]!r}' for f in fields)}"]
    for i in range(1, index):
        mark = "x" if i + 1 == index else " "
        lines.append(f"{mark} {i + 1}  {_changes(rows[i - 1], rows[i], fields)}")
    if index == 1:
        return [*lines, "Cause: the model cannot start in this state."]
    if not _rejects(contract, (), rows[:index]):
        rules = [name for name in contract.invariants if _rejects(contract, (name,), rows[:index])]
        return [*lines, f"Cause: the model allows this step but it breaks {', '.join(rules or contract.invariants)}. "
                        "The model can break its own rule. Run --tla-model-check."]
    lines.append("Cause: no action of the model makes this step.")
    graph = _graph(contract)
    if not isinstance(graph, str):
        allowed = {
            f"  {action}: {_changes(graph.states[state], graph.states[target], sorted(graph.states[state]))}"
            for state in _match(graph, fields, rows[:index - 1])[1]
            for action, target in graph.edges.get(state, [])
        }
        lines += ["The model allows here:", *(sorted(allowed) or ["  nothing, this state is final"])]
    return lines


def _acceptance(contract, rows):
    graph = _graph(contract)
    if isinstance(graph, str):
        return [f"No explanation available. {graph}"]
    lines = ["TLC accepts this trace, for example as:"]
    state = None
    for i, edges in enumerate(_match(graph, contract.fields, rows)[0], 2):
        source, action, target = min(edge for edge in edges if state in (None, edge[0]))
        before, after = graph.states[source], graph.states[target]
        hidden = [n for n in sorted(after) if n not in contract.fields and before[n] != after[n]]
        note = f"  (not observed: {_changes(before, after, hidden)})" if hidden else ""
        lines.append(f"  {i}  {action}{note}")
        state = target
    return lines


def _wrap(original):
    def verify(contract, observations, *, scenario=None, fault=None):
        suite = _suites.setdefault((contract.module, contract._settings, contract.fields), Suite(contract))
        suite.unchallenged.update(s.name for s in contract.scenarios if not s.faults)
        try:
            result = original(contract, observations, scenario=scenario, fault=fault)
        except (TraceMismatch, ObligationError) as exc:
            mismatch = exc if isinstance(exc, TraceMismatch) else exc.__cause__
            if isinstance(mismatch, TraceMismatch):
                notes = _rejection(contract, observations, mismatch.observation)
            elif isinstance(exc, SurvivedFault):
                notes = _acceptance(contract, observations)
            else:
                raise
            exc.args = ("\n".join([str(exc), *notes]),)
            raise
        graph = _graph(contract)
        if fault is None and not isinstance(graph, str):
            for edges in _match(graph, contract.fields, observations)[0]:
                actions = {action for _, action, _ in edges}
                suite.possible |= actions
                if len(actions) == 1:
                    suite.certain |= actions
        return result
    return verify


def pytest_configure(config):
    _patch.setattr(Contract, "_verify", _wrap(Contract._verify))


def pytest_unconfigure(config):
    _patch.undo()


def pytest_terminal_summary(terminalreporter):
    if not _suites:
        return
    terminalreporter.write_sep("=", "TLA+ suite gaps")
    for suite in _suites.values():
        graph = _graph(suite.contract)
        if isinstance(graph, str):
            gaps = {"action coverage unavailable": [graph]}
        else:
            known = {action for edges in graph.edges.values() for action, _ in edges}
            variables = next(iter(graph.states.values())).keys()
            gaps = {
                "actions no passing control exercises": known - suite.possible,
                "actions the fields cannot tell apart": suite.possible - suite.certain,
                "variables not observed, so TLC picks them": variables - set(suite.contract.fields),
            }
        gaps["scenarios without a fault"] = suite.unchallenged
        name = suite.contract.module.stem
        found = [f"{name}: {title}: {', '.join(sorted(items))}" for title, items in gaps.items() if items]
        for text in found or [f"{name}: none found"]:
            terminalreporter.write_line(text)
