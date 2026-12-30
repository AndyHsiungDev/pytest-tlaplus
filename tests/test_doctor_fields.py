"""What doctor says about the fields that a trace names or could name."""

import pytest

from tests.test_models import ENTRY, project, run

# It never ends, so an answer cannot come from a search of its states.
QUEUE = r"""---- MODULE Queue ----
EXTENDS Naturals, Sequences
CONSTANTS Jobs, Nobody
VARIABLES status, done, queue,
          attempts, owner
VARIABLE note, seen, last, _turn
Init == /\ status \in {"idle", "secret"} /\ done = FALSE /\ queue = <<>>
        /\ attempts = [j \in Jobs |-> 0] /\ owner = Nobody
        /\ note = "a, <<b>>" /\ seen = {} /\ last = [job |-> "none"] /\ _turn = 0
Next == /\ _turn' = _turn + 1
        /\ UNCHANGED <<status, done, queue, attempts, owner, note, seen, last>>
Waiting == Len(queue)
Busy == Waiting > 0
Retried(j) == attempts[j] > 0
AnyRetry == LET retried == {j \in Jobs : Retried(j)} IN retried # {}
Limit == 3
====
"""
CONFIG = 'INIT Init\nNEXT Next\nCONSTANTS\n  Jobs = {"a", "b"}\n  Nobody = Nobody\n'


@pytest.fixture
def queue(tmp_path):
    """Runs doctor on the Queue model, with changes to its text, configuration or declaration."""
    def doctor(trace="", *, model=QUEUE, config=CONFIG, ok=True):
        (tmp_path / "Queue.tla").write_text(model)
        (tmp_path / "Queue.cfg").write_text(config)
        (tmp_path / "pytest-tlaplus.toml").write_text(f'[models.queue]\nmodule = "Queue.tla"\n{trace}')
        return run(tmp_path, "doctor", module="pytest_tlaplus", ok=ok)
    return doctor


def fields(*names):
    return f"[models.queue.trace]\nfields = {list(names)}\n"


def test_the_suggested_table_can_be_pasted(project):
    inventory = project / "pytest-tlaplus.toml"
    inventory.write_text(ENTRY)
    output = run(project, "doctor", module="pytest_tlaplus")
    table = '  [models.order.trace]\n  fields = ["status", "paid", "shipped"]\n'
    assert "order trace disabled" in output and table in output
    inventory.write_text(f"{ENTRY}\n{table}")
    output = run(project, "doctor", module="pytest_tlaplus")
    assert "order trace ready\n" in output and "No field" not in output
    assert "1 passed" in run(project, "-m", "tla")


def test_only_single_values_are_suggested(queue):
    output = queue()
    assert 'fields = ["status", "done", "owner", "note"]\n' in output
    assert "queue, attempts, seen, last, _turn" in output and "operator" in output


def test_no_value_of_the_model_is_printed(queue):
    output = queue()
    assert "idle" not in output and "secret" not in output and "Nobody" not in output


def test_a_model_without_single_values_gets_no_list(queue):
    model = "---- MODULE Queue ----\nVARIABLE jobs\nInit == jobs = {}\nNext == UNCHANGED jobs\n====\n"
    output = queue(model=model, config="INIT Init\nNEXT Next\n")
    assert "[models.queue.trace]" in output and "fields = " not in output
    assert "jobs" in output and "operator" in output


@pytest.mark.parametrize("trace", ["[models.queue.trace]\n", '[models.queue.trace]\ninvariants = ["Busy"]\n', fields()])
def test_a_table_without_fields_gets_only_the_missing_line(queue, trace):
    output = queue(trace, ok=False)
    assert "queue trace unavailable" in output
    assert '  fields = ["status", "done", "owner", "note"]\n' in output
    assert "  [models.queue.trace]" not in output


def test_a_table_with_another_problem_gets_no_suggestion(queue):
    assert "fields = " not in queue(fields("status", "status"), ok=False)


@pytest.mark.parametrize(("config", "reason"), [
    (CONFIG.replace('  Jobs = {"a", "b"}\n', ""), "constant parameter Jobs is not assigned a value"),
    (CONFIG + "ALIAS Short\n", "unsupported or malformed ALIAS"),
    (CONFIG.replace("Init\n", "Missing\n"), "Missing"),
])
def test_a_model_that_tlc_cannot_start_gets_the_reason(queue, config, reason):
    output = queue(config=config)
    assert "queue standalone ready" in output and "Add [models.queue.trace] with fields" in output
    assert reason in output and "fields = " not in output


