"""Match one edge per observation gap without enumerating complete histories."""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from functools import cached_property
from itertools import count
from typing import TYPE_CHECKING, NamedTuple

from ._projection import Trace, unusable
from ._rejection import type_conflict, unwrap
from ._tools import ToolError

if TYPE_CHECKING:
    from ._graph import Graph, Steps

Edge = tuple[str, str, str]
Key = tuple[str, ...]


class Paths(NamedTuple):
    """Every complete path that explains a trace: the states of each row and the edges between rows."""

    layers: list[frozenset[str]]
    edges: list[list[Edge]]
    count: int
    witness: tuple[tuple[str, ...], tuple[str, ...]]


@dataclass
class Match:
    graph: Graph
    # The states that each row can reach from the start, and the edges into them.
    layers: list[frozenset[str]]
    edges: list[list[Edge]]
    rejection: dict | None = None
    # The edges behind each alternative of the rejection, and those into the rejected row itself.
    alternatives: list[list[Edge]] = field(default_factory=list)
    refused: list[Edge] = field(default_factory=list)
    kind: str = "control"
    violates: str | None = None
    counterexample: tuple[str, ...] | None = None
    # The path on which the model breaks an invariant of its own configuration.
    violation: str | None = None

    @cached_property
    def paths(self) -> Paths | None:
        """None for a rejected trace. Computed on demand, because most passing tests never ask."""
        return None if self.rejection else _complete(self.graph, self.layers, self.edges)


def _kind(literal: str) -> str:
    if literal.startswith('"'):
        return "string"
    return "boolean" if literal in ("TRUE", "FALSE") else "integer"


def _incomparable(
    graph: Graph, fields: tuple[str, ...], states: list[Key], observed: Key
) -> tuple[int, set[str]] | None:
    """
    Finds the position of a field in which the observation and a state have different types,
    and every type of the states there. TLC compares fields in contract order and stops at
    the first difference, so a later field can have any type. A model value differs from
    every value of another type.
    """
    conflicts = set()
    for state in states:
        if state != observed:
            i, actual, expected = next(
                item for item in zip(count(), state, observed) if item[1] != item[2])
            if _kind(actual) != _kind(expected) and fields[i] not in graph.named:
                conflicts.add(i)
    if not conflicts:
        return None
    first = min(conflicts)
    return first, {_kind(state[first]) for state in states if state[:first] == observed[:first]}


def _names(edges: list[list[Edge]]) -> list[list[str]]:
    return [sorted({name for _, name, _ in gap}) for gap in edges]


def _steps_needed(
    graph: Graph, start: frozenset[str], goal: frozenset[str], required: frozenset[str]
) -> list[list[str]] | None:
    """
    Finds the shortest ways from `start` to `goal` that break no required rule. Returns the
    actions that can take each step, or None if there is no way.
    """
    layers, edges, seen = [start], [], set(start)
    while layers[-1] and not layers[-1] & goal:
        edges.append([
            (source, action, target)
            for source in layers[-1] for action, target in graph.edges.get(source, ())
            if target not in seen and not graph.nodes[target].failed & required
        ])
        layers.append(frozenset(target for _, _, target in edges[-1]))
        seen |= layers[-1]
    layers[-1] &= goal
    return _names(live(layers, edges)[1]) if layers[-1] else None


def _alternatives(graph: Graph, candidates: list[Edge], required: frozenset[str]) -> list[list[Edge]]:
    """
    Groups the legal edges that look the same to a test, whatever label it gave the step.
    They can differ in hidden values.
    """
    groups = defaultdict(list)
    for edge in candidates:
        node = graph.nodes[edge[2]]
        if not node.failed & required:
            groups[edge[1], json.dumps(node.row, sort_keys=True)].append(edge)
    return [groups[key] for key in sorted(groups)]


def _rejection(result, rows, keys, index, fields, required, previous, matching, selected, allowed, reason):
    graph = result.graph
    failures = []
    universal = required if selected else frozenset()
    for _, action, target in selected:
        node = graph.nodes[target]
        failed = node.failed & required
        universal &= failed
        failures.append(dict(action=action, row=node.row, failed=sorted(failed)))

    details = dict(
        observation=index + 1, reason=reason, rejected=dict(rows[index]), label=None, call=None, lines=[],
        predecessor_count=len(previous), candidate_count=len(selected),
        alternatives=[dict(action=group[0][1], row=graph.nodes[group[0][2]].row) for group in result.alternatives],
        rule_failures=sorted(failures, key=lambda f: (f["action"], f["failed"])),
        universal_rules=sorted(universal), changed=[],
        # The actions into each observation before this one.
        possible_actions=_names(live(result.layers, result.edges)[1]),
    )
    if not matching:
        legal = {state for state, node in graph.nodes.items() if not node.failed & required}
        goal = frozenset(state for state in legal if graph.nodes[state].key == keys[index])
        start = previous if index else graph.initial & legal
        details.update(state_exists=bool(goal),
                       steps_needed=_steps_needed(graph, start, goal, required) if goal else None)
    if reason == "action":
        details.update(matching_actions=sorted({name for _, name, _ in matching}), allowed_actions=sorted(allowed))
    if index:
        details["previous"] = dict(rows[index - 1])
        details["changed"] = [
            field for field, before, after in zip(fields, keys[index - 1], keys[index]) if before != after
        ]
    return details


