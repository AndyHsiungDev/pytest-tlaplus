"""Trace checks of a model as its author runs it in TLC, without changes to its configuration."""

import json
import re

import pytest

from pytest_tlaplus import Contract, ToolError, TraceMismatch
from tests.test_models import run

MODEL = r"""---- MODULE Lock ----
EXTENDS Naturals, TLC
CONSTANTS Workers, Nobody, Max
VARIABLES owner, uses
vars == <<owner, uses>>
Init == owner = Nobody /\ uses = 0
Take(w) == owner = Nobody /\ owner' = w /\ uses' = uses + 1
Give == owner # Nobody /\ owner' = Nobody /\ UNCHANGED uses
Next == (\E w \in Workers: Take(w)) \/ Give
Spec == Init /\ [][Next]_vars /\ WF_vars(Give)
Two == 2
Small == uses <= Max
Growing == uses' >= uses
Perms == Permutations(Workers)
KnownOwner == owner \in Workers \cup {Nobody}
held == owner # Nobody
Released == [](held => <>(~held))
====
"""
CONFIG = r"""\* Two workers share the lock. SPECIFICATION Other
SPECIFICATION Spec
CONSTANTS
  Workers = {w1, w2}  (* CONSTRAINT Never (* PROPERTY Never *) INVARIANT Never *)
  Nobody = Nobody
  Max <- Two
CONSTRAINT Small
ACTION_CONSTRAINTS Growing
SYMMETRY Perms
INVARIANTS
  KnownOwner
PROPERTY Released
CHECK_DEADLOCK FALSE
"""


@pytest.fixture
def lock(tmp_path):
    """Declares a contract for the Lock model, with changes to its text or configuration."""
    def declare(*fields, model=MODEL, config=CONFIG):
        (tmp_path / "Lock.tla").write_text(model)
        (tmp_path / "Lock.cfg").write_text(config, "utf-8")
        return Contract(tmp_path / "Lock.tla", fields or ("held", "uses"), config=tmp_path / "Lock.cfg")
    return declare


def rows(*states):
    return [dict(held=held, uses=uses) for held, uses in states]


def test_the_configuration_of_the_model_serves_both_checks(tmp_path):
    (tmp_path / "Lock.tla").write_text(MODEL)
    (tmp_path / "Lock.cfg").write_text(CONFIG)
    (tmp_path / "pytest-tlaplus.toml").write_text(
        '[models.lock]\nmodule = "Lock.tla"\n[models.lock.trace]\nfields = ["held", "uses"]\n')
    (tmp_path / "test_lock.py").write_text("""
import pytest

@pytest.mark.tla("lock")
@pytest.mark.parametrize("uses", [1, 2])
def test_take(tla, uses):
    tla.observe(held=False, uses=0)
    tla.observe(held=True, uses=uses)
""")
    assert "lock trace ready" in run(tmp_path, "doctor", module="pytest_tlaplus")
    assert "1 passed" in run(tmp_path, "--tla-model-check")
    output = run(tmp_path, "-p", "no:cacheprovider", ok=False)
    assert "1 failed, 1 passed" in output
    assert "Lock does not allow observation 2, after the initial state" in output


def test_symmetric_values_stay_apart(lock):
    # With SYMMETRY, TLC would keep only one of the two workers.
    model = MODEL.replace("held ==", "first == owner = CHOOSE w \\in Workers: TRUE\nheld ==")
    contract = lock("held", "first", model=model)
    for first in (True, False):
        contract.check([dict(held=False, first=False), dict(held=True, first=first)])


def test_a_string_can_hold_what_looks_like_a_section_or_a_comment(lock):
    model = MODEL.replace("Nobody, Max", "Nobody, Max, Name").replace("held ==", "name == Name\nheld ==")
    contract = lock("name", model=model, config=CONFIG + r'CONSTANT Name = "NEXT (* \\* PROPERTY"')
    # TLC does not resolve escapes in a configuration.
    contract.check([dict(name=r"NEXT (* \\* PROPERTY")] * 2)


