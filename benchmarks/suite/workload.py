"""Seeded walks through a purchase order. A model profile sets the bounds of both the
application and the model."""

import random
import re
from collections.abc import Iterator
from pathlib import Path

from procurement import Limits, PurchaseOrder

MODELS = Path(__file__).with_name("models")
STEPS = 40


def config(profile: str) -> Path:
    return MODELS / f"Procurement-{profile}.cfg"


def new_order(profile: str) -> PurchaseOrder:
    values = dict(re.findall(r"CONSTANT (\w+) = (\d+)", config(profile).read_text()))
    return PurchaseOrder(Limits(int(values["MaxLines"]), int(values["Quantity"]), int(values["Required"])))


def walk(order: PurchaseOrder, seed: int) -> Iterator[str]:
    """
    Performs up to 40 enabled operations and yields the name of each one after it ran. It
    mostly moves forward, so that long walks reach receipts and billing.
    """
    rng = random.Random(seed)
    for _ in range(STEPS):
        options = order.available()
        if not options:
            return
        forward = [o for o in options if o not in ("cancel", "remove_line", "reject")]
        operation = rng.choice(forward if forward and rng.random() < 0.9 else options)
        getattr(order, operation)()
        yield operation
