"""Run the example in the onboarding skill exactly as a reader would copy it."""

import re
from pathlib import Path

import pytest

from tests.test_models import run

SKILL = Path(__file__).parents[1] / "skills/onboard-pytest-tlaplus"


def blocks(name, language):
    return re.findall(rf"```{language}\n(.*?)```", (SKILL / name).read_text(), re.S)


@pytest.fixture
def refund(tmp_path, monkeypatch):
    monkeypatch.setenv("PYTHONPATH", str(SKILL / "scripts"))
    files = {
        "conftest.py": "",
        "specs/Refund.tla": blocks("references/model.md", "tla")[0],
        "specs/Refund.cfg": blocks("references/model.md", "text")[0],
    }
    for block in blocks("references/suite.md", "python"):
        files[block.splitlines()[0].removeprefix("# ")] = block
    for name, text in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return tmp_path


def edit(path, old, new):
    text = path.read_text()
    assert text.count(old) == 1
    path.write_text(text.replace(old, new))


def test_documented_suite_passes_and_reports_its_gap(refund):
    run(refund, "init", "--model", "specs/Refund.tla", module="pytest_tlaplus")
    assert "1 passed" in run(refund, "--tla-model-check")
    output = run(refund, "tests/tla", "-p", "tla_insight")
    assert "5 passed" in output
    assert "Refund: actions no passing control exercises: Cancel" in output
    assert "variables not observed" not in output


def test_documented_failure_matches_the_real_one(refund):
    edit(refund / "refunds.py", "        return refund_id", "        import uuid\n        return str(uuid.uuid4())")
    output = run(refund, "tests/tla", "-p", "tla_insight", ok=False)
    assert blocks("SKILL.md", "text")[0] in output


@pytest.mark.parametrize("old, new, gap", [
    ('if self.status(refund_id) == "done":', 'if self.status(refund_id) in ("done", "cancelled"):',
     "('process', ('cancelled', 0), ('sending', 0))"),
    ('        self.provider.send(self.key(refund_id))\n', '', "('process', ('requested', 0), ('done', 0))"),
])
def test_search_fails_when_a_gap_closes_or_appears(refund, old, new, gap):
    edit(refund / "refunds.py", old, new)
    output = run(refund, "tests/tla/test_refund_orders.py", "-vv", ok=False)
    assert gap in output


@pytest.mark.parametrize("guard, loosened, rule", [
    ("sent = 0 /\\ sent' = 1", "sent < 2 /\\ sent' = sent + 1", "SentAtMostOnce"),
    ("sent = 1 /\\ status' = \"done\"", "status' = \"done\"", "DoneMeansSent"),
    ("Cancel == status = \"requested\"", "Cancel == TRUE", "CancelledMeansNotSent"),
])
def test_each_documented_rule_depends_on_its_guard(refund, guard, loosened, rule):
    run(refund, "init", "--model", "specs/Refund.tla", module="pytest_tlaplus")
    edit(refund / "specs/Refund.tla", guard, loosened)
    assert f"Invariant {rule} is violated" in run(refund, "--tla-model-check", ok=False)


def test_documented_property_holds_and_can_fail(refund):
    model = refund / "specs/Refund.tla"
    edit(model, "\n====\n", "\n" + blocks("references/model.md", "tla")[1] + "====\n")
    (refund / "specs/RefundEnds.cfg").write_text(blocks("references/model.md", "text")[1])
    run(refund, "init", "--model", "specs/Refund.tla", "--config", "specs/RefundEnds.cfg",
        "--name", "ends", module="pytest_tlaplus")
    assert "1 passed" in run(refund, "--tla-model-check")
    edit(model, "(Send \\/ Finish)", "(Send)")
    assert "Temporal properties were violated" in run(refund, "--tla-model-check", ok=False)


def test_insight_names_a_broken_rule_and_a_hidden_choice(refund):
    (refund / "specs/Door.tla").write_text("""---- MODULE Door ----
VARIABLES open, by
Init == open = FALSE /\\ by = "none"
Open == ~open /\\ open' = TRUE /\\ by' \\in {"owner", "guest"}
Next == Open
OwnerOpens == open => by = "owner"
====
""")
    (refund / "tests/tla/test_door.py").write_text("""
from pathlib import Path
import pytest
from pytest_tlaplus import Contract, Fault, Scenario

DOOR = Path(__file__).parents[2] / "specs/Door.tla"
RULE = Contract(DOOR, ("open", "by"), ("OwnerOpens",))
BLIND = Contract(DOOR, ("open",), scenarios=(
    Scenario("opens", lambda rows: rows[-1]["open"], (Fault("guest", 2, lambda rows: True),)),
))


@pytest.mark.tla(RULE)
def test_rule(tla):
    tla.observe(open=False, by="none")
    tla.observe(open=True, by="guest")


@pytest.mark.tla(BLIND, scenario="opens")
def test_blind(tla, tla_fault):
    tla.observe(open=False)
    tla.observe(open=True)
""")
    output = run(refund, "tests/tla/test_door.py", "-p", "tla_insight", ok=False)
    assert "Cause: the model allows this step but it breaks OwnerOpens." in output
    assert "2  Open  (not observed: by: 'none' -> " in output
    assert "Door: variables not observed, so TLC picks them: by" in output
