import sqlite3
from contextlib import closing


class Order:
    def __init__(self, path):
        self.path = path
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE orders (status TEXT, paid INTEGER, shipped INTEGER)")
            db.execute("INSERT INTO orders VALUES ('new', 0, 0)")

    def record_payment(self, db):
        db.execute("UPDATE orders SET paid = 1")

    def pay(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            self.record_payment(db)
            db.execute("UPDATE orders SET status = 'paid'")

    def ship(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE orders SET shipped = 1, status = 'shipped' WHERE status = 'paid'")

    @property
    def status(self):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute("SELECT status FROM orders").fetchone()[0]
