"""A model that breaks an invariant of its own configuration cannot vouch for a trace."""

import json
import re

import pytest

from pytest_tlaplus import Contract, PropertyViolation, _tools
from pytest_tlaplus._reuse import GraphCache, caching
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
    assert "Order does not allow observation 3, after Pay" in output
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


def test_a_generated_test_names_the_model(broken):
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
    assert "Order does not allow observation 3" in output and "breaks NeverShip" in output and "TLA+ models" not in output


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


COUNT = r"""---- MODULE Count ----
EXTENDS Naturals
VARIABLES n, log
Init == n = 0 /\ log = {}
Pair == n \in {0, 4} /\ log = {}
Up == n' = n + 1 /\ log' = log \cup {[count |-> n', note |-> "long enough for TLC to wrap the value"]}
Next == Up
Small == n < 3
Smaller == n' < 3
Never3 == n # 3
Never4 == n # 4
====
"""


@pytest.fixture
def count(tmp_path, monkeypatch):
    """Declares a contract for the Count model, and counts the runs of TLC in `count.runs`."""
    runs, original = [], _tools.tlc
    monkeypatch.setattr(_tools, "tlc", lambda *args, **kwargs: runs.append(args) or original(*args, **kwargs))

    def declare(rule, bound="CONSTRAINT Small", *, init="Init", invariants=()):
        (tmp_path / "Count.tla").write_text(COUNT)
        config = tmp_path / f"{rule or 'Plain'}.cfg"
        config.write_text(f"INIT {init}\nNEXT Next\n{bound}\nCHECK_DEADLOCK FALSE\nINVARIANTS {rule}\n")
        return Contract(tmp_path / "Count.tla", ("n",), invariants, config=config)

    declare.runs = runs
    return declare


# TLC checks the states just outside a constraint, although it neither explores nor exports them.
@pytest.mark.parametrize("bound", ["CONSTRAINT Small", "ACTION_CONSTRAINT Smaller"])
def test_a_state_just_outside_a_bound_can_break_the_model(count, bound):
    entry = '[count |-> {}, note |-> "long enough for TLC to wrap the value"]'
    with pytest.raises(PropertyViolation) as caught:
        count("Never3", bound).check([dict(n=0), dict(n=1)])
    first, initial, *steps, _ = str(caught.value).split("\n")
    assert first == "Count: the model can reach a state that breaks Never3, which Never3.cfg requires"
    assert initial == "  Initial  log = {}, n = 0"
    # TLC adds spaces when it wraps a value.
    assert [re.sub(r"(?<=[{[]) | (?=[]}])", "", step) for step in steps] == [
        f"  Up       log = {{{', '.join(map(entry.format, range(1, n + 1)))}}}, n = {n}" for n in (1, 2, 3)]
    count("Never4", bound).check([dict(n=0), dict(n=1)])


def test_an_excluded_initial_state_can_break_the_model(count):
    with pytest.raises(PropertyViolation, match="breaks Never4, which") as caught:
        count("Never4", init="Pair").check([dict(n=0), dict(n=1)])
    assert str(caught.value).split("\n")[1:-1] == ["  Initial  log = {}, n = 4"]


def test_only_a_broken_model_needs_a_second_run(count):
    rows = [dict(n=0), dict(n=1)]
    with caching(GraphCache()):
        for _ in range(2):
            count("Never4").check(rows)
        assert len(count.runs) == 1
        for _ in range(2):
            with pytest.raises(PropertyViolation):
                count("Never3").check(rows)
        assert len(count.runs) == 3


def test_a_kept_graph_belongs_to_the_configuration_that_names_the_invariant(count):
    rows = [dict(n=0), dict(n=1)]
    with caching(GraphCache()):
        count("", invariants=("Never3",)).check(rows)
        with pytest.raises(PropertyViolation):
            count("Never3").check(rows)


def test_both_checks_and_later_sessions_report_a_state_outside_a_bound(tmp_path, count):
    count("Never3")
    (tmp_path / "pytest-tlaplus.toml").write_text("""
[models.count]
module = "Count.tla"
config = "Never3.cfg"
[models.count.trace]
fields = ["n"]
""")
    (tmp_path / "test_count.py").write_text("""
import pytest

@pytest.mark.tla("count")
def test_up(tla):
    tla.observe(n=0)
    tla.observe(n=1)
""")
    output = run(tmp_path, "--tla-model-check", ok=False)
    assert "count PropertyViolation: Invariant Never3 is violated." in output and "/\\ n = 3" in output
    reports = [run(tmp_path, "--tla-report=result.json" if fresh else "-q", ok=False) for fresh in (True, False)]
    sections = {text[text.index("= TLA+ models ="):].partition("  Correct the model")[0] for text in reports}
    assert len(sections) == 1 and "n = 3\n" in sections.pop()
