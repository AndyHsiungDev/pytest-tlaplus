import json

import pytest

from tests.gate import gate, visits

pytest_plugins = ["pytester"]


def run(pytester, source, *options):
    pytester.makepyfile(test_trace=source)
    result = pytester.runpytest_subprocess("-q", "--tla-report=trace.json", *options)
    return result, json.loads((pytester.path / "trace.json").read_text())


def test_failed_check_in_report(pytester):
    pytester.makefile(".tla", Door=r"""
        ---- MODULE Door ----
        VARIABLES open, locked
        Init == open = FALSE /\ locked = FALSE
        Lock == ~open /\ locked' = TRUE /\ UNCHANGED open
        Open == ~locked /\ open' = TRUE /\ UNCHANGED locked
        Next == Lock \/ Open
        ====
    """)
    result, report = run(pytester, """
        from pathlib import Path

        import pytest

        from pytest_tlaplus import Contract

        @pytest.mark.tla(Contract(Path("Door.tla"), ("open", "locked")))
        def test_door(tla):
            tla.observe(open=False, locked=False)
            tla.observe(open=False, locked=True)
            tla.observe(open=True, locked=True)
    """)
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["Door does not allow observation 3, after Lock"])
    node = "test_trace.py::test_door"
    failure, = report["failures"][node]
    assert (failure["kind"], failure["observation"]) == ("TraceMismatch", 3)
    assert failure["rows"] == [{"open": False, "locked": False}, {"open": False, "locked": True},
                               {"open": True, "locked": True}]
    assert failure["changed"] == ["open"]
    assert node not in report["evidence"] and report["exitstatus"] == 1


GATE = """
from pathlib import Path

import pytest

from pytest_tlaplus import Contract, Fault, Scenario


def model(*scenarios):
    return Contract(Path("Gate.tla"), ("visits",), config=Path("Gate.cfg"), scenarios=scenarios)
"""


def test_opt_in_hidden_state(pytester):
    gate(pytester.path)
    source = GATE + """
@pytest.mark.tla(model())
@pytest.mark.parametrize("reset", [True, False])
def test_gate(tla, reset):
    tla.observe(visits=0)
    tla.observe(visits=1)
    if reset:
        tla.observe(visits=0)
"""
    node = "test_trace.py::test_gate[True]"
    result, report = run(pytester, source)
    result.assert_outcomes(passed=2)
    plain, = report["diagnostics"][node]
    assert plain["path_count"] == 1 and plain["hidden_names"] == ["banned"]
    assert plain["possible_actions"] == [["Enter"], ["Reset"]]
    assert plain["necessary_actions"] == ["Enter", "Reset"]
    assert "witness" not in plain and "hidden_values" not in plain and "unanimous" not in plain
    assert "banned" not in result.stdout.str()

    result, report = run(pytester, source, "--tla-explain")
    result.assert_outcomes(passed=2)
    detailed, = report["diagnostics"][node]
    assert detailed["rows"] == visits(0, 1, 0)
    assert detailed["witness"]["states"][1]["banned"] is True
    assert detailed["witness"]["actions"] == ["Enter", "Reset"]
    assert detailed["unanimous"][1] == {"banned": True}
    prefix, = report["diagnostics"]["test_trace.py::test_gate[False]"]
    assert prefix["hidden_values"][1] == {"banned": [False, True]}
    assert prefix["unanimous"][1] == {}
    assert "banned" in result.stdout.str()


def test_failure_kinds(pytester):
    gate(pytester.path)
    result, report = run(pytester, GATE + """
class Unsupported:
    def __repr__(self):
        raise AssertionError("must not call repr")

@pytest.mark.tla(model())
def test_bad(tla):
    tla.observe(visits=0)
    tla.observe(visits=Unsupported())

@pytest.mark.tla(model())
def test_jar(tla, monkeypatch):
    monkeypatch.delenv("TLA2TOOLS_JAR")
    tla.observe(visits=0)
    tla.observe(visits=1)

@pytest.mark.tla(model(Scenario("rare", lambda rows: False)), scenario="rare")
def test_rare(tla):
    tla.observe(visits=0)
    tla.observe(visits=1)
""")
    result.assert_outcomes(failed=3)
    failures = {key.split("::")[-1]: value[0] for key, value in report["failures"].items()}
    assert {key: value["kind"] for key, value in failures.items()} == {
        "test_bad": "ValueError", "test_jar": "ToolError", "test_rare": "ObligationError",
    }
    assert "Unsupported" in str(failures["test_bad"]["rows"][1]["visits"])
    assert {key: value["observation"] for key, value in failures.items()} == {
        "test_bad": 2, "test_jar": None, "test_rare": None,
    }
    assert not report["evidence"]


