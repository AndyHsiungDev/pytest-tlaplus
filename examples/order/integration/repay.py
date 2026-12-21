"""A known application/model disagreement, run separately as a negative control."""

import pytest
from test_trace import committed


@pytest.mark.tla("order")
def test_pay_after_shipping(tla, order):
    def snapshot():
        return committed(order)

    tla.watch(order, "pay", snapshot)
    tla.watch(order, "ship", snapshot)
    order.pay()
    order.ship()
    assert order.status == "shipped"
    order.pay()
