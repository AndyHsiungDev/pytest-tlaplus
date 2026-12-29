from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from hashlib import sha256
from inspect import iscoroutinefunction
from pathlib import Path

from . import _labels
from ._config import TraceConfig, read_config
from ._labels import ActionMap, Labels
from ._matching import Match, avoiding, match, violation_text
from ._projection import Projection, Scalar, Trace, validate_identifiers
from ._recorder import Origin
from ._rejection import explain, origin_text
from ._tlc import PropertyViolation as PropertyViolation
from ._tools import ToolError as ToolError


def validate_timeout(value: float) -> float:
    # poll() uses a signed integer number of milliseconds on some platforms.
    if type(value) not in (int, float) or not 0 < value <= (2**31 - 1) / 1000:
        raise ValueError("timeout must be a positive finite number of seconds up to 2147483.647")
    return value


class ObligationError(AssertionError):
    result: Match | None = None


class SurvivedFault(ObligationError):
    pass


@dataclass(frozen=True)
class Fault:
    name: str
    observation: int | Callable[[Mapping[str, Scalar]], bool]
    evidence: Callable[[Trace], bool]
    layer: str = "implementation"

    def __post_init__(self):
        if not isinstance(self.name, str) or not self.name.strip() or self.name == "control":
            raise ValueError("Expected a nonempty fault name other than 'control'")
        if self.layer not in ("implementation", "observer"):
            raise ValueError("Unknown mutation layer")
        target = self.observation
        if type(target) is int and target > 0:
            return
        if not callable(target) or iscoroutinefunction(target) or iscoroutinefunction(target.__call__):
            raise ValueError("Expected a positive observation number or synchronous predicate")

    def matches(self, index: int, rows: Trace) -> bool:
        if callable(self.observation):
            return _evaluate(self.name, self.observation, rows[index - 1])
        return self.observation == index


@dataclass(frozen=True)
class Scenario:
    name: str
    activated: Callable[[Trace], bool]
    faults: tuple[Fault, ...] = ()
    violates: str | None = None

    def __post_init__(self):
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("Expected a nonempty scenario name")
        if len({fault.name for fault in self.faults}) != len(self.faults):
            raise ValueError(f"Duplicate fault name in scenario {self.name!r}")
        if self.violates is not None:
            validate_identifiers(self.violates)
            if self.faults:
                raise ValueError("Cannot combine violates with faults")


class TraceMismatch(AssertionError):
    result: Match | None = None

    def __init__(self, message: str, *, observation: int | None = None, details: dict | None = None):
        super().__init__(message)
        self.observation = observation
        self.details = details


def _evaluate(name, predicate, value) -> bool:
    result = predicate(value)
    if not isinstance(result, bool):
        if hasattr(result, "close") and hasattr(result, "__await__"):
            result.close()
        raise ValueError(f"Predicate for {name!r} must return a bool")
    return result


