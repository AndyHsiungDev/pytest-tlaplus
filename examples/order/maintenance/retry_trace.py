import pytest

from retry import Retry
from test_trace import committed, exercise


@pytest.mark.tla("order")
def test_retry_payment(tla, order, monkeypatch):
    # The failed attempt rolls back. The trace begins at the next committed state.
    write = order.record_payment

    def interrupt(db):
        write(db)
        raise ConnectionError("lost connection")

    with monkeypatch.context() as patch:
        patch.setattr(order, "record_payment", interrupt)
        with pytest.raises(ConnectionError, match="lost connection"):
            order.pay()
    assert committed(order) == dict(status="new", paid=False, shipped=False)
    exercise(tla, order, monkeypatch, Retry(order), "retry.py")
