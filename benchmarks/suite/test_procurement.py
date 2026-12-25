import random

import pytest
from procurement import OPERATIONS, PurchaseOrder
from settings import CONFIG, MODE, MODELS, STEPS, TESTS, limits

from pytest_tlaplus import Contract

procurement = Contract(
    MODELS / "Procurement.tla",
    fields=("status", "lines", "approvals", "received", "billed"),
    config=CONFIG,
    timeout=300,
)
# Plain mode runs the same bodies without trace checks to give the baseline.
pytestmark = [pytest.mark.tla(procurement)] if MODE == "tla" else []


@pytest.fixture
def order(request):
    po = PurchaseOrder(limits())
    if MODE == "tla":
        tla = request.getfixturevalue("tla")
        for name in OPERATIONS:
            tla.watch(po, name, po.snapshot)
    return po


@pytest.mark.parametrize("seed", range(TESTS))
def test_purchase_order_walk(order, seed):
    rng = random.Random(seed)
    for _ in range(STEPS):
        options = order.available()
        if not options:
            break
        # Prefer forward progress so long walks reach receipt and billing states.
        forward = [o for o in options if o not in ("cancel", "remove_line", "reject")]
        getattr(order, rng.choice(forward if forward and rng.random() < 0.9 else options))()
    assert order.billed <= order.received <= order.ordered
