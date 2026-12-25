"""A session reuses TLC graphs only while every input that shapes them is unchanged."""

import copy
from collections import Counter

import pytest

from pytest_tlaplus import Contract, TraceMismatch, _diagnostics, _tools
from pytest_tlaplus._graph import GraphCache, caching
from pytest_tlaplus._recorder import Recording
from pytest_tlaplus.coverage import explore
from tests.gate import gate
from tests.test_diagnostics import GATE

pytest_plugins = ["pytester"]
OBSERVE = GATE + """
GATE_TLA = Path("Gate.tla")
ORIGINAL = GATE_TLA.read_text()


def walk(tla, *values):
    for value in values:
        tla.observe(visits=value)
"""


@pytest.fixture
def launches(monkeypatch):
    counts = Counter()
    for name in ("tlc", "export_declarations"):
        original = getattr(_tools, name)

        def counted(*args, _name=name, _original=original, **kwargs):
            counts[_name] += 1
            return _original(*args, **kwargs)

        monkeypatch.setattr(_tools, name, counted)
    return counts


def run(pytester, source):
    gate(pytester.path)
    pytester.makepyfile(test_trace=OBSERVE + source)
    return pytester.runpytest_inprocess("-q", "-p", "no:cacheprovider")


def test_a_session_builds_each_graph_once(pytester, launches):
    result = run(pytester, """
with_ban = Contract(GATE_TLA, ("visits", "banned"), config=Path("Gate.cfg"))


@pytest.mark.tla(model())
@pytest.mark.parametrize("values", [(0, 1), (0, 1, 2), (0, 1, 0)])
def test_visits(tla, values):
    walk(tla, *values)


@pytest.mark.tla(with_ban)
def test_ban(tla):
    tla.observe(visits=0, banned=False)
    tla.observe(visits=1, banned=True)
""")
    result.assert_outcomes(passed=4)
    # One graph per projection, however many contract objects name it.
    assert launches == {"tlc": 2, "export_declarations": 2}


def test_edited_and_broken_models_are_checked_again(pytester, launches):
    result = run(pytester, """
BROKEN = ORIGINAL.replace("Next ==", "Next == (")


@pytest.mark.tla(model())
def test_1_original(tla):
    walk(tla, 0, 1, 2)


@pytest.mark.tla(model())
def test_2_tightened(tla):
    GATE_TLA.write_text(ORIGINAL.replace("visits < MaxVisits", "visits < 1"))
    walk(tla, 0, 1, 2)


@pytest.mark.tla(model())
def test_3_broken(tla):
    GATE_TLA.write_text(BROKEN)
    walk(tla, 0, 1)


@pytest.mark.tla(model())
def test_4_restored(tla):
    GATE_TLA.write_text(ORIGINAL)
    walk(tla, 0, 1, 2)


@pytest.mark.tla(model())
def test_5_broken_again(tla):
    GATE_TLA.write_text(BROKEN)
    walk(tla, 0, 1)
""")
    result.assert_outcomes(passed=2, failed=3)
    output = result.stdout.str()
    assert "TraceMismatch: Gate: no matching TLA+ path at observation 3" in output
    assert output.count("ToolError: Gate.tla\n***Parse Error***") == 2
    # The restored model reuses the first graph. Neither broken model left a graph behind.
    assert launches["tlc"] == 2


def test_models_that_depend_on_the_run_launch_tlc_every_time(pytester, launches):
    (pytester.path / "Coin.tla").write_text(
        "---- MODULE Coin ----\nEXTENDS TLC\nFlip == RandomElement({TRUE, FALSE})\n====\n"
    )
    result = run(pytester, """
@pytest.mark.tla(model())
@pytest.mark.parametrize("values", [(0, 1), (0, 1, 2)])
def test_visits(tla, values):
    walk(tla, *values)
""")
    result.assert_outcomes(passed=2)
    assert launches["tlc"] == 2


def _scribble(value):
    if isinstance(value, dict):
        for item in value.values():
            _scribble(item)
        value.clear()
    elif isinstance(value, list):
        for item in value:
            _scribble(item)
        value.clear()


def test_reports_cannot_change_a_shared_graph(tmp_path):
    module = tmp_path / "Bag.tla"
    module.write_text(r"""---- MODULE Bag ----
EXTENDS Naturals
VARIABLES n, items
Init == n = 0 /\ items = {}
Next == n < 2 /\ n' = n + 1 /\ items' = items \cup {n}
====
""")
    bag = Contract(module, ("n",))
    rows = [{"n": n} for n in range(3)]
    with caching(GraphCache()):
        result = bag._match(rows, labels=None, monitor=None)
        shared = copy.deepcopy(result.graph)
        with pytest.raises(TraceMismatch) as mismatch:
            bag.check([{"n": 0}, {"n": 2}])
        _scribble(mismatch.value.details)
        record = _diagnostics.describe(result, Recording(rows, [], [None] * 3), {}, scenario=None,
                                       fault=None, error=None, explain=True)
        assert record["witness"]["states"][-1]["items"] == {"tla": "{0, 1}"}
        _scribble(record)
        inventory = explore(bag, steps=2)
        for path in inventory.paths:
            for state in path.states:
                _scribble(state)
        _scribble(inventory.profile)
        again = bag._match(rows, labels=None, monitor=None)
    assert again.graph is result.graph
    assert result.graph == shared
