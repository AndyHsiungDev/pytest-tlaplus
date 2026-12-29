"""Turn graph facts into JSON-safe diagnostics, independently of verification credit."""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from typing import TYPE_CHECKING

from ._graph import permitted
from ._matching import Match, avoiding
from ._rejection import rejection_text
from ._tools import ToolError

if TYPE_CHECKING:
    from ._recorder import Recording


def _hidden_names(result: Match) -> list[str]:
    node = next(iter(result.graph.nodes.values()))
    return sorted(set(node.names) - set(node.fields))


def _hidden_choices(result: Match, names: list[str]) -> dict:
    hidden, unanimous = [], []
    for layer in result.paths.layers:
        states = [result.graph.nodes[state].values for state in layer]
        choices = {}
        for name in names:
            # Opaque TLC terms are unhashable and Python equates False and 0.
            distinct = {json.dumps(values[name], sort_keys=True) for values in states}
            choices[name] = [json.loads(key) for key in sorted(distinct)]
        hidden.append(choices)
        unanimous.append({k: vs[0] for k, vs in choices.items() if len(vs) == 1})
    return dict(hidden_values=hidden, unanimous=unanimous)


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
    if result.rejection:
        record.update(result.rejection)
        return record

    names = _hidden_names(result)
    possible = [sorted({name for _, name, _ in gap}) for gap in result.paths.edges]
    record.update(path_count=_path_count(result.paths.count), hidden_names=names, possible_actions=possible,
                  necessary_actions=[names[0] if len(names) == 1 else None for names in possible])
    if explain:
        record.update(_hidden_choices(result, names))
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
    line = f"{prefix}{len(summary['observed'])} of {summary['total']} actions exercised."
    if summary["missing"]:
        line += " Never: " + ", ".join(summary["missing"])
    if summary["possible"]:
        line += " Possible only: " + ", ".join(summary["possible"])
    if summary["hidden_names"]:
        line += " Hidden: " + ", ".join(summary["hidden_names"])
    if summary["partial"]:
        line += " (partial)"
    return line
