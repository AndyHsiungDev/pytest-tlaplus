"""Suite shape, read from the environment so every xdist worker collects the same items."""

import os
import re
from pathlib import Path

from procurement import Limits

MODELS = Path(__file__).with_name("models")
TESTS = int(os.environ.get("BENCH_TESTS", "100"))
STEPS = int(os.environ.get("BENCH_STEPS", "40"))
SIZE = os.environ.get("BENCH_SIZE", "medium")
MODE = os.environ.get("BENCH_MODE", "tla")
CONFIG = MODELS / f"Procurement-{SIZE}.cfg"

if MODE not in ("tla", "plain"):
    raise ValueError(f"BENCH_MODE must be 'tla' or 'plain', got {MODE!r}")
if not CONFIG.is_file():
    raise ValueError(f"No size profile {CONFIG.name}")


def limits() -> Limits:
    values = dict(re.findall(r"CONSTANT (\w+) = (\d+)", CONFIG.read_text()))
    return Limits(int(values["MaxLines"]), int(values["Quantity"]), int(values["Required"]))
