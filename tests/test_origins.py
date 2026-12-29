"""Which line of the test an observation came from."""

import asyncio
import inspect
import linecache
import sys
import threading
from contextlib import contextmanager

import pytest

from pytest_tlaplus._recorder import Recorder
from tests.gate import gate

pytest_plugins = ["pytester"]


class Order:
    def pay(self):
        pass

    def checkout(self):
        self.pay()

    async def ship(self):
        pass


@pytest.fixture
def order():
    return Order()


@contextmanager
def recorded(files=((__name__, "test_order.py"),)):
    """Yields a recorder and a list that gets the source of the lines of each observation."""
    def read(recording):
        for origin in recording.origins:
            numbers = [int(line.removeprefix("test_order.py:")) for line in origin.lines]
            sources.append([linecache.getline(__file__, number).strip() for number in numbers])

    sources, recorder = [], Recorder(dict(files))
    with recorder.execution(read):
        yield recorder, sources


def test_each_way_to_observe_has_the_line_of_the_test(order):
    with recorded() as (tla, sources):
        tla.watch(order, "pay", dict)
        order.pay()
        order.checkout()
        tla.observe(x=1)
        with tla.transaction(dict):
            pass
    assert sources == [['tla.watch(order, "pay", dict)'], ["order.pay()"], ["order.checkout()", "self.pay()"],
                       ["tla.observe(x=1)"], ["with tla.transaction(dict):"]]


def test_a_helper_in_the_test_file_adds_the_line_that_makes_the_call(order):
    def pay_twice():
        for _ in range(2):
            order.pay()

    with recorded() as (tla, sources):
        tla.watch(order, "pay", dict)
        pay_twice()
    assert sources[1:] == [["pay_twice()", "order.pay()"]] * 2


def test_an_awaited_call_has_the_line_of_the_test(order):
    async def main():
        await asyncio.sleep(0)
        await order.ship()

    with recorded() as (tla, sources):
        tla.watch(order, "ship", dict)
        asyncio.run(main())
    assert sources[1:] == [["await order.ship()"]]


@pytest.mark.skipif(sys.version_info < (3, 12), reason="A coroutine function cannot be marked")
def test_a_call_that_runs_in_a_task_has_the_line_that_made_it(order):
    async def main():
        await asyncio.gather(
            asyncio.create_task(order.ship()),
            order.ship(),
        )

    with recorded() as (tla, sources):
        tla.watch(order, "ship", dict)
        asyncio.run(main())
    assert sources[1:] == [["asyncio.create_task(order.ship()),"], ["order.ship(),"]]


def test_a_watched_coroutine_function_stays_one(order):
    with recorded() as (tla, sources):
        for _ in range(2):
            tla.watch(order, "ship", dict)
        assert inspect.iscoroutinefunction(order.ship) and asyncio.iscoroutine(call := order.ship())
        # A warning about a call that was never awaited uses this name.
        assert call.__qualname__ == "Order.ship"
        call.close()
        assert len(tla._current.rows) == 1
        asyncio.run(order.ship())
    assert len(sources) == 3


def test_a_library_between_two_lines_of_the_test_ends_the_search():
    @contextmanager
    def session(tla):
        tla.observe(x=0)
        yield

    with recorded() as (tla, sources):
        with session(tla):
            tla.observe(x=1)
    assert sources == [["tla.observe(x=0)"], ["tla.observe(x=1)"]]


def test_a_thread_that_runs_only_the_application_has_no_line(order):
    with recorded() as (tla, sources):
        tla.watch(order, "pay", dict)
        thread = threading.Thread(target=order.pay)
        thread.start()
        thread.join()
    assert sources[1:] == [[]]


def test_a_recorder_that_knows_no_test_file_has_no_lines():
    with recorded(files=()) as (tla, sources):
        tla.observe(x=0)
    assert sources == [[]]


def test_a_failure_shows_the_line_of_the_rejected_call(pytester):
    pytest.importorskip("hypothesis")
    gate(pytester.path)
    pytester.mkdir("suite")
    pytester.path.joinpath("suite/base.py").write_text("""
class Checks:
    def test_inherited(self, tla):
        tla.observe(visits=0)
        tla.observe(visits=7)
""")
    source = """
import pytest
from hypothesis import HealthCheck, given, settings, strategies as st
from pathlib import Path
from pytest_tlaplus import Contract
from suite.base import Checks

MODEL = Contract(Path("Gate.tla"), ("visits",), config=Path("Gate.cfg"))
pytestmark = pytest.mark.tla(MODEL)

def enter(tla, visits):
    tla.observe(visits=visits)

def test_plain(tla):
    for visits in (0, 1):
        tla.observe(visits=visits)
    tla.observe(visits=5)

def test_helper(tla):
    enter(tla, 0)
    enter(tla, 5)

def test_late(request):
    tla = request.getfixturevalue("tla")
    tla.observe(visits=0)
    tla.observe(visits=6)

@settings(database=None, deadline=None, suppress_health_check=list(HealthCheck))
@given(st.just(8))
def test_generated(tla, visits):
    tla.observe(visits=0)
    tla.observe(visits=visits)

def test_body(tla):
    tla.observe(visits=0)
    tla.observe(visits=9)
    raise RuntimeError("the application failed")

class TestShared(Checks):
    pass
"""
    pytester.path.joinpath("suite/test_gate.py").write_text(source)
    pytester.path.joinpath("suite/__init__.py").touch()

    def number(text, source=source):
        return source.splitlines().index(text) + 1

    result = pytester.runpytest_subprocess("-q", "-p", "no:randomly")
    result.assert_outcomes(failed=6)
    found = [line.removeprefix("E").strip() for line in result.outlines if "Recorded at" in line]
    path = "suite/test_gate.py"
    assert set(found) == {
        f"Recorded at {path}:{number('    tla.observe(visits=5)')}",
        f"Recorded at {path}:{number('    enter(tla, 5)')}, through line {number('    tla.observe(visits=visits)')}",
        f"Recorded at {path}:{number('    tla.observe(visits=6)')}",
        f"Recorded at {path}:{len(source[:source.index('def test_generated')].splitlines()) + 3}",
        f"Recorded at {path}:{number('    tla.observe(visits=9)')}",
        "Recorded at suite/base.py:5",
    }
