"""Keep TLC's dumps in a directory, for other xdist workers and later sessions."""

import hmac
import json
import os
import time
import zlib
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from functools import cache
from hashlib import sha256
from pathlib import Path
from tempfile import mkstemp
from typing import IO

from ._graph import Dump
from ._tlc import Search

try:
    from fcntl import LOCK_EX, LOCK_NB, LOCK_SH, flock
except ImportError:
    # On Windows no process waits for another, so each one builds the graphs that it needs.
    flock = None

_SUMMARY = ("initial", "generated_initial", "depth", "generated", "distinct", "dependencies")
_SEAL = sha256().digest_size


@cache
def _plugin() -> str:
    """Identifies the code that runs TLC and reads its dumps."""
    digest = sha256()
    for path in sorted(Path(__file__).parent.glob("*.py")):
        digest.update(path.read_bytes())
    return digest.hexdigest()


class Store:
    """
    Dumps by the inputs that shaped them, in the directory that `directory` creates and
    returns. A damaged record counts as absent, and a directory that cannot be used holds
    nothing. The secret `run` marks the records of one pytest run. With `own`, no other
    record counts. The oldest records go first once they need more than `capacity` bytes.
    """

    def __init__(self, directory: Callable[[], Path], run: bytes, *, own: bool = False,
                 capacity: int = 256 * 2**20):
        self._directory = directory
        self._run = run
        self._own = own
        self._capacity = capacity
        self._turns: set[tuple] = set()

    def _path(self, key: tuple) -> Path:
        # A digest, because the key holds environment variables that can contain secrets.
        return self._directory() / sha256(f"{_plugin()} {key}".encode()).hexdigest()

    def _seal(self, body: bytes) -> bytes:
        return hmac.digest(self._run, b"TLC dump" + body, "sha256")

    def read(self, key: tuple) -> Dump | None:
        try:
            path = self._path(key)
            content = path.read_bytes()
            seal, body = content[:_SEAL], content[_SEAL:]
            if self._own and not hmac.compare_digest(seal, self._seal(body)):
                return None
            header, _, text = zlib.decompress(body).decode().partition("\n")
            record = json.loads(header)
            # The name of a file can change, so the record itself says what it belongs to.
            if record["name"] != path.name:
                return None
            search = Search(counterexample=(), **{name: record[name] for name in _SUMMARY})
            return Dump(tuple(record["variables"]), search, text)
        except (OSError, ValueError, LookupError, TypeError, zlib.error):
            return None

    def write(self, key: tuple, dump: Dump) -> None:
        with suppress(OSError):
            path = self._path(key)
            record = dict(name=path.name, variables=dump.variables,
                          **{name: getattr(dump.search, name) for name in _SUMMARY})
            body = zlib.compress(f"{json.dumps(record)}\n{dump.text}".encode(), 1)
            handle, unfinished = mkstemp(dir=path.parent)
            try:
                with open(handle, "wb") as file:
                    file.write(self._seal(body) + body)
                os.replace(unfinished, path)
            finally:
                Path(unfinished).unlink(missing_ok=True)
            self._trim(path.parent)

    def _trim(self, directory: Path) -> None:
        records = {path: path.stat() for path in directory.iterdir() if path.suffix != ".lock"}
        total = 0
        for path in sorted(records, key=lambda path: records[path].st_mtime_ns, reverse=True):
            total += records[path].st_size
            if total > self._capacity:
                path.unlink()

    @contextmanager
    def turn(self, key: tuple, timeout: float) -> Iterator[bool]:
        """
        Lets one process at a time prepare the record of `key`. Yields True to a process
        that waited for another, up to `timeout` seconds, so the record may exist now. Only
        the first turn of each key waits, so a model that never builds delays one test.
        """
        lock = self._lock(key)
        if lock is None:
            yield False
            return
        with lock:
            waited = _wait(lock, timeout)
            try:
                yield waited
            finally:
                if not waited:
                    with suppress(OSError):
                        os.unlink(lock.name)

    def _lock(self, key: tuple) -> IO | None:
        if flock is None or key in self._turns:
            return None
        self._turns.add(key)
        try:
            return self._path(key).with_suffix(".lock").open("wb")
        except OSError:
            return None


def _wait(lock: IO, timeout: float) -> bool:
    """
    Returns False if this process now holds the lock, or if the file system has no locks.
    Returns True once another holder is done or the time is up.
    """
    deadline = time.monotonic() + timeout
    mode = LOCK_EX
    while True:
        try:
            flock(lock, mode | LOCK_NB)
            return mode != LOCK_EX
        except BlockingIOError:
            if time.monotonic() > deadline:
                return True
            # The processes that wait share the lock, so they do not hold up each other.
            mode = LOCK_SH
            time.sleep(0.01)
        except OSError:
            return False
