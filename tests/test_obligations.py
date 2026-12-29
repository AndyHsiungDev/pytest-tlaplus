import json
from pathlib import Path

import pytest

pytest_plugins = ["pytester"]
EXAMPLES = Path(__file__).parents[1] / "examples"


@pytest.fixture
def suite(pytester):
    pytester.makefile(".tla", Approval=(EXAMPLES / "Approval.tla").read_text())

    def run(source, *options):
        pytester.makepyfile(test_obligations=source)
        return pytester.runpytest_subprocess("-q", *options)

    return run


BASE = """
from pathlib import Path

import pytest

from pytest_tlaplus import Contract, Fault, Scenario


def approved(rows):
    return rows[0]["status"] == "pending" and rows[-1]["status"] == "approved"


def lost_decision(rows):
    return approved(rows) and rows[-1]["decided"] is False


def contract(*scenarios):
    return Contract(
        Path("Approval.tla"),
        fields=("status", "decided"),
        invariants=("DecisionRecorded",),
        scenarios=scenarios,
    )
"""


def test_a_valid_trace_must_activate_the_required_scenario(suite):
    result = suite(BASE + """
approval = contract(Scenario("retry", activated=lambda rows: len(rows) >= 3))


@pytest.mark.tla(approval, scenario="retry")
def test_retry(tla):
    tla.observe(status="pending", decided=False)
    tla.observe(status="approved", decided=True)
""")
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["*Scenario*retry*not activated*"])


FAULT_TEST = BASE + """
fault = Fault("lose_decision", observation=2, evidence=lost_decision)
approval = contract(Scenario("approve", activated=approved, faults=(fault,)))


@pytest.fixture
def item(tla_fault):
    return {"status": "pending", "decided": False}


@pytest.mark.tla(approval, scenario="approve")
def test_approve(tla, item, tla_fault):
    tla.observe(**item)
    item.update(status="approved", decided=tla_fault != "lose_decision")
    tla.observe(**item)
    assert item["status"] == "approved"
"""


def test_pytest_runs_a_control_and_a_fault_on_fresh_fixtures(suite):
    result = suite(FAULT_TEST, "-vv")
    result.assert_outcomes(passed=2)
    result.stdout.fnmatch_lines(["*test_approve*control*PASSED*", "*test_approve*lose_decision*PASSED*"])


def test_fault_surviving_tlc_fails_the_test(suite):
    result = suite(FAULT_TEST.replace('decided=tla_fault != "lose_decision"', 'decided=True'))
    result.assert_outcomes(passed=1, failed=1)
    result.stdout.fnmatch_lines(["*lose_decision*survived*"])



@pytest.mark.parametrize(("mutation", "message"), [
    ('item["decided"] = True', "*expected rejection at observation 2, got 1*"),
    ('item.pop("decided")', "*ValueError: Observation 1: missing field decided*"),
    ('raise AssertionError("application crash")', "*AssertionError: application crash*"),
])
def test_early_mismatch_bad_input_or_crash_cannot_kill_the_fault(suite, mutation, message):
    source = FAULT_TEST.replace("    tla.observe(**item)\n    item.update", f"""
    if tla_fault:
        {mutation}
    tla.observe(**item)
    item.update""")
    result = suite(source)
    result.assert_outcomes(passed=1, failed=1)
    result.stdout.fnmatch_lines([message])


def test_different_defect_at_expected_step_does_not_count(suite):
    source = FAULT_TEST.replace('status="approved", decided=', 'status="wrong" if tla_fault else "approved", decided=')
    result = suite(source.replace('assert item["status"] == "approved"', 'assert item["status"]'))
    result.assert_outcomes(passed=1, failed=1)
    result.stdout.fnmatch_lines(["*No evidence for fault*lose_decision*"])


def test_a_selected_fault_requires_passing_control_evidence(suite):
    result = suite(FAULT_TEST, "-k", "lose_decision")
    assert result.ret == pytest.ExitCode.TESTS_FAILED
    result.stdout.fnmatch_lines(["*NOT SELECTED*Approval*approve*control*"])


def test_an_unexercised_scenario_is_reported(suite):
    result = suite(FAULT_TEST.replace("approval = contract(", 'approval = contract(Scenario("retry", activated=approved), '))
    assert result.ret == pytest.ExitCode.TESTS_FAILED
    result.stdout.fnmatch_lines(["*NOT SELECTED*Approval*retry*control*"])


def test_a_skipped_fault_cannot_discharge_an_obligation(suite):
    result = suite(FAULT_TEST.replace("    return {", '    if tla_fault: pytest.skip("unavailable")\n    return {'))
    assert result.ret == pytest.ExitCode.TESTS_FAILED
    result.stdout.fnmatch_lines(["*SKIPPED*Approval*approve*lose_decision*unavailable*"])


def test_a_fault_cannot_be_present_on_the_healthy_path(suite):
    result = suite(FAULT_TEST.replace("evidence=lost_decision", "evidence=approved"))
    result.assert_outcomes(failed=1, passed=1)
    result.stdout.fnmatch_lines(["*Control already shows fault*lose_decision*"])


def test_checker_errors_are_never_valid_fault_evidence(suite):
    source = FAULT_TEST.replace("def item(tla_fault):", """def item(tla_fault, monkeypatch):
    if tla_fault:
        monkeypatch.delenv("TLA2TOOLS_JAR")""")
    result = suite(source)
    result.assert_outcomes(passed=1, failed=1)
    result.stdout.fnmatch_lines(["*ToolError*TLA2TOOLS_JAR*"])


