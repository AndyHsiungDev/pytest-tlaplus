import subprocess
import sys
from time import monotonic

import pytest

from pytest_tlaplus.timing import _timed_run

HANG = "import sys, time; sys.stdout.buffer.write({}); sys.stdout.flush(); time.sleep(60)"


def timed(source, tmp_path, timeout):
    return _timed_run([sys.executable, "-c", source], cwd=tmp_path, timeout=timeout)


@pytest.mark.parametrize(("output", "timeout", "error"), [
    (b"", 0.5, subprocess.TimeoutExpired), (b"\xff" * 100_000, 30, UnicodeDecodeError),
])
def test_a_failed_measurement_does_not_leave_the_process_running(tmp_path, output, timeout, error):
    source = HANG.format(f"{output[:1]!r} * {len(output)}")
    start = monotonic()
    with pytest.raises(error):
        timed(source, tmp_path, timeout)
    assert monotonic() - start < 30


def test_a_jvm_that_started_after_its_own_search_is_not_a_measurement(tmp_path):
    lines = ["[startuptime] Create VM, 999.0 secs", "Computing initial states...", "Model checking completed."]
    result, measurement = timed(f"print({chr(10).join(lines)!r})", tmp_path, 30)
    assert result.returncode == 0 and result.stdout.splitlines() == lines
    assert measurement is None
