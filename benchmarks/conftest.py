"""Settings that every benchmark shares."""

import subprocess


def pytest_benchmark_update_machine_info(machine_info):
    # pytest-benchmark warns when it compares runs from different machines. Another JVM or
    # other JVM options change the results just as much.
    java = subprocess.run(["java", "-version"], capture_output=True, text=True, check=True)
    machine_info["java"] = java.stderr.splitlines()
