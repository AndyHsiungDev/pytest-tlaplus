"""CPU time and memory of a command and every process that it starts."""

import os
import subprocess
import time
from contextlib import suppress

import psutil


def _resident(root: psutil.Process) -> int:
    total = 0
    # Any of these processes can end at any moment.
    with suppress(psutil.Error):
        for process in [root, *root.children(recursive=True)]:
            with suppress(psutil.Error):
                total += process.memory_info().rss
    return total


def measure(command: list[str], *, interval: float = 0.02, **options) -> dict[str, float]:
    """
    Runs the command and returns the CPU seconds and the peak memory in MB of its process
    tree. Memory is the largest sampled sum, so it can miss short peaks and counts shared
    pages once for each process.

    Raises
        CalledProcessError: the command failed.
    """
    before = os.times()
    process = psutil.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **options)
    peak = 0
    while process.poll() is None:
        peak = max(peak, _resident(process))
        time.sleep(interval)
    if process.returncode:
        raise subprocess.CalledProcessError(process.returncode, command)
    after = os.times()
    cpu = (after.children_user - before.children_user) + (after.children_system - before.children_system)
    return dict(cpu_s=round(cpu, 2), peak_memory_mb=round(peak / 2**20))
