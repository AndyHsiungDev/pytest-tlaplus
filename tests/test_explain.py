"""What --tla-explain adds to a rejected trace: the model values that the test does not observe."""

import json
import re

import pytest

from pytest_tlaplus import TraceMismatch
from pytest_tlaplus._diagnostics import describe, render
from pytest_tlaplus._graph import Graph, Node
from pytest_tlaplus._matching import match
from pytest_tlaplus._projection import Projection, literal
from pytest_tlaplus._recorder import Recording

pytest_plugins = ["pytester"]

PAYMENT = r"""---- MODULE Payment ----
EXTENDS Naturals
VARIABLES status, attempts, gateway
Init == status = "pending" /\ attempts = 0 /\ gateway \in {"up", "down"}
Fail == status = "pending" /\ gateway = "down" /\ attempts < 2
        /\ attempts' = attempts + 1 /\ gateway' \in {"up", "down"} /\ UNCHANGED status
Pay == status = "pending" /\ gateway = "up" /\ status' = "paid" /\ UNCHANGED <<attempts, gateway>>
Refund == status = "paid" /\ status' = "refunded" /\ UNCHANGED <<attempts, gateway>>
Next == Fail \/ Pay \/ Refund
====
"""
SUITE = """
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings, strategies as st

from pytest_tlaplus import Contract, Fault, Scenario

MODEL = Contract(Path("Payment.tla"), ("status",), config=Path("Payment.cfg"))
SKIP = Fault("skip", 2, lambda rows: rows[-1]["status"] == "refunded")
FAULTY = Contract(MODEL.module, MODEL.fields, config=MODEL.config, scenarios=(Scenario("pay", bool, (SKIP,)),))

@pytest.mark.tla(MODEL)
def test_rejected(tla):
    tla.observe(status="pending")
    tla.observe(status="refunded")

@pytest.mark.tla(MODEL)
def test_body(tla):
    tla.observe(status="pending")
    tla.observe(status="refunded")
    raise RuntimeError("the application failed")

@pytest.mark.tla(MODEL)
@settings(database=None, deadline=None, suppress_health_check=list(HealthCheck))
@given(st.just("refunded"))
def test_generated(tla, status):
    tla.observe(status="pending")
    tla.observe(status=status)

@pytest.mark.tla(FAULTY, scenario="pay")
def test_fault(tla, tla_fault):
    tla.observe(status="pending")
    tla.observe(status="refunded" if tla_fault else "paid")
"""
INFERRED = """
  Not observed by the test, inferred from the model:

     step   attempts  gateway
  1  start  0         down or up
     Fail   0 -> 1    down -> down or up
     Pay    0         up
"""


@pytest.mark.parametrize("explain", [False, True])
def test_a_rejection_shows_what_the_model_infers_only_when_asked(pytester, explain):
    pytest.importorskip("hypothesis")
    (pytester.path / "Payment.tla").write_text(PAYMENT)
    (pytester.path / "Payment.cfg").write_text("INIT Init\nNEXT Next\n")
    pytester.makepyfile(test_payment=SUITE)
    result = pytester.runpytest_subprocess(
        "-q", "-p", "no:randomly", "--tla-report=report.json", *(["--tla-explain"] if explain else []))
    result.assert_outcomes(failed=3, passed=2)
    # Pytest indents a message as deep as the line that raised it.
    # In CI it also repeats the whole message in its summary.
    output = result.stdout.str().partition("short test summary info")[0]
    lines = [line.removeprefix("E").strip() for line in output.splitlines()]
    shown = [lines[i:i + 6] for i, line in enumerate(lines) if line.startswith("Not observed")]
    assert shown == [[line.strip() for line in INFERRED.splitlines()[1:]]] * (4 if explain else 0)
    assert ("gateway" in result.stdout.str()) == explain

    report = json.loads((pytester.path / "report.json").read_text())
    records = [record.get("trace", record) for group in report["failures"].values() for record in group]
    records += [record for group in report["diagnostics"].values() for record in group if record["fault"]]
    assert len(records) == 4
    for record in records:
        assert record["hidden_names"] == ["attempts", "gateway"]
        fail, pay = record["alternatives"]
        if explain:
            assert record["hidden_values"] == [{"attempts": [0], "gateway": ["down", "up"]}]
            assert fail["hidden"] == {
                "before": {"attempts": [0], "gateway": ["down"]},
                "after": {"attempts": [1], "gateway": ["down", "up"]},
                "changed": ["attempts", "gateway"],
            }
            assert pay["hidden"]["changed"] == []
        else:
            assert "hidden_values" not in record and "hidden" not in fail


