import json
import subprocess
from hashlib import sha256
from pathlib import Path

import pytest

from pytest_tlaplus.impact import assess

pytest_plugins = ["pytester"]
MODEL = Path(__file__).parents[1] / "examples/Approval.tla"
NODE = "test_flow.py::test_approve"
INVENTORY = """
[contracts.approval]
model = "Approval.tla"
protected = ["decision"]
writers = ["service.py"]
steps = 1
fields = ["status", "decided"]
invariants = ["DecisionRecorded"]
nodes = ["test_flow.py::test_approve"]
"""
SOURCE = """
from pathlib import Path
import pytest
from pytest_tlaplus import Contract

@pytest.mark.tla(Contract(Path("Approval.tla"), ("status", "decided"), ("DecisionRecorded",)))
def test_approve(tla):
    tla.writer("service.py")
    tla.observe(status="pending", decided=False)
    tla.observe(status="approved", decided=True)
"""


def commit(root, files):
    for name, content in files.items():
        (root / name).write_text(content)
    def git(*args):
        return subprocess.check_output(["git", "-C", root, *args], text=True).strip()

    git("init", "-q")
    git("add", ".")
    git("-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-qm", "fixture")
    return git("rev-parse", "HEAD")


def setup(root):
    return commit(root, {
        "pytest-tlaplus.toml": INVENTORY, "Approval.tla": MODEL.read_text(),
        "service.py": "item.decision = actor", "test_flow.py": SOURCE,
    })


def evidence(writer="service.py"):
    return {NODE: dict(model="Approval.tla", writers=[writer], steps=1, fault=None, dependencies={},
                       sha256=sha256(MODEL.read_bytes()).hexdigest(),
                       rows=[dict(status="pending", decided=False), dict(status="approved", decided=True)],
                       fields=["status", "decided"], invariants=["DecisionRecorded"])}


@pytest.mark.parametrize("files,expected", [
    ({"service.py": "item.decision = user"}, "checked"),
    ({"jobs.py": "item.decision = user"}, "review"),
    ({"jobs.py": "item.decision += user"}, "review"),
    ({"jobs.py": 'row["decision"] = user'}, "review"),
    ({"jobs.py": 'item.other = row["other"] = rows[key] = item.decision'}, "checked"),
    ({"jobs.py": "def broken(:"}, "review"),
    ({"jobs.py": 'Request.objects.bulk_update(items, ["decision"])'}, "review"),
    ({"jobs.py": 'Request.objects.bulk_create([Request(decision="yes")])'}, "review"),
    ({"jobs.py": 'Request.objects.get_or_create(decision=True)'}, "review"),
    ({"jobs.py": 'request.save(update_fields=["decision"])'}, "review"),
    ({"test_flow.py": "def test_approve(): pass"}, "review"),
    ({"pytest-tlaplus.toml": INVENTORY.replace("steps = 1", "steps = 0")}, "review"),
    ({"pytest-tlaplus.toml": ""}, "review"),
    ({"README.md": "help"}, "unaffected"),
    ({"unrelated.py": "x=1"}, "checked"),
])
def test_changes(tmp_path, files, expected):
    base = setup(tmp_path)
    head = commit(tmp_path, files)
    records = {} if "test_flow.py" in files else evidence()
    result = assess(tmp_path, base, head, records)
    assert result["decision"] == expected
    assert result["base"] == base and result["head"] == head
    if "jobs.py" in files:
        assert ("jobs.py" in str(result["gaps"])) == (expected == "review")
    if expected == "unaffected":
        assert not result["selected"]


def test_unknown_observed_writer_and_empty_selection(tmp_path):
    base = setup(tmp_path)
    head = commit(tmp_path, {"service.py": "item.decision = user"})
    for records in ({}, evidence("unknown.py")):
        assert assess(tmp_path, base, head, records)["decision"] == "review"


def test_unexecuted_writer_and_lost_binding_fail_ci(pytester):
    root = pytester.path
    base = setup(root)
    commit(root, {"job.py": "items.update(decision=True)"})
    pytester.runpytest_subprocess("-q").assert_outcomes(passed=1)
    args = ["-q", "--tla-base", base, "--tla-report", "impact.json"]
    assert pytester.runpytest_subprocess(*args).ret == 1
    report = json.loads((root / "impact.json").read_text())
    assert report["evidence"][NODE]["writers"] == ["service.py"]
    assert "job.py" in str(report["gaps"])
    prior = commit(root, {"job.py": ""})
    commit(root, {"test_flow.py": "def test_approve(): pass"})
    assert pytester.runpytest_subprocess("-q", "--tla-base", prior).ret == 1


