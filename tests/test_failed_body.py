import json

import pytest

from tests.gate import gate, visits
from tests.test_diagnostics import GATE

pytest_plugins = ["pytester"]


def test_failure_preserves_assertion_and_prefix(pytester):
    gate(pytester.path)
    pytester.makepyfile(test_body=GATE + """
@pytest.mark.tla(model())
@pytest.mark.parametrize("mode", ["legal", "illegal", "short", "bad", "missing", "explicit"])
def test_body(tla, mode, monkeypatch):
    tla.observe(visits=0)
    if mode != "short":
        tla.observe(visits=[] if mode == "bad" else 1)
    if mode == "illegal":
        tla.observe(visits=3)
    if mode == "missing":
        monkeypatch.delenv("TLA2TOOLS_JAR")
    if mode == "explicit":
        pytest.fail("original")
    assert False, "application failed"
""")
    result = pytester.runpytest_subprocess("-q", "--tla-report=body.json", "--tla-skip-missing-tools")
    result.assert_outcomes(failed=6)
    output = result.stdout.str()
    assert "TLA+ trace" in output and "application failed" in output and "observation 3" in output
    assert "2 observations matched" in output and "banned" not in output
    report = json.loads((pytester.path / "body.json").read_text())
    assert not report["evidence"]
    errors = {n.split("[")[-1][:-1]: records[0] for n, records in report["failures"].items()}
    assert errors["explicit"]["kind"] == "Failed"
    assert errors["illegal"]["kind"] == "AssertionError"
    assert errors["illegal"]["trace"]["observation"] == 3
    assert errors["legal"]["trace"]["verdict"] == "matched"
    assert errors["short"]["trace"]["verdict"] == "unavailable"
    assert errors["bad"]["trace"]["kind"] == "ValueError"
    assert errors["missing"]["trace"]["kind"] == "ToolError"


def test_generated_body_uses_final_example(pytester):
    pytest.importorskip("hypothesis")
    gate(pytester.path)
    pytester.makepyfile(test_body=GATE + """
from hypothesis import settings, given, strategies as st, HealthCheck

@pytest.mark.tla(model())
@settings(deadline=None, database=None, derandomize=True,
          suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(payload=st.integers(min_value=7, max_value=50))
def test_body(tla, payload):
    tla.observe(visits=0)
    tla.observe(visits=payload)
    assert payload < 7
""")
    result = pytester.runpytest_subprocess("-q", "--tla-report=body.json")
    result.assert_outcomes(failed=1)
    report = json.loads((pytester.path / "body.json").read_text())
    [failure], = report["failures"].values()
    assert failure["trace"]["rows"] == visits(0, 7)
    assert not report["evidence"]


@pytest.mark.parametrize("defect", ["trace", "tool"])
def test_generated_verification_reports_only_the_final_example(pytester, defect):
    pytest.importorskip("hypothesis")
    gate(pytester.path)
    value = "payload" if defect == "trace" else '"text" if payload > 6 else 1'
    pytester.makepyfile(test_body=GATE + f"""
from hypothesis import settings, given, strategies as st, HealthCheck

@pytest.mark.tla(model())
@settings(deadline=None, database=None, derandomize=True, max_examples=10,
          suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(payload=st.integers(min_value=1, max_value=12))
def test_body(tla, payload):
    tla.observe(visits=0)
    tla.observe(visits={value})
""")
    result = pytester.runpytest_subprocess("-q", "--tla-report=body.json")
    result.assert_outcomes(failed=1)
    report = json.loads((pytester.path / "body.json").read_text())
    [failure], = report["failures"].values()
    assert failure["kind"] == ("TraceMismatch" if defect == "trace" else "ToolError")
    assert failure["rows"] == (visits(0, 2) if defect == "trace" else visits(0, "text"))
