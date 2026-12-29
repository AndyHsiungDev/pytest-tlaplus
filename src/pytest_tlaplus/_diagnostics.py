"""Turn graph facts into JSON-safe diagnostics, independently of verification credit."""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from typing import TYPE_CHECKING

from ._graph import Graph, permitted
from ._matching import Edge, Match, avoiding, live
from ._rejection import hidden_text, rejection_text
from ._tools import ToolError

if TYPE_CHECKING:
    from ._recorder import Recording


def _hidden_names(result: Match) -> list[str]:
    node = next(iter(result.graph.nodes.values()))
    return sorted(set(node.names) - set(node.fields))


def _key(value) -> str:
    # Opaque TLC terms are unhashable and Python equates False and 0.
    return json.dumps(value, sort_keys=True)


def _choices(states: list[dict], names: list[str]) -> dict[str, list]:
    """The distinct values of each variable, with integers in numeric order."""
    choices = {}
    for name in names:
        distinct = {_key(state[name]): state[name] for state in states}
        choices[name] = [distinct[key] for key in sorted(
            distinct, key=lambda key: (0, distinct[key], "") if type(distinct[key]) is int else (1, 0, key))]
    return choices


def _hidden_choices(graph: Graph, layers: list[frozenset[str]], names: list[str]) -> dict:
    hidden = [_choices([graph.nodes[state].values for state in layer], names) for layer in layers]
    return dict(hidden_values=hidden,
                unanimous=[{k: vs[0] for k, vs in choices.items() if len(vs) == 1} for choices in hidden])


def _hidden_step(graph: Graph, edges: list[Edge], names: list[str]) -> dict:
    before = [graph.nodes[source].values for source, _, _ in edges if source is not None]
    after = [graph.nodes[target].values for _, _, target in edges]
    return dict(before=_choices(before, names), after=_choices(after, names), changed=[
        name for name in names if any(_key(a[name]) != _key(b[name]) for a, b in zip(before, after))])


def _hidden_rejection(result: Match, names: list[str]) -> dict:
    graph = result.graph
    hidden = _hidden_choices(graph, live(result.layers, result.edges)[0], names)
    hidden["alternatives"] = [dict(item, hidden=_hidden_step(graph, edges, names))
                              for item, edges in zip(result.rejection["alternatives"], result.alternatives)]
    if result.refused:
        hidden["rejected_hidden"] = _hidden_step(graph, result.refused, names)
    return hidden


def _example(result: Match, states: tuple[str, ...], actions: tuple[str, ...] | None = None) -> dict:
    if actions is None:
        # The counterexample was selected by state predicate alone.
        actions = tuple(
            next(name for a, name, b in gap if a == source and b == target)
            for gap, source, target in zip(result.paths.edges, states, states[1:])
        )
    return dict(states=[result.graph.nodes[key].values for key in states], actions=list(actions))


def _scalar(value):
    if isinstance(value, bool | str):
        return value
    if isinstance(value, int):
        return int(value)
    return {"unsupported": type(value).__name__}


def _path_count(count: int) -> int | str:
    # Both JSON and terminal output use Python's bounded decimal conversion.
    try:
        str(count)
    except ValueError:
        return hex(count)
    return count


def describe(
    result: Match | None, recording: Recording, profile: dict | None, *,
    scenario: str | None, fault: str | None, error: Exception | None, explain: bool,
) -> dict:
    record = dict(
        verdict=result.kind if result is not None and error is None else "failed",
        scenario=scenario, fault=fault, profile=profile,
        scope="Recorded observations within the configured finite model.",
        rows=[{k: _scalar(v) for k, v in row.items()} for row in recording.rows],
        labels=[None if label is None else _scalar(label) for label in recording.labels],
    )
    if error is not None:
        from .contract import ObligationError, TraceMismatch

        kind = next((cls.__name__ for cls in (ToolError, TraceMismatch, ObligationError, ValueError)
                     if isinstance(error, cls)), type(error).__name__)
        record.update(kind=kind, message="\n".join([str(error), *getattr(error, "__notes__", ())]),
                      observation=getattr(error, "observation", None))
        if kind == "PropertyViolation":
            # The session reports the path once for all tests of the model.
            record["message"] = record["message"].partition("\n")[0]
        if transcript := getattr(error, "transcript", ""):
            record["transcript"] = transcript if explain else None
    if result is None:
        return record
    if result.violates:
        record["violates"] = result.violates
    names = _hidden_names(result)
    if result.rejection:
        record.update(result.rejection, hidden_names=names)
        if explain:
            record.update(_hidden_rejection(result, names))
        return record

    possible = [sorted({name for _, name, _ in gap}) for gap in result.paths.edges]
    record.update(path_count=_path_count(result.paths.count), hidden_names=names, possible_actions=possible,
                  necessary_actions=[names[0] if len(names) == 1 else None for names in possible])
    if explain:
        record.update(_hidden_choices(result.graph, result.paths.layers, names))
        record["witness"] = _example(result, *result.paths.witness)
        if result.counterexample:
            record["counterexample"] = _example(result, result.counterexample)
    return record


