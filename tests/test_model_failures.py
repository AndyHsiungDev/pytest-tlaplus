"""TLC runs that end without a usable verdict, and models that fail on their own."""

import os
import re
import subprocess
from pathlib import Path

import pytest

from examples.test_decision_audit import approval
from pytest_tlaplus import Contract, ToolError
from pytest_tlaplus.coverage import explore
from pytest_tlaplus.mutations import audit_mutations
from tests.gate import raised
from tests.test_coverage import CALLBACK, DELIVERY
from tests.test_models import project, run
from tests.test_mutations import run as approve

PENDING = dict(status="pending", decided=False)
APPROVED = dict(status="approved", decided=True)


def wrap_tlc(monkeypatch, *, before=None, after=None):
    """Run the real TLC, with a change to its surroundings or its result."""
    original = subprocess.run

    def wrapped(command, **kwargs):
        # Discovery uses SANY first. Only TLC emits a graph and a search transcript.
        if "tlc2.TLC" not in command and not before:
            return original(command, **kwargs)
        if before:
            before()
        result = original(command, **kwargs)
        if after:
            after(result, Path(kwargs["cwd"]))
        return result

    monkeypatch.setattr(subprocess, "run", wrapped)


def rewrite(*replacements):
    def change(result, work):
        for pattern, replacement in replacements:
            result.stdout, count = re.subn(pattern, replacement, result.stdout, flags=re.M | re.S)
            assert count == 1, pattern
    return change


def model_check(project, change, config=""):
    module = project / "specs/Order.tla"
    source = module.read_text()
    assert change(source) != source or config
    module.write_text(change(source))
    cfg = module.with_suffix(".cfg")
    cfg.write_text(cfg.read_text() + config)
    return run(project, "--tla-model-check", ok=False)


def test_an_initial_state_that_breaks_the_invariant_is_shown(project):
    output = model_check(project, lambda s: s.replace("shipped = FALSE", "shipped = TRUE", 1))
    assert "PropertyViolation" in output and "ToolError" not in output
    assert "PaymentBeforeShipping is violated by the initial state" in output
    assert "State 1" in output and "shipped = TRUE" in output


LIVENESS = "EventuallyPaid == <>paid\nEventuallyShipped == <>shipped\n===="


@pytest.mark.parametrize(("config", "named"), [
    ("PROPERTY EventuallyShipped\n", True),
    ("PROPERTY EventuallyShipped\nPROPERTY EventuallyPaid\n", False),
])
def test_a_temporal_violation_names_the_property_only_when_it_is_certain(project, config, named):
    output = model_check(project, lambda s: s.replace("====", LIVENESS), config)
    assert "PropertyViolation" in output and "Temporal properties were violated" in output
    assert "State 1" in output
    assert ("(EventuallyShipped)" in output) == named


def test_a_model_without_initial_states_is_not_verified(project):
    output = model_check(project, lambda s: s.replace("Init == ", "Init == /\\ FALSE\n        "))
    assert "ToolError" in output and "no initial states" in output


def test_an_unreadable_model_is_a_tool_error(project, monkeypatch):
    from pytest_tlaplus._tlc import standalone

    config = project / "specs/Order.cfg"
    config.unlink()
    with pytest.raises(ToolError, match="Cannot stage"):
        standalone(project / "specs/Order.tla", config)


@pytest.mark.parametrize(("source", "message"), [
    (None, "Cannot find TLA"),
    (lambda s: s.replace('status = "pending"\n', 'status = "pending" /\\ FALSE\n', 1), "no initial states"),
])
def test_an_unusable_mutant_is_neither_killed_nor_survived(tmp_path, source, message):
    mutant = tmp_path / "Approval.tla"
    if source:
        original = approval.module.read_text()
        assert source(original) != original
        mutant.write_text(source(original))
    with pytest.raises(ToolError, match=message):
        audit_mutations(approval, "approve", "DecisionRecorded", mutant, approve)


@pytest.mark.parametrize(("java", "message"), [(False, "Install Java"), (True, "Could not run SANY variable discovery")])
def test_java_that_cannot_start_is_a_tool_error(tmp_path, monkeypatch, java, message):
    if java:
        (tmp_path / "java").write_text("not executable")
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(ToolError, match=message):
        approval.check([PENDING, APPROVED], scenario="approve")


@pytest.mark.parametrize(("event", "message"), [
    ("appears", "Unexpected imported module"),
    ("changes", "changed during verification"),
    ("disappears", "Cannot read imported module"),
])
def test_an_import_that_moves_during_the_run_earns_no_verdict(tmp_path, monkeypatch, event, message):
    module = tmp_path / "Public.tla"
    module.write_text("---- MODULE Public ----\nEXTENDS Approval\n====\n")
    imported = tmp_path / "Approval.tla"
    source = approval.module.read_text()
    if event == "appears":
        wrap_tlc(monkeypatch, before=lambda: imported.write_text(source))
    else:
        imported.write_text(source)
        move = imported.unlink if event == "disappears" else lambda: imported.write_text(source + "\n")
        wrap_tlc(monkeypatch, after=lambda result, work: move())
    with pytest.raises(ToolError, match=message):
        Contract(module, ("status", "decided")).check([PENDING, APPROVED])


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="Only POSIX has named pipes")
def test_an_import_that_becomes_a_pipe_does_not_hold_up_a_check(tmp_path, monkeypatch):
    module, imported = tmp_path / "Public.tla", tmp_path / "Approval.tla"
    module.write_text("---- MODULE Public ----\nEXTENDS Approval\n====\n")
    imported.write_text(approval.module.read_text())
    contract = Contract(module, ("status", "decided"))
    wrap_tlc(monkeypatch, after=lambda result, work: (imported.unlink(), os.mkfifo(imported)))
    error = raised(lambda: contract.check([PENDING, APPROVED]), timeout=30)
    assert isinstance(error, ToolError) and "Cannot read imported module" in str(error)