def node(observed, *failed, **hidden):
    """A state of a hand-made graph. Hidden values are TLA+ text."""
    key = tuple(map(literal, observed.values()))
    return Node((*hidden, *observed), (*hidden.values(), *key), tuple(observed), key, frozenset(failed))


def inferred(nodes, edges, *rows, initial=("s",), required=(), allowed=()):
    """Returns what an explained rejection of `rows` adds to its message."""
    fields = next(iter(nodes.values())).fields
    rows = [row if isinstance(row, dict) else {fields[0]: row} for row in rows]
    result = match(Graph(nodes, frozenset(initial), edges, {}), fields, rows, Projection(fields).trace(rows),
                   frozenset(required), allowed)
    details = json.dumps(result.rejection)
    record = describe(result, Recording(rows, [], [None] * len(rows)), None, scenario=None, fault=None,
                      error=TraceMismatch("The message", details=result.rejection), explain=True)
    assert json.dumps(result.rejection) == details
    text = render(json.loads(json.dumps(record))).removeprefix("The message")
    return text.removeprefix("\n\n  Not observed by the test, inferred from the model:\n\n")


def text(*lines):
    return "\n".join(lines)


@pytest.mark.parametrize(("required", "allowed"), [(["Safe"], ()), ([], (None, frozenset({"Skip"})))])
def test_a_state_that_breaks_a_rule_or_a_label_shows_its_own_values(required, allowed):
    nodes = {"s": node({"x": 0}, lock="FALSE"), "t": node({"x": 1}, "Safe", lock="TRUE"),
             "u": node({"x": 2}, lock="FALSE")}
    edges = {"s": (("Take", "t"), ("Skip", "u"))}
    shown = inferred(nodes, edges, 0, 1, required=required, allowed=allowed)
    assert shown.startswith(text(
        "     step      lock",
        "  1  start     False",
        "  2  observed  False -> True  <- not allowed",
    ))


def test_the_values_come_only_from_states_that_fit_the_whole_trace():
    nodes = {
        "s": node({"x": 0}, h="1"), "dead end": node({"x": 0}, h="2"), "t": node({"x": 1}, h="1"),
        "legal": node({"x": 2}, h="5"), "illegal": node({"x": 2}, "Safe", h="6"),
    }
    edges = {"s": (("Go", "t"),), "t": (("End", "legal"), ("End", "illegal"))}
    assert inferred(nodes, edges, 0, 1, 9, initial=("s", "dead end"), required=["Safe"]) == text(
        "     step   h",
        "  1  start  1",
        "  2  Go     1",
        "     End    1 -> 5",
    )


def test_steps_with_one_name_are_told_apart_by_what_the_test_would_see():
    nodes = {"s": node({"x": 0, "y": 0}, h="0"), "a": node({"x": 1, "y": 0}, h="1"),
             "b": node({"x": 2, "y": 0}, h="2"), "c": node({"x": 3, "y": 0}, h="3")}
    edges = {"s": (("Take", "a"), ("Take", "b"), ("Drop", "c"))}
    assert inferred(nodes, edges, {"x": 0, "y": 0}, {"x": 2, "y": 9}) == text(
        "     step        h",
        "  1  start       0",
        "     Take (x=2)  0 -> 2",
        "     Drop        0 -> 3",
        "     Take (x=1)  0 -> 1",
    )


