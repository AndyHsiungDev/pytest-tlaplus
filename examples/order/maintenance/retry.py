"""A worker can now finish an order whose first payment attempt never committed."""

import sqlite3
from contextlib import closing


class Retry:
    def __init__(self, order):
        self.order = order

    def pay(self):
        with closing(sqlite3.connect(self.order.path)) as db, db:
            if db.execute("SELECT paid FROM orders").fetchone()[0]:
                return
            self.order.record_payment(db)
            db.execute("UPDATE orders SET status = 'paid'")
