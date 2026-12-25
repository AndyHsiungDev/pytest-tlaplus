"""The baseline. The walks run without trace checks."""

from workload import walk


def pytest_generate_tests(metafunc):
    metafunc.parametrize("seed", range(metafunc.config.getoption("walks")))


def test_walk(order, seed):
    for _ in walk(order, seed):
        assert order.billed <= order.received <= order.ordered
