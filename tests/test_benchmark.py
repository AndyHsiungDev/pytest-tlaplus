import json
from dataclasses import replace
from enum import IntEnum

import pytest

from pytest_tlaplus import ToolError, TraceMismatch
from pytest_tlaplus.coverage import explore
from tests.test_delivery import DELIVERY, HISTORIES, LEGAL_PREFIXES, STATES


class Writes(IntEnum):
    NONE = 0
    ONE = 1


@pytest.mark.parametrize("kind", [int, Writes, bool])
def test_write_counts_have_the_same_meaning_across_checks(kind):
    inventory = explore(DELIVERY, steps=2)
    rows = [dict(STATES[s], writes=kind(i)) for i, s in enumerate("SC")]
    if kind is bool:
        # TLC refuses to compare an integer with a boolean.
        with pytest.raises(ToolError, match="field writes: got the boolean False, but the model has an integer"):
            DELIVERY.check(rows)
        with pytest.raises(TraceMismatch, match="observation 1"):
            inventory.checkpoints(rows)
        with pytest.raises(TraceMismatch):
            inventory.report({"test": rows})
    else:
        DELIVERY.check(rows)
        assert inventory.report({"test": rows})["actions"]["observed"] == {"Callback": ["test"]}
        assert [path.actions for path in inventory.checkpoints(rows)] == [("Callback",)]
        profile = inventory.profile
        record = dict(profile, model=profile["model_path"], rows=rows, steps=1, writers=[], fault=None)
        report = inventory.report_evidence({"exitstatus": 0, "evidence": {"test": record}})
        assert report["actions"]["observed"] == {"Callback": ["test"]}


def test_one_graph_matches_all_80_independent_verdicts():
    inventory = explore(DELIVERY, steps=2)
    for name in HISTORIES:
        rows = [STATES[symbol] for symbol in name]
        if name in LEGAL_PREFIXES:
            inventory.checkpoints(rows)
            inventory.report({name: rows})
        else:
            with pytest.raises(TraceMismatch):
                inventory.report({name: rows})
            with pytest.raises(TraceMismatch) as mismatch:
                inventory.checkpoints(rows)
            assert mismatch.value.observation == next(
                i for i in range(1, len(name) + 1) if name[:i] not in LEGAL_PREFIXES
            )
    with pytest.raises(ValueError, match="fields"):
        inventory.checkpoints([STATES["S"], {"writes": 1}])


@pytest.mark.parametrize("invalid", [{"writes": 1}, dict(STATES["C"], writes=1.0),
                                     dict(STATES["C"], writes="one\n")])
def test_malformed_projections_are_invalid_input(invalid):
    inventory = explore(DELIVERY, steps=2)
    rows = [STATES["S"], invalid]
    with pytest.raises(ValueError):
        DELIVERY.check(rows)
    with pytest.raises(ValueError):
        inventory.checkpoints(rows)
    with pytest.raises(ValueError):
        inventory.report({"test": rows})


def test_broken_retry_loses_the_callback_first_schedule(tmp_path):
    model = tmp_path / "Delivery.tla"
    model.write_text(DELIVERY.module.read_text().replace("~retryDone", r"~retryDone /\ ~callbackDone"))
    inventory = explore(replace(DELIVERY, module=model), steps=2)
    with pytest.raises(TraceMismatch) as mismatch:
        inventory.checkpoints([STATES[symbol] for symbol in "SCB"])
    assert mismatch.value.observation == 3


def test_comparison_times_the_same_corpus_and_counts_real_launches():
    from examples.benchmark import compare

    expected = {"SCB": None, "SR": None, "BB": 1, "SB": 2, "SCC": 3}
    report = compare(tuple(expected))
    assert json.loads(json.dumps(report)) == report
    for mode, launches in [("isolated", 5), ("batch", 1)]:
        result = report[mode]
        assert result["verdicts"] == expected
        assert len(result["runs"]) == launches
        for run in result["runs"]:
            assert 0 < run["jvm_ns"] <= run["before_search_ns"]
            assert 0 < run["search_ns"] < run["total_ns"] <= result["elapsed_ns"]
            assert run["before_search_ns"] + run["search_ns"] <= run["total_ns"]
    assert report["recording"]["observations"] == 12
    assert report["recording"]["watched_ns"] > 0
    assert report["recording"]["plain_ns"] > 0


def test_timing_context_is_optional_and_does_not_credit_tool_errors(tmp_path):
    from pytest_tlaplus.timing import measure_tlc

    model = tmp_path / "Broken.tla"
    model.write_text("invalid")
    with measure_tlc() as runs:
        with pytest.raises(ToolError):
            explore(replace(DELIVERY, module=model), steps=2)
    assert runs == []
    DELIVERY.check([STATES["S"], STATES["C"]])
    assert runs == []


def test_missing_jvm_metrics_cannot_be_reported_as_zero(monkeypatch):
    from pytest_tlaplus.timing import measure_tlc

    monkeypatch.setenv("_JAVA_OPTIONS", "-Xlog:startuptime=off")
    with measure_tlc() as runs, pytest.raises(ToolError, match="timing"):
        explore(DELIVERY, steps=2)
    assert runs == []
