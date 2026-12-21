# Observe effects

Read the writer and its transaction manager. Watch only when return means the operation completed. For example, use a new SQLite connection after commit to read status, paid and shipped from the same row. Convert database flags to actual booleans. Never infer payment from status.

```python
@pytest.mark.tla("order")
def test_flow(tla, order):
    snapshot = lambda: read_committed(order.path)
    tla.watch(order, "pay", snapshot)
    tla.watch(order, "ship", snapshot)
    order.pay()
    order.ship()
    assert order.status == "shipped"
```

Watches do not identify source files. For a writer inventory, call
`tla.writer("retry.py")` with the actual project-relative path after the
test exercises that writer. Check the report's writers list. Two writers can
produce identical rows.

Both watches share one initial observation. Expect exactly three rows here. For explicit commits or rollbacks use `with tla.transaction(snapshot):` outside the transaction and avoid double observation. Await completion barriers. Use `python -m pytest -m tla --tla-report=report.json` only for synthetic data. The report contains the selected rows.