@dataclass(frozen=True)
class Contract:
    module: Path
    fields: tuple[str, ...]
    invariants: tuple[str, ...] = ()
    scenarios: tuple[Scenario, ...] = ()
    config: Path | None = None
    actions: ActionMap = field(default_factory=dict, kw_only=True, hash=False)
    timeout: float = field(default=30, kw_only=True)
    _settings: TraceConfig = field(init=False, repr=False, default=TraceConfig())

    def __post_init__(self):
        validate_timeout(self.timeout)
        object.__setattr__(self, "actions", _labels.normalize(self.actions))
        if self.config is not None:
            settings = read_config(self.config)
            object.__setattr__(self, "_settings", settings)
            rules = tuple(dict.fromkeys((*self.invariants, *settings.invariants)))
            object.__setattr__(self, "invariants", rules)
        reserved = {"PTview", "PTindex", "PTsamples", "PTmatches", "PTinit", "PTnext", "PTincomplete"}
        for name in (*self.fields, *self.invariants, *self._settings.operators):
            if isinstance(name, str) and name in reserved:
                raise ValueError(f"{name} is reserved by the trace checker")
        if len({scenario.name for scenario in self.scenarios}) != len(self.scenarios):
            raise ValueError("Duplicate scenario name in contract")

    def scenario(self, name: str | None) -> Scenario | None:
        if not self.scenarios and name is None:
            return None
        for scenario in self.scenarios:
            if scenario.name == name:
                return scenario
        raise ValueError(f"Expected a declared scenario for {self.module.stem}, got {name!r}")

    def check(
        self, observations: Trace, *, scenario: str | None = None, fault: str | None = None,
        labels: Labels | None = None,
    ) -> None:
        self._verify(observations, scenario=scenario, fault=fault, labels=labels)

    def _verify(
        self, observations: Trace, *, scenario: str | None = None, fault: str | None = None,
        labels: Labels | None = None, origins: Sequence[Origin] | None = None,
    ) -> Match:
        required = self.scenario(scenario)
        challenge = None
        if fault is not None:
            if required:
                challenge = next((item for item in required.faults if item.name == fault), None)
            if challenge is None:
                raise ValueError(f"Unknown fault {fault!r} for scenario {scenario!r}")

        monitor = required.violates if required else None
        result = self._match(observations, labels=labels, monitor=monitor, origins=origins)
        try:
            self._obligation(result, observations, required, challenge)
        except (TraceMismatch, ObligationError, ValueError) as exc:
            exc.result = result
            raise
        # The verdict on the application comes first. Only a pass depends on the model.
        if result.violation:
            broken = PropertyViolation(result.violation)
            broken.result = result
            raise broken
        return result

    def _obligation(self, result: Match, rows: Trace, required: Scenario | None, challenge: Fault | None):
        if details := result.rejection:
            index = details["observation"]
            mismatch = self._mismatch(details, rows)
            if not challenge:
                raise mismatch
            if not challenge.matches(index, rows):
                expected = challenge.observation
                if callable(expected):
                    reason = f"observation predicate rejected row {index}"
                else:
                    row = rows[expected - 1] if expected <= len(rows) else "<absent>"
                    reason = f"expected rejection at observation {expected}, got {index}. Expected row {row}"
                raise ObligationError(
                    f"Fault {challenge.name!r} {reason}. Actual row {rows[index - 1]}"
                ) from mismatch
            if not _evaluate(challenge.name, challenge.evidence, rows):
                raise ObligationError(f"No evidence for fault {challenge.name!r}") from mismatch
            result.kind = "fault"
            return
        if challenge:
            raise SurvivedFault(f"Fault {challenge.name!r} survived trace validation")
        if required:
            if not _evaluate(required.name, required.activated, rows):
                raise ObligationError(f"Scenario {required.name!r} was not activated")
            if required.violates:
                result.counterexample = avoiding(result, rule=required.violates)
                if result.counterexample is not None:
                    raise ObligationError(
                        f"Scenario {required.name!r} admits a path satisfying {required.violates} throughout"
                    )
                result.kind = "known_violation"
            for item in required.faults:
                if _evaluate(item.name, item.evidence, rows):
                    raise ObligationError(f"Control already shows fault {item.name!r}")

    def _mismatch(self, details: dict, rows: Trace) -> TraceMismatch:
        return TraceMismatch(explain(self.module.stem, details, rows),
                             observation=details["observation"], details=details)

    def _projection(self) -> Projection:
        if self.module.suffix != ".tla" or not self.module.is_file():
            raise ToolError(f"Cannot find TLA+ module {self.module}")
        validate_identifiers(self.module.stem, *self.invariants)
        return Projection(self.fields)

    def _graph(self, monitor: str | None = None):
        from ._reuse import load

        rules = self.invariants
        if monitor and monitor not in rules:
            rules = (*rules, monitor)
        self._check_config()
        graph = load(self.module, self._settings, self.fields, rules, timeout=self.timeout)
        self._check_config()
        for label, names in self.actions.items():
            if unknown := set(names) - graph.actions:
                raise ValueError(f"Unknown model actions for label {label!r}: {sorted(unknown)}")
        return graph

    def _violation(self, graph) -> str | None:
        from ._graph import counterexample

        required = frozenset(self._settings.invariants)
        steps = counterexample(graph, required)
        return steps and violation_text(self.module.stem, self.config.name, required, steps)

    def _match(
        self, observations: Trace, *, labels: Labels | None, monitor: str | None,
        origins: Sequence[Origin] | None = None,
    ) -> Match:
        projection = self._projection()
        required = frozenset(name for name in self.invariants if name != monitor)
        try:
            keys = projection.trace(observations)
            allowed = _labels.resolve(self.actions, labels, len(observations))
            graph = self._graph(monitor)
            result = match(graph, projection.fields, observations, keys, required, allowed)
        except (ValueError, ToolError) as exc:
            number = getattr(exc, "observation", None)
            if origins and number and (text := origin_text(origins[number - 1])):
                exc.add_note(text)
            raise
        result.violates = monitor
        result.violation = self._violation(graph)
        if result.rejection:
            index = result.rejection["observation"] - 1
            origin = origins[index] if origins else Origin()
            result.rejection.update(label=labels[index] if labels else None, call=origin.call, lines=list(origin.lines))
        # The graph lacks a step beyond a bound, although the model may allow it.
        if result.rejection and self._settings.bounds and result.rejection["reason"] != "invariant":
            result.rejection["bounds"] = list(self._settings.bounds)
        return result

    def _check_config(self):
        if self.config is None:
            return
        try:
            digest = sha256(self.config.read_bytes()).hexdigest()
        except OSError as exc:
            raise ToolError(f"Cannot read TLC configuration {self.config}: {exc}") from exc
        if digest != self._settings.digest:
            raise ToolError(f"TLC configuration changed. Reload the contract for {self.config}")
