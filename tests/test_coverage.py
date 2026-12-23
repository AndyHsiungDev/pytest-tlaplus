import json
from pathlib import Path

import pytest

from pytest_tlaplus import Contract, TraceMismatch
from pytest_tlaplus.coverage import explore

DELIVERY = Contract(
    Path(__file__).parents[1] / "examples/Delivery.tla",
    ("callbackDone", "retryDone", "writes"), ("WriteOnce",),
)
START = dict(callbackDone=False, retryDone=False, writes=0)
END = dict(callbackDone=True, retryDone=True, writes=1)
CALLBACK = [START, dict(START, callbackDone=True, writes=1), END]
RETRY = [START, dict(START, retryDone=True, writes=1), END]


def test_orders():
    inventory = explore(DELIVERY, steps=2)
    report = inventory.report(
        {"test_callback": CALLBACK},
        guards={"retry-enabled": lambda row: not row["retryDone"]},
        activations={"callback-first": lambda rows: rows[1]["callbackDone"],
                     "never": lambda rows: False},
        required={"actions": ["Cancel"]}, mutations=[{"status": "survived"}],
    )
    assert json.loads(json.dumps(report)) == report
    assert report["schedules"]["observed"] == {"Callback Retry": ["test_callback"]}
    assert report["schedules"]["missing"] == ["Retry Callback"]
    assert report["actions"]["unreachable"] == ["Cancel"]
    assert report["guards"]["observed"]["retry-enabled"] == ["test_callback"]
    assert report["activations"]["observed"]["callback-first"] == ["test_callback"]
    assert "never" in report["activations"]["unreachable"]
    assert report["mutations"] == [{"status": "survived"}]
    both = inventory.report({"a": CALLBACK, "b": RETRY})
    for kind, count in [("states", 4), ("actions", 2), ("transitions", 4), ("schedules", 2)]:
        assert len(both[kind]["observed"]) == count
        assert both[kind]["missing"] == []
    with pytest.raises(TraceMismatch):
        inventory.report({"bad": [START, END]})


def test_hidden_order_and_cap():
    partial = Contract(DELIVERY.module, ("writes",))
    trace = [{"writes": n} for n in (0, 1, 1)]
    report = explore(partial, steps=2).report({"t": trace})
    assert report["schedules"]["observed"] == {}
    assert set(report["schedules"]["possible"]) == {"Callback Retry", "Retry Callback"}
    assert report["transitions"]["observed"] == {}
    limited = explore(partial, steps=2, limit=1)
    capped = limited.report({"t": trace}, required={"actions": ["Cancel"]})
    assert not capped["complete"]
    assert capped["schedules"]["unresolved"]
    assert "Cancel" in capped["actions"]["unresolved"]
    assert not capped["schedules"]["observed"]


def test_ambiguous_single_step():
    inventory = explore(Contract(DELIVERY.module, ("writes",)), steps=1)
    report = inventory.report({"test": [{"writes": 0}, {"writes": 1}]})
    assert not report["actions"]["observed"]
    assert set(report["actions"]["possible"]) == {"Callback", "Retry"}


def test_dead_end_and_longer_path_share_a_prefix(tmp_path):
    module = tmp_path / "Choice.tla"
    module.write_text(r"""---- MODULE Choice ----
VARIABLES seen, hidden
Init == /\ seen = 0 /\ hidden = 0
Stop == /\ seen = 0 /\ seen' = 1 /\ hidden' = 1
Go == /\ seen = 0 /\ seen' = 1 /\ hidden' = 2
Finish == /\ hidden = 2 /\ seen' = 2 /\ hidden' = 3
Next == Stop \/ Go \/ Finish
====
""")
    inventory = explore(Contract(module, ("seen",)), steps=2)
    report = inventory.report({"t": [{"seen": 0}, {"seen": 1}]})
    assert not report["actions"]["observed"]
    assert set(report["actions"]["possible"]) == {"Stop", "Go"}
    assert not report["transitions"]["observed"]
    assert not report["schedules"]["observed"]
    assert report["schedules"]["possible"] == {"Stop": ["t"]}
    assert report["schedules"]["missing"] == ["Go Finish"]
    assert len(report["states"]["observed"]) == 1


def test_partial_trace_has_no_complete_schedule():
    report = explore(DELIVERY, steps=2).report({"t": CALLBACK[:2]})
    assert report["actions"]["observed"] == {"Callback": ["t"]}
    assert report["schedules"]["missing"] == ["Callback Retry", "Retry Callback"]


def test_undefined_predicate_is_unresolved():
    report = explore(DELIVERY, steps=2).report(
        {}, required={"guards": ["retry-enabled"], "activations": ["active"]}
    )
    assert report["guards"]["unresolved"] == ["retry-enabled"]
    assert report["activations"]["unresolved"] == ["active"]
    assert not report["guards"]["unreachable"]


@pytest.mark.parametrize("bound", [dict(steps=0), dict(steps=1, limit=0)])
def test_a_search_needs_positive_bounds(bound):
    with pytest.raises(ValueError, match="positive step and path limits"):
        explore(DELIVERY, **bound)


def test_a_report_refuses_unknown_categories_and_longer_traces():
    inventory = explore(DELIVERY, steps=1)
    with pytest.raises(ValueError, match="Unknown coverage category"):
        inventory.report({}, required={"branches": ["retry"]})
    with pytest.raises(TraceMismatch, match="No bounded schedule explains long"):
        inventory.report({"long": CALLBACK})
    with pytest.raises(ValueError, match="visible step"):
        inventory.checkpoints(CALLBACK, stutter_at=(2, 3))
