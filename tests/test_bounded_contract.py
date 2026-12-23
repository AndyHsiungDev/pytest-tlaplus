import pytest

from pytest_tlaplus import Fault, ObligationError, Scenario, TraceMismatch
from tests.gate import gate, visits


def test_labels_constrain_only_the_incoming_action(tmp_path):
    contract = gate(tmp_path, actions={"entered": ("Enter",), "reset": ("Reset",)})
    rows = visits(0, 1, 0)
    contract.check(rows)
    contract.check(rows, labels=[None, "entered", "reset"])
    with pytest.raises(TraceMismatch) as error:
        contract.check(rows, labels=[None, "entered", "entered"])
    assert error.value.observation == 3
    assert error.value.details["reason"] == "action"
    for labels in ([None], ["entered", None, None], [None, "typo", None]):
        with pytest.raises(ValueError, match="label"):
            contract.check(rows, labels=labels)


def test_shifted_fault_and_unavoidable_violation(tmp_path):
    fault = Fault("over", lambda row: row["visits"] == 3, lambda rows: len(rows) > 3)
    contract = gate(tmp_path, invariants=("FewVisits",), scenarios=(
        Scenario("limit", bool, (fault,)), Scenario("gap", bool, violates="FewVisits"),
    ))
    contract.check(visits(0, 1, 0, 1, 2, 3), scenario="limit", fault="over")
    with pytest.raises(ObligationError, match="visits"):
        contract.check(visits(0, 2, 3, 3), scenario="limit", fault="over")
    contract.check(visits(0, 1, 2, 3), scenario="gap")
    with pytest.raises(ObligationError, match="FewVisits"):
        contract.check(visits(0, 1, 2), scenario="gap")
    with pytest.raises(TraceMismatch, match="observation 2"):
        contract.check(visits(0, 3), scenario="gap")


def test_violation_is_required_on_every_path(tmp_path):
    module = tmp_path / "Merge.tla"
    module.write_text(r"""---- MODULE Merge ----
VARIABLES x, healthy
Init == x = 0 /\ healthy \in BOOLEAN
Next == \/ x = 0 /\ x' = 1 /\ healthy' = ~healthy
        \/ x = 1 /\ x' = 2 /\ healthy' = TRUE
Safe == healthy
====
""")
    from pytest_tlaplus import Contract
    contract = Contract(module, ("x",), scenarios=(Scenario("gap", bool, violates="Safe"),))
    rows = [{"x": i} for i in range(3)]
    contract.check(rows, scenario="gap")
    module.write_text(module.read_text().replace("~healthy", "TRUE"))
    with pytest.raises(ObligationError, match="Safe"):
        contract.check(rows, scenario="gap")


def test_invalid_faults_and_known_gaps():
    with pytest.raises(ValueError, match="fault"):
        Scenario("gap", bool, (Fault("f", 2, bool),), violates="Safe")

    async def predicate(row):
        return True

    with pytest.raises(ValueError, match="synchronous"):
        Fault("f", predicate, bool)
