"""Exercise actual worker scheduling and controller-owned verification."""

import json
import shutil

import pytest

from tests import test_impact
from tests.test_obligations import EXAMPLES

XDIST = tuple(map(int, pytest.importorskip("xdist").__version__.split(".")[:2]))
pytest_plugins = ["pytester"]


@pytest.fixture
def run(pytester, monkeypatch):
    monkeypatch.setenv("PYTEST_XDIST_AUTO_NUM_WORKERS", "2")
    shutil.copy(EXAMPLES / "Approval.tla", pytester.path)

    def execute(*options):
        path = pytester.path / "run.json"
        path.unlink(missing_ok=True)
        result = pytester.runpytest_subprocess("-q", "--tla-report=run.json", *options)
        assert "INTERNALERROR" not in result.stdout.str()
        return result, json.loads(path.read_text())

    return execute


def test_scenarios_do_not_block_unrelated(run, pytester, monkeypatch):
    shutil.copy(EXAMPLES / "test_decision_audit.py", pytester.path)
    pytester.makepyfile("def test_unrelated(): pass")
    monkeypatch.delenv("TLA2TOOLS_JAR", raising=False)
    result, report = run("-n2", "-k", "unrelated")
    result.assert_outcomes(passed=1)
    assert result.ret == 0 and report["obligations"] == []


def test_two_plain_traces_match_serial_report(run, pytester):
    for name in ("test_approval.py", "test_second.py"):
        shutil.copy(EXAMPLES / "test_approval.py", pytester.path / name)
    result, serial = run()
    assert result.ret == 0
    assert set(serial["evidence"]) == {"test_approval.py::test_approve", "test_second.py::test_approve"}
    for options in (["-n0"], ["-n2"], ["-n", "auto"]):
        parallel, report = run(*options)
        assert parallel.ret == 0 and report == serial


def test_scenarios_split_and_one_writer(run, pytester):
    source = (EXAMPLES / "test_decision_audit.py").read_text()
    pytester.makepyfile(test_audit=source.replace("@pytest.mark.tla", '@pytest.mark.xdist_group("audit")\n@pytest.mark.tla'))
    pytester.makeconftest("""
import os
from pathlib import Path
import pytest

@pytest.fixture(autouse=True)
def track(request, worker_id):
    Path(request.node.name).write_text(worker_id + " " + request.node.nodeid)

def pytest_configure(config):
    if not hasattr(config, "workerinput"):
        Path("controller").write_text(str(os.getpid()))
    write_text = Path.write_text
    def write(path, *args, **kwargs):
        if path.name == "run.json":
            with open("writers", "a") as out:
                print(os.getpid(), file=out)
        return write_text(path, *args, **kwargs)
    Path.write_text = write
""")
    _, serial = run()
    assert serial["verified"] == serial["required"] == 3
    for options in (["-n2"], ["-n2", "--dist=loadgroup"]):
        (pytester.path / "writers").unlink()
        result, report = run(*options)
        assert result.ret == 0 and report == serial
        assert (pytester.path / "writers").read_text().splitlines() == [(pytester.path / "controller").read_text()]
        logs = [p.read_text().split(" ", 1) for p in pytester.path.glob("test_approve*")]
        workers = {worker for worker, _ in logs}
        assert len(logs) == 3
        if options == ["-n2"]:
            assert len(workers) == 2
        # xdist 3.8 groups by a suffix on _nodeid, which pytest 9.2 ignores. Later releases
        # send the group separately. The suffix must stay off the evidence keys.
        elif XDIST >= (3, 9):
            assert len(workers) == 1 and not any(node.endswith("@audit") for _, node in logs)
        elif pytest.version_tuple < (9, 2):
            assert len(workers) == 1 and all(node.endswith("@audit") for _, node in logs)


def test_distributed_selection_and_missing_tool_skip(run, pytester, monkeypatch):
    shutil.copy(EXAMPLES / "test_decision_audit.py", pytester.path)
    result, report = run("-n2", "-k", "control", "--tla-partial")
    assert result.ret == 0 and report["verified"] == 1 and not report["complete"]
    monkeypatch.delenv("TLA2TOOLS_JAR", raising=False)
    result, report = run("-n2", "--tla-skip-missing-tools")
    assert result.ret == 0 and not report["evidence"] and not report["complete"]
    assert [case["status"] for case in report["obligations"]] == ["SKIPPED"] * 3


