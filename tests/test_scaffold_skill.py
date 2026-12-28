"""Run the scaffolding skill as its reader would, on the documented example and on awkward models."""

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tests.test_models import run

ROOT = Path(__file__).parents[1]
SKILL = ROOT / "skills/scaffold-pytest-tlaplus"
OUT = "verification/formal/tests"

LOCKS = """---- MODULE Locks ----
EXTENDS Naturals, Sequences
CONSTANTS Clients, Limit
VARIABLES owner, taken, held, log
vars == <<owner, taken, held, log>>
Init == owner = "none" /\\ taken = 0 /\\ held = [c \\in Clients |-> FALSE] /\\ log = <<>>
Take(c) == /\\ owner = "none" /\\ taken < Limit
           /\\ owner' = c /\\ taken' = taken + 1
           /\\ held' = [held EXCEPT ![c] = TRUE] /\\ log' = Append(log, c)
Drop(c) == /\\ owner = c /\\ owner' = "none"
           /\\ held' = [held EXCEPT ![c] = FALSE] /\\ UNCHANGED <<taken, log>>
Use(from) == Take(from) \\/ Drop(from)
Next == (\\E client \\in Clients : Use(client)) \\/ (taken = Limit /\\ UNCHANGED vars)
Bounded == taken <= Limit
Spec == Init /\\ [][Next]_vars /\\ \\A c \\in Clients : WF_vars(Drop(c))
====
"""

RING = """---- MODULE Ring ----
(* Spec == Wrong /\\ [][Wrong]_token *)
EXTENDS Integers,
        TLC
CONSTANTS Size, \\* of the ring
          Null
VARIABLES token, busy, last
vars == <<token, busy, last>>
Node == 0..(Size - 1)
Init ==
  /\\ token = Null
  /\\ busy = [node \\in Node |-> 0]
  /\\ last = "nobody"
Give(node) == /\\ token = Null /\\ token' = node
              /\\ busy' = [busy EXCEPT ![node] = 1] /\\ last' = node
Next == \\E node \\in Node : Give(node)
Spec ==
  /\\ Init
  /\\ [][Next]_vars
OneBusy == token # Null => busy[token] = 1
====
"""

LOCKS_DRIVER = """import pytest

REFUSES_WITH, INTERNAL, KNOWN_GAPS = (), (), {}


class Driver:
    def Init(self, state):
        self.owner, self.taken = None, 0

    def observe(self):
        return dict(owner=self.owner or "none", taken=self.taken,
                    held_ann=self.owner == "ann", held_bob=self.owner == "bob")

    def Take(self, c):
        if self.owner is None and self.taken < 2:
            self.owner, self.taken = c, self.taken + 1

    def Drop(self, c):
        if self.owner == c:
            self.owner = None


@pytest.fixture
def driver():
    return Driver()
"""


