import pytest
from order import Order


@pytest.fixture
def order(tmp_path):
    return Order(tmp_path / "order.sqlite")
