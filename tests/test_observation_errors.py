"""What a developer reads when an observation cannot be compared with the model."""

import json
from decimal import Decimal
from enum import Enum, IntEnum

import pytest

from pytest_tlaplus import Contract, ToolError
from pytest_tlaplus._graph import Graph, Node
from pytest_tlaplus._matching import match
from pytest_tlaplus._projection import Projection, literal
from tests.gate import gate
from tests.test_matching import check, state

pytest_plugins = ["pytester"]


class Status(str, Enum):
    OWNER = "José"


class Plain(Enum):
    PAID = "paid"


class Silent:
    def __repr__(self):
        raise AssertionError("must not call repr")


SCALARS = "Use a string, an integer or a boolean"


@pytest.mark.parametrize(("row", "message"), [
    ({"a": 1}, "Observation 2: missing field b"),
    ({}, "Observation 2: missing fields a, b"),
    ({"a": 1, "b": 2, "c": 3}, "Observation 2: unknown field c"),
    ({"a": 1, "is_b": 2, "c": 3}, "Observation 2: missing field b and unknown fields is_b, c"),
    ((1, 2), "Observation 2: expected a mapping of fields to values, got tuple"),
    ({"a": 1, "b": None}, f"Observation 2, field b: unsupported value None. {SCALARS}"),
    ({"a": 1, "b": Decimal("1.5")}, f"Observation 2, field b: unsupported type Decimal. {SCALARS}"),
    ({"a": 1, "b": Plain.PAID}, f"Observation 2, field b: unsupported type Plain. {SCALARS}"),
    ({"a": 1, "b": Silent()}, f"Observation 2, field b: unsupported type Silent. {SCALARS}"),
    ({"a": 1, "b": "José"},
     "Observation 2, field b: unsupported character 'é' in 'José'. Use printable ASCII"),
    ({"a": 1, "b": Status.OWNER},
     "Observation 2, field b: unsupported character 'é' in 'José'. Use printable ASCII"),
    ({"a": 1, "b": "one\ntwo"},
     r"Observation 2, field b: unsupported character '\n' in 'one\ntwo'. Use printable ASCII"),
])
def test_an_unusable_observation_names_its_field_and_what_is_wrong(row, message):
    with pytest.raises(ValueError) as caught:
        Projection(["a", "b"]).trace([{"a": 0, "b": 0}, row])
    assert str(caught.value) == message
    assert caught.value.observation == 2


def test_a_long_string_is_cut_but_its_unsupported_character_shows():
    with pytest.raises(ValueError) as caught:
        Projection(["a"]).trace([{"a": 0}, {"a": "x" * 5000 + "é" + "x" * 5000}])
    assert "unsupported character 'é' in 'xxx" in str(caught.value)
    assert len(str(caught.value)) < 150


class Count(IntEnum):
    ONE = 1


@pytest.mark.parametrize(("model", "observed", "message"), [
    (False, 0, "got the integer 0, but the model has a boolean here. Convert it with bool()"),
    (False, Count.ONE, "got the integer 1, but the model has a boolean here. Convert it with bool()"),
    (0, True, "got the boolean True, but the model has an integer here. Convert it with int()"),
    (0, "-12", "got the string '-12', but the model has an integer here. Convert it with int()"),
    # A conversion would hide what is wrong.
    (False, 2, "got the integer 2, but the model has a boolean here"),
    (False, "False", "got the string 'False', but the model has a boolean here"),
    (0, "many", "got the string 'many', but the model has an integer here"),
    ("free", 1, "got the integer 1, but the model has a string here"),
    ("free", False, "got the boolean False, but the model has a string here"),
])
def test_a_value_of_another_type_names_both_types(model, observed, message):
    nodes, edges = {"s": state(model)}, {"s": (("Idle", "s"),)}
    with pytest.raises(ToolError) as caught:
        check(nodes, edges, model, observed)
    assert str(caught.value) == f"Observation 2, field x: {message}"
    assert caught.value.observation == 2
    with pytest.raises(ToolError, match="^Observation 1, field x: ") as caught:
        check(nodes, edges, observed, model)
    assert caught.value.observation == 1


def test_a_value_that_fits_neither_type_of_the_model_names_both():
    nodes = {"s": state(0), "a": state("none"), "b": state(1)}
    with pytest.raises(ToolError, match="got the boolean True, but the model has an integer or a string here$"):
        check(nodes, {"s": (("Fail", "a"), ("Finish", "b"))}, 0, True)


def test_the_first_field_of_the_contract_that_cannot_be_compared_is_named():
    def node(*values):
        key = tuple(map(literal, values))
        return Node(("x", "y"), key, ("x", "y"), key, frozenset())

    nodes = {"s": node(0, "a"), "early": node("none", "b"), "late": node(0, 5)}
    graph = Graph(nodes, frozenset({"s"}), {"s": (("Late", "late"), ("Early", "early"))}, {})
    rows = [dict(x=0, y="a"), dict(x=0, y="b")]
    with pytest.raises(ToolError, match="^Observation 2, field x: the model has an integer or a string here"):
        match(graph, ("x", "y"), rows, Projection(("x", "y")).trace(rows), frozenset())