@pytest.mark.parametrize(("change", "message"), [
    (("  Max <- Two\n", ""), "constant parameter Max is not assigned a value"),
    (("  Max <- Two", "  Max <- Three"), "undefined identifier Three"),
    (("CONSTRAINT Small", "CONSTRAINT Tiny"), "The constraint Tiny specified in the configuration file\nis not defined"),
    (("  Nobody = Nobody", "  Nobody Nobody"), "error in the configuration file at line 5\nIt was expecting = or <-"),
    (("SPECIFICATION Spec", "INIT Init NEXT Next SPECIFICATION Spec"), "cannot specify both INIT/NEXT and SPECIFICATION"),
])
def test_tlc_says_what_is_wrong_with_a_configuration(lock, change, message):
    assert change[0] in CONFIG
    with pytest.raises(ToolError, match="^TLC cannot check Lock. ") as caught:
        lock(config=CONFIG.replace(*change)).check(rows((False, 0), (True, 1)))
    assert message in str(caught.value) and "Finished in" not in str(caught.value)


def test_a_false_assumption_is_named(lock):
    model = MODEL.replace("vars ==", "ASSUME Max > 5\nvars ==")
    with pytest.raises(ToolError, match="^TLC cannot check Lock. Assumption line 5.* is false"):
        lock(model=model).check(rows((False, 0), (True, 1)))


# TLC stops at the first character that it does not know and ignores the rest of the file.
@pytest.mark.parametrize(("text", "problem"), [
    (CONFIG.replace("CONSTRAINT Small", "$ CONSTRAINT Small"), "CONSTANTS. Unexpected $ on line 7"),
    (CONFIG.replace("PROPERTY Released", "PROPERTY Released # INVARIANT KnownOwner"),
     "PROPERTY. Unexpected # on line 12"),
    (CONFIG + 'CONSTANT Name = "open', 'CONSTANT. Unexpected " on line 14'),
    (CONFIG.replace("INVARIANT Never *)", "INVARIANT Never"), "comment."),
])
def test_a_configuration_that_tlc_would_read_only_in_part_is_refused(lock, text, problem):
    assert text != CONFIG
    with pytest.raises(ValueError, match=re.escape(f"Lock.cfg: unsupported or malformed {problem}")):
        lock(config=text)


# TLC takes these for the end of the text, although they look like white space.
@pytest.mark.parametrize(("character", "name"), [
    ("\N{NO-BREAK SPACE}", "U+00A0"), ("\N{EM SPACE}", "U+2003"), ("\f", "U+000C"), ("\v", "U+000B"),
])
def test_invisible_characters_cannot_hide_the_rest_of_a_configuration(lock, character, name):
    with pytest.raises(ValueError, match=re.escape(f"INVARIANTS. Unexpected {name} on line 11")):
        lock(config=CONFIG.replace("  KnownOwner", f" {character}KnownOwner"))


@pytest.mark.parametrize("end", ["\r", "\r\n"])
def test_a_line_comment_ends_where_tlc_ends_it(lock, tmp_path, end):
    config = CONFIG.replace("INVARIANTS", "\\* rules\nINVARIANTS").replace("\n", end)
    contract = lock(config=config)
    (tmp_path / "Lock.cfg").write_bytes(config.encode())
    contract = Contract(contract.module, contract.fields, config=contract.config)
    assert contract._settings.invariants == ("KnownOwner",) and contract._settings.bounds == ("Small", "Growing")
    contract.check(rows((False, 0), (True, 1)))


def test_a_mutant_is_checked_within_the_bounds_of_the_model(lock, tmp_path):
    from pytest_tlaplus._tlc import violates

    contract = lock(model=MODEL.replace("held ==", "JustOutside == uses # Max + 1\nheld =="))
    assert not violates(contract.module, "KnownOwner", contract._settings)
    assert violates(contract.module, "JustOutside", contract._settings)


def test_a_model_value_is_observed_as_its_name(lock):
    contract = lock("owner")
    free, first, second = (dict(owner=name) for name in ("Nobody", "w1", "w2"))
    contract.check([free, first, free, second])
    with pytest.raises(TraceMismatch, match="observation 3") as caught:
        contract.check([free, first, second])
    assert caught.value.details["alternatives"] == [dict(action="Give", row=free)]
    with pytest.raises(TraceMismatch, match="observation 2"):
        contract.check([free, dict(owner="w3")])


