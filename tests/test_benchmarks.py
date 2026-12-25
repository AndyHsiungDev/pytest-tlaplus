import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tests.test_models import run

BENCHMARKS = Path(__file__).parents[1] / "benchmarks"


def _env(tmp_path, **settings):
    return dict(os.environ, BENCH_OUT=str(tmp_path), **settings)


def _records(tmp_path):
    return [json.loads(line) for line in (tmp_path / "tests-main.jsonl").read_text().splitlines()]


@pytest.mark.parametrize("mode", ["plain", "tla"])
def test_suite_passes_and_records_every_test(tmp_path, mode):
    env = _env(tmp_path, BENCH_TESTS="3", BENCH_SIZE="small", BENCH_MODE=mode)
    assert "3 passed" in run(BENCHMARKS / "suite", env=env)
    records = _records(tmp_path)
    assert [r["call_outcome"] for r in records] == ["passed"] * 3
    launches = sum(len(r["tlc"]) for r in records)
    assert launches == 0 if mode == "plain" else launches >= 1


def test_suite_rejects_an_order_approved_too_early(tmp_path):
    suite = tmp_path / "suite"
    shutil.copytree(BENCHMARKS / "suite", suite)
    app = suite / "procurement.py"
    app.write_text(app.read_text().replace("self.approvals == self.limits.required", "True"))
    # Seed 0 adds a line, submits and approves once. The medium profile requires two approvals.
    output = run(suite, ok=False, env=_env(tmp_path, BENCH_TESTS="1", BENCH_SIZE="medium"))
    assert "no matching TLA+ path at observation 4" in output


def test_runner_reports_valid_runs(tmp_path):
    pytest.importorskip("psutil")
    result = subprocess.run(
        [sys.executable, str(BENCHMARKS / "run.py"), "--tests", "2", "--sizes", "small",
         "--workers", "0", "--out", str(tmp_path)],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    assert result.returncode == 0, result.stdout
    folder, = tmp_path.iterdir()
    runs = json.loads((folder / "results.json").read_text())["runs"]
    assert [(r["mode"], r["valid"]) for r in runs] == [("plain", True), ("tla", True)]
    assert "## Trace-check overhead" in (folder / "summary.md").read_text()
