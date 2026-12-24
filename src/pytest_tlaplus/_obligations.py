"""Bind a test's control and challenges before pytest filters its inputs."""

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass

import pytest

from ._evidence import portable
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


@dataclass
class Case:
    contract: Contract
    scenario: str
    fault: str | None
    nodeid: str | None = None


def _cases(contract: Contract, scenario: Scenario) -> dict[str | None, Case]:
    return {fault: Case(contract, scenario.name, fault) for fault in _variants(scenario)}


@dataclass(frozen=True)
class Identity:
    nodeid: str
    evidence_key: str


_identity = pytest.StashKey[Identity]()


def identify(item: pytest.Item) -> Identity:
    if _identity not in item.stash:
        root = item.config.invocation_params.dir
        path = portable(item.path, root)
        _, sep, suffix = item.nodeid.partition("::")
        item.stash[_identity] = Identity(item.nodeid, path + sep + suffix)
    return item.stash[_identity]


def tracked(item: pytest.Item) -> bool:
    return bool(item.get_closest_marker("tla") or item.config.getoption("tla_model_check"))


def capture(items: Iterable[pytest.Item]) -> None:
    """
    Keeps the original node IDs, because a scheduler can append grouping suffixes later.
    """
    for item in items:
        if tracked(item):
            identify(item)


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
            groups[group] = _cases(contract, scenario)
        siblings = groups[group]
        siblings[fault].nodeid = identify(item).nodeid
        item.stash[_case] = siblings[fault]
        item.stash[_siblings] = siblings


def required(items: Iterable[pytest.Item]) -> list[list[Case]]:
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

    result = [list(siblings.values()) for siblings in groups.values()]
    for identity, contract in contracts.items():
        for scenario in contract.scenarios:
            if (identity, scenario.name) not in selected:
                result.append(list(_cases(contract, scenario).values()))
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
