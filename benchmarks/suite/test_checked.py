"""The same walks, with every operation watched and checked against the model."""

import pytest
from contracts import contract
from procurement import OPERATIONS
from workload import walk


def pytest_generate_tests(metafunc):
    # The marker needs its contract at collection, before a fixture could read the profile.
    mark = pytest.mark.tla(contract(metafunc.config.getoption("profile")))
    metafunc.parametrize("seed", [
        pytest.param(seed, marks=mark) for seed in range(metafunc.config.getoption("walks"))
    ])


def test_walk(order, tla, seed):
    for operation in OPERATIONS:
        tla.watch(order, operation, order.snapshot)
    for _ in walk(order, seed):
        assert order.billed <= order.received <= order.ordered
