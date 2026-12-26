"""A model that breaks an invariant of its own configuration cannot vouch for a trace."""

import json

import pytest

from pytest_tlaplus import Contract, PropertyViolation
from pytest_tlaplus.coverage import explore
from tests.test_models import project, run

FIELDS = ("status", "paid", "shipped")
NEW, PAID, SHIPPED = (dict(zip(FIELDS, values)) for values in (
    ("new", False, False), ("paid", True, False), ("shipped", True, True)))
PROBLEM = "Order: the model can reach a state that breaks NeverShip, which Order.cfg requires"
PATH = """
  Initial  paid = FALSE, shipped = FALSE, status = "new"
  Pay      paid = TRUE, shipped = FALSE, status = "paid"
  Ship     paid = TRUE, shipped = TRUE, status = "shipped"
"""


@pytest.fixture
def broken(project):
    """The order project, whose model ships orders although its configuration forbids it."""
    config = project / "specs/Order.cfg"
    config.write_text(config.read_text().replace("PaymentBeforeShipping", "NeverShip"))
    return project


def write_test(root, body, *, marks="", arguments="tla", declared='"order"'):
    (root / "tests/test_trace.py").write_text(f"""
from pathlib import Path
import pytest
from pytest_tlaplus import Contract, Fault, Scenario

SPECS = Path(__file__).parents[1] / "specs"
NEW, PAID, SHIPPED = {NEW}, {PAID}, {SHIPPED}

{marks}
@pytest.mark.tla({declared})
def test_trace({arguments}):
{body}
""")


PAY = "    tla.observe(**NEW)\n    tla.observe(**PAID)"


def test_a_passing_trace_cannot_hide_a_broken_model(broken):
    write_test(broken, PAY)
    output = run(broken, "-m", "tla", ok=False)
    assert f"PropertyViolation: {PROBLEM}" in output and "TraceMismatch" not in output
    assert "= TLA+ models =" in output and PATH in output


@pytest.mark.parametrize("workers", [0, 2])
def test_the_path_is_reported_once(broken, workers):
    if workers:
        pytest.importorskip("xdist")
    write_test(broken, PAY, marks='@pytest.mark.parametrize("case", range(4))', arguments="tla, case")
    options = ["-n", str(workers)] if workers else []
    output = run(broken, "-m", "tla", "--tla-report=result.json", *options, ok=False)
    assert "4 failed" in output and output.count(PATH) == 1
    report = json.loads((broken / "result.json").read_text())
    text, = report["model_violations"]
    assert text.startswith(PROBLEM + PATH) and not report["evidence"]


def test_a_rejected_trace_keeps_its_own_message(broken):
    write_test(broken, PAY + "\n    tla.observe(**SHIPPED)")
    output = run(broken, "-m", "tla", ok=False)
    assert "TraceMismatch: Order: no matching TLA+ path at observation 3" in output
    assert "PropertyViolation" not in output and output.count(PATH) == 1


def test_a_failed_test_body_keeps_its_own_message(broken):
    write_test(broken, PAY + "\n    assert 1 + 1 == 3")
    output = run(broken, "-m", "tla", ok=False)
    assert "assert (1 + 1) == 3" in output and "2 observations matched" in output
    assert "PropertyViolation" not in output and output.count(PATH) == 1


SCENARIOS = {
    "fault": 'Scenario("pay", lambda rows: rows[1]["paid"], (Fault("lost", 2, lambda rows: not rows[1]["paid"]),))',
    "known violation": 'Scenario("pay", lambda rows: rows[-1]["shipped"], violates="NeverShip")',
}


@pytest.mark.parametrize("kind", SCENARIOS)
@pytest.mark.parametrize("model", ["healthy", "broken"])
def test_no_scenario_passes_against_a_broken_model(request, project, kind, model):
    if model == "broken":
        request.getfixturevalue("broken")
    declared = (f'Contract(SPECS / "Order.tla", {FIELDS}, config=SPECS / "Order.cfg", '
                f'scenarios=({SCENARIOS[kind]},)), scenario="pay"')
    if kind == "fault":
        body = '    tla.observe(**NEW)\n    tla.observe(**dict(PAID, paid=tla_fault is None))'
        write_test(project, body, arguments="tla, tla_fault", declared=declared)
    else:
        write_test(project, PAY + "\n    tla.observe(**SHIPPED)", declared=declared)
    cases = 2 if kind == "fault" else 1
    output = run(project, "-m", "tla", ok=model == "healthy")
    assert f"{cases} {'passed' if model == 'healthy' else 'failed'}" in output
    assert output.count("PropertyViolation: ") >= cases if model == "broken" else "TLA+ models" not in output


def test_a_generated_test_fails_without_a_search_for_a_smaller_example(broken):
    pytest.importorskip("hypothesis")
    write_test(broken, PAY, arguments="tla, case", marks="""
from hypothesis import HealthCheck, given, settings, strategies as st

@settings(suppress_health_check=[HealthCheck.function_scoped_fixture], database=None)
@given(case=st.integers())""")
    output = run(broken, "-m", "tla", ok=False)
    assert f"PropertyViolation: {PROBLEM}" in output and output.count(PATH) == 1


def test_the_model_may_break_a_predicate_of_the_trace_table(project):
    entry = project / "pytest-tlaplus.toml"
    entry.write_text(entry.read_text().replace('"PaymentBeforeShipping"', '"NeverShip"'))
    write_test(project, PAY)
    assert "TLA+ models" not in run(project, "-m", "tla")
    write_test(project, PAY + "\n    tla.observe(**SHIPPED)")
    output = run(project, "-m", "tla", ok=False)
    assert "TraceMismatch" in output and "NeverShip" in output and "TLA+ models" not in output


def test_a_direct_check_and_an_inventory_carry_the_path(broken):
    contract = Contract(broken / "specs/Order.tla", FIELDS, config=broken / "specs/Order.cfg")
    for use in (lambda: contract.check([NEW, PAID]), lambda: explore(contract, steps=2)):
        with pytest.raises(PropertyViolation) as caught:
            use()
        assert str(caught.value).startswith(PROBLEM + PATH)


def test_every_process_reports_the_same_shortest_path(tmp_path):
    module = tmp_path / "Walk.tla"
    module.write_text(r"""---- MODULE Walk ----
EXTENDS Naturals
VARIABLES at, seen
Init == at \in {3, 7} /\ seen = {at}
Up == at < 9 /\ at' = at + 1 /\ seen' = seen \cup {at'}
Down == at > 0 /\ at' = at - 1 /\ seen' = seen \cup {at'}
Next == Up \/ Down
Inside == at \in 2..8
Few == at # 9
====
""")
    config = module.with_suffix(".cfg")
    config.write_text("INIT Init\nNEXT Next\nINVARIANTS Few Inside\n")
    walk = Contract(module, ("at",), config=config)
    messages = set()
    for _ in range(2):
        with pytest.raises(PropertyViolation) as caught:
            walk.check([dict(at=3), dict(at=4)])
        messages.add(str(caught.value))
    message, = messages
    assert "breaks Inside, which" in message
    assert """
  Initial  at = 3, seen = {3}
  Down     at = 2, seen = {2, 3}
  Down     at = 1, seen = {1, 2, 3}
""" in message
