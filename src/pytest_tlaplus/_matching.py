"""Match one edge per observation gap without enumerating complete histories."""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cached_property
from typing import TYPE_CHECKING, NamedTuple

from ._projection import Trace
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


def _agrees(graph: Graph, fields: tuple[str, ...], state: Key, observed: Key) -> bool:
    """
    Compares fields in contract order and stops at the first difference, as TLC does for
    a conjunction. A later field may then hold another type. A model value differs from
    every value of another type.

    Raises
        ToolError: the first field that differs holds values of two types.
    """
    if state == observed:
        return True
    field, actual, expected = next(item for item in zip(fields, state, observed) if item[1] != item[2])
    if _kind(actual) != _kind(expected) and field not in graph.named:
        raise ToolError(f"Cannot check equality of {_kind(actual)} and {_kind(expected)} for {field}")
    return False


def _rejection(graph, rows, keys, index, fields, required, previous, candidates, selected, reason):
    # These are legal next projections before imposing the attempted label.
    # Multiple hidden assignments can admit exactly the same suggestion.
    alternatives = {}
    for _, action, target in candidates:
        node = graph.nodes[target]
        if not node.failed & required:
            key = action, json.dumps(node.row, sort_keys=True)
            alternatives[key] = dict(action=action, row=node.row)

    failures = []
    universal = required if selected else frozenset()
    for _, action, target in selected:
        node = graph.nodes[target]
        failed = node.failed & required
        universal &= failed
        failures.append(dict(action=action, row=node.row, failed=sorted(failed)))

    details = dict(
        observation=index + 1, reason=reason, rejected=dict(rows[index]), label=None,
        predecessor_count=len(previous), candidate_count=len(selected),
        alternatives=[alternatives[key] for key in sorted(alternatives)],
        rule_failures=sorted(failures, key=lambda f: (f["action"], f["failed"])),
        universal_rules=sorted(universal), changed=[],
    )
    if index:
        details["previous"] = dict(rows[index - 1])
        details["changed"] = [
            field for field, before, after in zip(fields, keys[index - 1], keys[index]) if before != after
        ]
    return details


def rejection_text(details: dict) -> str:
    """
    Explains a rejection from observed fields only. The text continues the first line of a
    TraceMismatch message.
    """
    lines = [f"Reason   {details['reason']}"]
    if "previous" in details:
        lines.append(f"Previous {details['previous']}")
    lines.append(f"Rejected {details['rejected']}")
    for field in details["changed"]:
        lines.append(f"{field:<8} {details['previous'][field]!r} -> {details['rejected'][field]!r}")
    if details["label"] is not None:
        lines.append(f"Label    {details['label']!r}")
    lines.append(f"Predecessors {details['predecessor_count']}, candidates {details['candidate_count']}")
    if "bounds" in details:
        lines.append(f"Bounds   {', '.join(details['bounds'])}. TLC does not explore beyond them")

    failures = details["rule_failures"]
    if failures:
        if failures[0]["action"] is not None:
            lines.append("Action   " + ", ".join(sorted({f["action"] for f in failures})))
        if details["universal_rules"]:
            lines.append("Failed   " + ", ".join(details["universal_rules"]))
        else:
            lines.append("Joint exclusion by different rules")
        groups = Counter((f["action"], tuple(f["failed"])) for f in failures)
        if len(groups) > 1:
            for (action, rules), count in groups.items():
                lines.append(f"{action or 'Initial'} ({count}) failed " + ", ".join(rules))

    alternatives = details["alternatives"]
    lines.append("Legal alternatives" if alternatives else "No legal alternatives")
    for item in alternatives[:5]:
        lines.append(f"  {item['action'] or 'Initial'}  {item['row']}")
    if len(alternatives) > 5:
        lines.append(f"  {len(alternatives) - 5} omitted")
    return "\n  " + "\n  ".join(lines)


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
        # TLC wraps long values.
        values = (re.sub(r"\n\s*", " ", text) for text in node.texts)
        state = ", ".join(f"{variable} = {value}" for variable, value in zip(node.names, values))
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
        ToolError: a row and a candidate state hold values of two types.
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

        matching = [e for e in candidates if _agrees(graph, fields, nodes[e[2]].key, observed)]

        actions = allowed[index] if allowed else None
        selected = matching if actions is None else [e for e in matching if e[1] in actions]
        legal = [e for e in selected if not nodes[e[2]].failed & required]
        if not legal:
            if not matching:
                reason = "transition" if index else "initial"
            else:
                reason = "invariant" if selected else "action"
            result.rejection = _rejection(
                graph, rows, keys, index, fields, required, previous, candidates, selected, reason
            )
            return result

        previous = frozenset([target for _, _, target in legal])
        result.layers.append(previous)
        if index:
            result.edges.append(legal)

    return result


def _complete(graph: Graph, layers: list[frozenset[str]], edges: list[list[Edge]]) -> Paths:
    """
    Drops edges that cannot lead to the last row, then counts the paths and picks a
    witness. The order follows state contents, because fingerprints differ between runs.
    """
    layers, edges = layers.copy(), edges.copy()
    order = {
        state: json.dumps(graph.nodes[state].values, sort_keys=True)
        for state in set().union(*layers)
    }
    for i in reversed(range(len(edges))):
        live = [e for e in edges[i] if e[2] in layers[i + 1]]
        edges[i] = sorted(live, key=lambda e: (order[e[0]], e[1], order[e[2]]))
        layers[i] = frozenset(source for source, _, _ in edges[i])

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
