import subprocess
from pathlib import Path

import pytest

from pytest_tlaplus import Contract, Fault, Scenario, ToolError, TraceMismatch

APPROVAL = Path(__file__).parents[1] / "examples" / "Approval.tla"
PENDING = {"status": "pending", "decided": False}
APPROVED = {"status": "approved", "decided": True}


def test_approval_with_a_decision_matches_the_specification():
    contract = Contract(APPROVAL, fields=("status", "decided"))
    contract.check([PENDING, APPROVED])


@pytest.mark.parametrize("rows", [
    [PENDING, {"status": "approved", "decided": False}],
    [APPROVED, PENDING],
])
def test_impossible_histories_are_mismatches(rows):
    with pytest.raises(TraceMismatch, match="Approval"):
        Contract(APPROVAL, fields=("status", "decided")).check(rows)


@pytest.mark.parametrize("rows", [[], [PENDING], [PENDING, {"status": "approved"}]])
def test_missing_evidence_is_a_contract_error(rows):
    with pytest.raises(ValueError, match="observations|missing field"):
        Contract(APPROVAL, fields=("status", "decided")).check(rows)


def test_one_hidden_choice_must_explain_the_entire_history(tmp_path):
    module = tmp_path / "Hidden.tla"
    module.write_text(r"""
---------------- MODULE Hidden ----------------
EXTENDS Naturals
VARIABLES bit, step, visible
Init == /\ bit \in {0, 1}
        /\ step = 0
        /\ visible = bit
Next == /\ step < 2
        /\ step' = step + 1
        /\ UNCHANGED bit
        /\ visible' = IF step = 0 THEN 2 ELSE bit
===============================================
""")
    contract = Contract(module, fields=("visible",))
    contract.check([{"visible": n} for n in [0, 2, 0]])
    with pytest.raises(TraceMismatch, match="observation 3"):
        contract.check([{"visible": n} for n in [0, 2, 1]])


def test_a_contract_can_require_an_invariant_even_if_next_allows_the_bug(tmp_path):
    module = tmp_path / "Approval.tla"
    module.write_text(APPROVAL.read_text().replace("decided' = TRUE", "decided' = FALSE"))
    rows = [PENDING, {"status": "approved", "decided": False}]
    fields = ("status", "decided")
    Contract(module, fields=fields).check(rows)
    contract = Contract(module, fields=fields, invariants=("DecisionRecorded",))
    with pytest.raises(TraceMismatch, match="observation 2"):
        contract.check(rows)


def test_unavailable_tlc_is_a_tool_error(monkeypatch):
    monkeypatch.delenv("TLA2TOOLS_JAR", raising=False)
    with pytest.raises(ToolError, match="TLA2TOOLS_JAR"):
        Contract(APPROVAL, fields=("status", "decided")).check([PENDING, APPROVED])


def test_contract_rejects_ambiguous_scenario_names():
    scenario = Scenario("approve", activated=bool)
    with pytest.raises(ValueError, match="scenario"):
        Contract(APPROVAL, fields=("status",), scenarios=(scenario, scenario))


@pytest.mark.parametrize("names", [("control",), ("",), ("drop", "drop")])
def test_fault_ids_must_be_distinct_from_each_other_and_control(names):
    with pytest.raises(ValueError, match="fault"):
        Scenario(
            "approve",
            activated=bool,
            faults=tuple(Fault(name, observation=2, evidence=bool) for name in names),
        )


@pytest.mark.parametrize("index", [0, -1, None, True])
def test_fault_requires_a_positive_observation_number(index):
    with pytest.raises(ValueError, match="observation"):
        Fault("drop", observation=index, evidence=bool)


@pytest.mark.parametrize("definition", ["Init == (", "CONSTANT Initial\nInit == x = Initial"])
def test_invalid_module_or_missing_binding_is_a_tool_error(tmp_path, definition):
    module = tmp_path / "Broken.tla"
    module.write_text(f"""---- MODULE Broken ----
VARIABLE x
{definition}
Next == x' = 1
====
""")
    with pytest.raises(ToolError):
        Contract(module, fields=("x",)).check([{"x": 0}, {"x": 1}])


def test_tlc_timeout_is_a_tool_error(monkeypatch):
    def timeout(command, **kwargs):
        raise subprocess.TimeoutExpired(command, kwargs["timeout"])

    monkeypatch.setattr(subprocess, "run", timeout)
    with pytest.raises(ToolError, match="timed out"):
        Contract(APPROVAL, fields=("status", "decided")).check([PENDING, APPROVED])


@pytest.mark.parametrize(("status", "output"), [
    (0, "unrecognized output"),
    (0, "Model checking completed. No error has been found."),
    (12, "Invariant PTincomplete is violated by an unrelated tool"),
    (12, "Error: Invariant PTincomplete is violated."),
    (0, "Model checking completed. No error has been found.\n"
        "The depth of the complete state graph search is 2."),
])
def test_ambiguous_tool_output_cannot_decide_a_trace(monkeypatch, status, output):
    def unexpected(command, **kwargs):
        return subprocess.CompletedProcess(command, status, stdout=output)

    monkeypatch.setattr(subprocess, "run", unexpected)
    with pytest.raises(ToolError):
        Contract(APPROVAL, fields=("status", "decided")).check([PENDING, APPROVED])


@pytest.mark.parametrize(("initial", "depths", "expected_index"), [
    (1, (1, 2), 2),
    (0, (2,), 1),
    (1, (0,), 1),
])
def test_contradictory_search_summary_cannot_discharge_fault(
    monkeypatch, initial, depths, expected_index
):
    output = [
        f"Finished computing initial states: {initial} distinct states generated at 12:00.",
        "Model checking completed. No error has been found.",
        *(f"The depth of the complete state graph search is {depth}." for depth in depths),
    ]

    def inconsistent(command, **kwargs):
        return subprocess.CompletedProcess(command, 0, stdout="\n".join(output))

    monkeypatch.setattr(subprocess, "run", inconsistent)
    fault = Fault("drop", observation=expected_index, evidence=lambda rows: not rows[-1]["decided"])
    contract = Contract(
        APPROVAL,
        fields=("status", "decided"),
        scenarios=(Scenario("approve", activated=bool, faults=(fault,)),),
    )
    with pytest.raises(ToolError):
        contract.check([PENDING, dict(APPROVED, decided=False)], scenario="approve", fault="drop")
