import json
from pathlib import Path

import pytest

from pytest_tlaplus import Contract
from pytest_tlaplus.coverage import explore

pytest.importorskip("hypothesis")
pytest_plugins = ["pytester"]
EXAMPLES = Path(__file__).parents[1] / "examples"
NODE = "test_generated.py::test_delivery"


@pytest.fixture
def run(pytester):
    pytester.makefile(".tla", Delivery=(EXAMPLES / "Delivery.tla").read_text())
    pytester.makepyfile(delivery=(EXAMPLES / "delivery.py").read_text())

    def execute(source):
        pytester.makepyfile(test_generated=source)
        result = pytester.runpytest_subprocess("-q", "--tb=short", "--tla-report=run.json")
        return result, json.loads((pytester.path / "run.json").read_text())

    return execute


HEADER = """
from hypothesis import HealthCheck, Phase, example, given, settings, strategies as st
import pytest
from delivery import DELIVERY, Driver

options = settings(deadline=None, database=None, derandomize=True,
                   suppress_health_check=[HealthCheck.function_scoped_fixture])
"""

ORDERS = HEADER + """
previous = []

@pytest.mark.tla(DELIVERY)
@options
@given(first=st.sampled_from(["Callback", "Retry"]))
def test_delivery(tla, first):
    driver = Driver()
    tla.watch(driver, "execute", driver.snapshot)
    tla.writer(first + ".py")
    assert driver.execute(first, 7)
    assert driver.execute("Retry" if first == "Callback" else "Callback", 7)
    previous.append(driver)


def test_watches_restored():
    assert all(driver.execute.__func__ is Driver.execute for driver in previous)
"""


def test_generated_schedules_have_independent_witnesses(run, pytester):
    result, report = run(ORDERS)
    result.assert_outcomes(passed=2)
    records = report["evidence"][NODE]["examples"]
    assert len(records) == 2
    assert {tuple(r["writers"]) for r in records} == {("Callback.py",), ("Retry.py",)}
    for record in records:
        assert record["steps"] == 2
        assert record["rows"] == [
            dict(callbackDone=False, retryDone=False, writes=0),
            dict(callbackDone=record["writers"] == ["Callback.py"],
                 retryDone=record["writers"] == ["Retry.py"], writes=1),
            dict(callbackDone=True, retryDone=True, writes=1),
        ]
    model = Contract(pytester.path / "Delivery.tla", ("callbackDone", "retryDone", "writes"),
                     ("WriteOnce",))
    schedules = explore(model, steps=2, root=pytester.path).report_evidence(report)["schedules"]
    assert set(schedules["observed"]) == {"Callback Retry", "Retry Callback"}
    assert {node for nodes in schedules["observed"].values() for node in nodes} == {
        f"{NODE}::example[1]", f"{NODE}::example[2]",
    }


def test_single_rows_from_different_examples_cannot_form_a_trace(run):
    result, report = run(HEADER + """
@pytest.mark.tla(DELIVERY)
@settings(options, phases=[Phase.explicit])
@given(start=st.booleans())
@example(start=True)
@example(start=False)
def test_delivery(tla, start):
    tla.observe(callbackDone=not start, retryDone=False, writes=int(not start))
""")
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["*at least two observations*"])
    assert not report["evidence"]


def test_discard_restores_watch_and_drops_observations_and_writers(run):
    result, report = run(HEADER + """
from hypothesis import assume

discarded = []

@pytest.mark.tla(DELIVERY)
@settings(options, max_examples=1)
@given(payload=st.integers())
def test_delivery(tla, payload):
    driver = Driver()
    if not discarded:
        tla.watch(driver, "execute", driver.snapshot)
        discarded.append((driver, driver.execute))
        tla.writer("discarded.py")
        driver.execute("Retry", payload)
        assume(False)

    previous, cached_execute = discarded[0]
    assert previous.execute.__func__ is Driver.execute
    # A reference captured while the watch was active belongs to that example.
    cached_execute("Callback", payload)
    tla.watch(driver, "execute", driver.snapshot)
    tla.writer("kept.py")
    driver.execute("Callback", payload)
""")
    result.assert_outcomes(passed=1)
    record, = report["evidence"][NODE]["examples"]
    assert record["writers"] == ["kept.py"]
    assert record["rows"] == [
        dict(callbackDone=False, retryDone=False, writes=0),
        dict(callbackDone=True, retryDone=False, writes=1),
    ]


