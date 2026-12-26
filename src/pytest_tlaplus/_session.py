"""Selected verification work, lifecycle outcomes and the owner-only verdict."""

import json
import re
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field

import pytest

from . import _obligations


@dataclass
class Node:
    nodeid: str
    evidence_key: str
    generated: bool = False
    standalone: str | None = None


@dataclass
class Group:
    """Ordered variants of one parameter position, including unselected siblings."""

    model: str
    scenario: str
    faults: list[str | None]
    ids: list[str | None]
    violates: str | None = None


@dataclass
class Manifest:
    nodes: list[Node] = field(default_factory=list)
    groups: list[Group] = field(default_factory=list)
    contracts: list[list[str]] = field(default_factory=list)


def collect(items: Sequence[pytest.Item]) -> Manifest:
    nodes = []
    contracts = defaultdict(list)
    for item in items:
        marker = item.get_closest_marker("tla")
        standalone = item.config.getoption("tla_model_check")
        if not marker and not standalone:
            continue
        identity = _obligations.identify(item)
        if not standalone:
            target = marker.args[0] if marker.args else None
            # Named models resolve independently on workers. Object identity is local only.
            key = target if isinstance(target, str) else id(target)
            contracts[key].append(identity.nodeid)
        generated = not standalone and bool(getattr(item.obj, "is_hypothesis_test", False))
        nodes.append(Node(identity.nodeid, identity.evidence_key, generated, item.name if standalone else None))

    groups = []
    for cases in _obligations.required(items):
        first = cases[0]
        scenario = first.contract.scenario(first.scenario)
        groups.append(Group(first.contract.module.stem, first.scenario,
                            [c.fault for c in cases], [c.nodeid for c in cases], scenario.violates))
    return Manifest(nodes, groups, [sorted(ids) for ids in contracts.values()])


@dataclass
class Phase:
    status: str
    reason: str = ""
    wasxfail: bool = False

    @classmethod
    def of(cls, report: pytest.TestReport) -> "Phase":
        reason = getattr(report, "wasxfail", "")
        if report.failed:
            crash = getattr(report.longrepr, "reprcrash", None)
            reason = crash.message if crash else str(report.longrepr)
        elif report.skipped and not reason:
            reason = report.longrepr[2] if isinstance(report.longrepr, tuple) else str(report.longrepr)
        return cls(report.outcome, str(reason), hasattr(report, "wasxfail"))


@dataclass
class Outcome:
    nodeid: str
    phases: dict[str, Phase] = field(default_factory=dict)
    kind: str | None = None
    profile: dict | None = None
    evidence: dict | None = None
    failures: list[dict] = field(default_factory=list)
    diagnostics: list[dict] = field(default_factory=list)
    actions: list[dict] = field(default_factory=list)
    standalone: dict | None = None
    inputs: dict[str, int] | None = None
    missing_tool: bool = False
    violation: str | None = None
    # The constraints of the model that may be the only reason why it rejects a fault.
    bounds: list[str] = field(default_factory=list)

    def revoke(self) -> None:
        """
        Withdraws the credit of a node that failed after its examples were verified.
        """
        self.kind = self.inputs = self.evidence = None


@dataclass
class Run:
    manifest: Manifest = field(default_factory=Manifest)
    outcomes: list[Outcome] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def start(self, outcome: Outcome, *, replaces: Outcome | None) -> None:
        """
        Adds the outcome of a new attempt. Only an earlier attempt of the same item gives
        way, so a second execution of one node ID still counts as a duplicate.
        """
        if replaces:
            self.outcomes = [entry for entry in self.outcomes if entry is not replaces]
        self.outcomes.append(outcome)


@dataclass(frozen=True)
class Policy:
    partial: bool = False
    skip_missing_tools: bool = False


def policy(config: pytest.Config) -> Policy:
    return Policy(config.getoption("tla_partial"),
                  config.getoption("tla_skip_missing_tools") or config.getini("tla_skip_missing_tools"))


@dataclass
class Verdict:
    """Whether the session met its obligations. Pytest's own failures are not part of it."""

    met: bool
    report: dict
    lines: list[str]
    actions: list[dict]

    def review(self, assessment: dict) -> None:
        self.report.update(assessment)
        self.met = self.met and not assessment["gaps"]


_CREDIT = {"PASS", "KNOWN VIOLATION"}


