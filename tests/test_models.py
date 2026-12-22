import json
import os
import shutil
import subprocess
import sys
from hashlib import sha256
from pathlib import Path

import pytest

from pytest_tlaplus.impact import assess
from tests.test_impact import INVENTORY, MODEL, NODE, SOURCE, commit

EXAMPLE = Path(__file__).parents[1] / "examples/order"
ENTRY = '[models.order]\nmodule = "specs/Order.tla"\n'
TRACE = """
[models.order.trace]
fields = ["status", "paid", "shipped"]
invariants = ["PaymentBeforeShipping"]
"""


@pytest.fixture
def project(tmp_path):
    shutil.copytree(EXAMPLE / "project", tmp_path, dirs_exist_ok=True)
    (tmp_path / "pytest-tlaplus.toml").write_text(ENTRY + TRACE)
    (tmp_path / "tests/test_trace.py").write_text("""
import pytest

@pytest.mark.tla("order")
def test_trace(tla):
    tla.observe(status="new", paid=False, shipped=False)
    tla.observe(status="paid", paid=True, shipped=False)
    tla.observe(status="shipped", paid=True, shipped=True)
""")
    return tmp_path


def run(root, *args, ok=True, env=None, module="pytest"):
    result = subprocess.run(
        [sys.executable, "-m", module, *args], cwd=root,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env,
    )
    assert (result.returncode == 0) == ok, result.stdout
    assert "INTERNALERROR" not in result.stdout
    return result.stdout


def test_named_marker_from_root_and_nested_directory(project):
    # Use a bound wrapper to isolate name resolution from constant handling.
    shutil.copy(EXAMPLE / "integration/BoundOrder.tla", project / "specs")
    cfg = project / "specs/BoundOrder.cfg"
    cfg.write_text("INIT Init\nNEXT Next\nCHECK_DEADLOCK FALSE\n")
    (project / "pytest-tlaplus.toml").write_text(ENTRY.replace("Order.", "BoundOrder.") + TRACE)
    for cwd in [project, project / "tests"]:
        assert "1 passed" in run(cwd, "-m", "tla", "--tla-report=result.json")
        record, = json.loads((cwd / "result.json").read_text())["evidence"].values()
        assert record["config_sha256"] == sha256(cfg.read_bytes()).hexdigest()
        assert set(record["dependencies"]) == {"Order.tla", "OrderStates.tla"}


@pytest.mark.parametrize(("entry", "issue"), [
    ("", "order"),
    (ENTRY, "fields"),
    (ENTRY.replace("Order.", "Missing."), "Missing.tla"),
    (ENTRY + 'config = "absent.cfg"', "absent.cfg"),
    (ENTRY + 'typo = true', "typo"),
    (ENTRY + TRACE.replace('"paid"', '"status"'), "distinct"),
    (ENTRY + TRACE.replace('["PaymentBeforeShipping"]', '"Bad"'), "invariants"),
])
def test_bad_entry_only_blocks_requested_checks(project, entry, issue):
    (project / "pytest-tlaplus.toml").write_text(entry)
    assert "1 passed" in run(project, "-m", "not tla", env=dict(os.environ, PATH=""))
    failure = run(project, "-m", "tla", ok=False)
    assert "models.order" in failure and issue in failure


def test_no_arbitrary_profile(project):
    cfg = project / "specs/Order.cfg"
    cfg.rename(cfg.with_name("A.cfg"))
    cfg.with_name("B.cfg").write_text("INIT Init\nNEXT Next\n")
    assert "ambiguous" in run(project, "-m", "tla", ok=False)


def test_config_drift_invalidates_git_evidence(tmp_path):
    config = "INIT Init\nNEXT Next\nCHECK_DEADLOCK FALSE\n"
    inventory = INVENTORY + 'config = "Approval.cfg"\n' + """
[models.approval]
module = "Approval.tla"
[models.approval.trace]
fields = ["status", "decided"]
invariants = ["DecisionRecorded"]
"""
    base = commit(tmp_path, {
        "pytest-tlaplus.toml": inventory, "Approval.tla": MODEL.read_text(),
        "Approval.cfg": config, "service.py": "",
        "test_flow.py": SOURCE.replace('tla(Contract(Path("Approval.tla"), ("status", "decided"), ("DecisionRecorded",)))', 'tla("approval")'),
    })
    run(tmp_path, "--tla-report=run.json")
    records = json.loads((tmp_path / "run.json").read_text())["evidence"]
    assert NODE in records
    head = commit(tmp_path, {"service.py": "item.decision = user"})
    assert assess(tmp_path, base, head, records)["decision"] == "checked"
    head = commit(tmp_path, {"Approval.cfg": config + "CONSTANT Bound = 2\n"})
    assert "config_sha256" in str(assess(tmp_path, base, head, records)["gaps"])


