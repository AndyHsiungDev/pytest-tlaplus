def test_shipping(order):
    order.pay()
    order.ship()
    assert order.status == "shipped"