def _status(node: Node, result: Outcome | None) -> tuple[str, str]:
    if result is None:
        return "MISSING", "No trusted result"
    phases = result.phases
    if "setup" not in phases or "teardown" not in phases:
        return "MISSING", "Incomplete pytest lifecycle"
    for status in ("failed", "skipped"):
        for name, phase in phases.items():
            if phase.status == status:
                return status.upper(), f"{name}: {phase.reason}"
    if phases.keys() != {"setup", "call", "teardown"}:
        return "MISSING", "Incomplete pytest lifecycle"
    if any(p.wasxfail for p in phases.values()):
        return "MISSING", "Unexpected pass (XPASS)"
    if result.failures:
        return "FAILED", "Verification failure suppressed during test execution"
    if node.standalone:
        if result.standalone and result.standalone["status"] == "passed":
            return "PASS", ""
    elif result.kind == "known_violation":
        return "KNOWN VIOLATION", ""
    elif result.kind in ("control", "fault"):
        return "PASS", ""
    return "MISSING", "Verification did not finish"


def _trusted(run: Run, errors: list[str]) -> dict[str, Outcome]:
    """
    Selects the outcomes that can earn credit. Every copy of duplicate work and every node
    of a contract with conflicting revisions is left out and reported in `errors`.
    """
    counts = Counter(o.nodeid for o in run.outcomes)
    selected = {node.nodeid for node in run.manifest.nodes}
    for node in sorted(counts):
        if node not in selected:
            errors.append(f"Unexpected TLA+ execution: {node}")
        elif counts[node] > 1:
            errors.append(f"Duplicate TLA+ execution: {node}")
    results = {o.nodeid: o for o in run.outcomes if o.nodeid in selected and counts[o.nodeid] == 1}
    for contract in run.manifest.contracts:
        profiles = [results[node].profile for node in contract if node in results and results[node].profile]
        if any(profile != profiles[0] for profile in profiles):
            errors.append(f"Conflicting TLA+ revisions: {', '.join(contract)}")
            for node in contract:
                results.pop(node, None)
    return results


def finish(run: Run, *, stopped: bool = False, policy: Policy = Policy()) -> Verdict:
    """
    Decides the credit of every selected node. After an early stop the printed lines only
    count the nodes that never ran. The report still names them.
    """
    errors = list(run.errors)
    started = {outcome.nodeid for outcome in run.outcomes}
    unstarted = {n.nodeid for n in run.manifest.nodes if n.nodeid not in started} if stopped else set()
    results = _trusted(run, errors)
    statuses = {n.nodeid: _status(n, results.get(n.nodeid)) for n in run.manifest.nodes}
    obligations, lines, actions = [], [], []
    evidence, diagnostics, failures, models = {}, {}, {}, {}
    verified = 0
    unmet = False
    for group in run.manifest.groups:
        draws = [results[node].inputs for node in group.ids
                 if node in results and statuses[node][0] in _CREDIT]
        if any(counter != draws[0] for counter in draws):
            for node in group.ids:
                if node in statuses and statuses[node][0] in _CREDIT:
                    statuses[node] = "FAILED", "Control and fault covered different generated inputs"
        for node, fault in zip(group.ids, group.faults):
            status, reason = statuses.get(node, ("NOT SELECTED", "Outside the current selection"))
            if status == "KNOWN VIOLATION":
                reason = group.violates
            elif status == "PASS" and results[node].bounds:
                reason = f"{', '.join(results[node].bounds)} may be the reason for the rejection"
            if status in _CREDIT:
                verified += 1
            elif status == "NOT SELECTED":
                unmet |= not policy.partial
            elif status == "SKIPPED":
                unmet |= not (results[node].missing_tool and policy.skip_missing_tools)
            else:
                unmet = True
            obligations.append(dict(nodeid=node, model=group.model, scenario=group.scenario,
                                    fault=fault, status=status, reason=reason))
            if node in unstarted:
                continue
            label = f"{group.model} / {group.scenario} / {fault or 'control'}"
            line = f"{status:14}{label}  {node or ''}".rstrip()
            lines.append(f"{line}  ({reason})" if reason else line)

    printed = list(errors)
    for node in run.manifest.nodes:
        result = results.get(node.nodeid)
        status, reason = statuses[node.nodeid]
        unmet |= status == "FAILED"
        if status == "MISSING" and not (result and any(p.wasxfail for p in result.phases.values())):
            errors.append(f"Missing TLA+ verification: {node.nodeid} ({reason})")
            if node.nodeid not in unstarted:
                printed.append(errors[-1])
        if node.standalone:
            model = result.standalone if result else None
            if status == "SKIPPED":
                model = {"status": "skipped"}
            elif not model or status != "PASS" and model["status"] == "passed":
                model = {"status": "unresolved"}
            models[node.standalone] = model
        if not result:
            continue
        if status == "PASS" and result.evidence:
            evidence[node.evidence_key] = result.evidence
        if result.failures:
            failures[node.evidence_key] = result.failures
        if result.diagnostics:
            diagnostics[node.evidence_key] = result.diagnostics
        credit = status == "PASS" and result.kind == "control"
        actions.extend(dict(action, credit=credit) for action in result.actions)

    if verified != len(obligations):
        lines.append(f"Verification incomplete: {verified} of {len(obligations)} obligations verified")
    lines.extend(printed)
    if unstarted:
        checks = "check" if len(unstarted) == 1 else "checks"
        lines.append(f"{len(unstarted)} TLA+ {checks} did not run because pytest stopped early")
    complete = (not errors and verified == len(obligations)
                and all(status in _CREDIT for status, _ in statuses.values()))
    report = dict(evidence=evidence, failures=failures, diagnostics=diagnostics,
                  obligations=obligations, verified=verified, required=len(obligations), complete=complete)
    if models:
        report["models"] = models
    # Every test of a broken model finds the same path.
    if violations := {outcome.violation for outcome in run.outcomes if outcome.violation}:
        report["model_violations"] = sorted(violations)
    if errors:
        report["errors"] = errors
    return Verdict(not (unmet or errors), report, lines, actions)


