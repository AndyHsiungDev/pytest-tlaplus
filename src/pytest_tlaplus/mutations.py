from collections.abc import Callable
from pathlib import Path

from ._tlc import violates
from .contract import Contract, ObligationError, SurvivedFault, Trace


def audit_mutations(
    contract: Contract, scenario: str, invariant: str, mutant: Path,
    run: Callable[[str | None], Trace],
) -> list[dict]:
    required = contract.scenario(scenario)
    if not required or not required.faults or contract.invariants != (invariant,):
        raise ValueError("Provide a scenario with faults and a single matching invariant")
    if mutant.name != contract.module.name:
        raise ValueError("Mutate a copy of the same module")
    contract.check(run(None), scenario=scenario)
    if violates(contract.module, invariant, contract._settings, timeout=contract.timeout):
        raise ObligationError(f"Healthy model violates {invariant}")
    common = dict(scenario=scenario, invariant=invariant, model=contract.module.stem)
    records = [
        dict(common, layer="control", status="passed"),
        dict(common, layer="model", status="killed" if violates(mutant, invariant, contract._settings, timeout=contract.timeout) else "survived"),
    ]
    for fault in required.faults:
        rows = run(fault.name)
        record = dict(common, layer=fault.layer, fault=fault.name, expected="predicate" if callable(fault.observation) else fault.observation)
        try:
            result = contract._verify(rows, scenario=scenario, fault=fault.name)
        except SurvivedFault:
            record.update(status="survived")
        else:
            record.update(status="killed", observation=result.rejection["observation"])
        records.append(record)
    return records