def render(record: dict) -> str:
    """
    Formats a record for the terminal. Hidden values appear only if the record holds them.
    """
    if "kind" in record:
        # The first line of a mismatch says what it is, and a summary line has little room.
        lines = [record["message"] if record["kind"] == "TraceMismatch" else f"{record['kind']}: {record['message']}"]
        if record["kind"] == "ObligationError" and "rejected" in record:
            lines[0] += rejection_text(record, record["rows"])
        if record["kind"] == "PropertyViolation":
            lines.append('  See "TLA+ models" at the end of the run for the path to this state')
        if "transcript" in record:
            lines.append(record["transcript"] or "  Use --tla-explain to see the tool output")
    elif record["verdict"] == "fault":
        lines = [f"Fault {record['fault']} rejected at observation {record['observation']}"
                 + rejection_text(record, record["rows"])]
    elif record["verdict"] == "known_violation":
        lines = [f"KNOWN VIOLATION {record['scenario']} ({record['violates']})"]
    else:
        lines = ["Matching TLA+ trace"]
    if "rejected" in record:
        lines += filter(None, [hidden_text(record)])
    if "witness" in record:
        lines.append(f"  Compatible paths: {record['path_count']}")
        for i, row in enumerate(record["rows"]):
            if i:
                choices = ", ".join(record["possible_actions"][i - 1])
                label = "Required" if record["necessary_actions"][i - 1] else "Possible"
                lines.append(f"    {label} action: {choices}")
            lines.append(f"  Observed {i + 1}: {row}")
            for name, values in record["hidden_values"][i].items():
                if name in record["unanimous"][i]:
                    lines.append(f"    Inferred {name} = {values[0]!r}")
                else:
                    lines.append(f"    Possible {name}: {values}")
        for key, label in (("witness", "Example path"), ("counterexample", "Healthy counterexample")):
            if key in record:
                path = record[key]
                lines.append(f"  {label}: {path['states'][0]}")
                for name, state in zip(path["actions"], path["states"][1:]):
                    lines.append(f"    {name} -> {state}")
    return "\n".join(lines)


def actions(result: Match, required: frozenset[str]) -> dict:
    """
    Reduces a match to the facts that action coverage needs. Pytest decides later whether
    the node earns credit for them.
    """
    try:
        healthy = permitted(result.graph, required)
    except ToolError as exc:
        return dict(status="unresolved", reason=str(exc))
    possible, observed = set(), set()
    if result.kind == "control" and not result.violates and not result.rejection:
        possible = {name for gap in result.paths.edges for _, name, _ in gap}
        observed = {name for name in possible if avoiding(result, action=name) is None}
    return dict(status="resolved", hidden_names=_hidden_names(result), reachable=sorted(healthy.actions),
                observed=sorted(observed), possible=sorted(possible - observed))


def summarize(records: list[dict], *, partial: bool) -> list[dict]:
    groups = defaultdict(list)
    for record in records:
        key = json.dumps(record["profile"], sort_keys=True)
        groups[key].append(record)

    summaries = []
    for key in sorted(groups):
        group = groups[key]
        profile = group[0]["profile"]
        model = Path(profile["model"]).stem if profile else "Unknown model"
        summary = dict(model=model, profile=profile, partial=partial)
        summaries.append(summary)
        complete = [r for r in group if r["status"] == "resolved"]
        if not complete:
            summary.update(status="unresolved", reason=group[0]["reason"])
            continue
        first = complete[0]
        if any(r["reachable"] != first["reachable"] for r in complete):
            summary.update(status="unresolved", reason="Inconsistent reachable actions for this profile")
            continue
        reachable = set(first["reachable"])
        observed = {a for r in complete if r["credit"] for a in r["observed"]}
        possible = {a for r in complete if r["credit"] for a in r["possible"]}
        summary.update(status="resolved", total=len(reachable), hidden_names=first["hidden_names"],
                       observed=sorted(observed), possible=sorted(possible - observed),
                       missing=sorted(reachable - possible - observed))
    return summaries


def render_summary(summary: dict) -> str:
    prefix = summary["model"] + "  "
    if summary["status"] == "unresolved":
        return prefix + "Action coverage unresolved: " + summary["reason"]
    parts = [f"{len(summary['observed'])} of {summary['total']} actions exercised"]
    for label, key in (("Never", "missing"), ("Possible only", "possible"), ("Hidden", "hidden_names")):
        if summary[key]:
            parts.append(f"{label}: {', '.join(summary[key])}")
    return prefix + ". ".join(parts) + (" (partial)" if summary["partial"] else "")