def test_missing_required_writer_and_changed_profile(tmp_path):
    base = setup(tmp_path)
    profile = INVENTORY + 'required_writers = ["service.py"]\n'
    head = commit(tmp_path, {"pytest-tlaplus.toml": profile})
    later = commit(tmp_path, {"service.py": "item.decision = user"})
    records = evidence()
    records[NODE]["writers"] = []
    assert assess(tmp_path, head, later, records)["decision"] == "review"
    assert assess(tmp_path, base, later, evidence())["decision"] == "review"


def test_existing_report_outside_repository(pytester, tmp_path):
    root = pytester.path
    base = setup(root)
    commit(root, {"service.py": "item.decision = user"})
    report = tmp_path / "impact.json"
    report.write_text("{}")
    result = pytester.runpytest_subprocess("-q", "--tla-base", base, "--tla-report", str(report))
    assert result.ret == 0
    assert json.loads(report.read_text())["decision"] == "checked"


def test_teardown_does_not_extend_verified_rows(pytester):
    setup(pytester.path)
    pytester.makeconftest("""
        import pytest

        @pytest.fixture(autouse=True)
        def late(tla):
            yield
            tla.observe(status="pending", decided=False)
    """)
    result = pytester.runpytest_subprocess("-q", "--tla-report=trace.json")
    result.assert_outcomes(passed=1)
    record = json.loads((pytester.path / "trace.json").read_text())["evidence"][NODE]
    assert len(record["rows"]) == record["steps"] + 1 == 2


def test_checked_out_model_must_match_committed_bytes(pytester):
    root = pytester.path
    base = setup(root)
    commit(root, {"service.py": "item.decision = user"})
    model = root / "Approval.tla"
    original = model.read_bytes()
    model.write_bytes(original + b"\n")
    args = ["-q", "--tla-base", base, "--tla-report=impact.json"]
    result = pytester.runpytest_subprocess(*args)
    result.assert_outcomes(passed=1)
    assert result.ret == 1
    report = json.loads((root / "impact.json").read_text())
    assert report["decision"] == "review"
    assert "sha256" in str(report["gaps"])
    model.write_bytes(original)
    assert pytester.runpytest_subprocess(*args).ret == 0


def test_stale_writers_do_not_discharge_obligations(tmp_path):
    base = commit(tmp_path, {
        "pytest-tlaplus.toml": INVENTORY + 'required_writers = ["service.py"]\n',
        "Approval.tla": MODEL.read_text(), "test_flow.py": SOURCE, "service.py": "",
    })
    head = commit(tmp_path, {"service.py": "item.decision = actor"})
    for change in ({"sha256": "0" * 64}, {"sha256": None}, {"fields": []}, {"fault": "lost"}):
        records = evidence()
        records[NODE].update(change)
        report = assess(tmp_path, base, head, records)
        assert report["decision"] == "review"
        assert "Missing control witness" in str(report["gaps"])


def test_checked_out_import_must_match_committed_bytes(pytester):
    root = pytester.path
    base = commit(root, {
        "pytest-tlaplus.toml": INVENTORY.replace("Approval.tla", "Public.tla"),
        "Public.tla": "---- MODULE Public ----\nEXTENDS Approval\n====\n",
        "Approval.tla": MODEL.read_text(), "service.py": "item.decision = actor",
        "test_flow.py": SOURCE.replace("Approval.tla", "Public.tla"),
    })
    commit(root, {"service.py": "item.decision = user"})
    args = ["-q", "--tla-base", base, "--tla-report=impact.json"]
    assert pytester.runpytest_subprocess(*args).ret == 0
    (root / "Approval.tla").write_text(MODEL.read_text() + "\n")
    result = pytester.runpytest_subprocess(*args)
    result.assert_outcomes(passed=1)
    assert result.ret == 1
    assert "Approval.tla" in str(json.loads((root / "impact.json").read_text())["gaps"])


@pytest.mark.parametrize("reverse", [False, True])
def test_dependency_mismatch_is_independent_of_node_order(tmp_path, reverse):
    second = "test_flow.py::test_other"
    nodes = [NODE, second]
    if reverse:
        nodes.reverse()
    profile = INVENTORY.replace(f'["{NODE}"]', json.dumps(nodes))
    base = commit(tmp_path, {
        "pytest-tlaplus.toml": profile, "Approval.tla": MODEL.read_text(),
        "Rules.tla": "rules", "test_flow.py": SOURCE, "service.py": "",
    })
    head = commit(tmp_path, {"service.py": "item.decision = actor"})
    records = evidence()
    records[second] = dict(records[NODE], dependencies={"Rules.tla": sha256(b"rules").hexdigest()})
    result = assess(tmp_path, base, head, records)
    assert result["decision"] == "review"
    assert "dependencies" in str(result["gaps"])


