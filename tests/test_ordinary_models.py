"""Trace checks of a model as its author runs it in TLC, without changes to its configuration."""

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
        (tmp_path / "Lock.cfg").write_text(config)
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
    assert "TraceMismatch: Lock: no matching TLA+ path at observation 2" in output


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


def test_a_mutant_is_checked_within_the_bounds_of_the_model(lock, tmp_path):
    from pytest_tlaplus._tlc import violates

    contract = lock()
    assert not violates(contract.module, "KnownOwner", contract._settings)
