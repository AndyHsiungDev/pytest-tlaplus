"""A benchmark of trace checks means nothing if its workload is not really checked."""

import shutil
from pathlib import Path

import pytest

from tests.test_models import run

SUITE = Path(__file__).parents[1] / "benchmarks/suite"


@pytest.mark.parametrize("module", ["test_plain.py", "test_checked.py"])
def test_every_walk_follows_the_model(module):
    assert "5 passed" in run(SUITE, module, "--profile=small", "--walks=5", "-p", "no:cacheprovider")


def test_only_the_checked_walk_notices_an_order_approved_too_early(tmp_path):
    suite = tmp_path / "suite"
    shutil.copytree(SUITE, suite)
    app = suite / "procurement.py"
    app.write_text(app.read_text().replace("self.approvals == self.limits.required", "True"))
    assert "1 passed" in run(suite, "test_plain.py", "--walks=1")
    # Seed 0 adds a line, submits and approves once. The medium profile requires two approvals.
    output = run(suite, "test_checked.py", "--walks=1", ok=False)
    assert "Procurement does not allow approve() at observation 4, after" in output
