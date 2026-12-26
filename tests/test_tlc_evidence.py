import re
import subprocess
from pathlib import Path

import pytest

from examples.test_decision_audit import approval
from pytest_tlaplus import Contract, Fault, Scenario, ToolError, TraceMismatch
from pytest_tlaplus.coverage import explore
from pytest_tlaplus.mutations import audit_mutations
from tests.test_delivery import DELIVERY


def observations(fault=None):
    return [
        {"status": "pending", "decided": False},
        {"status": "approved", "decided": fault is None},
    ]


def damage_output(monkeypatch, change, *, mutant_only=False):
    run = subprocess.run

    def damaged(command, **kwargs):
        result = run(command, **kwargs)
        if "tlc2.TLC" not in command:
            return result
        if mutant_only and (command[-1] != "Approval" or result.returncode != 12):
            return result
        changed = change(result.stdout)
        assert changed != result.stdout
        result.stdout = changed
        return result

    monkeypatch.setattr(subprocess, "run", damaged)


def truncate(output):
    return output.rsplit("Finished in ", 1)[0]


def contradict(output):
    return output.replace("Finished in ", "Error: Search aborted.\nFinished in ")


def duplicate_depth(output):
    return output.replace(
        "Finished in ", "The depth of the complete state graph search is 2.\nFinished in "
    )


@pytest.mark.parametrize("change", [truncate, contradict, duplicate_depth])
@pytest.mark.parametrize("mode", ["match", "fault", "graph", "mutant"])
def test_bad_transcript_never_earns_credit(monkeypatch, tmp_path, mode, change):
    mutant = tmp_path / "Approval.tla"
    mutant.write_text(approval.module.read_text().replace("decided' = TRUE", "decided' = FALSE"))
    damage_output(monkeypatch, change, mutant_only=mode == "mutant")
    with pytest.raises(ToolError):
        if mode == "match":
            approval.check(observations(), scenario="approve")
        elif mode == "fault":
            approval.check(observations("drop_write"), scenario="approve", fault="drop_write")
        elif mode == "graph":
            explore(approval, steps=1)
        else:
            audit_mutations(approval, "approve", "DecisionRecorded", mutant, observations)


@pytest.mark.parametrize("damage", [
    "missing footer", "dangling source", "dangling target", "missing view",
])
def test_graph_must_be_complete_even_with_all_nodes(monkeypatch, damage):
    run = subprocess.run

    def corrupt_graph(command, **kwargs):
        result = run(command, **kwargs)
        if "graph.dot" not in command:
            return result
        graph = Path(kwargs["cwd"]) / "graph.dot"
        original = graph.read_text()
        if damage == "missing footer":
            changed = original.rstrip().removesuffix("}")
        elif damage == "dangling source":
            changed = re.sub(r"(?m)^-?\d+(?= -> )", "999", original, count=1)
        elif damage == "missing view":
            changed = re.sub(r'(?<=label="){<<.*?>>}', "{<<>>}", original, count=1)
        else:
            changed = re.sub(r"(?<= -> )-?\d+", "999", original, count=1)
        assert changed != original
        graph.write_text(changed)
        return result

    monkeypatch.setattr(subprocess, "run", corrupt_graph)
    with pytest.raises(ToolError):
        if damage == "missing view":
            approval.check(observations(), scenario="approve")
        else:
            explore(DELIVERY, steps=2)


@pytest.mark.parametrize("change", [
    lambda output: truncate(output) + "Finished in ",
    lambda output: output.replace("graph search is 2.", "graph search is 1."),
])
def test_inconsistent_witness_summary(monkeypatch, change):
    damage_output(monkeypatch, change)
    with pytest.raises(ToolError):
        approval.check(observations(), scenario="approve")


@pytest.mark.parametrize("mode", ["trace", "graph", "mismatch"])
def test_duplicate_initial_choices_share_one_distinct_state(tmp_path, mode):
    module = tmp_path / "Branch.tla"
    module.write_text(r"""---- MODULE Branch ----
VARIABLES x, y
Init == (x = 0 /\ y = 0) \/ (x = 0 /\ y = 0) \/ (x = 0 /\ y = 0)
Next == /\ x = 0 /\ x' = 1 /\ UNCHANGED y
====
""")
    contract = Contract(module, ("x", "y"))
    rows = [dict(x=0, y=0), dict(x=1, y=0)]
    if mode == "trace":
        contract.check(rows)
    elif mode == "mismatch":
        with pytest.raises(TraceMismatch, match="observation 2"):
            contract.check([rows[0], dict(x=2, y=0)])
    else:
        report = explore(contract, steps=1).report({"t": rows})
        assert len(report["states"]["observed"]) == 2


def test_single_variable_graph_matches_the_same_trace(tmp_path):
    module = tmp_path / "Single.tla"
    module.write_text(r"""---- MODULE Single ----
VARIABLE x
Init == x = 0
Next == x = 0 /\ x' = 1
====
""")
    contract = Contract(module, ("x",))
    rows = [{"x": 0}, {"x": 1}]
    contract.check(rows)
    inventory = explore(contract, steps=1)
    assert inventory.checkpoints(rows)[0].actions == ("Next",)
    assert inventory.report({"t": rows})["actions"]["observed"] == {"Next": ["t"]}


def test_depth_one_with_a_successor_cannot_discharge_a_fault(monkeypatch):
    delivery = Contract(
        approval.module.with_name("Delivery.tla"), ("callbackDone", "retryDone", "writes"),
        scenarios=(Scenario("retry", lambda rows: True, (
            Fault("lost", 2, lambda rows: rows[-1]["writes"] == 0),
        )),),
    )
    start = dict(callbackDone=False, retryDone=False, writes=0)
    damage_output(monkeypatch, lambda output: output.replace("graph search is 3.", "graph search is 1."))
    with pytest.raises(ToolError):
        delivery.check(
            [start, dict(start, callbackDone=True, writes=1), start], scenario="retry", fault="lost"
        )


@pytest.mark.parametrize("change", [
    lambda output: re.sub(r"(?m)^/\\ .*\n", "", output),
    lambda output: re.sub(r"\d+ states left on queue", "99 states left on queue", output),
])
def test_inconsistent_mutation_witness(monkeypatch, tmp_path, change):
    mutant = tmp_path / "Approval.tla"
    mutant.write_text(approval.module.read_text().replace("decided' = TRUE", "decided' = FALSE"))
    damage_output(monkeypatch, change, mutant_only=True)
    with pytest.raises(ToolError):
        audit_mutations(approval, "approve", "DecisionRecorded", mutant, observations)