def test_example_demonstrates_both_challenges(pytester):
    result = pytester.runpytest_subprocess("-q", str(EXAMPLES / "test_decision_audit.py"))
    result.assert_outcomes(passed=3)
    result.stdout.fnmatch_lines([
        "*PASS*Approval*approve*control*test_approve*",
        "*PASS*Approval*approve*drop_write*test_approve*",
        "*PASS*Approval*approve*hide_decision*test_approve*",
    ])


def test_control_and_fault_must_cover_the_same_parameter_values(suite):
    source = FAULT_TEST.replace(
        "def test_approve(tla, item, tla_fault):",
        """@pytest.mark.parametrize("actor", ["alice", "bob"])
def test_approve(tla, item, tla_fault, actor):
    if (actor == "alice") == (tla_fault is None):
        pytest.skip("unpaired")""",
    )
    result = suite(source)
    result.assert_outcomes(passed=2, skipped=2)
    assert result.ret == pytest.ExitCode.TESTS_FAILED
    result.stdout.fnmatch_lines(["*SKIPPED*Approval*approve*control*unpaired*", "*SKIPPED*Approval*approve*lose_decision*unpaired*"])


DUPLICATE_INPUTS = FAULT_TEST.replace(
    "def test_approve(tla, item, tla_fault):",
    """@pytest.mark.parametrize("actor", [[], []], ids=["first", "second"])
def test_approve(tla, item, tla_fault, actor):""",
)


@pytest.mark.parametrize(("options", "inputs"), [
    ([], ("first", "second")),
    (["-k", "second"], ("second",)),
])
def test_each_selected_input_has_its_own_complete_pair(suite, pytester, options, inputs):
    result = suite(DUPLICATE_INPUTS, "--tla-report=run.json", *options)
    result.assert_outcomes(passed=2 * len(inputs), deselected=4 - 2 * len(inputs))
    assert result.ret == pytest.ExitCode.OK
    report = json.loads((pytester.path / "run.json").read_text())
    assert report["exitstatus"] == 0
    assert {node: record["fault"] for node, record in report["evidence"].items()} == {
        f"test_obligations.py::test_approve[{case}-{actor}]": fault
        for actor in inputs
        for case, fault in [("control", None), ("lose_decision", "lose_decision")]
    }
    assert "MISSING" not in result.stdout.str()


def test_selecting_opposite_halves_of_duplicate_inputs_leaves_two_gaps(suite):
    result = suite(
        DUPLICATE_INPUTS,
        "test_obligations.py::test_approve[control-first]",
        "test_obligations.py::test_approve[lose_decision-second]",
    )
    result.assert_outcomes(passed=2)
    assert result.ret == pytest.ExitCode.TESTS_FAILED
    missing = [line for line in result.stdout.lines if line.startswith("NOT SELECTED")]
    assert len(missing) == 2
    assert any("approve / control " in line and "test_approve[control-second]" in line for line in missing)
    assert any("approve / lose_decision " in line and "test_approve[lose_decision-first]" in line for line in missing)


def test_collection_only_does_not_require_the_unselected_challenges(suite):
    result = suite(DUPLICATE_INPUTS, "--collect-only", "-k", "control")
    assert result.ret == pytest.ExitCode.OK
    assert "TLA+ obligations" not in result.stdout.str()


def test_truthy_values_cannot_accidentally_satisfy_a_predicate(suite):
    source = FAULT_TEST.replace("activated=approved", 'activated=lambda rows: "False"')
    result = suite(source)
    result.assert_outcomes(passed=1, failed=1)
    result.stdout.fnmatch_lines(["*approve*must return a bool*"])


@pytest.mark.parametrize(("options", "exitstatus"), [([], 1), (["--tla-partial"], 0)])
def test_control_only_policy(suite, pytester, options, exitstatus):
    control = "test_obligations.py::test_approve[control]"
    result = suite(FAULT_TEST, control, "--tla-report=run.json", *options)
    assert result.ret == exitstatus
    report = json.loads((pytester.path / "run.json").read_text())
    assert (report["verified"], report["required"], report["complete"]) == (1, 2, False)
    assert list(report["evidence"]) == [control]
    assert report["obligations"][1]["status"] == "NOT SELECTED"


def test_partial_preserves_empty_selection_and_failure(suite):
    assert suite(FAULT_TEST, "--tla-partial", "-k", "absent").ret == 5
    broken = FAULT_TEST.replace('assert item["status"] == "approved"', 'assert False')
    assert suite(broken, "--tla-partial", "-k", "control").ret == 1


@pytest.mark.parametrize(("options", "passed"), [([], 4), (["-k", "unrelated"], 1)])
def test_xdist_isolates_scenario_tests_from_unrelated_tests(suite, options, passed):
    pytest.importorskip("xdist")
    source = FAULT_TEST + """

approval_no_fault = contract(Scenario("approve", activated=approved))


@pytest.mark.tla(approval_no_fault, scenario="approve")
def test_one_visit(tla):
    tla.observe(status="pending", decided=False)
    tla.observe(status="approved", decided=True)


def test_unrelated():
    pass
"""
    result = suite(source, "-n", "2", *options)
    result.assert_outcomes(passed=passed)
    assert result.ret == pytest.ExitCode.OK
    assert ("TLA+ obligations" in result.stdout.str()) == (passed == 4)
