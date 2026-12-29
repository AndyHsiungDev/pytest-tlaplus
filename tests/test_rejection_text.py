"""What a developer reads when a trace is rejected."""

import asyncio
import shutil
from enum import Enum, IntEnum
from pathlib import Path

import pytest

from pytest_tlaplus import TraceMismatch
from pytest_tlaplus._graph import Graph, Node
from pytest_tlaplus._matching import match
from pytest_tlaplus._projection import Projection, literal
from pytest_tlaplus._recorder import Recorder
from pytest_tlaplus._rejection import explain
from tests.gate import gate, visits

pytest_plugins = ["pytester"]

EXAMPLES = Path(__file__).parents[1] / "examples"


def text(*lines):
    return "\n".join(lines)


def node(*failed, hidden=0, **fields):
    key = tuple(map(literal, fields.values()))
    return Node(("hidden", *fields), (literal(hidden), *key), tuple(fields), key, frozenset(failed))


def reject(nodes, edges, *rows, initial=("s",), required=(), allowed=(), **facts):
    """Explains the rejection of `rows` by a hand-made graph."""
    fields = nodes["s"].fields
    graph = Graph(nodes, frozenset(initial), edges, {})
    rows = [row if isinstance(row, dict) else {fields[0]: row} for row in rows]
    keys = Projection(fields).trace(rows)
    details = match(graph, fields, rows, keys, frozenset(required), allowed).rejection
    return explain("Model", dict(details, **facts), rows)


def counter(size):
    nodes = {"s": node(x=0), **{str(n): node(x=n) for n in range(1, size + 1)}}
    names = list(nodes)
    return nodes, {a: (("Add", b),) for a, b in zip(names, names[1:])}


def test_a_failure_names_the_call_the_path_before_it_and_the_legal_step(pytester):
    for path in (EXAMPLES / "Withdrawals.tla", EXAMPLES / "Withdrawals.cfg"):
        shutil.copy(path, pytester.path)
    test = pytester.makepyfile("""
        from pathlib import Path

        import pytest

        from pytest_tlaplus import Contract

        MODEL = Contract(Path("Withdrawals.tla"), ("event", "balance", "a", "b"), config=Path("Withdrawals.cfg"))

        class Account:
            def __init__(self):
                self.balance, self.event, self.quotes = 10, "start", {}
                self.requests = {"A": "new", "B": "new"}

            def read(self, client):
                self.quotes[client] = self.balance
                self.requests[client], self.event = "pending", "Read" + client

            def settle(self, client):
                self.requests[client] = "paid" if self.quotes[client] >= 7 else "refused"
                self.balance -= 7 if self.quotes[client] >= 7 else 0
                self.event = "Settle" + client

        @pytest.mark.tla(MODEL)
        def test_overlap(tla):
            account = Account()
            for method in ("read", "settle"):
                tla.watch(account, method, lambda: dict(event=account.event, balance=account.balance,
                                                        a=account.requests["A"], b=account.requests["B"]))
            account.read("A")
            account.read("B")
            account.settle("A")
            account.settle("B")
    """)
    result = pytester.runpytest_subprocess("-q")
    result.assert_outcomes(failed=1)
    line = test.read_text().splitlines().index('    account.settle("B")') + 1
    assert text(
        "Withdrawals does not allow settle() at observation 5, after ReadA > ReadB > SettleA",
        f"  Called from {test.name}:{line}",
        "",
        "     step      event    balance  a        b",
        "  1  start     start    10       new      new",
        "  2  ReadA     ReadA    10       pending  new",
        "  3  ReadB     ReadB    10       pending  pending",
        "  4  SettleA   SettleA  3        paid     pending",
        "  5  settle()  SettleB  -4       paid     paid     <- not allowed",
        "     SettleB   SettleB  3        paid     refused  <- the only step allowed",
        "",
        "  The model never allows this state",
    ) in result.stdout.str()


