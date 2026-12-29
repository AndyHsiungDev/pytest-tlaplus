from pytest_tlaplus._diagnostics import actions, render_summary, summarize
from tests.test_matching import check, state


DOOR = {"model": "models/Door.tla", "fields": ["x"], "invariants": [], "dependencies": {},
        "sha256": "a" * 64}


def door():
    return check({"s": state(0), "t": state(1, {"tla": "[id |-> 42]"})},
                 {"s": (("Open", "t"), ("Lock", "s")), "t": (("Close", "s"),)}, 0, 1)


def test_door_summary_on_partial_run():
    facts = actions(door(), frozenset())
    summary, = summarize([dict(facts, profile=DOOR, credit=True)], partial=True)
    assert summary["hidden_names"] == ["hidden"] and summary["partial"]
    assert summary["observed"] == ["Open"] and summary["missing"] == ["Close", "Lock"]
    assert render_summary(summary) == "Door  1 of 3 actions exercised. Never: Close, Lock. Hidden: hidden (partial)"


def test_parallel_actions_are_only_possible():
    nodes = {"s": state(0), "t": state(1)}
    edges = {"s": (("Open", "t"), ("AlsoOpen", "t"))}
    ambiguous = check(nodes, edges, 0, 1)
    definite = check(nodes, edges, 0, 1, allowed=(None, frozenset(["Open"])))
    first = dict(actions(ambiguous, frozenset()), profile=DOOR, credit=True)
    second = dict(actions(definite, frozenset()), profile=DOOR, credit=False)
    parallel, = summarize([first, second], partial=False)
    assert parallel["possible"] == ["AlsoOpen", "Open"] and not parallel["observed"]
    assert not parallel["missing"]
    second["credit"] = True
    stronger, = summarize([first, second], partial=False)
    assert stronger["observed"] == ["Open"] and stronger["possible"] == ["AlsoOpen"]


def test_action_required_at_different_steps():
    nodes = {"s": state(0), "a": state(1), "b": state(1, 1), "t": state(2)}
    edges = {"s": (("Open", "a"), ("Wait", "b")),
             "a": (("Pause", "t"),), "b": (("Open", "t"),)}
    facts = actions(check(nodes, edges, 0, 1, 2), frozenset())
    assert facts["observed"] == ["Open"]
    assert facts["possible"] == ["Pause", "Wait"]


def test_profiles_never_share_credit():
    facts = actions(door(), frozenset())
    profiles = [DOOR, dict(DOOR, sha256="b" * 64), dict(DOOR, dependencies={"X.tla": "c" * 64}),
                dict(DOOR, actions={"open": ["Open"]})]
    summaries = summarize([dict(facts, profile=p, credit=i == 0)
                           for i, p in enumerate(profiles)], partial=True)
    assert len(summaries) == 4
    assert [s["profile"] for s in summaries if s["observed"]] == [DOOR]


def test_known_violation_cannot_expand_healthy_denominator():
    nodes = {"s": state(0), "bad": state(1, 1, "Safe")}
    edges = {"s": (("Break", "bad"), ("Idle", "s"))}
    result = check(nodes, edges, 0, 1)
    result.violates = "Safe"
    result.kind = "known_violation"
    facts = actions(result, frozenset(["Safe"]))
    summary, = summarize([dict(facts, profile=DOOR, credit=True)], partial=False)
    assert summary["missing"] == ["Idle"] and not summary["observed"] and summary["total"] == 1


def test_incomplete_graph_has_no_denominator():
    unavailable, = summarize([dict(profile=DOOR, status="unresolved", reason="timed out")],
                             partial=True)
    assert unavailable["status"] == "unresolved" and "total" not in unavailable
    assert "timed out" in render_summary(unavailable)
