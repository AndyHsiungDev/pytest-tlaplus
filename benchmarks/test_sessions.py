"""Time whole pytest sessions. Each group runs the same walks without trace checks, with
checks that have to build the model's graph first, and with checks that find the graph of an
earlier session. The table shows what the checks add."""

import os
import re
import subprocess
import sys
from functools import partial
from pathlib import Path

import pytest
from resources import measure

SUITE = Path(__file__).with_name("suite")
# The number of walks varies on one model only. A check that finds its graph takes the same time on each.
SIZES = [("medium", 300), ("large", 100), ("large", 300), ("large", 500), ("xlarge", 300)]


def run(command: list[str], *, walks: int, **options) -> None:
    """
    Runs one session to its end.

    Raises
        AssertionError: a walk failed or did not run, so the time would mean nothing.
    """
    result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, **options)
    passed = re.search(rf"^{walks} passed in ", result.stdout, re.M)
    assert passed and result.returncode == 0, result.stdout


@pytest.mark.parametrize("workers", ["0", "auto"], ids=["serial", "xdist"])
@pytest.mark.parametrize(("profile", "walks"), SIZES)
@pytest.mark.parametrize("kind", ["plain", "first", "repeated"])
def test_session(benchmark, tmp_path_factory, kind, profile, walks, workers):
    benchmark.group = f"{walks} walks, {profile}, {'serial' if workers == '0' else 'xdist'}"
    plugins = ["-p", "xdist", "-n", workers] if workers != "0" else []
    if kind != "plain":
        plugins += ["-p", "pytest_tlaplus"]
    module = "test_plain.py" if kind == "plain" else "test_checked.py"
    # Only the plugins named here may load, whatever else is installed or set for this session.
    env = {name: value for name, value in os.environ.items() if not name.startswith("PYTEST_")}
    options = dict(cwd=SUITE, env=dict(env, PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"))
    earlier = tmp_path_factory.mktemp("cache")

    def session(execute):
        cache = tmp_path_factory.mktemp("cache") if kind == "first" else earlier
        return execute([sys.executable, "-m", "pytest", "-q", *plugins, module, f"--profile={profile}",
                        f"--walks={walks}", "-o", f"cache_dir={cache}"], **options)

    complete = partial(run, walks=walks)
    if kind == "repeated":
        session(complete)
    benchmark(session, complete)
    benchmark.extra_info.update(session(measure))
