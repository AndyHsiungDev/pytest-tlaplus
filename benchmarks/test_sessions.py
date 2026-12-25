"""Time whole pytest sessions. Each group holds a plain and a checked session of the same
walks, so the table shows what the trace checks add."""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from resources import measure

SUITE = Path(__file__).with_name("suite")
WALKS = 300


def run(command: list[str], **options) -> None:
    """
    Runs one session to its end.

    Raises
        AssertionError: a walk failed or did not run, so the time would mean nothing.
    """
    result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, **options)
    passed = re.search(rf"^{WALKS} passed in ", result.stdout, re.M)
    assert passed and result.returncode == 0, result.stdout


@pytest.mark.parametrize("workers", ["0", "auto"], ids=["serial", "xdist"])
@pytest.mark.parametrize("profile", ["medium", "large", "xlarge"])
@pytest.mark.parametrize("kind", ["plain", "checked"])
def test_session(benchmark, kind, profile, workers):
    benchmark.group = f"{WALKS} walks, {profile}, {'serial' if workers == '0' else 'xdist'}"
    plugins = ["-p", "xdist", "-n", workers] if workers != "0" else []
    if kind == "checked":
        plugins += ["-p", "pytest_tlaplus"]
    command = [sys.executable, "-m", "pytest", "-q", *plugins,
               f"test_{kind}.py", f"--profile={profile}", f"--walks={WALKS}"]
    # Only the plugins named here may load, whatever else is installed or set for this session.
    env = {name: value for name, value in os.environ.items() if not name.startswith("PYTEST_")}
    options = dict(cwd=SUITE, env=dict(env, PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"))

    benchmark(run, command, **options)
    benchmark.extra_info.update(measure(command, **options))
