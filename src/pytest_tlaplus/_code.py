"""Identify the code of this plugin that a process has loaded."""

import secrets
from functools import cache
from hashlib import sha256
from pathlib import Path


def _digest() -> str | None:
    # The files stand for the code. Python can run older bytecode if a file changes twice
    # within a second and keeps its size, but installing another version does not do that.
    try:
        sources = [path.read_bytes() for path in sorted(Path(__file__).parent.glob("*.py"))]
    except OSError:
        return None
    return sha256(b"".join(sources)).hexdigest() if sources else None


_FIRST = _digest()


@cache
def identity() -> str:
    """
    Names the code that was loaded after this module and before the first call. If an upgrade
    replaced a file meanwhile, or if the files cannot be read, no other process has this name.
    """
    return _FIRST if _FIRST and _digest() == _FIRST else secrets.token_hex()
