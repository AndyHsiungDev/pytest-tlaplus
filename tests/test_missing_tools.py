import json
import os
import shutil

import pytest

from tests.test_obligations import EXAMPLES
from tests.test_models import project, run

pytest_plugins = ["pytester"]


@pytest.mark.parametrize("partial", [True, False])
@pytest.mark.parametrize("skip", [True, False])
def test_skip_and_partial_are_independent(pytester, monkeypatch, partial, skip):
    shutil.copy(EXAMPLES / "Approval.tla", pytester.path)
    shutil.copy(EXAMPLES / "test_decision_audit.py", pytester.path)
    monkeypatch.delenv("TLA2TOOLS_JAR")
    options = ["--tla-partial"] if partial else []
    if skip:
        options.append("--tla-skip-missing-tools")
    result = pytester.runpytest_subprocess("-q", "-k", "control", "--tla-report=result.json", *options)
    assert result.ret == (0 if partial and skip else 1)
    report = json.loads((pytester.path / "result.json").read_text())
    assert not report["evidence"] and not report["complete"]
    assert report["obligations"][0]["status"] == ("SKIPPED" if skip else "FAILED")
    assert "TLA2TOOLS_JAR" in report["obligations"][0]["reason"]


def test_named_and_standalone_skip_only_absent_tools(project):
    (project / "pytest.ini").write_text("[pytest]\ntla_skip_missing_tools=true\n")
    corrupt = project / "corrupt.jar"
    corrupt.write_bytes(b"broken")
    for options in (["--tla-model-check"], ["-m", "tla"]):
        for env in (dict(os.environ, PATH=""), dict(os.environ, TLA2TOOLS_JAR="missing.jar")):
            assert "1 skipped" in run(project, *options, env=env)
            assert "ToolError" in run(project, *options, "-o", "tla_skip_missing_tools=false", env=env, ok=False)
        env = dict(os.environ, TLA2TOOLS_JAR=str(corrupt))
        assert "ToolError" in run(project, *options, env=env, ok=False)


def test_deferred_skip_keeps_application_failures(pytester, monkeypatch):
    pytest.importorskip("hypothesis")
    shutil.copy(EXAMPLES / "Approval.tla", pytester.path)
    monkeypatch.delenv("TLA2TOOLS_JAR")
    pytester.makepyfile("""
from pathlib import Path
from hypothesis import HealthCheck, example, given, settings, Phase, strategies as st
import pytest
from pytest_tlaplus import Contract

@pytest.mark.tla(Contract(Path("Approval.tla"), ("status",)))
@settings(phases=[Phase.explicit], suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(fail=st.booleans())
@example(fail=True)
@example(fail=False)
def test_run(tla, fail):
    tla.observe(status="pending")
    tla.observe(status="approved")
    assert not fail, "application assertion"
""")
    result = pytester.runpytest_subprocess("-q", "--tla-skip-missing-tools", "--tla-report=result.json")
    result.assert_outcomes(failed=1)
    assert "application assertion" in result.stdout.str()
    assert not json.loads((pytester.path / "result.json").read_text())["evidence"]