@pytest.mark.parametrize("observed", [7, 8, "error"])
def test_a_model_that_mixes_types_is_not_blamed_on_the_observation(tmp_path, observed):
    module = tmp_path / "Job.tla"
    module.write_text(r"""---- MODULE Job ----
VARIABLES status, result
Init == status = "run" /\ result = "none"
Finish == status = "run" /\ status' = "done" /\ result' = 7
Fail == status = "run" /\ status' = "failed" /\ result' = "error"
Next == Finish \/ Fail
====
""")
    job = Contract(module, ("result", "status"))
    with pytest.raises(ToolError) as caught:
        job.check([dict(status="run", result="none"), dict(status="done", result=observed)])
    assert str(caught.value) == (
        "Observation 2, field result: the model has an integer or a string here, which TLA+ cannot compare. "
        "List a field that tells them apart before result")


def test_a_model_with_an_unsupported_string_names_the_field(tmp_path):
    module = tmp_path / "Note.tla"
    module.write_text(r"""---- MODULE Note ----
VARIABLES note, secret
Init == note = "a" /\ secret = "x\ty"
Next == note' = "one\ttwo" /\ UNCHANGED secret
====
""")
    with pytest.raises(ToolError) as caught:
        Contract(module, ("note",)).check([dict(note="a"), dict(note="b")])
    assert str(caught.value) == (
        r"Invalid TLC graph node: field note: unsupported character '\t' in 'one\ttwo'. Use printable ASCII")


SUITE = """
import sqlite3
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings, strategies as st

from pytest_tlaplus import Contract

MODEL = Contract(Path("Gate.tla"), ("visits", "banned"), config=Path("Gate.cfg"))
pytestmark = pytest.mark.tla(MODEL)


class Club:
    def __init__(self):
        self.db = sqlite3.connect(":memory:")
        self.db.execute("create table club (visits integer, banned boolean)")
        self.db.execute("insert into club values (0, false)")

    def enter(self):
        self.db.execute("update club set visits = visits + 1")

    def snapshot(self):
        visits, banned = self.db.execute("select visits, banned from club").fetchone()
        return dict(visits=visits, banned=banned)


def test_sqlite(tla):
    club = Club()
    tla.observe(visits=0, banned=False)
    tla.watch(club, "enter", club.snapshot)
    club.enter()  # sqlite

def test_first(tla):
    club = Club()
    tla.watch(club, "enter", club.snapshot)  # first
    club.enter()

def test_missing(tla):
    tla.observe(visits=0, banned=False)
    tla.observe(visits=1)  # missing

@settings(database=None, deadline=None, suppress_health_check=list(HealthCheck))
@given(st.just(None))
def test_generated(tla, banned):
    tla.observe(visits=0, banned=False)
    tla.observe(visits=1, banned=banned)  # generated

def test_body(tla):
    tla.observe(visits=0, banned=False)
    tla.observe(visits=1, banned="José")  # body
    raise RuntimeError("the application failed")
"""


def test_a_failure_says_where_the_unusable_observation_came_from(pytester):
    pytest.importorskip("hypothesis")
    gate(pytester.path)
    pytester.makepyfile(test_club=SUITE)

    def line(mark):
        lines = (pytester.path / "test_club.py").read_text().splitlines()
        return next(n for n, text in enumerate(lines, 1) if text.endswith(f"# {mark}"))

    result = pytester.runpytest_subprocess("-q", "-p", "no:randomly", "--tla-report=report.json")
    result.assert_outcomes(failed=5)
    boolean = "got the integer 0, but the model has a boolean here. Convert it with bool()"
    output = [text.removeprefix("E").strip() for text in result.outlines]
    for message, source in (
        (f"ToolError: Observation 2, field banned: {boolean}", f"After enter(), called from test_club.py:{line('sqlite')}"),
        (f"ToolError: Observation 1, field banned: {boolean}", f"Recorded at test_club.py:{line('first')}"),
        ("ValueError: Observation 2: missing field banned", f"Recorded at test_club.py:{line('missing')}"),
        (f"ValueError: Observation 2, field banned: unsupported value None. {SCALARS}",
         f"Recorded at test_club.py:{line('generated')}"),
        ("ValueError: Observation 2, field banned: unsupported character 'é' in 'José'. Use printable ASCII",
         f"Recorded at test_club.py:{line('body')}"),
    ):
        assert output[output.index(message) + 1] == source

    failures = json.loads((pytester.path / "report.json").read_text())["failures"]
    records = {node.rpartition("::")[2]: record.get("trace", record) for node, (record, *_) in failures.items()}
    assert {name: record["observation"] for name, record in records.items()} == {
        "test_sqlite": 2, "test_first": 1, "test_missing": 2, "test_generated": 2, "test_body": 2,
    }


def test_the_action_summary_gives_the_reason_on_one_line(pytester):
    gate(pytester.path)
    pytester.makepyfile("""
        from pathlib import Path
        import pytest
        from pytest_tlaplus import Contract

        @pytest.mark.tla(Contract(Path("Gate.tla"), ("visits",), config=Path("Gate.cfg")))
        def test_visit(tla):
            tla.observe(visits=0)
            tla.observe(visits=True)
    """)
    result = pytester.runpytest_subprocess("-q", "--tla-explain")
    lines = result.outlines
    number = next(i for i, line in enumerate(lines) if "Action coverage unresolved: Observation 2, field visits" in line)
    assert lines[number].endswith("Convert it with int()") and "Recorded at" not in lines[number + 1]