def test_verified_challenges_and_healthy_counterexample(pytester):
    gate(pytester.path)
    source = GATE + """
fault = Fault("skip", 2, lambda rows: rows[-1]["visits"] == 2)
contract = model(Scenario("step", bool, (fault,)), Scenario("gap", bool, violates="FewVisits"))


@pytest.mark.tla(contract, scenario="step")
def test_challenge(tla, tla_fault):
    tla.observe(visits=0)
    tla.observe(visits=2 if tla_fault else 1)


@pytest.mark.tla(contract, scenario="gap")
@pytest.mark.parametrize("end", [2, 3])
def test_known(tla, end):
    for n in range(end + 1):
        tla.observe(visits=n)
"""
    result, report = run(pytester, source, "--tla-explain")
    result.assert_outcomes(passed=3, failed=1)
    records = [records[0] for records in report["diagnostics"].values()]
    challenge, = [r for r in records if r["fault"] == "skip"]
    assert (challenge["verdict"], challenge["observation"]) == ("fault", 2)
    known, = [r for r in records if r["scenario"] == "gap"]
    assert (known["verdict"], known["violates"]) == ("known_violation", "FewVisits")
    [failure], = report["failures"].values()
    assert failure["counterexample"]["actions"] == ["Enter", "Enter"]
    assert all("test_known" not in node for node in report["evidence"])
    assert "KNOWN VIOLATION" in result.stdout.str()


def test_large_path_count_survives_json_and_terminal_output():
    from pytest_tlaplus._diagnostics import describe, render
    from pytest_tlaplus._recorder import Recording
    from tests.test_matching import check, state

    size = 14_300
    result = check({"s": state(0)}, {"s": (("Wait", "s"), ("Idle", "s"))}, *([0] * size))
    rows = Recording([{"x": 0}] * size, [], [None] * size)
    record = describe(result, rows, None, scenario=None, fault=None, error=None, explain=True)
    count = json.loads(json.dumps(record))["path_count"]
    if isinstance(count, str):
        assert count.startswith("0x")
        count = int(count, 16)
    assert count == 2 ** (size - 1)
    assert "Compatible paths" in render(record)


SECRET = r"""---- MODULE Secret ----
EXTENDS Naturals, Sequences
VARIABLES step, hidden
Init == step = 0 /\ hidden = <<"PRIVATE-STATE">>
Next == step < 3 /\ step' = step + 1 /\ hidden' = IF step = 2 THEN Tail(<<>>) ELSE hidden
====
"""


@pytest.mark.parametrize("explain", [False, True])
def test_a_tool_failure_shows_the_transcript_only_when_asked(pytester, explain):
    (pytester.path / "Secret.tla").write_text(SECRET)
    result, report = run(pytester, """
        from pathlib import Path

        import pytest

        from pytest_tlaplus import Contract

        @pytest.mark.tla(Contract(Path("Secret.tla"), ("step",)))
        def test_secret(tla):
            tla.observe(step=0)
            tla.observe(step=1)
    """, *(["--tla-explain"] if explain else []))
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["*ToolError: Unexpected TLC result*"])
    output = result.stdout.str()
    assert ("PRIVATE-STATE" in output) == ("PRIVATE-STATE" in json.dumps(report)) == explain
    assert ("--tla-explain" in output) != explain
    assert "During handling of the above exception" not in output


def test_a_misplaced_fault_still_shows_the_rejected_transition(pytester):
    gate(pytester.path)
    result, _ = run(pytester, GATE + """
fault = Fault("skip", 2, lambda rows: True)

@pytest.mark.tla(model(Scenario("step", lambda rows: True, (fault,))), scenario="step")
def test_step(tla, tla_fault):
    tla.observe(visits=0)
    tla.observe(visits=1)
    if tla_fault:
        tla.observe(visits=3)
""", "-k", "skip", "--tla-partial")
    result.assert_outcomes(failed=1, deselected=1)
    output = result.stdout.str()
    assert "expected rejection at observation 2, got 3" in output
    assert "3  observed  3       <- not allowed" in output and "Enter     2       <- allowed" in output