def test_a_direct_check_explains_the_same(tmp_path):
    with pytest.raises(TraceMismatch) as caught:
        gate(tmp_path).check(visits(0, 1, 5))
    assert str(caught.value) == text(
        "Gate does not allow observation 3, after Enter",
        "",
        "     step      visits",
        "  1  start     0",
        "  2  Enter     1",
        "  3  observed  5       <- not allowed",
        "     Enter     2       <- allowed",
        "     Reset     0       <- allowed",
        "",
        "  The model never allows this state",
    )
    assert caught.value.details["possible_actions"] == [["Enter"]]


def test_the_first_step_has_no_path_before_it():
    assert reject({"s": node(x=0), "a": node(x=1)}, {"s": (("Go", "a"),)}, 0, 2).startswith(
        "Model does not allow observation 2, after the initial state\n")


def test_a_wrong_start():
    assert reject({"s": node(x=0)}, {}, 1, 0) == text(
        "Model does not allow observation 1 as an initial state",
        "",
        "     step      x",
        "  1  observed  1  <- not allowed",
        "     start     0  <- the only initial state",
        "",
        "  The model never allows this state",
    )


def test_a_step_that_several_actions_explain_shows_them_all():
    nodes = {"s": node(x=0), "a": node(x=1, hidden=1), "b": node(x=1, hidden=2), "c": node(x=2)}
    edges = {"s": (("Pull", "a"), ("Push", "b")), "a": (("Go", "c"),)}
    assert reject(nodes, edges, 0, 1, 7).startswith("Model does not allow observation 3, after Pull or Push\n")
    # Only the state behind Pull leads on.
    assert reject(nodes, edges, 0, 1, 2, 7).startswith("Model does not allow observation 4, after Pull > Go\n")


def test_many_actions_that_explain_a_step_are_counted():
    nodes = {"s": node(x=0), **{name: node(x=1, hidden=i) for i, name in enumerate("abc", 1)}}
    edges = {"s": (("FromApi", "a"), ("FromImport", "b"), ("FromWebhook", "c"))}
    output = reject(nodes, edges, 0, 1, 7)
    assert output.startswith("Model does not allow observation 3, after FromApi or 2 others\n")
    assert "  2  FromApi or 2 others  1\n" in output


def test_a_label_that_stands_for_another_action():
    nodes, edges = {"s": node(x=0), "a": node(x=1)}, {"s": (("Reset", "a"),)}
    assert reject(nodes, edges, 0, 1, allowed=(None, frozenset(["Enter"])), label="entered") == text(
        "Model does not allow 'entered' at observation 2, after the initial state",
        "",
        "     step       x",
        "  1  start      0",
        "  2  'entered'  1  <- not allowed",
        "     Reset      1  <- the only step allowed",
        "",
        "  Reset leads to this state, but the label 'entered' stands for Enter",
    )


def test_a_broken_rule_is_named_with_the_action():
    nodes, edges = {"s": node(x=0), "a": node("Safe", x=1)}, {"s": (("Go", "a"),)}
    assert reject(nodes, edges, 0, 1, required=("Safe",)) == text(
        "Model does not allow observation 2, after the initial state",
        "",
        "     step      x",
        "  1  start     0",
        "  2  observed  1  <- not allowed",
        "",
        "  Go leads to this state, but breaks Safe",
        "  The model allows no step here",
    )


def test_each_way_to_break_a_rule_has_its_own_line():
    nodes = {"s": node(x=0), "a": node("A", x=1, hidden=1), "b": node("B", x=1, hidden=2)}
    edges = {"s": (("Go", "a"), ("Go", "b"), ("Run", "b"))}
    output = reject(nodes, edges, 0, 1, required=("A", "B"))
    assert "  Go leads to this state, but breaks A\n  Go or Run leads to this state, but breaks B\n" in output
    assert "hidden" not in output


def test_an_initial_state_that_breaks_a_rule():
    output = reject({"s": node("Safe", x=0)}, {}, 0, 0, required=("Safe",))
    assert "  An initial state matches, but breaks Safe\n  The model allows no initial state" in output


