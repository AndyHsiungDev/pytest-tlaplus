"""Opt-in wall-clock measurements for HotSpot and TLC 1.7.4."""

import os
import re
import subprocess
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from time import perf_counter_ns


@dataclass(frozen=True)
class Timing:
    jvm_ns: int
    before_search_ns: int
    search_ns: int
    total_ns: int


_runs = ContextVar[list[Timing] | None]("tlc_timings", default=None)


@contextmanager
def measure_tlc() -> Iterator[list[Timing]]:
    """Collect validated TLC process timings in the current context."""
    runs = []
    token = _runs.set(runs)
    try:
        yield runs
    finally:
        _runs.reset(token)


def _read(process):
    lines, starts, finishes = [], [], []
    for line in process.stdout:
        if line.startswith("Computing initial states..."):
            starts.append(perf_counter_ns())
        elif line.startswith(("Model checking completed.", "Error: Invariant ")):
            finishes.append(perf_counter_ns())
        lines.append(line)
    return process.wait(), "".join(lines), starts, finishes


def _timed_run(command, *, cwd, timeout):
    command = [command[0], "-Xlog:startuptime", *command[1:]]
    # Read continuously to timestamp the search boundaries. The calling thread
    # still owns the deadline even if TLC hangs without emitting another line.
    with ThreadPoolExecutor(max_workers=1) as pool:
        start = perf_counter_ns()
        with subprocess.Popen(command, cwd=cwd, env=os.environ.copy(), stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, text=True) as process:
            try:
                status, output, starts, finishes = pool.submit(_read, process).result(timeout)
            except TimeoutError as exc:
                process.kill()
                raise subprocess.TimeoutExpired(command, timeout) from exc
            except BaseException:
                process.kill()
                raise
        end = perf_counter_ns()
    result = subprocess.CompletedProcess(command, status, output)
    vm = re.findall(r"^.*\[startuptime\] Create VM, ([0-9]+\.[0-9]+) secs$", output, re.M)
    if len(vm) != 1 or len(starts) != 1 or len(finishes) != 1:
        return result, None
    jvm = round(float(vm[0]) * 1_000_000_000)
    if not 0 < jvm <= starts[0] - start or finishes[0] <= starts[0]:
        return result, None
    return result, Timing(jvm, starts[0] - start, finishes[0] - starts[0], end - start)
