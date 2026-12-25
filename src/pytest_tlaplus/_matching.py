"""Match one edge per observation gap without enumerating complete histories."""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

from ._projection import Projection, Scalar, Trace
from ._tools import ToolError

if TYPE_CHECKING:
    from ._graph import Graph

Edge = tuple[str, str, str]
Witness = tuple[tuple[str, ...], tuple[str, ...]]


@dataclass
class Match:
    graph: Graph
    layers: list[frozenset[str]]
    edges: list[tuple[Edge, ...]]
    path_count: int = 0
    witness: Witness | None = None
    rejection: dict | None = None
    kind: str = "control"
    violates: str | None = None
    counterexample: tuple[str, ...] | None = None


def _kind(value: Scalar) -> str:
    if isinstance(value, bool):
        return "boolean"
    return "integer" if isinstance(value, int) else "string"


def _agrees(fields: tuple[str, ...], state: Mapping[str, Scalar], observed: Mapping[str, Scalar]) -> bool:
    """
    Compares fields in contract order and stops at the first difference, as TLC does for
    a conjunction. A later field may then hold another type.

    Raises
        ToolError: the first field that differs holds values of two types.
    """
    for field in fields:
        actual, expected = _kind(state[field]), _kind(observed[field])
        if actual != expected:
            raise ToolError(f"Cannot check equality of {actual} and {expected} for {field}")
        if state[field] != observed[field]:
            return False
    return True


def _rejection(graph, rows, index, fields, required, previous, candidates, selected, reason):
    # These are legal next projections before imposing the attempted label.
    # Multiple hidden assignments can admit exactly the same suggestion.
    alternatives = {}
    for _, action, target in candidates:
        node = graph.nodes[target]
        if not node.failed & required:
            key = action, json.dumps(dict(node.row), sort_keys=True)
            alternatives[key] = dict(action=action, row=dict(node.row))

    failures = []
    universal = required if selected else frozenset()
    for _, action, target in selected:
        node = graph.nodes[target]
        failed = node.failed & required
        universal &= failed
        failures.append(dict(action=action, row=dict(node.row), failed=sorted(failed)))

    details = dict(
        observation=index + 1, reason=reason, rejected=dict(rows[index]), label=None,
        predecessor_count=len(previous), candidate_count=len(selected),
        alternatives=[alternatives[key] for key in sorted(alternatives)],
        rule_failures=sorted(failures, key=lambda f: (f["action"], f["failed"])),
        universal_rules=sorted(universal), changed=[],
    )
    if index:
        before, after = rows[index - 1], rows[index]
        details["previous"] = dict(before)
        details["changed"] = [
            f for f in fields if _kind(before[f]) != _kind(after[f]) or before[f] != after[f]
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


def match(
    graph: Graph,
    projection: Projection,
    rows: Trace,
    required: frozenset[str],
    allowed: tuple[frozenset[str] | None, ...] = (),
) -> Match:
    projection.trace(rows)
    result = Match(graph, [], [])
    previous = frozenset()
    for index, observed in enumerate(rows):
        if index:
            candidates = {
                (source, action, target)
                for source in previous
                for action, target in graph.edges.get(source, ())
            }
        else:
            candidates = {(None, None, target) for target in graph.initial}

        matching = {e for e in candidates if _agrees(projection.fields, graph.nodes[e[2]].row, observed)}

        actions = allowed[index] if allowed else None
        selected = {e for e in matching if actions is None or e[1] in actions}
        legal = {e for e in selected if not graph.nodes[e[2]].failed & required}
        if not legal:
            if not matching:
                reason = "transition" if index else "initial"
            else:
                reason = "invariant" if selected else "action"
            result.rejection = _rejection(
                graph, rows, index, projection.fields, required, previous, candidates, selected, reason
            )
            return result

        previous = frozenset(target for _, _, target in legal)
        result.layers.append(previous)
        if index:
            result.edges.append(tuple(legal))

    _complete(result)
    return result


def _complete(result: Match) -> None:
    """
    Drops edges that cannot lead to the last row, then counts the paths and picks a
    witness. The order follows state contents, because fingerprints differ between runs.
    """
    order = {
        state: json.dumps(result.graph.nodes[state].copy_values(), sort_keys=True)
        for state in set().union(*result.layers)
    }
    for i in reversed(range(len(result.edges))):
        live = (e for e in result.edges[i] if e[2] in result.layers[i + 1])
        result.edges[i] = tuple(sorted(live, key=lambda e: (order[e[0]], e[1], order[e[2]])))
        result.layers[i] = frozenset(source for source, _, _ in result.edges[i])

    counts = {state: 1 for state in result.layers[0]}
    states = [min(counts, key=order.get)]
    actions = []
    for gap in result.edges:
        following = Counter()
        for source, _, target in gap:
            following[target] += counts[source]
        counts = following
        _, action, target = next(edge for edge in gap if edge[0] == states[-1])
        states.append(target)
        actions.append(action)
    result.path_count = sum(counts.values())
    result.witness = tuple(states), tuple(actions)


def avoiding(
    match: Match, *, rule: str | None = None, action: str | None = None
) -> tuple[str, ...] | None:
    """
    Finds a complete path on which `rule` always holds or `action` never occurs. Returns
    None if every matching path breaks the rule or takes the action.
    """
    if not match.path_count:
        return None
    nodes = match.graph.nodes
    live = {state for state in match.layers[0] if rule not in nodes[state].failed}
    links = []
    for gap in match.edges:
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
