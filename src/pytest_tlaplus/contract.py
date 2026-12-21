from collections.abc import Callable
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path

from ._config import TraceConfig, read_config
from ._projection import Projection, Scalar, Trace, validate_identifiers
from ._tlc import ToolError, first_mismatch


class ObligationError(AssertionError):
    pass


class SurvivedFault(ObligationError):
    pass


@dataclass(frozen=True)
class Fault:
    name: str
    observation: int
    evidence: Callable[[Trace], bool]
    layer: str = "implementation"

    def __post_init__(self):
        if not isinstance(self.name, str) or not self.name.strip() or self.name == "control":
            raise ValueError("Expected a nonempty fault name other than 'control'")
        if self.layer not in ("implementation", "observer"):
            raise ValueError("Unknown mutation layer")
        if type(self.observation) is not int or self.observation < 1:
            raise ValueError("Expected a positive observation number")


@dataclass(frozen=True)
class Scenario:
    name: str
    activated: Callable[[Trace], bool]
    faults: tuple[Fault, ...] = ()

    def __post_init__(self):
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("Expected a nonempty scenario name")
        if len({fault.name for fault in self.faults}) != len(self.faults):
            raise ValueError(f"Duplicate fault name in scenario {self.name!r}")


class TraceMismatch(AssertionError):
    def __init__(self, message: str, *, observation: int | None = None):
        super().__init__(message)
        self.observation = observation


def _evaluate(name: str, predicate: Callable[[Trace], bool], rows: Trace) -> bool:
    result = predicate(rows)
    if not isinstance(result, bool):
        raise ValueError(f"Predicate for {name!r} must return a bool")
    return result


@dataclass(frozen=True)
class Contract:
    module: Path
    fields: tuple[str, ...]
    invariants: tuple[str, ...] = ()
    scenarios: tuple[Scenario, ...] = ()
    config: Path | None = None
    _settings: TraceConfig = field(init=False, repr=False, default=TraceConfig())

    def __post_init__(self):
        if self.config is not None:
            settings = read_config(self.config)
            object.__setattr__(self, "_settings", settings)
            rules = tuple(dict.fromkeys((*self.invariants, *settings.invariants)))
            object.__setattr__(self, "invariants", rules)
        reserved = {"PTindex", "PTsamples", "PTmatches", "PTinit", "PTnext", "PTincomplete"}
        for name in (*self.fields, *self.invariants, self._settings.init, self._settings.next):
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
        self, observations: Trace, *, scenario: str | None = None, fault: str | None = None
    ) -> None:
        self._verify(observations, scenario=scenario, fault=fault)

    def _verify(
        self, observations: Trace, *, scenario: str | None = None, fault: str | None = None
    ) -> dict[str, str]:
        required = self.scenario(scenario)
        challenge = None
        if fault is not None:
            if required:
                challenge = next((item for item in required.faults if item.name == fault), None)
            if challenge is None:
                raise ValueError(f"Unknown fault {fault!r} for scenario {scenario!r}")

        index, dependencies = self._check_trace(observations)
        if index is not None:
            mismatch = TraceMismatch(
                f"{self.module.stem}: no matching TLA+ path at observation {index}",
                observation=index,
            )
            if not challenge:
                raise mismatch
            if index != challenge.observation:
                raise ObligationError(
                    f"Fault {fault!r} expected rejection at observation "
                    f"{challenge.observation}, got {index}"
                ) from mismatch
            if not _evaluate(challenge.name, challenge.evidence, observations):
                raise ObligationError(f"No evidence for fault {fault!r}") from mismatch
            return dependencies

        if challenge:
            raise SurvivedFault(f"Fault {fault!r} survived trace validation")
        if required:
            if not _evaluate(required.name, required.activated, observations):
                raise ObligationError(f"Scenario {required.name!r} was not activated")
            for item in required.faults:
                if _evaluate(item.name, item.evidence, observations):
                    raise ObligationError(f"Control already shows fault {item.name!r}")
        return dependencies

    def _projection(self) -> Projection:
        if self.module.suffix != ".tla" or not self.module.is_file():
            raise ToolError(f"Cannot find TLA+ module {self.module}")
        validate_identifiers(self.module.stem, *self.invariants)
        return Projection(self.fields)

    def _check_trace(self, observations: Trace) -> tuple[int | None, dict[str, str]]:
        samples = self._projection().samples(observations)
        self._check_config()
        result = first_mismatch(self.module, self._wrapper(samples), len(samples), self._settings.constants)
        self._check_config()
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

    def _wrapper(self, samples: list[str]) -> str:
        match = " /\\ ".join(f"{key} = PTsamples[PTindex].{key}" for key in self.fields)
        for invariant in self.invariants:
            match += f" /\\ ({invariant})"
        return f"""---------------- MODULE PytestTrace ----------------
EXTENDS {self.module.stem}, Integers
VARIABLE PTindex
PTsamples == <<{", ".join(samples)}>>
PTmatches == {match}
PTinit == {self._settings.init} /\\ PTindex = 1 /\\ PTmatches
PTnext == /\\ PTindex < {len(samples)}
          /\\ {self._settings.next}
          /\\ PTindex' = PTindex + 1
          /\\ PTmatches'
PTincomplete == PTindex < {len(samples)}
======================================================
"""