INITIAL = r"^(Finished computing initial states: )[^\n]+"
TOTALS = r"^\d+ states generated, \d+ distinct states found, 0 states left on queue\.$"


def totals(generated, distinct):
    return TOTALS, f"{generated} states generated, {distinct} distinct states found, 0 states left on queue."


@pytest.mark.parametrize("replacements", [
    [(INITIAL, r"\1an unknown number at 2026-01-01 00:00:00.")],
    [(INITIAL, r"\g<1>0 distinct states generated at 2026-01-01 00:00:00.")],
    [totals(2, 3)],
], ids=["unknown count", "states without a start", "more distinct than generated"])
def test_contradictory_totals_are_a_tool_error(monkeypatch, replacements):
    wrap_tlc(monkeypatch, after=rewrite(*replacements))
    with pytest.raises(ToolError, match="Unexpected TLC result"):
        approval.check([PENDING, APPROVED], scenario="approve")


def test_an_unknown_exit_status_is_a_tool_error(monkeypatch):
    def abort(result, work):
        result.returncode = 75

    wrap_tlc(monkeypatch, after=abort)
    with pytest.raises(ToolError, match="exit 75"):
        approval.check([PENDING, APPROVED], scenario="approve")


def test_a_witness_needs_a_complete_reachable_graph(monkeypatch):
    wrap_tlc(monkeypatch, after=rewrite((r"graph search is 3\.", "graph search is 2.")))
    with pytest.raises(ToolError, match="Inconsistent TLC graph reachability or depth"):
        DELIVERY.check(CALLBACK)


def test_a_mismatch_cannot_come_from_an_incomplete_graph(monkeypatch):
    wrap_tlc(monkeypatch, after=rewrite(totals(3, 3)))
    with pytest.raises(ToolError, match="Incomplete TLC graph"):
        approval.check([PENDING, dict(APPROVED, decided=False)], scenario="approve")


def graph(change):
    def damage(result, work):
        path = work / "graph.dot"
        original = path.read_text()
        changed = change(original)
        assert changed != original
        path.write_text(changed)
    return damage


NODE = r"(?m)^(-?\d+ \[label=.*style = filled.*)$"


@pytest.mark.parametrize(("damage", "message"), [
    (lambda result, work: (work / "graph.dot").unlink(), "Cannot stage or read TLC graph"),
    (graph(lambda text: re.sub(NODE, r"\1\n\1", text, count=1)), "Duplicate TLC graph node"),
    (graph(lambda text: text.replace('label="{<<', 'label="{<<0, ', 1)), "wrong VIEW arity"),
    (graph(lambda text: re.sub(r'(?m)^(-?\d+ -> -?\d+) .*$', r"\1;", text, count=1)),
     "Unsupported TLC graph entry"),
    (graph(lambda text: re.sub(r"(?m)^-?\d+ -> .*\n", "", text, count=1)), "missing action labels"),
], ids=["missing", "repeated state", "repeated field", "unlabelled edge", "lost edge"])
def test_a_damaged_graph_is_not_an_inventory(monkeypatch, damage, message):
    wrap_tlc(monkeypatch, after=damage)
    with pytest.raises(ToolError, match=message):
        explore(DELIVERY, steps=2)


def test_a_non_scalar_projection_cannot_be_explored(tmp_path):
    module = tmp_path / "Bag.tla"
    module.write_text("---- MODULE Bag ----\nVARIABLE items\nInit == items = {1}\n"
                      "Next == items' = {}\n====\n")
    with pytest.raises(ToolError, match="expected a scalar projection for items"):
        explore(Contract(module, ("items",)), steps=1)


def test_a_field_that_the_model_does_not_have_cannot_be_explored():
    with pytest.raises(ToolError, match="Unknown operator.*approver"):
        explore(Contract(approval.module, ("status", "approver")), steps=1).report({"t": [
            dict(status="pending", approver="none"), dict(status="approved", approver="alice"),
        ]})


BROKEN = {
    "syntax": ("Init == x = = 0", "line 3, column 15"),
    "undefined": ("Init == x = Missng", "line 3, col 13 to line 3, col 18 of module Kid"),
    "duplicate": ("Init == x = 0\nInit == x = 1", "line 4, col 1 to line 4, col 13 of module Kid"),
}


@pytest.mark.parametrize("kind", BROKEN)
@pytest.mark.parametrize("imported", [False, True])
def test_a_broken_model_names_its_module_and_line(tmp_path, kind, imported):
    source, location = BROKEN[kind]
    module = tmp_path / "Kid.tla"
    module.write_text(f"---- MODULE Kid ----\nVARIABLE x\n{source}\nNext == UNCHANGED x\n====\n")
    if imported:
        module = tmp_path / "Top.tla"
        module.write_text("---- MODULE Top ----\nEXTENDS Kid\n====\n")
    with pytest.raises(ToolError) as exc:
        Contract(module, ("x",)).check([{"x": 0}, {"x": 0}])
    message = str(exc.value)
    assert "Kid.tla" in message and location in message and "Top.tla" not in message
    assert "Exception in thread" not in message

    module.with_suffix(".cfg").write_text("INIT Init\nNEXT Next\n")
    (tmp_path / "pytest-tlaplus.toml").write_text(f'[models.broken]\nmodule = "{module.name}"\n')
    output = run(tmp_path, "doctor", module="pytest_tlaplus", ok=False)
    assert "Kid.tla" in output and location in output and "Top.tla" not in output