def test_a_rejected_first_observation_shows_the_initial_states():
    nodes = {"a": node({"x": 0}, h='"fast"'), "b": node({"x": 0}, h='"slow"'), "c": node({"x": 1}, h='"slow"')}
    assert inferred(nodes, {}, 5, 0, initial="abc") == text(
        "     step         h",
        "     start (x=0)  fast or slow",
        "     start (x=1)  slow",
    )


def test_a_value_that_always_changes_differs_from_one_that_stays():
    nodes = {name: node({"x": x}, stays=stays, flips=flips) for name, x, stays, flips in (
        ("a", 0, "1", "1"), ("b", 0, "2", "2"), ("c", 1, "1", "2"), ("d", 1, "2", "1"))}
    edges = {"a": (("Flip", "c"),), "b": (("Flip", "d"),)}
    assert inferred(nodes, edges, 0, 9, initial="ab") == text(
        "     step   flips             stays",
        "  1  start  1 or 2            1 or 2",
        "     Flip   1 or 2 -> 1 or 2  1 or 2",
    )


def test_many_possible_values_are_counted_in_numeric_order():
    nodes = {"s": node({"x": 0}, h="0"), **{str(n): node({"x": 1}, h=str(n)) for n in range(2, 13)}}
    edges = {"s": tuple(("Pick", str(n)) for n in range(12, 1, -1))}
    assert inferred(nodes, edges, 0, 9).endswith("  0 -> 2 or 3 or 4 or 8 others")


def test_wide_values_get_a_list_that_starts_at_the_last_legal_step():
    long = '<< [id |-> 1, kind |-> "retry"],\n        [id |-> 2, kind |-> "retry"] >>'
    nodes = {"s": node({"x": 0}, queue="<<>>", n="0"), "t": node({"x": 1}, queue=long, n="1"),
             "u": node({"x": 2}, queue="<<>>", n="2")}
    line = re.sub(r"\n\s*", " ", long)
    assert inferred(nodes, {"s": (("Fill", "t"),), "t": (("Flush", "u"),)}, 0, 1, 9) == text(
        "  n",
        "    2  Fill   1",
        "       Flush  1 -> 2",
        "  queue",
        f"    2  Fill   {line}",
        f"       Flush  {line} -> <<>>",
    )


def test_every_allowed_step_is_shown_even_if_the_table_has_room_for_one():
    a, b, c = (f'"{letter * 18}"' for letter in "abc")
    same = dict(one=a, two=a, three=a)
    nodes = {"s": node({"x": 0}, h=a, **same), "t": node({"x": 1}, h=b, **same), "u": node({"x": 2}, h=c, **same)}
    shown = inferred(nodes, {"s": (("Take", "t"), ("Drop", "u"))}, 0, 9)
    assert "  Take  " in shown and "  Drop  " in shown


def test_zero_and_false_are_different_values():
    nodes = {"s": node({"x": 0}, h="0"), "t": node({"x": 1}, h="FALSE")}
    assert inferred(nodes, {"s": (("Go", "t"),)}, 0, 9).endswith("  0 -> False")


def test_many_variables_turn_the_table_on_its_side():
    names = [f"variable_{letter}" for letter in "abcdefg"]
    nodes = {"s": node({"x": 0}, **dict.fromkeys(names, "0")), "t": node({"x": 1}, **dict.fromkeys(names, "1"))}
    lines = inferred(nodes, {"s": (("Go", "t"),)}, 0, 9).splitlines()
    assert lines[:3] == ["  observation  1      allowed", "  step         start  Go", "  variable_a   0      0 -> 1"]
    assert len(lines) == 9


def test_a_dead_end_still_shows_the_values_that_lead_there():
    assert inferred({"s": node({"x": 0}, h="7")}, {}, 0, 1) == text("     step   h", "  1  start  7")


def test_nothing_is_added_if_the_test_observes_every_variable():
    assert inferred({"s": node({"x": 0}), "t": node({"x": 1})}, {"s": (("Go", "t"),)}, 0, 9) == ""