def test_a_field_can_change_between_a_model_value_and_another_type(lock):
    model = MODEL.replace("held ==", "last == IF owner = Nobody THEN Nobody ELSE uses\nheld ==")
    contract = lock("last", model=model)
    free, used = dict(last="Nobody"), dict(last=1)
    contract.check([free, used, free])
    for wrong in ([free, free], [free, used, dict(last=2)], [used, free]):
        with pytest.raises(TraceMismatch):
            contract.check(wrong)
    with pytest.raises(ToolError, match="field uses: got the string 'Nobody', but the model has an integer"):
        lock("uses").check([dict(uses=0), dict(uses="Nobody")])


def test_a_model_value_and_a_string_of_the_same_name_give_no_verdict(lock):
    model = MODEL.replace("held ==", 'mixed == IF owner = Nobody THEN "w1" ELSE owner\nheld ==')
    with pytest.raises(ToolError, match='mixed holds both "w1" and w1'):
        lock("mixed", model=model).check([dict(mixed="w1"), dict(mixed="w1")])


def test_a_step_beyond_a_constraint_names_the_bound(lock):
    contract = lock()
    taken = rows((False, 0), (True, 1), (False, 1), (True, 2), (False, 2))
    contract.check(taken)
    with pytest.raises(TraceMismatch, match="observation 6") as caught:
        contract.check(taken + rows((True, 3)))
    assert caught.value.details["bounds"] == ["Small", "Growing"]
    assert "Bounds: Small, Growing. TLC does not explore beyond them" in str(caught.value)


def test_only_a_missing_step_can_be_beyond_a_bound(lock):
    unbounded = lock(model=MODEL.replace("Two == 2", "Two == 2\nBounded == uses < Max")
                     .replace("Take(w) ==", "Take(w) == uses < 2 /\\"),
                     config=CONFIG.replace("CONSTRAINT Small\nACTION_CONSTRAINTS Growing\n", ""))
    with pytest.raises(TraceMismatch) as caught:
        unbounded.check(rows((False, 0), (True, 2)))
    assert "bounds" not in caught.value.details and "Bounds" not in str(caught.value)

    bounded = lock(config=CONFIG.replace("INVARIANTS", "INVARIANTS Unused"),
                   model=MODEL.replace("Two == 2", "Two == 2\nUnused == uses = 0"))
    with pytest.raises(TraceMismatch) as caught:
        bounded.check(rows((False, 0), (True, 1)))
    assert caught.value.details["reason"] == "invariant" and "bounds" not in caught.value.details


def test_initial_states_beyond_a_constraint_give_no_verdict(lock):
    contract = lock(model=MODEL.replace("Small == uses <= Max", "Small == uses > Max"))
    with pytest.raises(ToolError, match="no initial states"):
        contract.check(rows((False, 0), (True, 1)))


def test_credit_for_a_fault_names_the_bound_that_may_have_rejected_it(tmp_path):
    (tmp_path / "Lock.tla").write_text(MODEL)
    (tmp_path / "Lock.cfg").write_text(CONFIG)
    (tmp_path / "test_lock.py").write_text("""
from pathlib import Path
import pytest
from pytest_tlaplus import Contract, Fault, Scenario

LOCK = Path(__file__).with_name("Lock.tla")
SKIP = Fault("skip", 2, lambda rows: rows[1]["uses"] == 2)
CONTRACT = Contract(LOCK, ("held", "uses"), config=LOCK.with_suffix(".cfg"),
                    scenarios=(Scenario("take", lambda rows: rows[1]["held"], (SKIP,)),))

@pytest.mark.tla(CONTRACT, scenario="take")
def test_take(tla, tla_fault):
    tla.observe(held=False, uses=0)
    tla.observe(held=True, uses=2 if tla_fault else 1)
""")
    output = run(tmp_path, "--tla-report=result.json")
    note = "Small, Growing may be the reason for the rejection"
    assert f"test_take[skip]  ({note})" in output and output.count(note) == 1
    report = json.loads((tmp_path / "result.json").read_text())
    assert [entry["reason"] for entry in report["obligations"]] == ["", note]
