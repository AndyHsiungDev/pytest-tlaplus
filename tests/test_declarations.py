"""Contracts, scenarios and project files that are refused before TLC runs."""

import os

import pytest

from examples.test_decision_audit import approval
from pytest_tlaplus import Contract, Fault, Scenario, ToolError
from pytest_tlaplus._evidence import model_profile
from tests.test_models import ENTRY, TRACE, project, run

ROWS = [dict(status="pending", decided=False), dict(status="approved", decided=True)]
CONFIG = "INIT Init\nNEXT Next\n"


@pytest.fixture
def configured(tmp_path):
    module = tmp_path / "Approval.tla"
    module.write_bytes(approval.module.read_bytes())
    config = tmp_path / "Approval.cfg"
    config.write_text(CONFIG)
    return Contract(module, ("status", "decided"), config=config)


@pytest.mark.parametrize(("declare", "message"), [
    (lambda: Fault("lost", 2, bool, layer="network"), "mutation layer"),
    (lambda: Scenario(" ", bool), "nonempty scenario name"),
    (lambda: approval.check(ROWS, scenario="refund"), "declared scenario for Approval"),
    (lambda: approval.check(ROWS), "declared scenario for Approval"),
    (lambda: approval.check(ROWS, scenario="approve", fault="typo"), "Unknown fault 'typo'"),
    (lambda: Contract(approval.module, ("not a name",)).check(ROWS), "Invalid TLA"),
])
def test_a_bad_declaration_is_a_value_error(declare, message):
    with pytest.raises(ValueError, match=message):
        declare()


@pytest.mark.parametrize("name", ["Absent.tla", "Approval.txt"])
def test_a_missing_module_is_a_tool_error(tmp_path, name):
    (tmp_path / "Approval.txt").write_bytes(approval.module.read_bytes())
    with pytest.raises(ToolError, match="Cannot find TLA"):
        Contract(tmp_path / name, ("status", "decided")).check(ROWS)


@pytest.mark.parametrize(("text", "setting"), [
    ("INIT Init\nINIT Init\nNEXT Next", "INIT"),
    ("INIT 1\nNEXT Next", "INIT"),
    ("INIT NEXT\nNEXT Next", "INIT"),
    (CONFIG + "CHECK_DEADLOCK maybe", "CHECK_DEADLOCK"),
    (CONFIG + "INVARIANT", "INVARIANT"),
    (CONFIG + "INVARIANT INVARIANT Safe", "INVARIANT"),
    (CONFIG + "INVARIANT 1", "INVARIANT"),
    (CONFIG + "INVARIANT Safe PROPERTY Live", "PROPERTY"),
    ("INIT Init", "NEXT"),
    ("NEXT Next", "INIT"),
])
def test_a_malformed_configuration_names_the_setting(tmp_path, text, setting):
    config = tmp_path / "Approval.cfg"
    config.write_text(text)
    with pytest.raises(ValueError, match=rf"Approval\.cfg: unsupported or malformed {setting}\."):
        Contract(approval.module, ("status", "decided"), config=config)


def test_a_configuration_that_is_not_text_is_refused(tmp_path):
    config = tmp_path / "Approval.cfg"
    for prepare in (lambda: None, lambda: config.write_bytes(b"\xff\xfe")):
        prepare()
        with pytest.raises(ValueError, match="Cannot read"):
            Contract(approval.module, ("status", "decided"), config=config)


def test_a_removed_configuration_cannot_verify_a_trace(configured):
    configured.check(ROWS)
    configured.config.unlink()
    with pytest.raises(ToolError, match="Cannot read TLC configuration"):
        configured.check(ROWS)


def test_evidence_is_bound_to_one_model_and_configuration(configured, tmp_path):
    with pytest.raises(ToolError, match="configuration changed during"):
        with model_profile(configured, tmp_path):
            configured.config.write_text(CONFIG + "CHECK_DEADLOCK FALSE\n")
    with pytest.raises(ToolError, match="configuration changed before"):
        with model_profile(configured, tmp_path):
            pytest.fail("a stale configuration was accepted")
    configured.config.write_text(CONFIG)
    with pytest.raises(ToolError, match="Cannot read TLA"):
        with model_profile(configured, tmp_path):
            configured.module.unlink()


@pytest.mark.parametrize(("text", "message"), [
    ("[models", "Cannot read"),
    ("models = 1", "expected [models.<name>] tables"),
    ("[models]\norder = 1", "expected a TOML table"),
    ("[models.order]\nmodule = 1", "expected a .tla path, got 1"),
    (ENTRY + "trace = 1", "expected a TOML table"),
    (ENTRY + TRACE.replace('"PaymentBeforeShipping"', '"not a name"'), "Invalid TLA+ identifier"),
])
def test_a_malformed_project_file_says_what_is_expected(project, text, message):
    (project / "pytest-tlaplus.toml").write_text(text)
    assert message in run(project, "-m", "tla", ok=False)


def test_a_model_check_needs_a_project_file(project):
    (project / "pytest-tlaplus.toml").unlink()
    assert "Run pytest-tlaplus init" in run(project, "--tla-model-check", ok=False)
    assert "No models in" in run(project, "doctor", ok=False, module="pytest_tlaplus")


@pytest.mark.parametrize(("args", "message"), [
    (["--model", "specs/Absent.tla"], "--model"),
    (["--model", "specs/Order.cfg"], "--model"),
    (["--model", "specs/Order.tla", "--name", "my order"], "--name"),
    (["--model", "specs/Order.tla", "--config", "specs/Order.tla"], "--config"),
    (["--model", "specs/Order.tla", "--config", "absent.cfg"], "--config"),
])
def test_init_refuses_a_path_or_name_it_cannot_use(project, args, message):
    inventory = project / "pytest-tlaplus.toml"
    inventory.unlink()
    assert message in run(project, "init", *args, ok=False, module="pytest_tlaplus")
    assert not inventory.exists()


def test_doctor_reports_a_java_that_fails(project):
    java = project / "java"
    java.write_text("#!/bin/sh\nexit 3\n")
    java.chmod(0o755)
    output = run(project, "doctor", env=dict(os.environ, PATH=str(project)), ok=False, module="pytest_tlaplus")
    assert "Java failed" in output and "standalone ready" not in output