def test_worker_loss_and_duplicate_execution(run, pytester):
    source = (EXAMPLES / "test_approval.py").read_text()
    pytester.makepyfile(test_flow=source)
    result, report = run("-n2", "--dist=each", "--tla-partial")
    assert result.ret == 1 and not report["complete"] and not report["evidence"]
    result.stdout.fnmatch_lines(["*uplicate*test_flow.py*"])
    pytester.makepyfile(test_flow=source.replace('pending_request.approve("alice")', 'import os\n    os._exit(4)'))
    result, report = run("-n2", "--max-worker-restart=0")
    assert result.ret != 0 and not report["complete"] and not report["evidence"]


def test_standalone_report(run, pytester):
    shutil.copy(EXAMPLES / "Approval.cfg", pytester.path)
    (pytester.path / "pytest-tlaplus.toml").write_text('[models.approval]\nmodule = "Approval.tla"\n')
    pytester.makepyfile("raise RuntimeError('should not import')")
    result, report = run("-n2", "--tla-model-check")
    assert result.ret == 0 and report["models"]["approval"]["distinct"] == 2
    assert report["complete"] and not report["evidence"]


def test_git_assessment_once_on_controller(run, pytester):
    base = test_impact.setup(pytester.path)
    test_impact.commit(pytester.path, {"job.py": "items.update(decision=True)"})
    pytester.makeconftest("""
import os
from pathlib import Path
from pytest_tlaplus import plugin

def pytest_configure(config):
    if not hasattr(config, 'workerinput'):
        Path('controller').write_text(str(os.getpid()))
    assess = plugin.assess
    def record(*args, **kwargs):
        with open('pids', 'a') as log:
            print(os.getpid(), file=log)
        return assess(*args, **kwargs)
    plugin.assess = record
""")
    result, report = run("-n2", "--tla-base", base, "--tla-partial")
    assert result.ret == 1 and report["decision"] == "review"
    assert (pytester.path / "pids").read_text().splitlines() == [(pytester.path / "controller").read_text()]


def test_split_generated_pairs_and_different_draws(run, pytester):
    from tests.test_generated import CHALLENGE

    shutil.copy(EXAMPLES / "Delivery.tla", pytester.path)
    shutil.copy(EXAMPLES / "delivery.py", pytester.path)
    source = CHALLENGE.replace(
        "@example(payload=8)\n@example(payload=7)",
        "@example(payload=8)\n@example(payload=7)\n@example(payload=8)",
    )
    pytester.makepyfile(test_schedules=source)
    result, report = run("-n2")
    assert result.ret == 0 and report["verified"] == 2 and len(report["evidence"]) == 2
    mismatch = source.replace('    driver = Driver(', '''    from hypothesis import assume
    assume(payload == (8 if tla_fault else 7))
    driver = Driver(''')
    pytester.makepyfile(test_schedules=mismatch)
    result, report = run("-n2", "--tla-partial")
    assert result.ret == 1 and not report["evidence"]
    result.stdout.fnmatch_lines(["*different generated inputs*"])


def test_known_violation_earns_only_scenario_credit(run, pytester):
    from tests.gate import gate

    gate(pytester.path)
    pytester.makepyfile(test_gap="""
from pathlib import Path
import pytest
from pytest_tlaplus import Contract, Scenario

gate = Contract(Path("Gate.tla"), ("visits",), config=Path("Gate.cfg"),
                scenarios=(Scenario("gap", bool, violates="FewVisits"),))

@pytest.mark.tla(gate, scenario="gap")
def test_gap(tla):
    for visits in range(4):
        tla.observe(visits=visits)
""")
    _, serial = run()
    result, report = run("-n2")
    assert result.ret == 0 and report == serial
    case, = report["obligations"]
    assert case["status"] == "KNOWN VIOLATION" and "FewVisits" in case["reason"]
    assert report["verified"] == 1 and not report["evidence"]


def test_distributed_failing_lifecycle(run, pytester):
    from tests.test_obligations import FAULT_TEST

    pytester.makepyfile(test_flow=FAULT_TEST + """
@pytest.fixture(autouse=True)
def broken(tla_fault):
    if tla_fault:
        pytest.fail("setup failed")
    yield
    pytest.fail("teardown failed")
""")
    _, serial = run()
    result, report = run("-n2")
    assert result.ret == 1 and report == serial
    assert [case["status"] for case in report["obligations"]] == ["FAILED", "FAILED"]
    assert not report["evidence"]
