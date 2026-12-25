"""Time single trace checks in this process, on a walk of 41 observations."""

import pytest
from contracts import contract
from workload import new_order, walk

from pytest_tlaplus.timing import measure_tlc

PROFILES = ["medium", "large", "xlarge"]


@pytest.fixture
def rows(profile):
    order = new_order(profile)
    rows = [order.snapshot(), *(order.snapshot() for _ in walk(order, seed=5))]
    assert len(rows) == 41
    return rows


@pytest.mark.benchmark(group="first check")
@pytest.mark.parametrize("profile", PROFILES)
def test_first_check(benchmark, profile, rows):
    """Outside a marked test nothing is reused, so each check builds the graph."""
    check = contract(profile).check
    benchmark(check, rows)
    with measure_tlc() as runs:
        check(rows)
    assert len(runs) == 1, "This check did not build a graph"
    benchmark.extra_info["tlc_ms"] = round(runs[0].total_ns / 1e6)


@pytest.mark.benchmark(group="later check")
@pytest.mark.parametrize("profile", [pytest.param(p, marks=pytest.mark.tla(contract(p))) for p in PROFILES])
def test_later_check(benchmark, tla, profile, rows):
    """A marked test shares the graph of its session."""
    for row in rows:
        tla.observe(**row)
    check = contract(profile).check
    check(rows)
    with measure_tlc() as runs:
        check(rows)
    assert not runs, "This environment rules out graph reuse. See 'When TLC runs for every check' in docs/runtime.md"
    benchmark(check, rows)