def test_a_long_trace_shows_the_steps_before_the_failure():
    nodes, edges = counter(40)
    lines = reject(nodes, edges, *range(40), 50).splitlines()
    assert lines[0] == "Model does not allow observation 41, after ... > Add > Add > Add > Add"
    assert lines[3:5] == ["      32 earlier observations", "  33  Add       32"]
    assert lines[12:14] == ["  41  observed  50  <- not allowed", "      Add       40  <- the only step allowed"]
    assert lines[14] == ""


def test_many_legal_steps_are_cut():
    nodes = {"s": node(x=0), **{str(n): node(x=n) for n in range(1, 8)}}
    output = reject(nodes, {"s": tuple(("Go", str(n)) for n in range(1, 8))}, 0, 9)
    assert output.count("<- allowed") == 5 and "\n  2 more steps are allowed\n\n" in output


ORDER = dict(cart_status="open", items_in_cart=2, stock_reserved=0, stock_available=5,
             payment_status="none", amount_captured=0, shipment_status="none")
RESERVED = dict(ORDER, cart_status="reserved", stock_reserved=2, stock_available=3)
CAPTURED = dict(RESERVED, payment_status="captured", amount_captured=20)
SHIPPED = dict(CAPTURED, cart_status="complete", stock_reserved=0, shipment_status="dispatched")


def test_a_table_that_is_too_wide_has_one_line_per_field():
    nodes = {"s": node(**ORDER), "r": node(**RESERVED), "c": node(**CAPTURED), "d": node(**SHIPPED)}
    edges = {"s": (("Reserve", "r"),), "r": (("Capture", "c"),), "c": (("Ship", "d"),)}
    assert reject(nodes, edges, ORDER, RESERVED, CAPTURED, dict(SHIPPED, stock_reserved=2), call="ship") == text(
        "Model does not allow ship() at observation 4, after Reserve > Capture",
        "",
        "  observation      2         3         4           allowed",
        "  step             Reserve   Capture   ship()      Ship",
        "  cart_status      reserved  reserved  complete    complete",
        "  items_in_cart    2         2         2           2",
        "  stock_reserved   2         2         2           0           <- not allowed",
        "  stock_available  3         3         3           3",
        "  payment_status   none      captured  captured    captured",
        "  amount_captured  0         20        20          20",
        "  shipment_status  none      none      dispatched  dispatched",
        "",
        "  The model never allows this state",
    )


def test_a_field_is_marked_only_if_no_legal_step_gives_its_value():
    nodes = {"s": node(**ORDER), "a": node(**dict(ORDER, items_in_cart=3)), "r": node(**RESERVED)}
    output = reject(nodes, {"s": (("Add", "a"), ("Reserve", "r"))}, ORDER, CAPTURED)
    marked = [line.split()[0] for line in output.splitlines() if line.endswith("<- not allowed")]
    assert marked == ["payment_status", "amount_captured"]


def test_a_field_is_not_marked_for_a_value_of_a_legal_step_that_is_left_out():
    legal = [dict(ORDER, items_in_cart=n) for n in range(3, 9)] + [dict(SHIPPED, payment_status="late")]
    nodes = {"s": node(**ORDER), **{str(i): node(**state) for i, state in enumerate(legal)}}
    edges = {"s": tuple(("Go", str(i)) for i in range(len(legal)))}
    output = reject(nodes, edges, ORDER, dict(ORDER, payment_status="late", items_in_cart=9))
    marked = [line.split()[0] for line in output.splitlines() if line.endswith("<- not allowed")]
    assert "late" in output and marked == ["items_in_cart"]


def test_a_broken_rule_marks_no_field():
    nodes = {"s": node(**ORDER), "a": node(**dict(ORDER, items_in_cart=3)), "r": node("Safe", **RESERVED)}
    output = reject(nodes, {"s": (("Add", "a"), ("Reserve", "r"))}, ORDER, RESERVED, required=("Safe",))
    assert "observation" in output.splitlines()[2] and "<-" not in output
    assert output.endswith("\n\n  Reserve leads to this state, but breaks Safe")


