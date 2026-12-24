import json
import re
import subprocess
from hashlib import sha256
from pathlib import Path

import pytest

from pytest_tlaplus import Contract, ToolError
from pytest_tlaplus.coverage import explore
from tests.gate import gate

pytest_plugins = ["pytester"]
EXAMPLES = Path(__file__).parents[1] / "examples"


def approval(module):
    return Contract(module, ("status", "decided"), ("DecisionRecorded",))


def test_read_export_from_two_revisions_with_identical_rows(pytester):
    model = pytester.path / "Approval.tla"
    model.write_bytes((EXAMPLES / "Approval.tla").read_bytes())
    pytester.makepyfile(test_flow=(EXAMPLES / "test_decision_audit.py").read_text())

    def collect():
        pytester.runpytest_subprocess("-q", "--tla-report=run.json").assert_outcomes(passed=3)
        return json.loads((pytester.path / "run.json").read_text())

    old = collect()
    model.write_bytes(model.read_bytes() + b"\n")
    current = collect()
    inventory = explore(approval(model), steps=1)
    node = "test_flow.py::test_approve[control]"
    healthy = current["evidence"][node]
    assert healthy["rows"] == old["evidence"][node]["rows"]
    assert healthy["sha256"] == sha256(model.read_bytes()).hexdigest()
    assert inventory.profile["sha256"] == healthy["sha256"]

    stale = inventory.report_evidence(old)
    assert stale["schedules"]["missing"] == ["Approve"]
    assert "sha256" in stale["excluded"][node]
    current["evidence"]["old"] = old["evidence"][node]
    report = inventory.report_evidence(current, guards={"pending": lambda row: not row["decided"]})
    assert report["schedules"]["observed"] == {"Approve": [node]}
    assert report["guards"]["observed"] == {"pending": [node]}
    assert set(report["excluded"]) == current["evidence"].keys() - {node}
    assert "fault" in report["excluded"]["test_flow.py::test_approve[drop_write]"]
    assert json.loads(json.dumps(report)) == report


def test_only_explicit_healthy_controls_for_the_same_profile_receive_credit(tmp_path):
    model = tmp_path / "Approval.tla"
    model.write_bytes((EXAMPLES / "Approval.tla").read_bytes())
    inventory = explore(approval(model), steps=1, root=tmp_path)
    rows = [dict(status="pending", decided=False), dict(status="approved", decided=True)]
    control = dict(model=model.name, sha256=sha256(model.read_bytes()).hexdigest(),
                   fields=["status", "decided"], invariants=["DecisionRecorded"],
                   steps=1, dependencies={}, rows=rows, fault=None, scenario=None, writers=[])
    records = {
        "healthy": control,
        "other-path": dict(control, model="elsewhere/Approval.tla"),
        "reordered": dict(control, fields=["decided", "status"]),
        "weaker": dict(control, invariants=[]),
        "challenge": dict(control, fault="drop_write"),
        "wrong-length": dict(control, steps=2),
        "missing-field": dict(control, rows=[rows[0], {"status": "approved"}]),
        "unsupported-scalar": dict(control, rows=[rows[0], dict(rows[1], status="approved\n")]),
        "legacy": {k: v for k, v in control.items() if k != "sha256"},
        "unclear": {k: v for k, v in control.items() if k != "fault"},
        "corrupt": None,
    }
    report = inventory.report_evidence({"exitstatus": 0, "evidence": records})
    assert report["actions"]["observed"] == {"Approve": ["healthy"]}
    assert set(report["excluded"]) == records.keys() - {"healthy"}
    assert inventory.report({"fresh": rows})["actions"]["observed"] == {"Approve": ["fresh"]}
    for invalid in [{}, {"exitstatus": 0}, {"exitstatus": 1, "evidence": records}]:
        with pytest.raises(ValueError):
            inventory.report_evidence(invalid)


def test_inventory_rejects_model_changed_during_search(tmp_path, monkeypatch):
    model = tmp_path / "Approval.tla"
    model.write_bytes((EXAMPLES / "Approval.tla").read_bytes())
    run = subprocess.run

    def changed(*args, **kwargs):
        result = run(*args, **kwargs)
        model.write_bytes(model.read_bytes() + b"\n")
        return result

    monkeypatch.setattr(subprocess, "run", changed)
    with pytest.raises(ToolError, match="changed"):
        explore(approval(model), steps=1)


