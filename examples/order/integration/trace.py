import os
import sqlite3
from contextlib import closing

import pytest


def committed(order):
    with closing(sqlite3.connect(order.path)) as db:
        status, paid, shipped = db.execute("SELECT status, paid, shipped FROM orders").fetchone()
    return dict(status=status, paid=bool(paid), shipped=bool(shipped))


def exercise(tla, order, monkeypatch, writer, source):
    fault = os.environ.get("ORDER_FAULT")
    if fault == "implementation":
        monkeypatch.setattr(order, "record_payment", lambda db: None)

    def snapshot():
        row = committed(order)
        if fault == "observer":
            row["paid"] = False
        return row

    tla.watch(writer, "pay", snapshot)
    tla.watch(order, "ship", snapshot)
    writer.pay()
    tla.writer(source)
    order.ship()
    assert order.status == "shipped"
    if fault:
        # A missing write and a lying observer produce the same trace.
        assert committed(order)["paid"] is (fault == "observer")


@pytest.mark.tla("order")
def test_payment(tla, order, monkeypatch):
    exercise(tla, order, monkeypatch, order, "order.py")