def test_a_wide_table_drops_the_legal_steps_that_do_not_fit():
    nodes = {"s": node(**ORDER), **{str(n): node(**dict(ORDER, items_in_cart=n)) for n in range(3, 9)}}
    edges = {"s": tuple(("AddManyItems", str(n)) for n in range(3, 9))}
    output = reject(nodes, edges, ORDER, dict(ORDER, items_in_cart=9))
    assert max(map(len, output.splitlines())) <= 80
    shown = output.splitlines()[2].count("allowed")
    assert 1 <= shown < 6 and f"\n  {6 - shown} more steps are allowed\n\n" in output


def test_the_closest_legal_steps_come_first():
    nodes = {"s": node(x=0, y=0), **{str(n): node(x=n, y=0) for n in range(1, 10)}}
    output = reject(nodes, {"s": tuple(("Go", str(n)) for n in range(1, 10))}, dict(x=0, y=0), dict(x=8, y=8))
    assert next(line for line in output.splitlines() if "<- allowed" in line).split()[:3] == ["Go", "8", "0"]


LEASE = {
    "s": node(holder="nobody", jobs=0), "a": node(holder="w1", jobs=0), "b": node(holder="w2", jobs=0),
    "c": node(holder="w1", jobs=1), "d": node(holder="nobody", jobs=1),
}
LEASE_EDGES = {
    "s": (("Acquire", "a"), ("Acquire", "b")), "a": (("Release", "s"), ("Work", "c")),
    "b": (("Release", "s"),), "c": (("Release", "d"),),
}


def lease(holder, jobs):
    return dict(holder=holder, jobs=jobs)


def hint(*rows, nodes=LEASE, edges=LEASE_EDGES, **options):
    """The lines below the table."""
    return reject(nodes, edges, *rows, **options).split("\n\n")[2:]


def test_a_call_that_does_two_steps_of_the_model():
    assert hint(lease("nobody", 0), lease("w1", 1)) == ["  The model needs 2 steps to get here: Acquire > Work"]


def test_a_call_that_changes_nothing():
    assert hint(lease("nobody", 0), lease("w1", 0), lease("w1", 0)) == [
        "  No observed value changed, but every step allowed here changes one"]
    # The same values would also be back after two steps.
    assert hint(lease("nobody", 0), lease("w1", 0), lease("nobody", 0), lease("nobody", 0)) == [
        "  No observed value changed, but every step allowed here changes one"]


def test_a_call_that_changes_nothing_where_the_model_stops():
    nodes, edges = {"s": node(x=0), "a": node(x=1)}, {"s": (("Go", "a"),)}
    assert hint(0, 1, 1, nodes=nodes, edges=edges) == ["  No observed value changed\n  The model allows no step here"]


def test_a_state_that_the_model_never_allows():
    assert hint(lease("nobody", 0), lease("w1", 5)) == ["  The model never allows this state"]


def test_a_state_that_the_model_cannot_get_to_any_more():
    assert hint(lease("nobody", 0), lease("w1", 0), lease("w1", 1), lease("w2", 0)) == [
        "  The model has this state, but cannot get to it from here"]


def test_a_start_that_the_model_reaches_later():
    assert hint(lease("w1", 1), lease("nobody", 1)) == [
        "  The model needs 2 steps from the start to get here: Acquire > Work"]
    assert hint(lease("w1", 0), lease("w1", 1)) == ["  The model needs 1 step from the start to get here: Acquire"]


def test_a_long_way_is_cut():
    nodes, edges = counter(12)
    assert hint(0, 12, nodes=nodes, edges=edges) == [
        "  The model needs 12 steps to get here: Add > Add > Add > Add > ..."]


