# Challenge the layers separately

First run a healthy case. For a retry, first verify the interrupted attempt rolled back and restore its patch before injecting the retry fault. On a fresh instance use pytest monkeypatch to suppress only the payment write, retaining the status change. Run exactly the same operations and assertions. Confirm that the trace fails with `TraceMismatch` at observation 2 and that a separate read shows the missing payment. Use an explicit opt-in for a deliberately failing run or assert the exact verdict in a subprocess test. Keep ordinary pytest green. A generic xfail cannot establish the reason.

In another run leave the writer intact, hide the paid flag only in the observer and verify independently that payment persisted. Attribute this rejection to the observer. Never count a ToolError, invalid snapshot, failed assertion or unrelated exception. Restore state and rerun all controls.