def encode(run: Run) -> str:
    return json.dumps(dict(version=1, **asdict(run)), separators=(",", ":"), allow_nan=False)


def _require(condition) -> None:
    if not condition:
        raise ValueError("Invalid verification payload")


def _name(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _names(value) -> bool:
    return isinstance(value, list) and all(map(_name, value))


def _digest(value) -> bool:
    return isinstance(value, str) and bool(re.fullmatch("[0-9a-f]{64}", value))


def _profile(profile: dict) -> None:
    _require(_name(profile["model"]) and _digest(profile["sha256"]))
    _require(_names(profile["fields"]) and profile["fields"] and _names(profile["invariants"]))
    _require(all(_name(n) and _digest(d) for n, d in profile["dependencies"].items()))
    if "config" in profile or "config_sha256" in profile:
        _require(_name(profile["config"]) and _digest(profile["config_sha256"]))
    for label, actions in profile.get("actions", {}).items():
        _require(_name(label) and _names(actions) and actions)


def _declarations(manifest: Manifest) -> dict:
    nodes = {node.nodeid: node for node in manifest.nodes}
    _require(len(nodes) == len(manifest.nodes) == len({node.evidence_key for node in manifest.nodes}))
    for node in manifest.nodes:
        _require(_name(node.nodeid) and _name(node.evidence_key) and type(node.generated) is bool)
        _require(node.standalone is None or _name(node.standalone) and not node.generated)
    _require(isinstance(manifest.contracts, list))
    membership = {}
    for contract in manifest.contracts:
        _require(_names(contract) and contract and contract == sorted(contract))
        for node in contract:
            _require(node not in membership)
            membership[node] = contract[0]
    _require(membership.keys() == {n.nodeid for n in manifest.nodes if not n.standalone})
    cases = {}
    for group in manifest.groups:
        _require(_name(group.model) and _name(group.scenario))
        _require(isinstance(group.faults, list) and isinstance(group.ids, list))
        _require(len(group.faults) == len(group.ids) and group.faults[0] is None)
        _require(_names(group.faults[1:]) and len(set(group.faults)) == len(group.faults))
        _require(group.violates is None or _name(group.violates) and len(group.ids) == 1)
        if all(node is None for node in group.ids):
            continue
        _require(_names(group.ids) and len({membership[n] for n in group.ids if n in membership}) == 1)
        for node, fault in zip(group.ids, group.faults):
            _require(node not in cases)
            cases[node] = group, fault
    return cases


def _validate(node: Node, outcome: Outcome, case) -> None:
    from ._evidence import histories, rejection

    for rows in (outcome.failures, outcome.actions, outcome.diagnostics):
        _require(isinstance(rows, list) and all(isinstance(row, dict) for row in rows))
    for action in outcome.actions:
        _require(_name(action["profile"]["model"]))
        if action["status"] == "unresolved":
            _require(_name(action["reason"]))
        else:
            _require(action["status"] == "resolved")
            _profile(action["profile"])
            if outcome.kind:
                _require(action["profile"] == outcome.profile)
            for key in ("reachable", "hidden_names", "observed", "possible"):
                _require(_names(action[key]))
            observed, possible = set(action["observed"]), set(action["possible"])
            _require(not observed & possible and observed | possible <= set(action["reachable"]))
    _require(outcome.phases and outcome.phases.keys() <= {"setup", "call", "teardown"})
    for phase in outcome.phases.values():
        _require(phase.status in ("passed", "failed", "skipped"))
        _require(isinstance(phase.reason, str) and type(phase.wasxfail) is bool)
    _require(type(outcome.missing_tool) is bool)
    _require(_names(outcome.bounds))
    _require(outcome.violation is None or _name(outcome.violation) and outcome.kind is None)
    if outcome.failures:
        _require(outcome.kind is None and outcome.phases["call"].status != "passed")
    if outcome.missing_tool:
        _require(outcome.phases["call"].status == "skipped" and not outcome.evidence)
    if node.standalone:
        _require(outcome.kind is None and outcome.inputs is None and outcome.evidence is None)
        if outcome.standalone is not None:
            status = outcome.standalone["status"]
            _require(status in ("passed", "skipped", "violation", "unresolved"))
            if status == "passed":
                for key in ("generated", "distinct"):
                    _require(type(outcome.standalone[key]) is int and outcome.standalone[key] >= 0)
        return

    _require(outcome.standalone is None)
    group, fault = case or (None, None)
    if outcome.profile is not None:
        _profile(outcome.profile)
    if outcome.kind:
        expected = "known_violation" if group and group.violates else "fault" if fault else "control"
        _require(outcome.kind == expected and outcome.profile is not None)
        if node.generated and group and len(group.ids) > 1:
            _require(outcome.inputs)
    else:
        _require(outcome.kind is None and outcome.evidence is None)
    if outcome.inputs is not None:
        _require(node.generated and outcome.inputs)
        for digest, count in outcome.inputs.items():
            _require(_digest(digest) and type(count) is int and count > 0)
    if outcome.evidence is not None:
        _require(isinstance(outcome.evidence, dict) and outcome.kind in ("control", "fault"))
        _require(node.generated == ("examples" in outcome.evidence))
        for _, example in histories(node.nodeid, outcome.evidence):
            _require(rejection(example, outcome.profile, fault=fault) is None)
            _require(example.get("scenario") == (group.scenario if group else None))
        if outcome.inputs:
            _require(len(outcome.evidence["examples"]) == sum(outcome.inputs.values()))


def _decode(payload: str) -> Run:
    data = json.loads(payload)
    _require(type(data["version"]) is int and data["version"] == 1)
    _require(data["errors"] == [])
    spec = data["manifest"]
    _require(all(isinstance(spec[k], list) for k in ("nodes", "groups", "contracts")))
    manifest = Manifest([Node(**n) for n in spec["nodes"]], [Group(**g) for g in spec["groups"]], spec["contracts"])
    nodes = {n.nodeid: n for n in manifest.nodes}
    cases = _declarations(manifest)
    outcomes = []
    _require(isinstance(data["outcomes"], list))
    for entry in data["outcomes"]:
        outcome = Outcome(**entry)
        outcome.phases = {name: Phase(**p) for name, p in outcome.phases.items()}
        _validate(nodes[outcome.nodeid], outcome, cases.get(outcome.nodeid))
        outcomes.append(outcome)
    return Run(manifest, outcomes)


def merge(payloads: Sequence[str], *, lost: Sequence[str]) -> Run:
    """
    Combines the payloads of all workers. A worker may complete no tests, but every worker
    must agree on the selection. Problems become errors of the combined run.
    """
    workers, errors = [], []
    for payload in payloads:
        try:
            workers.append(_decode(payload))
        except (ValueError, TypeError, KeyError, AttributeError, IndexError, RecursionError):
            errors.append("Invalid TLA+ worker result")
    if not workers:
        return Run(errors=errors or ["No TLA+ worker results"] if errors or lost else [])
    manifest = workers[0].manifest
    if any(worker.manifest != manifest for worker in workers):
        return Run(errors=["Inconsistent TLA+ worker manifests"])
    if manifest.nodes:
        errors.extend(f"Lost TLA+ worker: {name}" for name in lost)
    outcomes = [result for worker in workers for result in worker.outcomes]
    return Run(manifest, outcomes, errors)