def violation_text(module: str, config: str, required: frozenset[str], steps: Steps) -> str:
    """
    Explains that a model breaks its own configuration. The first line stands alone, and
    the path holds every model variable as TLA+ text.
    """
    rules = ", ".join(sorted(steps[-1][1].failed & required))
    names = [action or "Initial" for action, _ in steps]
    width = max(map(len, names))
    lines = [f"{module}: the model can reach a state that breaks {rules}, which {config} requires"]
    for name, (_, node) in zip(names, steps):
        state = ", ".join(f"{variable} = {unwrap(value)}" for variable, value in zip(node.names, node.texts))
        lines.append(f"  {name:<{width}}  {state}")
    lines.append("  Correct the model or the invariant. Until then no trace check of this model can pass")
    return "\n".join(lines)


def match(
    graph: Graph,
    fields: tuple[str, ...],
    rows: Trace,
    keys: Sequence[Key],
    required: frozenset[str],
    allowed: tuple[frozenset[str] | None, ...] = (),
) -> Match:
    """
    Follows the trace through the graph. `keys` holds the literals of each row, as
    `Projection.trace` returns them.

    Raises
        ToolError: an observation and a candidate state have different types in a field.
    """
    nodes = graph.nodes
    result = Match(graph, [], [])
    previous = frozenset()
    for index, observed in enumerate(keys):
        if index:
            candidates = [
                (source, action, target)
                for source in previous
                for action, target in graph.edges.get(source, ())
            ]
        else:
            candidates = [(None, None, target) for target in graph.initial]

        states = [nodes[target].key for _, _, target in candidates]
        if conflict := _incomparable(graph, fields, states, observed):
            position, kinds = conflict
            field = fields[position]
            problem = type_conflict(field, rows[index][field], kinds, _kind(observed[position]))
            raise unusable(ToolError, index + 1, problem, field)
        matching = [e for e, state in zip(candidates, states) if state == observed]

        actions = allowed[index] if allowed else None
        selected = matching if actions is None else [e for e in matching if e[1] in actions]
        legal = [e for e in selected if not nodes[e[2]].failed & required]
        if not legal:
            if not matching:
                reason = "transition" if index else "initial"
            else:
                reason = "invariant" if selected else "action"
            result.alternatives = _alternatives(graph, candidates, required)
            result.refused = selected or matching
            result.rejection = _rejection(
                result, rows, keys, index, fields, required, previous, matching, selected, actions, reason
            )
            return result

        previous = frozenset([target for _, _, target in legal])
        result.layers.append(previous)
        if index:
            result.edges.append(legal)

    return result


def live(
    layers: list[frozenset[str]], edges: list[list[Edge]]
) -> tuple[list[frozenset[str]], list[list[Edge]]]:
    """Drops the edges that cannot lead to the last row."""
    layers, edges = layers.copy(), edges.copy()
    for i in reversed(range(len(edges))):
        edges[i] = [e for e in edges[i] if e[2] in layers[i + 1]]
        layers[i] = frozenset(source for source, _, _ in edges[i])
    return layers, edges


def _complete(graph: Graph, layers: list[frozenset[str]], edges: list[list[Edge]]) -> Paths:
    """
    Counts the complete paths and picks a witness. The order follows state contents,
    because fingerprints differ between runs.
    """
    layers, edges = live(layers, edges)
    order = {
        state: json.dumps(graph.nodes[state].values, sort_keys=True)
        for state in set().union(*layers)
    }
    edges = [sorted(gap, key=lambda e: (order[e[0]], e[1], order[e[2]])) for gap in edges]

    counts = {state: 1 for state in layers[0]}
    states = [min(counts, key=order.get)]
    actions = []
    for gap in edges:
        following = Counter()
        for source, _, target in gap:
            following[target] += counts[source]
        counts = following
        _, action, target = next(edge for edge in gap if edge[0] == states[-1])
        states.append(target)
        actions.append(action)
    return Paths(layers, edges, sum(counts.values()), (tuple(states), tuple(actions)))


def avoiding(
    match: Match, *, rule: str | None = None, action: str | None = None
) -> tuple[str, ...] | None:
    """
    Finds a complete path on which `rule` always holds or `action` never occurs. Returns
    None if every matching path breaks the rule or takes the action.
    """
    if match.paths is None:
        return None
    nodes = match.graph.nodes
    live = {state for state in match.paths.layers[0] if rule not in nodes[state].failed}
    links = []
    for gap in match.paths.edges:
        parents = {}
        for source, name, target in gap:
            if source in live and name != action and rule not in nodes[target].failed:
                parents.setdefault(target, source)
        if not parents:
            return None
        links.append(parents)
        live = parents.keys()
    path = [next(iter(live))]
    for parents in reversed(links):
        path.append(parents[path[-1]])
    return tuple(reversed(path))