def scaffold(root, *args, ok=True):
    result = subprocess.run(
        [sys.executable, str(SKILL / "scripts/scaffold.py"), *map(str, args)], cwd=root,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    assert (result.returncode == 0) == ok, result.stdout
    assert "Traceback" not in result.stdout
    return result.stdout


def write(root, files):
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def edit(path, old, new):
    text = path.read_text()
    assert text.count(old) == 1
    path.write_text(text.replace(old, new))


def snapshot(root):
    return {path: path.read_bytes() for path in root.rglob("*")
            if path.is_file() and "__pycache__" not in path.parts}


def documented():
    """Each file of the example names itself in its first line."""
    text = (SKILL / "references/binding.md").read_text()
    files = {}
    for block in re.findall(r"```(?:python|tla|text)\n(.*?)```", text, re.S):
        name = re.match(r"(?:#|\\\*) (\S+\.(?:py|tla|cfg))\n", block)
        if name:
            files[name[1]] = block
    return files


@pytest.fixture
def refund(tmp_path):
    files = documented()
    write(tmp_path, {"conftest.py": "", **{k: v for k, v in files.items() if not k.startswith(OUT)}})
    return tmp_path


@pytest.fixture
def bound(refund):
    scaffold(refund, "specs/Refund.tla")
    write(refund, {k: v for k, v in documented().items() if k.startswith(OUT)})
    return refund


@pytest.fixture
def locks(tmp_path):
    write(tmp_path, {
        "conftest.py": "",
        "specs/Locks.tla": LOCKS,
        "specs/Locks.cfg": "SPECIFICATION Spec\nCONSTANTS\n  Clients = {ann, bob} \\* model values\n"
                           "  Limit = 2\nINVARIANT Bounded\n",
    })
    return tmp_path


def test_new_suite_fails_until_it_is_bound(refund):
    output = scaffold(refund, "specs/Refund.tla")
    assert "5 states, 2 paths for 4 of 4 transitions, 16 of 16 forbidden calls" in output
    assert {path.name for path in (refund / OUT).iterdir()} == {"test_tla_refund.py", "tla_refund_driver.py"}
    result = run(refund, OUT, ok=False)
    assert "NotImplementedError" in result
    assert re.search(r"18 failed, 1 passed", result)
    assert "1 passed" in run(refund, "--tla-model-check")


def test_documented_binding_passes(bound):
    assert "13 passed" in run(bound, OUT)
    scaffold(bound, "specs/Refund.tla", "--check")


@pytest.mark.parametrize("old, new, case", [
    ('if self.status(refund_id) == "done":', 'if self.status(refund_id) in ("done", "cancelled"):',
     "test_forbidden_action[Start when status=cancelled sent=0]"),
    ('if self.status(refund_id) == "done":', 'if False:',
     "test_forbidden_action[Start when status=done sent=1]"),
    ('        self._set(refund_id, "done")\n', '', "test_allowed_path[Start-Send-Finish]"),
    # The wrong state is a legal one, but the model reaches it with another action.
    ("SET status = 'cancelled'", "SET status = 'sending'", "test_allowed_path[Cancel]"),
    ("return refund_id", "return str(len(self.provider.accepted))",
     "test_retry_after_timeout[control]"),
])
def test_documented_suite_catches_a_change_in_the_code(bound, old, new, case):
    edit(bound / "refunds.py", old, new)
    assert f"{case}" in run(bound, OUT, "-rf", ok=False)


def test_tlc_rejects_a_suite_that_is_older_than_its_model(bound):
    edit(bound / "specs/Refund.tla", 'status\' = "done"', 'status\' = "finished"')
    edit(bound / "specs/Refund.tla", 'DoneMeansSent == status = "done"', 'DoneMeansSent == status = "finished"')
    assert "Refund does not allow observation 4, after" in run(bound, OUT, ok=False)
    before = snapshot(bound)
    assert "stale" in scaffold(bound, "specs/Refund.tla", "--check", ok=False)
    assert snapshot(bound) == before


def test_calls_are_named_only_if_they_make_the_same_steps(tmp_path):
    module = """---- MODULE Baton ----
VARIABLE holder
Init == holder = "ann"
Give(from, to) == holder = from /\\ holder' = to
Next == %s
====
"""
    write(tmp_path, {
        "specs/Baton.tla": module % '\\E a, b \\in {"ann", "bob"} : Give(a, b)', "specs/Baton.cfg": "INIT Init\nNEXT Next\n",
    })
    scaffold(tmp_path, "specs")
    assert "def Give(self, from_, to):" in (tmp_path / OUT / "tla_baton_driver.py").read_text()
    # Every pair of these arguments would let ann give the baton to ann, which this model does not allow.
    write(tmp_path, {"specs/Baton.tla": module % 'Give("ann", "bob") \\/ Give("bob", "ann")'})
    assert "arguments unknown: Give" in scaffold(tmp_path, "specs")


def test_step_from_a_set_that_depends_on_the_state_needs_a_name(locks):
    model = locks / "specs/Locks.tla"
    edit(model, "\\E client \\in Clients : Use(client)", "\\E client \\in {c \\in Clients : c # owner} : Use(client)")
    assert "Write each step as a named action" in scaffold(locks, "specs", ok=False)
    edit(model, "Next == (\\E client \\in {c \\in Clients : c # owner} : Use(client))",
         "TakeAny == \\E client \\in {c \\in Clients : c # owner} : Take(client)\n"
         "Next == TakeAny \\/ (\\E client \\in Clients : Drop(client))")
    scaffold(locks, "specs")
    stub = (locks / OUT / "tla_locks_driver.py").read_text()
    assert "def TakeAny(self, outcome):" in stub and "def Drop(self, c):" in stub


def test_second_run_keeps_the_driver_and_names_a_new_action(bound):
    driver = bound / OUT / "tla_refund_driver.py"
    before = driver.read_text()
    edit(bound / "specs/Refund.tla", "Next == Start",
         'Reopen == status = "cancelled" /\\ status\' = "requested" /\\ UNCHANGED sent\nNext == Reopen \\/ Start')
    output = scaffold(bound, "specs/Refund.tla", ok=False)
    assert "def Reopen(self):" in output
    assert driver.read_text() == before
    edit(driver, "def Init(self, state):", "def start(self, state):")
    assert "def Init(self, state):" in scaffold(bound, "specs/Refund.tla", ok=False)
    assert '"Reopen"' in (bound / OUT / "test_tla_refund.py").read_text()


def test_output_is_the_same_every_time(locks):
    scaffold(locks, "specs")
    before = snapshot(locks)
    scaffold(locks, "specs")
    scaffold(locks, "specs", "--check")
    assert snapshot(locks) == before


def test_structured_state_and_model_values_get_an_adapter(locks):
    output = scaffold(locks, "specs", "--out", "checks")
    assert "not observed: log" in output
    adapter = (locks / "specs/LocksTrace.tla").read_text()
    assert 'Clients <- {"ann", "bob"}' in adapter
    assert 'held_ann == held["ann"]' in adapter
    stub = (locks / "checks/tla_locks_driver.py").read_text()
    assert "def Take(self, c):" in stub and "def Drop(self, c):" in stub
    write(locks, {"checks/tla_locks_driver.py": LOCKS_DRIVER})
    assert "failed" not in run(locks, "checks")
    edit(locks / "checks/tla_locks_driver.py", "if self.owner == c:", "if True:")
    output = run(locks, "checks", "-rf", ok=False)
    assert "test_forbidden_action[Drop(bob) when owner=ann taken=1 held_ann=True held_bob=False]" in output
    assert "test_forbidden_action[Drop(ann) when owner=ann" not in output


def test_plain_state_is_checked_against_the_model_itself(tmp_path):
    write(tmp_path, {
        "specs/Turns.tla": """---- MODULE Turns ----
CONSTANTS Players, Nobody
VARIABLE turn
Init == turn = Nobody
Take(player) == turn = Nobody /\\ turn' = player
End == turn # Nobody /\\ turn' = Nobody
Next == (\\E player \\in Players : Take(player)) \\/ End
Spec == Init /\\ [][Next]_turn
====
""",
        "specs/Turns.cfg": "SPECIFICATION Spec\nCONSTANTS Players = {ann, bob} Nobody = Nobody\n",
        "specs/TurnsTrace.tla": "\\* Generated by scaffold.py from Turns.tla. Do not edit.\n",
    })
    output = scaffold(tmp_path, "specs/Turns.tla")
    assert re.search(r"unused +specs/TurnsTrace.tla", output)
    assert "TurnsTrace" not in (tmp_path / OUT / "test_tla_turns.py").read_text()


def test_arguments_that_the_source_does_not_show_give_the_outcome(locks):
    edit(locks / "specs/Locks.tla", "\\E client \\in Clients : Use(client)",
         "\\E client \\in Clients : \\E other \\in Clients \\ {client} : Use(other)")
    output = scaffold(locks, "specs")
    assert "arguments unknown: Drop, Take" in output
    stub = (locks / OUT / "tla_locks_driver.py").read_text()
    assert "def Take(self, outcome):" in stub and "def Drop(self, outcome):" in stub


def test_adapter_that_changes_the_model_is_refused(locks):
    # Without its model value, the client none is the same as the string for a free lock.
    edit(locks / "specs/Locks.cfg", "{ann, bob}", "{none, bob}")
    before = snapshot(locks)
    assert "does not have the same behavior" in scaffold(locks, "specs", ok=False)
    assert snapshot(locks) == before


def test_model_value_among_numbers_needs_a_second_configuration(tmp_path):
    config = "SPECIFICATION Spec\nINVARIANTS OneBusy\nCONSTANT Size = 3\nCONSTANT Null = "
    write(tmp_path, {"specs/Ring.tla": RING, "specs/Ring.cfg": config + "Null\n", "plain.cfg": config + "99\n"})
    before = snapshot(tmp_path)
    output = scaffold(tmp_path, "specs/Ring.tla", ok=False)
    assert "Attempted to check equality" in output and "--config" in output
    assert snapshot(tmp_path) == before
    output = scaffold(tmp_path, "specs/Ring.tla", "--config", "plain.cfg")
    assert "4 states, 3 paths for 3 of 3 transitions" in output
    assert "not observed: last" in output
    assert 'fields=("token", "busy_0", "busy_1", "busy_2")' in (tmp_path / OUT / "test_tla_ring.py").read_text()


def test_directory_scaffolds_what_it_can_and_explains_the_rest(tmp_path):
    for path in (ROOT / "examples").glob("*.[tc][lf][ag]"):
        shutil.copy(path, tmp_path)
    shutil.copy(ROOT / "examples/order/project/specs/OrderStates.tla", tmp_path)
    output = scaffold(tmp_path, ".", ok=False)
    assert re.search(r"Recovery +not scaffolded: .*named action", output)
    assert re.search(r"OrderStates +skipped: no OrderStates.cfg", output)
    names = {path.name for path in (tmp_path / OUT).glob("test_*.py")}
    assert names == {"test_tla_approval.py", "test_tla_delivery.py", "test_tla_withdrawals.py"}
    toml = (tmp_path / "pytest-tlaplus.toml").read_text()
    assert "[models.withdrawals]" in toml and "recovery" not in toml


@pytest.mark.parametrize("old, new, config, message", [
    ("sent = 0 /\\ sent' = 1", "sent < 2 /\\ sent' = sent + 1", "", "Invariant SentAtMostOnce is violated"),
    ("Next == Start", "Next == Strat", "", "Strat"),
    ("Next == Start", "Next == Start", "CONSTRAINT SentAtMostOnce\n", "CONSTRAINT"),
    ("Next == Start", "Next == Start", "SYMMETRY SentAtMostOnce\n", "SYMMETRY"),
])
def test_a_model_that_cannot_be_scaffolded_writes_nothing(refund, old, new, config, message):
    edit(refund / "specs/Refund.tla", old, new)
    with (refund / "specs/Refund.cfg").open("a") as file:
        file.write(config)
    before = snapshot(refund)
    assert message in scaffold(refund, "specs/Refund.tla", ok=False)
    assert snapshot(refund) == before


def test_a_handwritten_file_is_never_replaced(refund):
    write(refund, {f"{OUT}/test_tla_refund.py": "def test_mine(): pass\n"})
    before = snapshot(refund)
    assert "was not generated" in scaffold(refund, "specs/Refund.tla", ok=False)
    assert snapshot(refund) == before


def test_limit_is_reported_and_reaches_every_action_first(locks):
    output = scaffold(locks, "specs", "--limit", "1")
    assert re.search(r"\d of \d+ transitions", output) and "raise --limit" in output
    text = (locks / OUT / "test_tla_locks.py").read_text()
    assert '"Take", "ann"' in text and '"Drop", "ann"' in text


@pytest.mark.parametrize("target, message", [
    ("missing.tla", "missing.tla"), ("specs/Refund.cfg", ".tla"), ("empty", "No .tla files"),
])
def test_wrong_input_is_explained(refund, target, message):
    (refund / "empty").mkdir()
    assert message in scaffold(refund, target, ok=False)
