from enum import IntEnum

import pytest

from pytest_tlaplus import Contract, ToolError, TraceMismatch
from pytest_tlaplus._graph import Graph, Node
from pytest_tlaplus._matching import avoiding, match, rejection_text
from pytest_tlaplus._projection import Projection, literal
from tests.gate import gate, visits


def state(value, hidden=0, *failed):
    key = (literal(value),)
    text = hidden["tla"] if isinstance(hidden, dict) else literal(hidden)
    return Node(("hidden", "x"), (text, *key), ("x",), key, frozenset(failed))


def check(nodes, edges, *values, initial=("s",), required=(), allowed=()):
    graph = Graph(nodes, frozenset(initial), edges, {})
    projection, rows = Projection(["x"]), [{"x": x} for x in values]
    return match(graph, projection.fields, rows, projection.trace(rows), frozenset(required), allowed)


def test_cycles_do_not_expand_histories():
    paths = check({"s": state(0)}, {"s": (("Wait", "s"), ("Idle", "s"))}, *([0] * 101)).paths
    assert paths.count == 2**100 and len(paths.layers) == 101
    assert paths.witness == (("s",) * 101, ("Idle",) * 100)


def test_only_whole_histories_survive():
    nodes = {"s": state(0), "a": state(1, 1), "z": state(1, 0)}
    edges = {"s": (("Choose", "a"), ("Choose", "z")), "a": (("Undo", "s"),)}
    short = check(nodes, edges, 0, 1).paths
    assert short.count == 2
    assert short.witness[0] == ("s", "z")  # Sorted by content, independent of state ids.
    full = check(nodes, edges, 0, 1, 0).paths
    assert full.count == 1
    assert full.layers[1] == {"a"}
    assert full.edges[0] == [("s", "Choose", "a")]


def test_joint_exclusion():
    nodes = {"s": state(0), "a": state(1, 1, "A"), "b": state(1, 2, "B")}
    edges = {"s": (("Go", "a"), ("Go", "b"))}
    result = check(nodes, edges, 0, 1, required=("A", "B"))
    assert result.paths is None
    details = result.rejection
    assert details["reason"] == "invariant" and details["universal_rules"] == []
    assert details["candidate_count"] == 2
    assert sorted(entry["failed"] for entry in details["rule_failures"]) == [["A"], ["B"]]
    assert "joint" in rejection_text(details).lower()
    assert "hidden" not in str(details)


def test_label_filters_after_projection_before_rules():
    nodes = {"s": state(0), "a": state(1, 1, "A"), "b": state(1, 2)}
    edges = {"s": (("Bad", "a"), ("Good", "b"), ("Stay", "s"))}
    def reject(x, action):
        return check(nodes, edges, 0, x, required=("A",),
                     allowed=(None, frozenset([action]))).rejection

    assert reject(2, "Stay")["reason"] == "transition"
    assert reject(1, "Stay")["reason"] == "action"
    assert reject(1, "Bad")["universal_rules"] == ["A"]
    assert reject(1, "Bad")["alternatives"] == [
        {"action": "Good", "row": {"x": 1}}, {"action": "Stay", "row": {"x": 0}}
    ]


def test_initial_rejection():
    details = check({"s": state(0)}, {}, 1, 0).rejection
    assert details["reason"] == "initial" and "previous" not in details
    assert details["alternatives"] == [{"action": None, "row": {"x": 0}}]
    assert "Previous" not in rejection_text(details)


def test_terminal_alternative_limit():
    nodes = {"s": state(0), **{str(i): state(i) for i in range(1, 7)}, "extra": state(1, 1)}
    edges = {"s": tuple(("Go", target) for target in nodes if target != "s")}
    details = check(nodes, edges, 0, 7).rejection
    assert len(details["alternatives"]) == 6
    assert "1 omitted" in rejection_text(details)


def test_typed_matching():
    class Count(IntEnum):
        ZERO = 0

    nodes, edges = {"s": state(0)}, {"s": (("Idle", "s"),)}
    assert check(nodes, edges, 0, Count.ZERO).paths.count == 1
    with pytest.raises(ToolError, match="equality of integer"):
        check(nodes, edges, 0, False)


def test_avoiding_tracks_violations_before_merges_and_shifted_actions():
    nodes = {"a": state(0, 0, "Safe"), "b": state(0, 1), "c": state(1, 0),
             "d": state(1, 1, "Safe"), "end": state(2)}
    edges = {"a": (("Open", "c"),), "b": (("Wait", "d"),),
             "c": (("Wait", "end"),), "d": (("Open", "end"),)}
    result = check(nodes, edges, 0, 1, 2, initial=("a", "b"))
    assert result.paths.count == 2
    assert avoiding(result, rule="Safe") is None
    assert avoiding(result, action="Open") is None
    edges["b"] += (("Wait", "c"),)
    repaired = check(nodes, edges, 0, 1, 2, initial=("a", "b"))
    assert avoiding(repaired, rule="Safe") == ("b", "c", "end")
    assert avoiding(repaired, action="Open") == ("b", "c", "end")


def test_gate_prunes_dead_prefixes(tmp_path):
    model = gate(tmp_path)
    short = model._verify(visits(0, 1))
    long = model._verify(visits(0, 1, 0))
    assert (short.paths.count, long.paths.count) == (2, 1)
    assert {long.graph.nodes[k].values["banned"] for k in long.paths.layers[1]} == {True}


def test_transition_rejection(tmp_path):
    with pytest.raises(TraceMismatch) as exc:
        gate(tmp_path).check(visits(0, 1, 5))
    error = exc.value
    assert str(error).splitlines()[0] == "Gate: no matching TLA+ path at observation 3"
    assert (error.observation, error.details["reason"]) == (3, "transition")
    assert error.details["predecessor_count"] == 2
    assert error.details["previous"] == {"visits": 1}
    assert error.details["changed"] == ["visits"]
    assert error.details["alternatives"] == [
        {"action": "Enter", "row": {"visits": 2}},
        {"action": "Reset", "row": {"visits": 0}},
    ]


def test_rule_rejection(tmp_path):
    with pytest.raises(TraceMismatch) as exc:
        gate(tmp_path, invariants=("FewVisits",)).check(visits(0, 1, 2, 3))
    error = exc.value
    assert (error.observation, error.details["universal_rules"]) == (4, ["FewVisits"])
    assert "Enter" in str(error) and "FewVisits" in str(error)


def test_an_earlier_field_rules_out_a_candidate_before_types_are_compared(tmp_path):
    module = tmp_path / "Job.tla"
    module.write_text(r"""---- MODULE Job ----
VARIABLES status, result
Init == status = "run" /\ result = "none"
Finish == status = "run" /\ status' = "done" /\ result' = 7
Fail == status = "run" /\ status' = "failed" /\ result' = "error"
Next == Finish \/ Fail
====
""")
    start = dict(status="run", result="none")
    job = Contract(module, ("status", "result"))
    job.check([start, dict(status="done", result=7)])
    with pytest.raises(ToolError, match="equality of integer and string for result"):
        job.check([start, dict(status="done", result="error")])
    with pytest.raises(TraceMismatch, match="observation 2"):
        job.check([start, dict(status="lost", result=7)])
    with pytest.raises(ToolError, match="for result"):
        Contract(module, ("result", "status")).check([start, dict(status="done", result=7)])
