"""Identify the code of this plugin that a process has loaded."""

import secrets
from hashlib import sha256
from pathlib import Path


def _digest() -> str | None:
    try:
        sources = [path.read_bytes() for path in sorted(Path(__file__).parent.glob("*.py"))]
    except OSError:
        return None
    return sha256(b"".join(sources)).hexdigest() if sources else None


_FIRST = _digest()


def identity() -> str:
    """
    Names the code that was loaded since this module was. If an upgrade replaced a file
    meanwhile, or if the files cannot be read, the name is one that no other process has.
    """
    return _FIRST if _FIRST and _digest() == _FIRST else secrets.token_hex()