def test_hypothesis_can_shrink_the_tlc_failure_and_discards_partial_credit(run):
    result, report = run(HEADER + """
@pytest.mark.tla(DELIVERY)
@settings(options, max_examples=12)
@given(payload=st.integers(5, 9))
def test_delivery(tla, payload):
    driver = Driver(defect=True)
    tla.watch(driver, "execute", driver.snapshot)
    assert driver.execute("Callback", payload)
    assert driver.execute("Retry", payload)
""")
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["*TraceMismatch*observation 3*", "*payload=7*"])
    assert not report["evidence"]


CHALLENGE = HEADER + """
from pytest_tlaplus import Contract, Fault, Scenario
fault = Fault("duplicate", 3, lambda rows: rows[-1]["writes"] == 2)
contract = Contract(DELIVERY.module, DELIVERY.fields, DELIVERY.invariants,
                    (Scenario("retry", lambda rows: rows[-1]["retryDone"], (fault,)),))

@pytest.mark.tla(contract, scenario="retry")
@settings(options, phases=[Phase.explicit])
@given(payload=st.integers())
@example(payload=8)
@example(payload=7)
def test_delivery(tla, tla_fault, payload):
    driver = Driver(defect=tla_fault == "duplicate")
    tla.watch(driver, "execute", driver.snapshot)
    driver.execute("Callback", payload)
    driver.execute("Retry", payload)
"""


def test_each_generated_fault_must_be_rejected(run):
    result, report = run(CHALLENGE)
    result.assert_outcomes(passed=2)
    assert result.ret == 0
    for case, fault in [("control", None), ("duplicate", "duplicate")]:
        records = report["evidence"][f"{NODE}[{case}]"]["examples"]
        assert [r["fault"] for r in records] == [fault, fault]

    result, report = run(CHALLENGE.replace("payload=8", "payload=6"))
    result.assert_outcomes(passed=1, failed=1)
    result.stdout.fnmatch_lines(["*survived trace validation*", "*FAILED*duplicate*"])
    assert list(report["evidence"]) == [f"{NODE}[control]"]


def test_different_generated_inputs_cannot_cover_each_others_faults(run):
    source = CHALLENGE.replace(
        """@settings(options, phases=[Phase.explicit])
@given(payload=st.integers())
@example(payload=8)
@example(payload=7)""",
        """@options
@given(payload=st.sampled_from([7, 8]))""",
    ).replace('    driver = Driver(', '''    from hypothesis import assume
    assume(payload == (7 if tla_fault else 8))
    driver = Driver(''')
    result, report = run(source)
    assert result.ret == pytest.ExitCode.TESTS_FAILED
    result.stdout.fnmatch_lines(["*different generated inputs*"])
    assert report["exitstatus"] == 1


def test_an_expected_example_failure_cannot_hide_a_rejected_trace(run):
    result, report = run(HEADER + """
from pytest_tlaplus import TraceMismatch

@pytest.mark.tla(DELIVERY)
@settings(options, phases=[Phase.explicit])
@given(ok=st.booleans())
@example(ok=False).xfail(raises=TraceMismatch)
@example(ok=True)
def test_delivery(tla, ok):
    tla.observe(callbackDone=False, retryDone=False, writes=0)
    tla.observe(callbackDone=True, retryDone=False, writes=1 if ok else 2)
""")
    result.assert_outcomes(failed=1)
    assert not report["complete"] and not report["evidence"]
    assert report["failures"][NODE][0]["kind"] == "TraceMismatch"
    assert not report["action_coverage"][0]["observed"]


def test_generated_tool_error_does_not_publish_hidden_state(run):
    result, report = run(HEADER + """
from pytest_tlaplus import Contract, ToolError, Scenario

contract = Contract(DELIVERY.module, DELIVERY.fields, scenarios=(Scenario("step", bool),))

@pytest.mark.tla(contract, scenario="step")
@settings(options, phases=[Phase.explicit])
@given(ok=st.booleans())
@example(ok=True)
def test_delivery(tla, ok):
    tla.observe(callbackDone=False, retryDone=False, writes=0)
    tla.observe(callbackDone=True, retryDone=False, writes=1)

def fail(*args, **kwargs):
    raise ToolError("Invalid TLC graph" + chr(10) + "private-" + "state")

Contract._graph = fail
""")
    result.assert_outcomes(failed=1)
    assert "Invalid TLC graph" in result.stdout.str()
    assert "private-state" not in result.stdout.str()
    assert "private-state" not in json.dumps(report)
