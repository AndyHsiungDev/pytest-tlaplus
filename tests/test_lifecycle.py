"""Credit and exit status follow the reports that pytest finally acts on."""

import json

import pytest

from tests.gate import gate
from tests.test_diagnostics import GATE

pytest_plugins = ["pytester"]
TRACE = GATE + """
def walk(tla, *values):
    for value in values:
        tla.observe(visits=value)
"""


@pytest.fixture
def run(pytester):
    gate(pytester.path)

    def execute(source, *args):
        path = pytester.path / "run.json"
        path.unlink(missing_ok=True)
        pytester.makepyfile(test_flow=TRACE + source)
        result = pytester.runpytest_subprocess("-q", "--tla-report=run.json", *args)
        return result, json.loads(path.read_text()) if path.exists() else None

    return execute


EARLIER_STATUS = """
import pytest

@pytest.hookimpl(tryfirst=True)
def pytest_sessionfinish(session):
    session.exitstatus = {status}
"""


def test_an_earlier_failure_status_survives_without_any_tla_test(pytester):
    pytester.makeconftest(EARLIER_STATUS.format(status=3))
    pytester.makepyfile("def test_plain(): pass")
    assert pytester.runpytest_subprocess("-q").ret == 3


@pytest.mark.parametrize(("status", "expected"), [(0, 1), (3, 3)])
def test_an_unmet_obligation_only_turns_success_into_failure(run, pytester, status, expected):
    pytester.makeconftest(EARLIER_STATUS.format(status=status))
    result, report = run("""
contract = model(Scenario("enter", bool), Scenario("reset", bool))

@pytest.mark.tla(contract, scenario="enter")
def test_enter(tla):
    walk(tla, 0, 1)
""")
    result.assert_outcomes(passed=1)
    assert result.ret == report["exitstatus"] == expected


RERUN = """
from _pytest.runner import runtestprotocol

def pytest_runtest_protocol(item, nextitem):
    item.ihook.pytest_runtest_logstart(nodeid=item.nodeid, location=item.location)
    for attempt in range(3):
        reports = runtestprotocol(item, nextitem=nextitem, log=False)
        if attempt == 2 or not any(report.failed for report in reports):
            break
    for report in reports:
        item.ihook.pytest_runtest_logreport(report=report)
    item.ihook.pytest_runtest_logfinish(nodeid=item.nodeid, location=item.location)
    return True
"""
FLAKY = """
attempts = []

@pytest.mark.tla(model(Scenario("enter", bool)), scenario="enter")
def test_enter(tla):
    attempts.append(None)
    walk(tla, 0, 1 if len(attempts) > FAILURES else 3)
"""


def test_a_later_attempt_replaces_the_failed_one(run, pytester):
    pytester.makeconftest(RERUN)
    result, report = run(FLAKY.replace("FAILURES", "1"))
    result.assert_outcomes(passed=1)
    assert result.ret == 0 and report["complete"]
    assert not report["failures"] and list(report["evidence"]) == ["test_flow.py::test_enter"]


def test_a_test_that_never_passes_keeps_only_its_last_attempt(run, pytester):
    pytester.makeconftest(RERUN)
    result, report = run(FLAKY.replace("FAILURES", "5"))
    result.assert_outcomes(failed=1)
    assert [len(records) for records in report["failures"].values()] == [1]
    assert not report["evidence"] and "errors" not in report


@pytest.mark.parametrize("option", ["--setup-plan", "--setup-only"])
def test_a_run_without_test_bodies_has_no_verdict(run, option):
    result, report = run("""
@pytest.mark.tla(model(Scenario("enter", bool)), scenario="enter")
def test_enter(tla):
    raise RuntimeError("must not run")
""", option)
    assert result.ret == 0 and report is None
    result.stdout.no_fnmatch_line("*TLA+*")


SUBTESTS = """
@pytest.mark.tla(model(Scenario("enter", bool)), scenario="enter")
def test_enter(tla, subtests):
    walk(tla, 0)
    with subtests.test("inner"):
        assert INNER
    walk(tla, 1)
    assert BODY
"""


@pytest.mark.skipif(pytest.version_tuple < (9,), reason="the subtests fixture is part of pytest 9")
@pytest.mark.parametrize(("inner", "status"), [(True, "PASS"), (False, "FAILED")])
def test_a_failed_subtest_revokes_credit(run, inner, status):
    result, report = run(SUBTESTS.replace("INNER", str(inner)).replace("BODY", "True"))
    case, = report["obligations"]
    assert case["status"] == status
    assert (result.ret == 0) == inner == bool(report["evidence"])
    coverage, = report["action_coverage"]
    assert coverage["observed"] == (["Enter"] if inner else [])


@pytest.mark.skipif(pytest.version_tuple < (9,), reason="the subtests fixture is part of pytest 9")
def test_a_subtest_keeps_the_diagnosis_of_a_later_failure(run):
    result, report = run(SUBTESTS.replace("INNER", "True").replace("BODY", "False"))
    result.stdout.fnmatch_lines(["*TLA+ trace*", "2 observations matched before the application failure."])
    [failure], = report["failures"].values()
    assert failure["kind"] == "AssertionError" and failure["trace"]["verdict"] == "matched"


@pytest.mark.skipif(pytest.version_tuple < (9,), reason="the subtests fixture is part of pytest 9")
@pytest.mark.parametrize(("after", "status"), [(True, "PASS"), (False, "FAILED")])
def test_subtests_of_a_fixture_belong_to_the_same_attempt(run, after, status):
    _, report = run(f"""
@pytest.fixture
def surrounded(subtests):
    with subtests.test("before"):
        pass
    yield
    with subtests.test("after"):
        assert {after}

@pytest.mark.tla(model(Scenario("enter", bool)), scenario="enter")
def test_enter(tla, surrounded):
    walk(tla, 0, 1)
""")
    assert "errors" not in report
    assert [case["status"] for case in report["obligations"]] == [status]
    assert bool(report["evidence"]) == after


STOPPED = """
def test_first():
    assert False, "the real failure"

@pytest.mark.tla(model())
@pytest.mark.parametrize("n", range(5))
def test_plain(tla, n):
    walk(tla, 0, 1)

@pytest.mark.tla(model(Scenario("enter", bool)), scenario="enter")
def test_enter(tla):
    walk(tla, 0, 1)
"""


def test_an_early_stop_counts_the_checks_that_never_ran(run):
    result, report = run(STOPPED, "-x")
    result.assert_outcomes(failed=1)
    output = result.stdout.str()
    assert "test_plain" not in output and "test_enter" not in output
    result.stdout.fnmatch_lines(["6 TLA+ checks did not run because pytest stopped early"])
    assert len(report["errors"]) == 6 and not report["complete"]
    assert [case["status"] for case in report["obligations"]] == ["MISSING"]


def test_a_check_lost_without_an_early_stop_is_named(run, pytester):
    pytester.makeconftest("""
def pytest_runtest_protocol(item):
    return True if item.name == "test_plain[3]" else None
""")
    result, _ = run(STOPPED.replace("assert False", "assert True"))
    assert result.ret == 1
    result.stdout.fnmatch_lines(["Missing TLA+ verification: test_flow.py::test_plain?3? (No trusted result)"])
