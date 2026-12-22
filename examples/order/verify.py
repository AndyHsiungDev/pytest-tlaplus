"""Run against an installed wheel. All changes and TLC products stay in the copy."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent


def verify(root):
    def run(*command, cwd=root, status=0, **env):
        result = subprocess.run(command, cwd=cwd, env={**os.environ, **env},
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        if result.returncode != status:
            raise AssertionError(f"{command} exited {result.returncode}\n{result.stdout}")
        return result.stdout

    pytest = [sys.executable, "-m", "pytest", "-q", "-W", "error"]
    specs = root / "specs"
    cfg = specs / "Order.cfg"
    original = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    assert "1 passed" in run(*pytest, TLA2TOOLS_JAR="")
    tlc = ["java", "-cp", os.environ["TLA2TOOLS_JAR"], "tlc2.TLC", "-config", cfg.name, "Order"]
    assert "3 distinct states found" in run(*tlc, cwd=specs)
    run("pytest-tlaplus", "init", "--model", "specs/Order.tla")
    run("pytest-tlaplus", "doctor")
    assert "1 passed" in run(*pytest, "--tla-model-check")
    cfg.write_text(cfg.read_text().replace("PaymentBeforeShipping", "NeverShip"))
    for output in (run(*tlc, cwd=specs, status=12), run(*pytest, "--tla-model-check", status=1)):
        assert "Invariant NeverShip is violated" in output and "State 3" in output
    cfg.write_text(original[cfg].decode().split("\n", 1)[1])
    assert "InitialStatus is not assigned" in run(*tlc, cwd=specs, status=151)
    unresolved = run(*pytest, "--tla-model-check", status=1)
    assert "ToolError" in unresolved and "InitialStatus" in unresolved
    cfg.write_bytes(original[cfg])
    print("Original test passed. TLC and pytest agreed on three states and NeverShip at state 3.")

    with (root / "pytest-tlaplus.toml").open("a") as file:
        file.write((HERE / "integration/trace.toml").read_text())
    shutil.copy(HERE / "integration/trace.py", root / "tests/test_trace.py")
    run("pytest-tlaplus", "doctor")

    def replay(count):
        assert f"{count} passed" in run(*pytest, "--tla-report=report.json")
        records = json.loads((root / "report.json").read_text())["evidence"]
        assert len(records) == count - 1
        for record in records.values():
            assert record["rows"] == [
                dict(status="new", paid=False, shipped=False),
                dict(status="paid", paid=True, shipped=False),
                dict(status="shipped", paid=True, shipped=True),
            ]
        for fault in ("implementation", "observer"):
            output = run(*pytest, "-m", "tla", status=1, ORDER_FAULT=fault)
            assert output.count("TraceMismatch: Order: no matching TLA+ path at observation 2") >= count - 1
            assert f"{count - 1} failed" in output
            print(f"{fault} challenge rejected at observation 2 for {count - 1} writer(s)")
        return records

    replay(2)
    assert all(p.read_bytes() == data for p, data in original.items())
    shutil.copy(HERE / "maintenance/retry.py", root)
    previous = replay(2)
    assert not any("retry.py" in r["writers"] for r in previous.values())
    print("Previous cases still pass but have no witness for retry.py.")
    shutil.copy(HERE / "maintenance/retry_trace.py", root / "tests/test_retry.py")
    witnesses = replay(3)
    assert {file for r in witnesses.values() for file in r["writers"]} == {"order.py", "retry.py"}
    assert all(p.read_bytes() == data for p, data in original.items())
    shutil.copy(HERE / "integration/repay.py", root / "tests/repay.py")
    output = run(*pytest, "tests/repay.py", status=1)
    assert "TraceMismatch: Order: no matching TLA+ path at observation 4" in output
    print("Known disagreement reproduced at observation 4 when paying after shipment.")
    print("Both writers witnessed. Only committed fields on these schedules were checked.")


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        verify(shutil.copytree(HERE / "project", Path(tmp) / "order"))