def test_pr_checks_every_generated_history_under_the_registered_node(tmp_path):
    base = setup(tmp_path)
    commit(tmp_path, {"service.py": "item.decision = user"})
    first = evidence()[NODE]
    second = dict(first, writers=[])
    for examples, decision in [
        ([first, second], "checked"),
        ([], "review"),
        ([first, dict(second, sha256="stale")], "review"),
        ([first, dict(second, writers=["other.py"])], "review"),
        ([first, None], "review"),
    ]:
        result = assess(tmp_path, base, "HEAD", {NODE: {"examples": examples}})
        assert result["decision"] == decision


@pytest.mark.parametrize(("change", "gap"), [
    ({"steps": 0, "rows": []}, "invalid rows"),
    ({"dependencies": None}, "missing dependencies"),
    ({"dependencies": {"../Rules.tla": "0"}}, "Invalid dependency path for approval"),
    ({"dependencies": {"Rules.tla": "0"}}, "Missing dependency Rules.tla for approval"),
    ({"writers": None}, "invalid writers"),
    ({"writers": None}, "Invalid writers for"),
])
def test_malformed_evidence_is_a_gap(tmp_path, change, gap):
    base = setup(tmp_path)
    head = commit(tmp_path, {"service.py": "item.decision = user"})
    records = evidence()
    records[NODE].update(change)
    report = assess(tmp_path, base, head, records)
    assert report["decision"] == "review"
    assert gap in str(report["gaps"])


@pytest.mark.parametrize(("profile", "gap"), [
    (("steps = 1", "steps = 2"), "Insufficient steps for"),
    (("steps = 1", 'steps = 1\nscenario = "approve"'), "Missing scenario for"),
])
def test_evidence_must_meet_the_registered_profile(tmp_path, profile, gap):
    base = commit(tmp_path, {
        "pytest-tlaplus.toml": INVENTORY.replace(*profile), "Approval.tla": MODEL.read_text(),
        "service.py": "", "test_flow.py": SOURCE,
    })
    head = commit(tmp_path, {"service.py": "item.decision = user"})
    report = assess(tmp_path, base, head, evidence())
    assert [gap in entry for entry in report["gaps"]] == [True]


@pytest.mark.parametrize(("inventory", "files", "gap"), [
    (INVENTORY, {"Approval.tla": MODEL.read_text() + "\n"}, "Review changed model Approval.tla"),
    (INVENTORY.replace("Approval.tla", "Absent.tla"), {}, "Missing model Absent.tla"),
    (INVENTORY + 'config = "Absent.cfg"\n', {}, "Missing configuration Absent.cfg"),
])
def test_a_changed_or_missing_model_needs_review(tmp_path, inventory, files, gap):
    base = commit(tmp_path, {
        "pytest-tlaplus.toml": inventory, "Approval.tla": MODEL.read_text(),
        "service.py": "", "test_flow.py": SOURCE,
    })
    head = commit(tmp_path, {"service.py": "item.decision = user", **files})
    report = assess(tmp_path, base, head, evidence())
    assert report["decision"] == "review" and gap in report["gaps"]


def test_a_changed_import_needs_review(tmp_path):
    rules = "---- MODULE Rules ----\n====\n"
    base = commit(tmp_path, {
        "pytest-tlaplus.toml": INVENTORY, "Approval.tla": MODEL.read_text(),
        "Rules.tla": rules, "service.py": "", "test_flow.py": SOURCE,
    })
    head = commit(tmp_path, {"Rules.tla": rules + "\n"})
    records = evidence()
    records[NODE]["dependencies"] = {"Rules.tla": sha256((rules + "\n").encode()).hexdigest()}
    assert assess(tmp_path, base, head, records)["gaps"] == ["Review changed dependency Rules.tla"]


def test_a_project_that_never_declared_a_contract_needs_review(tmp_path):
    base = commit(tmp_path, {"service.py": ""})
    head = commit(tmp_path, {"service.py": "item.decision = user"})
    assert assess(tmp_path, base, head, {})["gaps"] == ["Missing contract inventory"]
