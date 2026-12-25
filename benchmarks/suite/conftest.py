"""Record per-test phase durations and TLC launch timings for benchmarks/run.py."""

import json
import os
from dataclasses import asdict
from pathlib import Path
from time import perf_counter_ns

import pytest

from pytest_tlaplus.timing import measure_tlc

_OUT = os.environ.get("BENCH_OUT")
_records: dict[str, dict] = {}


def _record(nodeid: str) -> dict:
    return _records.setdefault(nodeid, {"nodeid": nodeid, "tlc": []})


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_call(item):
    # Outermost wrapper, so the trace check that pytest-tlaplus runs after the
    # body is inside both the timer and the TLC measurement context.
    with measure_tlc() as runs:
        start = perf_counter_ns()
        try:
            return (yield)
        finally:
            record = _record(item.nodeid)
            record["call_ns"] = perf_counter_ns() - start
            record["tlc"] = [asdict(run) for run in runs]


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_protocol(item, nextitem):
    start = perf_counter_ns()
    try:
        return (yield)
    finally:
        _record(item.nodeid)["total_ns"] = perf_counter_ns() - start


def pytest_runtest_logreport(report):
    record = _record(report.nodeid)
    record[f"{report.when}_outcome"] = report.outcome


def pytest_sessionfinish(session):
    if not _OUT:
        return
    # An outer xdist run exports PYTEST_XDIST_WORKER to this process as well.
    worker = getattr(session.config, "workerinput", {}).get("workerid", "main")
    path = Path(_OUT) / f"tests-{worker}.jsonl"
    with path.open("w") as stream:
        for record in _records.values():
            stream.write(json.dumps(record) + "\n")