def test_profile_controls_initial_state_and_operator_names(project):
    cfg = project / "specs/Order.cfg"
    module = project / "specs/Order.tla"
    cfg.write_text(cfg.read_text().replace("INIT Init", "INIT Start").replace("NEXT Next", "NEXT Step"))
    module.write_text(module.read_text().replace("Init ==", "Start ==").replace("Next ==", "Step =="))
    assert "2 passed" in run(project)
    cfg.write_text(cfg.read_text().replace('"new"', '"open"'))
    assert "TraceMismatch" in (output := run(project, ok=False)) and "observation 1" in output
    test = project / "tests/test_trace.py"
    test.write_text(test.read_text().replace('"new"', '"open"'))
    assert "2 passed" in run(project)


def test_model_only_checks_do_not_import_application_tests(project):
    (project / "pytest-tlaplus.toml").write_text(ENTRY + """
[models.broken]
module = "specs/Order.tla"
config = "fail.cfg"
""")
    (project / "fail.cfg").write_text(
        (project / "specs/Order.cfg").read_text().replace("PaymentBeforeShipping", "NeverShip")
    )
    (project / "tests/test_trace.py").write_text("raise RuntimeError('imported test')")
    args = ["--tla-model-check", "-q"]
    output = run(project / "tests", *args, ok=False)
    assert "1 failed, 1 passed" in output
    assert "broken" in output and "Invariant NeverShip" in output
    assert "State 3" in output and "Ship" in output and "3 distinct" in output
    assert "1 passed" in run(project, *args, "-k", "order")
    assert "no tests ran" in run(project, *args, "-k", "absent", ok=False)
    (project / "pytest-tlaplus.toml").write_text("[contracts.existing]\n")
    assert "models" in run(project, *args, ok=False)


def test_standalone_honors_deadlock_and_unbound_constant(project):
    cfg = project / "specs/Order.cfg"
    original = cfg.read_text()
    cfg.write_text(original.replace("CHECK_DEADLOCK FALSE", "CHECK_DEADLOCK TRUE"))
    assert "Deadlock" in run(project, "--tla-model-check", ok=False)
    cfg.write_text(original.split("\n", 1)[1])
    failure = run(project, "--tla-model-check", ok=False)
    assert "ToolError" in failure and "InitialStatus" in failure


@pytest.mark.parametrize(("extra", "setting"), [
    ("CONSTRAINT Allowed", "CONSTRAINT"), ("CONSTANT X <- Y", "<-"),
    ("ACTION_CONSTRAINT Bound", "ACTION_CONSTRAINT"), ("SPECIFICATION Spec", "SPECIFICATION"),
    ("CONSTANT C = {1,2}", "C"), ("PROPERTY EventuallyPaid", "PROPERTY"),
])
def test_unsupported_trace_settings_are_not_dropped(project, extra, setting):
    cfg = project / "specs/Order.cfg"
    cfg.write_text(cfg.read_text() + extra + "\n")
    output = run(project, "-m", "tla", ok=False)
    assert "models.order" in output and setting in output and "wrapper" in output
    assert "TraceMismatch" not in output


def test_missing_tools_do_not_look_like_counterexamples(project):
    for args in [("--tla-model-check",), ("-m", "tla")]:
        env = os.environ.copy()
        env.pop("TLA2TOOLS_JAR", None)
        output = run(project, *args, env=env, ok=False)
        assert "TLA2TOOLS_JAR" in output and "ToolError" in output
        assert "TraceMismatch" not in output


