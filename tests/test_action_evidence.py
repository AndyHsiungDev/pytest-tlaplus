import json
from dataclasses import replace

import pytest

from examples.test_decision_audit import approval
from pytest_tlaplus import Contract, TraceMismatch
from pytest_tlaplus.coverage import explore
from pytest_tlaplus.impact import assess
from pytest_tlaplus.mutations import audit_mutations
from tests.test_impact import INVENTORY, MODEL, NODE, commit, evidence
from tests.test_mutations import run

pytest_plugins = ["pytester"]


def test_named_labels_and_replay_credit(pytester):
    module = pytester.path / "Door.tla"
    module.write_text(r"""---- MODULE Door ----
VARIABLE open
Init == open = FALSE
Guest == ~open /\ open' = TRUE
Owner == ~open /\ open' = TRUE
Close == open /\ open' = FALSE
Next == Guest \/ Owner \/ Close
====
""")
    config = module.with_suffix(".cfg")
    config.write_text("INIT Init\nNEXT Next\n")
    (pytester.path / "pytest-tlaplus.toml").write_text("""
[models.door]
module = "Door.tla"
[models.door.trace]
fields = ["open"]
[models.door.trace.actions]
owner = ["Owner"]
close = ["Close"]
""")
    pytester.makepyfile(test_door="""
import pytest

@pytest.mark.tla("door")
def test_open(tla):
    tla.observe(open=False)
    tla.observe("owner", open=True)
""")
    pytester.runpytest_subprocess("-q", "--tla-report=run.json").assert_outcomes(passed=1)
    report = json.loads((pytester.path / "run.json").read_text())
    assert report["action_coverage"][0]["observed"] == ["Owner"]
    node, record = next(iter(report["evidence"].items()))
    assert record["labels"] == [None, "owner"]
    inventory = explore(Contract(module, ("open",), config=config,
                                 actions={"owner": ["Owner"], "close": ["Close"]}),
                        steps=2, root=pytester.path)
    assert inventory.report_evidence(report)["actions"]["observed"] == {"Owner": [node]}
    with pytest.raises(ValueError, match="complete"):
        inventory.report_evidence(dict(report, complete=False))
    record["labels"] = [None, "close"]
    with pytest.raises(TraceMismatch):
        inventory.report_evidence(report)
    del record["labels"]
    assert node in inventory.report_evidence(report)["excluded"]


def test_impact_rejects_stale_or_invalid_action_evidence(tmp_path):
    base = commit(tmp_path, {
        "pytest-tlaplus.toml": INVENTORY + '\n[contracts.approval.actions]\nyes = ["Approve"]\n',
        "Approval.tla": MODEL.read_text(), "service.py": "pass",
    })
    head = commit(tmp_path, {"service.py": "item.decision = actor"})
    record = dict(evidence()[NODE], actions={"yes": ["Approve"]}, kind="control", labels=[None, "yes"])
    assert not assess(tmp_path, base, head, {NODE: record})["gaps"]
    for update in (dict(labels=["yes", None]), dict(labels=[None]), dict(labels=[None, "no"]),
                   dict(actions={"yes": ["Cancel"]}), dict(kind="known_violation")):
        assert assess(tmp_path, base, head, {NODE: dict(record, **update)})["gaps"]


def test_mutation_report_serializes_actual_predicate_position(tmp_path):
    mutant = tmp_path / "Approval.tla"
    mutant.write_text(approval.module.read_text().replace("decided' = TRUE", "decided' = FALSE"))
    scenario, = approval.scenarios
    fault = replace(scenario.faults[0], observation=lambda row: not row["decided"])
    contract = replace(approval, scenarios=(replace(scenario, faults=(fault,)),))
    reports = audit_mutations(contract, "approve", "DecisionRecorded", mutant, run)
    last = json.loads(json.dumps(reports))[-1]
    assert last["observation"] == 2 and last["expected"] == "predicate"


def test_action_summary_survives_unrelated_failure(pytester):
    pytester.makefile(".tla", Door=r"""
---- MODULE Door ----
VARIABLES open, locked
Init == open = FALSE /\ locked = FALSE
Open == ~open /\ ~locked /\ open' = TRUE /\ UNCHANGED locked
Close == open /\ open' = FALSE /\ UNCHANGED locked
Lock == ~open /\ locked' = ~locked /\ UNCHANGED open
Next == Open \/ Close \/ Lock
====
""")
    pytester.makepyfile("""
import pytest
from pathlib import Path
from pytest_tlaplus import Contract

@pytest.mark.tla(Contract(Path("Door.tla"), ("open",)))
def test_open(tla):
    tla.observe(open=False)
    tla.observe(open=True)

def test_failure():
    assert False
""")
    result = pytester.runpytest_subprocess("-q", "--tla-explain", "--tla-report=run.json")
    result.assert_outcomes(passed=1, failed=1)
    assert "Door  1 of 3 actions exercised. Never: Close, Lock" in result.stdout.str()
    summary, = json.loads((pytester.path / "run.json").read_text())["action_coverage"]
    assert summary["observed"] == ["Open"] and summary["partial"]
