import json
from dataclasses import dataclass
from pathlib import Path

from . import _labels
from ._evidence import controls, model_profile
from ._graph import permitted
from ._projection import Projection
from ._tools import ToolError
from .contract import Contract, PropertyViolation, TraceMismatch, _evaluate


def _key(row):
    return json.dumps(row, sort_keys=True, separators=(",", ":"))


@dataclass(frozen=True)
class PathWitness:
    states: tuple[dict, ...]
    actions: tuple[str, ...]

    def targets(self, guards, activations):
        keys = list(map(_key, self.states))
        return {
            "states": set(keys),
            "actions": set(self.actions),
            "transitions": {
                f"{keys[i]} {action} {keys[i+1]}" for i, action in enumerate(self.actions)
            },
            "guards": {
                name for name, check in guards.items()
                if any(_evaluate(name, check, row) for row in self.states)
            },
            "activations": {
                name for name, check in activations.items() if _evaluate(name, check, self.states)
            },
            "schedules": {" ".join(self.actions)},
        }


@dataclass
class Inventory:
    profile: dict
    paths: list[PathWitness]
    complete: bool

    def checkpoints(self, rows, *, internal_actions=(), max_internal_steps=0, stutter_at=()):
        """Return all matching prefixes under the inventory and per-gap bounds.

        A normal gap consumes zero or more named internal actions followed
        by one visible action. A declared stutter consumes no actions.
        """
        if not self.complete:
            raise ToolError("Cannot match checkpoints against an incomplete inventory")
        if type(max_internal_steps) is not int or max_internal_steps < 0:
            raise ValueError("Expected a nonnegative internal step bound")
        projection = Projection(self.profile["fields"])
        observations = projection.trace(rows)
        stutters = set(stutter_at)
        if any(type(i) is not int or not 2 <= i <= len(rows) for i in stutters):
            raise ValueError("Invalid stutter position")
        if len(stutters) == len(rows) - 1:
            raise ValueError("Expected at least one visible step")
        internal = set(internal_actions)
        if internal - {action for path in self.paths for action in path.actions}:
            raise ValueError("Unknown internal action within the inventory bound")
        # Keep the path and position together so hidden choices cannot change
        # across gaps, even when two paths have identical projections.
        candidates = [(path, 0) for path in self.paths]
        for i, observation in enumerate(observations, 1):
            matches = []
            for path, pos in candidates:
                if i > 1 and i not in stutters:
                    start = pos
                    while pos < len(path.actions) and path.actions[pos] in internal:
                        pos += 1
                    if pos - start > max_internal_steps or pos == len(path.actions):
                        continue
                    pos += 1
                if projection.state(path.states[pos]) == observation:
                    matches.append((path, pos))
            if not matches:
                raise TraceMismatch(f"No bounded path at observation {i}", observation=i)
            candidates = matches

        prefixes = {}
        for path, pos in candidates:
            prefix = PathWitness(path.states[:pos + 1], path.actions[:pos])
            prefixes[_key((prefix.states, prefix.actions))] = prefix
        return tuple(prefixes.values())

    def report_evidence(self, run: dict, **options) -> dict:
        profile = dict(self.profile, model=self.profile["model_path"])
        traces, excluded, labels = controls(run, profile)
        return dict(self.report(traces, labels_by_node=labels, **options), excluded=excluded)

    def report(self, traces, *, guards=None, activations=None, required=None, mutations=(),
               labels_by_node=None):
        guards, activations = guards or {}, activations or {}
        required = dict(required or {})
        undefined = {}
        for kind, predicates in (("guards", guards), ("activations", activations)):
            required[kind] = set(required.get(kind, ())) | predicates.keys()
            undefined[kind] = required[kind] - predicates.keys()
        projection = Projection(self.profile["fields"])
        histories = {node: projection.trace(rows) for node, rows in traces.items()}
        lengths = {len(history) for history in histories.values()}
        candidates = {}
        targets = []
        for path in self.paths:
            items = path.targets(guards, activations)
            targets.append(items)
            states = tuple(map(projection.state, path.states))
            for length in lengths:
                if length > len(states):
                    continue
                prefix = items
                if length < len(states):
                    partial = PathWitness(path.states[:length], path.actions[:length - 1])
                    prefix = partial.targets(guards, {})
                    prefix["schedules"] = set()
                candidates.setdefault(states[:length], []).append((path.actions[:length - 1], prefix))
        if required.keys() - targets[0].keys():
            raise ValueError("Unknown coverage category")
        evidence = {}
        for node, history in histories.items():
            allowed = _labels.resolve(self.profile.get("actions", {}),
                                      (labels_by_node or {}).get(node), len(history))
            matches = [targets for names, targets in candidates.get(history, [])
                       if all(group is None or name in group for group, name in zip(allowed[1:], names))]
            if not matches and self.complete:
                raise TraceMismatch(f"No bounded schedule explains {node}")
            evidence[node] = matches
        result = dict(profile=self.profile, complete=self.complete, mutations=list(mutations))
        for kind in targets[0]:
            reachable = set.union(*(t[kind] for t in targets))
            observed, possible = {}, {}
            if self.complete:
                for node, matches in evidence.items():
                    definite = set.intersection(*(m[kind] for m in matches))
                    for target in sorted(set.union(*(m[kind] for m in matches))):
                        bucket = observed if target in definite else possible
                        bucket.setdefault(target, []).append(node)
            requested = set(required.get(kind, []))
            unknown = undefined.get(kind, set())
            result[kind] = dict(
                observed=observed, possible={k: v for k, v in possible.items() if k not in observed},
                missing=sorted(reachable - observed.keys() - possible.keys()) if self.complete else [],
                unreachable=sorted(requested - reachable - unknown) if self.complete else [],
                unresolved=sorted(unknown) if self.complete else sorted(requested | reachable),
            )
        return result


def explore(contract: Contract, *, steps: int, limit: int = 10000, root: Path | None = None) -> Inventory:
    if steps < 1 or limit < 1:
        raise ValueError("Expected positive step and path limits")
    contract._projection()
    with model_profile(contract, root or Path.cwd()) as profile:
        graph = contract._graph()
        if violation := contract._violation(graph):
            raise PropertyViolation(violation)
        graph = permitted(graph, frozenset(contract.invariants))
        profile["dependencies"] = dict(graph.dependencies)
    states = {key: {**node.values, **node.row} for key, node in graph.nodes.items()}
    pending = [((key,), ()) for key in sorted(graph.initial)]
    paths = []
    while pending and len(paths) < limit:
        keys, actions = pending.pop()
        next_edges = graph.edges.get(keys[-1], [])
        if len(actions) == steps or not next_edges:
            paths.append(PathWitness(tuple(states[key] for key in keys), actions))
        else:
            for action, target in sorted(next_edges, reverse=True):
                pending.append((keys + (target,), actions + (action,)))
    profile.update(model_path=profile["model"], model=contract.module.stem, steps=steps, limit=limit)
    return Inventory(profile, paths, not pending)