@pytest.mark.parametrize(("init", "reason"), [
    ("Init == status \\in {}", "no initial state"),
    ("Init == status = Head(<<>>)", "initial state"),
])
def test_a_model_without_an_initial_state_gets_the_reason(queue, init, reason):
    model = f"---- MODULE Queue ----\nEXTENDS Sequences\nVARIABLE status\n{init}\nNext == UNCHANGED status\n====\n"
    output = queue(model=model, config="INIT Init\nNEXT Next\n")
    assert "Add [models.queue.trace] with fields" in output and reason in output
    assert "fields = " not in output


def test_a_module_without_variables_says_so(queue):
    output = queue(model="---- MODULE Queue ----\nValue == TRUE\n====\n", config="")
    assert "queue standalone ready" in output and "no variables" in output
    assert "metadata" not in output and "fields = " not in output


def test_variables_that_no_field_reads_are_named(queue):
    output = queue(fields("status", "done", "owner"))
    assert "queue trace ready. No field reads queue, attempts, note, seen, last, _turn\n" in output


# The documentation recommends an operator for a value that an observation cannot hold.
@pytest.mark.parametrize(("operator", "variable"), [
    ("Waiting", "queue"), ("Busy", "queue"), ("AnyRetry", "attempts"),
])
def test_an_operator_reads_the_variables_behind_it(queue, operator, variable):
    names = ["queue", "attempts", "note", "seen", "last", "_turn"]
    names.remove(variable)
    output = queue(fields("status", "done", "owner", operator))
    assert f"No field reads {', '.join(names)}\n" in output


@pytest.mark.parametrize(("operator", "others"), [
    ("Full", "spare, low"), ("Low", "left, right, spare"), ("Both", "spare"),
])
def test_an_operator_of_an_instance_reads_what_replaces_its_variables(queue, tmp_path, operator, others):
    (tmp_path / "Tank.tla").write_text(
        "---- MODULE Tank ----\nEXTENDS Naturals\nVARIABLES level, alarm\n"
        "Limit == 3\nHigh == level > Limit\nFull == High\nLow == alarm\n====\n")
    model = """---- MODULE Queue ----
EXTENDS Naturals
VARIABLES left, right, spare, low
T == INSTANCE Tank WITH level <- left + right, alarm <- low
Init == left = 0 /\\ right = 0 /\\ spare = 0 /\\ low = FALSE
Next == UNCHANGED <<left, right, spare, low>>
Full == T!Full
Low == T!Low
Both == Full /\\ Low
====
"""
    output = queue(fields(operator), model=model, config="INIT Init\nNEXT Next\n")
    assert f"queue trace ready. No field reads {others}\n" in output


# TLC evaluates the operator that the configuration names, in a field and behind one.
@pytest.mark.parametrize("operator", ["Limit", "Above"])
def test_an_overridden_operator_reads_what_its_replacement_reads(queue, operator):
    model = QUEUE.replace("Limit == 3\n", "Limit == 3\nAbove == Limit > 1\n")
    output = queue(fields(operator), model=model, config=CONFIG + "  Limit <- Waiting\n")
    assert "No field reads status, done, attempts, owner, note, seen, last, _turn\n" in output


def test_an_overridden_operator_does_not_read_what_its_definition_reads(queue):
    output = queue(fields("Busy"), config=CONFIG + "  Waiting <- Limit\n")
    assert "No field reads status, done, queue, attempts," in output


def test_a_constant_operator_reads_nothing(queue):
    assert "No field reads status, done," in queue(fields("Limit"))


def test_variables_of_an_extended_module_count(tmp_path):
    (tmp_path / "Base.tla").write_text("---- MODULE Base ----\nVARIABLES zone, area\n====\n")
    (tmp_path / "Top.tla").write_text(
        "---- MODULE Top ----\nEXTENDS Base\nVARIABLE level\nInit == zone = 1 /\\ area = 1 /\\ level = 1\n"
        "Next == UNCHANGED <<zone, area, level>>\n====\n")
    (tmp_path / "Top.cfg").write_text("INIT Init\nNEXT Next\n")
    toml = tmp_path / "pytest-tlaplus.toml"
    toml.write_text('[models.top]\nmodule = "Top.tla"\n')
    assert 'fields = ["level", "zone", "area"]' in run(tmp_path, "doctor", module="pytest_tlaplus")
    toml.write_text('[models.top]\nmodule = "Top.tla"\n[models.top.trace]\nfields = ["level"]\n')
    assert "No field reads zone, area\n" in run(tmp_path, "doctor", module="pytest_tlaplus")


def test_a_name_that_toml_has_to_quote_is_quoted(project):
    inventory = project / "pytest-tlaplus.toml"
    entry = ENTRY.replace("models.order", 'models."my order"')
    inventory.write_text(entry)
    output = run(project, "doctor", module="pytest_tlaplus")
    table = '  [models."my order".trace]\n  fields = ["status", "paid", "shipped"]\n'
    assert table in output
    inventory.write_text(f"{entry}\n{table}")
    assert "my order trace ready" in run(project, "doctor", module="pytest_tlaplus")
