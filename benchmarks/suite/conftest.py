"""Options that size the workload."""

import pytest
from workload import new_order


def pytest_addoption(parser):
    group = parser.getgroup("procurement")
    group.addoption("--profile", choices=("small", "medium", "large", "xlarge"), default="medium",
                    help="Bounds of the application and its model")
    group.addoption("--walks", type=int, default=100, metavar="N", help="Run N tests, one seeded walk each")


@pytest.fixture
def order(pytestconfig):
    return new_order(pytestconfig.getoption("profile"))
