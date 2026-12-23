"""Bind a test's control and challenges before pytest filters its inputs."""

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass

import pytest

from .contract import Contract, Scenario


def _variants(scenario: Scenario) -> tuple[str | None, ...]:
    return (None, *(fault.name for fault in scenario.faults))


def _declaration(marker: pytest.Mark | None) -> tuple[Contract, Scenario] | None:
    if not marker or not marker.args or not isinstance(marker.args[0], Contract):
        return None
    contract = marker.args[0]
    scenario = contract.scenario(marker.kwargs.get("scenario"))
    return (contract, scenario) if scenario else None


def parametrize(metafunc: pytest.Metafunc) -> None:
    declaration = _declaration(metafunc.definition.get_closest_marker("tla"))
    if declaration is None:
        return
    _, scenario = declaration
    if not scenario.faults:
        return
    if "tla_fault" not in metafunc.fixturenames:
        raise pytest.UsageError(f"Scenario {scenario.name!r} requires the tla_fault fixture")
    variants = _variants(scenario)
    metafunc.parametrize("tla_fault", variants, ids=[fault or "control" for fault in variants])


def reject_distributed_scenario(item: pytest.Item) -> None:
    """Fail an unsupported scenario before its fixtures run, not during collection."""
    if (
        hasattr(item.config, "workerinput")
        and _declaration(item.get_closest_marker("tla")) is not None
    ):
        pytest.fail("TLA+ scenario obligations require a single pytest process", pytrace=False)


@dataclass
class Case:
    contract: Contract
    scenario: str
    fault: str | None
    nodeid: str
    witnessed: bool = False
    inputs: Counter | None = None

    @property
    def label(self) -> str:
        return f"{self.contract.module.stem} / {self.scenario} / {self.fault or 'control'}"


def _cases(contract: Contract, scenario: Scenario, nodeid: str) -> dict[str | None, Case]:
    return {fault: Case(contract, scenario.name, fault, nodeid) for fault in _variants(scenario)}


_case = pytest.StashKey[Case]()
_siblings = pytest.StashKey[dict[str | None, Case]]()


def bind(items: Iterable[pytest.Item]) -> None:
    """Pair the cases for one function before pytest selects individual node IDs."""
    # Pytest can renumber direct parameter indices across the entire product.
    # Each variant still visits the other inputs in the same order, including
    # repeated values. Count their occurrences before selection or reordering.
    positions = Counter()
    groups = {}
    for item in items:
        if not isinstance(item, pytest.Function):
            continue
        declaration = _declaration(item.get_closest_marker("tla"))
        if declaration is None:
            continue
        contract, scenario = declaration
        fault = item.callspec.params["tla_fault"] if scenario.faults else None
        variant = (id(contract), scenario.name, fault)
        group = (id(contract), scenario.name, positions[variant])
        positions[variant] += 1
        if group not in groups:
            groups[group] = _cases(contract, scenario, item.nodeid)
        siblings = groups[group]
        siblings[fault].nodeid = item.nodeid
        item.stash[_case] = siblings[fault]
        item.stash[_siblings] = siblings


def required(items: Iterable[pytest.Item]) -> list[Case]:
    """Selecting one variant activates its siblings and the contract's scenarios."""
    contracts = {}
    selected = set()
    groups = {}
    for item in items:
        if _case not in item.stash:
            continue
        bound = item.stash[_case]
        contracts[id(bound.contract)] = bound.contract
        selected.add((id(bound.contract), bound.scenario))
        siblings = item.stash[_siblings]
        groups[id(siblings)] = siblings

    result = [entry for siblings in groups.values() for entry in siblings.values()]
    for identity, contract in contracts.items():
        for scenario in contract.scenarios:
            if (identity, scenario.name) not in selected:
                result.extend(_cases(contract, scenario, "no selected test").values())
    return result


def case_for(item: pytest.Function, marker: pytest.Mark, contract: Contract) -> Case | None:
    bound = item.stash.get(_case, None)
    if bound is None:
        if contract.scenarios:
            pytest.fail("TLA+ scenario was not collected", pytrace=False)
        return None
    if (
        bound.contract is not contract
        or bound.scenario != marker.kwargs.get("scenario")
        or bound.fault != item.funcargs.get("tla_fault")
    ):
        pytest.fail("TLA+ scenario or fault changed after collection", pytrace=False)
    return bound


def pair_inputs(item: pytest.Function, inputs: Counter) -> None:
    for sibling in item.stash[_siblings].values():
        if sibling.witnessed and sibling.inputs != inputs:
            pytest.fail("Control and fault covered different generated inputs", pytrace=False)
    item.stash[_case].inputs = inputs
