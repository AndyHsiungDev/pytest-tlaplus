"""Tests that use the marker or the recorder in a way that proves nothing."""

import pytest

from tests.test_generated import CHALLENGE, HEADER, run
from tests.test_obligations import BASE, FAULT_TEST, suite

pytest_plugins = ["pytester"]


@pytest.mark.parametrize(("source", "message"), [
    ("def test_it(tla): pass", "*tla fixture requires @pytest.mark.tla(contract)*"),
    ("@pytest.mark.tla\ndef test_it(): pass", "*Expected @pytest.mark.tla(contract)*"),
    ("@pytest.mark.tla(1)\ndef test_it(): pass", "*Expected @pytest.mark.tla(contract)*"),
    ("@pytest.mark.tla('order', step=1)\ndef test_it(): pass", "*Expected @pytest.mark.tla(contract)*"),
    ("@pytest.mark.tla('order', scenario='pay')\ndef test_it(): pass", "*Named models do not declare scenarios*"),
])
def test_a_misused_marker_explains_itself(suite, source, message):
    result = suite("import pytest\n\n" + source)
    assert result.ret == pytest.ExitCode.TESTS_FAILED
    result.stdout.fnmatch_lines([message])


def test_a_scenario_with_faults_needs_the_fault_fixture(suite):
    result = suite(BASE + """
fault = Fault("lose_decision", observation=2, evidence=lost_decision)

@pytest.mark.tla(contract(Scenario("approve", activated=approved, faults=(fault,))), scenario="approve")
def test_approve(tla): pass
""")
    assert result.ret != 0
    result.stdout.fnmatch_lines(["*Scenario 'approve' requires the tla_fault fixture*"])


def test_a_scenario_added_after_collection_is_refused(suite):
    result = suite(BASE + """
approval = contract(Scenario("approve", activated=approved))

@pytest.fixture(autouse=True)
def late(request):
    request.node.add_marker(pytest.mark.tla(approval, scenario="approve"))

def test_approve(): pass
""")
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["*TLA+ scenario was not collected*"])


def test_a_fixture_cannot_turn_a_fault_into_a_control(suite):
    result = suite(FAULT_TEST + """

@pytest.fixture(autouse=True)
def healthy(request, tla_fault):
    request.node.funcargs["tla_fault"] = None
""")
    result.assert_outcomes(passed=1, failed=1)
    result.stdout.fnmatch_lines(["*scenario or fault changed after collection*"])


@pytest.mark.parametrize(("body", "message"), [
    ("""
@options
@given(payload=st.integers())
def test_delivery(payload): pass
""", "*Use the tla recorder inside each generated example*"),
    ("""
@options
@given(payload=st.integers())
async def test_delivery(tla, payload): pass
""", "*require a synchronous test body*"),
    ("""
@settings(options, phases=[Phase.explicit])
@given(payload=st.integers())
@example(payload=7)
def test_delivery(tla, payload):
    from hypothesis import assume
    assume(False)
""", "*No verified TLA+ examples*"),
])
def test_a_generated_test_must_record_each_example(run, body, message):
    result, report = run(HEADER + "\n@pytest.mark.tla(DELIVERY)" + body)
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines([message])
    assert not report["evidence"]


def paired(value):
    """The generated fault test, with the payload wrapped in another input type."""
    return (CHALLENGE.replace("@given(payload=st.integers())", "@given(payload=st.none())")
            .replace("@example(payload=8)\n", "")
            .replace("@example(payload=7)", f"@example(payload={value})")
            .replace("payload)\n    driver.execute", "7)\n    driver.execute")
            .replace('"Retry", payload)', '"Retry", 7)'))


@pytest.mark.parametrize("value", ["7.5", "[7, (True, None)]", "{'n': b'7'}"])
def test_control_and_fault_are_paired_by_input(run, value):
    result, _ = run(paired(value))
    result.assert_outcomes(passed=2)
    assert result.ret == 0


def test_an_input_that_cannot_be_compared_is_refused(run):
    result, report = run(paired("{7}"))
    result.assert_outcomes(failed=2)
    result.stdout.fnmatch_lines(["*Cannot pair generated fault inputs of type set*"])
    assert not report["evidence"]