@pytest.mark.parametrize("restore", [True, False])
def test_pytest_never_exports_a_moving_model(pytester, restore):
    model = pytester.path / "Approval.tla"
    model.write_bytes((EXAMPLES / "Approval.tla").read_bytes())
    pytester.makepyfile(test_flow=(EXAMPLES / "test_approval.py").read_text())
    pytester.makeconftest("""
        import subprocess
        from pathlib import Path
        import pytest

        @pytest.fixture(autouse=True)
        def moving_model(monkeypatch):
            run = subprocess.run
            def change(*args, **kwargs):
                model = Path("Approval.tla")
                before = model.read_bytes()
                model.write_bytes(before + b" ")
                result = run(*args, **kwargs)
                if RESTORE:
                    model.write_bytes(before)
                return result
            monkeypatch.setattr(subprocess, "run", change)
    """.replace("RESTORE", str(restore)))
    result = pytester.runpytest_subprocess("-q", "--tla-report=run.json")
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["*ToolError*changed*"])
    assert not json.loads((pytester.path / "run.json").read_text())["evidence"]


def test_only_imported_local_modules_affect_the_profile(pytester):
    model = pytester.path / "Public.tla"
    model.write_text("---- MODULE Public ----\nEXTENDS Approval\n====\n")
    imported = pytester.path / "Approval.tla"
    imported.write_bytes((EXAMPLES / "Approval.tla").read_bytes())
    source = (EXAMPLES / "test_approval.py").read_text().replace("Approval.tla", "Public.tla")
    pytester.makepyfile(test_flow=source)
    pytester.runpytest_subprocess("-q", "--tla-report=run.json").assert_outcomes(passed=1)
    run = json.loads((pytester.path / "run.json").read_text())
    (pytester.path / "Unrelated.tla").write_text("unrelated change")
    current = explore(approval(model), steps=1).report_evidence(run)
    assert not current["excluded"]
    imported.write_bytes(imported.read_bytes() + b"\n")
    stale = explore(approval(model), steps=1).report_evidence(run)
    assert stale["schedules"]["missing"] == ["Approve"]
    assert "dependencies" in str(stale["excluded"])


@pytest.mark.parametrize("removed", ["Approval", "Public", "PytestTrace"])
def test_missing_parsing_record_is_not_an_empty_dependency_set(tmp_path, monkeypatch, removed):
    model = tmp_path / "Public.tla"
    model.write_text("---- MODULE Public ----\nEXTENDS Approval\n====\n")
    (tmp_path / "Approval.tla").write_bytes((EXAMPLES / "Approval.tla").read_bytes())
    run = subprocess.run

    def incomplete(command, **kwargs):
        result = run(command, **kwargs)
        if "tlc2.TLC" not in command:
            return result
        output = re.sub(rf"(?m)^Parsing file .*/{removed}\.tla\n", "", result.stdout)
        assert output != result.stdout
        result.stdout = output
        return result

    monkeypatch.setattr(subprocess, "run", incomplete)
    with pytest.raises(ToolError):
        approval(model).check([
            dict(status="pending", decided=False), dict(status="approved", decided=True)
        ])


OTHER_DRIVE = """
import os

original = os.path.relpath

def relpath(path, start=os.curdir):
    if "other-drive" in str(path):
        raise ValueError("path is on mount 'C:', start on mount 'D:'")
    return original(path, start)

os.path.relpath = relpath
"""


def test_a_model_on_another_drive_is_identified_by_its_absolute_path(pytester):
    drive = pytester.mkdir("other-drive")
    module = gate(drive).module
    (drive / "test_far.py").write_text(f"""
from pathlib import Path
import pytest
from pytest_tlaplus import Contract

MODULE = Path({str(module)!r})

@pytest.mark.tla(Contract(MODULE, ("visits",), config=MODULE.with_suffix(".cfg")))
def test_far(tla):
    tla.observe(visits=0)
    tla.observe(visits=1)
""")
    pytester.makeconftest(OTHER_DRIVE)
    result = pytester.runpytest_subprocess("-q", "--tla-report=far.json", "other-drive")
    result.assert_outcomes(passed=1)
    (node, record), = json.loads((pytester.path / "far.json").read_text())["evidence"].items()
    assert node == f"{(drive / 'test_far.py').as_posix()}::test_far"
    assert record["model"] == module.as_posix()
    assert record["config"] == module.with_suffix(".cfg").as_posix()