def test_scalar_constants_and_invariants_are_kept(project):
    module = project / "specs/Order.tla"
    module.write_text(module.read_text().replace("CONSTANT InitialStatus", "CONSTANTS InitialStatus, Limit, Enabled")
                      .replace("~paid", "~paid /\\ Enabled /\\ Limit = 2"))
    cfg = project / "specs/Order.cfg"
    cfg.write_text(cfg.read_text().replace("CONSTANT ", "CONSTANTS\nLimit = 2\nEnabled = TRUE\n"))
    assert "1 passed" in run(project, "--tla-model-check")
    assert "1 passed" in run(project, "-m", "tla")
    cfg.write_text(cfg.read_text().replace("PaymentBeforeShipping", "NeverShip"))
    assert "observation 3" in run(project, "-m", "tla", ok=False)


@pytest.mark.parametrize("damage", ["timeout", "missing footer", "incomplete"])
def test_unresolved_model_search(project, damage):
    (project / "conftest.py").write_text(f"""
import subprocess
original = subprocess.run

def damaged(command, **kwargs):
    if "tlc2.TLC" not in command:
        return original(command, **kwargs)
    if {damage!r} == "timeout":
        raise subprocess.TimeoutExpired(command, kwargs["timeout"])
    result = original(command, **kwargs)
    if {damage!r} == "missing footer":
        result.stdout = result.stdout.split("Finished in ")[0]
    else:
        result.stdout = result.stdout.replace("0 states left", "1 states left")
    return result

subprocess.run = damaged
""")
    output = run(project, "--tla-model-check", ok=False)
    assert "ToolError" in output and "TraceMismatch" not in output


def test_model_collection_counts_profiles_without_java(project):
    output = run(project, "--tla-model-check", "--collect-only", "-q", env=dict(os.environ, PATH=""))
    assert "pytest-tlaplus.toml::order" in output and "1 test collected" in output


def test_model_summary_separates_profiles_from_traces(project):
    args = ["--tla-model-check", "--tla-report=result.json"]
    run(project, *args)
    report = json.loads((project / "result.json").read_text())
    assert not report["evidence"]
    assert report["models"]["order"] == dict(status="passed", generated=3, distinct=3)
    assert "standalone" in report["scope"]
    cfg = project / "specs/Order.cfg"
    cfg.write_text(cfg.read_text().replace("PaymentBeforeShipping", "NeverShip"))
    run(project, *args, ok=False)
    report = json.loads((project / "result.json").read_text())
    assert report["models"]["order"]["status"] == "violation"
    assert '"shipped"' not in json.dumps(report)


def test_named_coverage_requires_current_config_and_imports(project):
    from pytest_tlaplus import Contract
    from pytest_tlaplus.coverage import explore

    specs = project / "specs"
    cfg = specs / "Order.cfg"
    imported = specs / "OrderStates.tla"
    run(project, "-m", "tla", "--tla-report=result.json")
    report = json.loads((project / "result.json").read_text())
    assert "unobserved" in report["scope"]

    def count():
        contract = Contract(specs / "Order.tla", ("status", "paid", "shipped"), config=cfg)
        return explore(contract, root=project, steps=2).report_evidence(report)

    assert "Pay Ship" in count()["schedules"]["observed"]
    before = cfg.read_bytes()
    cfg.write_text(cfg.read_text().replace('"new"', '"open"'))
    assert "config_sha256" in str(count()["excluded"])
    cfg.write_bytes(before)
    imported.write_text(imported.read_text() + "\n")
    assert "OrderStates.tla" in str(count()["excluded"])


def test_configured_contract_does_not_reuse_a_changed_binding(project):
    from pytest_tlaplus import Contract, ToolError

    cfg = project / "specs/Order.cfg"
    contract = Contract(cfg.with_suffix(".tla"), ("status",), config=cfg)
    cfg.write_text(cfg.read_text().replace('"new"', '"open"'))
    with pytest.raises(ToolError, match="configuration changed"):
        contract.check([{"status": "new"}, {"status": "paid"}])


def test_trace_cannot_project_the_generated_sample_index(project):
    (project / "pytest-tlaplus.toml").write_text(ENTRY + '[models.order.trace]\nfields = ["PTindex"]\n')
    (project / "tests/test_trace.py").write_text("""
import pytest

@pytest.mark.tla("order")
def test_trace(tla):
    tla.observe(PTindex=1)
    tla.observe(PTindex=2)
""")
    output = run(project, "-m", "tla", ok=False)
    assert "PTindex" in output and "reserved" in output