def test_every_shortest_way_counts():
    nodes = {"s": node(x=0), "a": node(x=1), "b": node(x=2), "c": node(x=3), "d": node(x=4)}
    edges = {"s": (("Push", "a"), ("Pull", "b"), ("Lose", "d")), "a": (("Send", "c"), ("Drop", "s")),
             "b": (("Send", "c"),), "d": (("Find", "e"),)}
    nodes["e"] = node(x=5)
    assert hint(0, 3, nodes=nodes, edges=edges) == [
        "  The model needs 2 steps to get here: Pull or Push > Send"]


def test_a_way_never_breaks_a_required_rule():
    nodes = {"s": node(x=0), "a": node("Safe", x=1), "b": node(x=2)}
    edges = {"s": (("Break", "a"),), "a": (("Mend", "b"),)}
    assert hint(0, 2, nodes=nodes, edges=edges, required=("Safe",))[0].startswith(
        "  The model has this state, but cannot get to it from here")
    assert hint(0, 2, nodes=nodes, edges=edges)[0].startswith("  The model needs 2 steps")
    nodes, edges = {"s": node(x=0), "a": node("Safe", x=1), "b": node(x=2)}, {"a": (("Mend", "b"),)}
    assert hint(2, 0, nodes=nodes, edges=edges, initial=("s", "a"), required=("Safe",)) == [
        "  The model has this state, but cannot get to it from the start"]


def test_a_state_that_breaks_a_rule_somewhere_else_is_never_allowed():
    nodes = {"s": node(x=0), "a": node(x=1), "b": node("Safe", x=2)}
    edges = {"s": (("Go", "a"),), "a": (("Go", "b"),)}
    assert hint(0, 2, nodes=nodes, edges=edges, required=("Safe",)) == ["  The model never allows this state"]


def test_a_bounded_model_may_allow_a_state_that_tlc_did_not_see():
    assert hint(lease("nobody", 0), lease("w1", 5), bounds=["FewJobs"]) == [
        "  The model has no such state within its bounds\n"
        "  Bounds: FewJobs. TLC does not explore beyond them"]


def test_a_broken_rule_or_a_wrong_label_needs_no_way():
    nodes, edges = {"s": node(x=0), "a": node("Safe", x=1)}, {"s": (("Go", "a"),), "a": (("Back", "s"),)}
    assert hint(0, 1, nodes=nodes, edges=edges, required=("Safe",)) == [
        "  Go leads to this state, but breaks Safe\n  The model allows no step here"]


def test_values_that_look_alike_stay_apart():
    class Color(str, Enum):
        RED = "red"

    class Count(IntEnum):
        ONE = 1

    values = ["", "a b", "True", "3", Color.RED, Count.ONE, True, -3, "w1"]
    nodes = {"s": node(**{f"v{i}": value for i, value in enumerate(values)})}
    row = {f"v{i}": value for i, value in enumerate(values)}
    output = reject(nodes, {}, row, dict(row, v8="w2"))
    start = next(line for line in output.splitlines() if "start" in line)
    assert start.split("  ")[4:] and [cell.strip() for cell in start.split("  ") if cell.strip()][2:] == [
        "''", "'a b'", "'True'", "'3'", "red", "1", "True", "-3", "w1"]


def test_a_bound_that_may_be_the_reason_is_named():
    output = reject({"s": node(x=0)}, {}, 0, 1, bounds=["Small", "Growing"])
    assert output.endswith(text("  The model allows no step here",
                                "  Bounds: Small, Growing. TLC does not explore beyond them"))


def test_only_a_watched_method_names_its_observation():
    class Order:
        def pay(self):
            pass

        async def ship(self):
            pass

    order, recorder, recordings = Order(), Recorder(), []
    with recorder.execution(recordings.append):
        recorder.watch(order, "pay", lambda: {"x": 0})
        recorder.watch(order, "ship", lambda: {"x": 0})
        order.pay()
        asyncio.run(order.ship())
        with recorder.transaction(lambda: {"x": 0}):
            pass
        recorder.observe("paid", x=0)
    assert [origin.call for origin in recordings[0].origins] == [None, "pay", "ship", None, None]
