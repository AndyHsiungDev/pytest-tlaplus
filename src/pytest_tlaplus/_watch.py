"""Read files that other processes can change at any time."""

import os
import stat

Revision = tuple[int, ...]


def _revision(found: os.stat_result) -> Revision:
    # On Windows, this is another time for an open file than for its path, so it cannot help
    # there.
    changed = 0 if os.name == "nt" else found.st_ctime_ns
    return found.st_dev, found.st_ino, found.st_size, found.st_mtime_ns, changed


def revision(path: str | os.PathLike) -> Revision:
    """
    Identifies the state of a file, or of the names in a folder. Every change that the clock
    of the file system can tell apart leads to another revision, even one that restores an
    earlier state. On Windows, only the size and the time of a file show a change, and the
    time can be late until the file is closed.
    """
    return _revision(os.stat(path))


def _without_waiting(path: str, flags: int) -> int:
    # Opening a pipe waits until another process writes to it.
    return os.open(path, flags | getattr(os, "O_NONBLOCK", 0))


def read(path: str | os.PathLike) -> tuple[bytes, Revision]:
    """
    Returns the content of a file and the revision that it had before that.

    Raises
        OSError: the file cannot be read, or it is not a regular file.
    """
    with open(path, "rb", buffering=0, opener=_without_waiting) as file:
        found = os.fstat(file.fileno())
        if not stat.S_ISREG(found.st_mode):
            raise OSError(f"Not a regular file: {path}")
        return file.read(), _revision(found)


class Watch:
    """
    The files and folders that were looked at, each with the revision that it had before.
    If all of them still have it after the last look, they were in place together.
    """

    def __init__(self):
        self._revisions: dict[str, Revision] = {}

    def add(self, path: str | os.PathLike) -> Revision:
        """Has to come before the look at the path."""
        # The first revision counts, because the first look relies on it.
        return self._revisions.setdefault(os.fspath(path), revision(path))

    def read(self, path: str | os.PathLike) -> bytes:
        """
        Returns the content of a file.

        Raises
            OSError: the file cannot be read, or it is not a regular file.
        """
        content, found = read(path)
        self._revisions.setdefault(os.fspath(path), found)
        return content

    def changed(self, path: str | os.PathLike) -> bool:
        """
        Whether a path that was looked at has another revision now.

        Raises
            OSError: the path is gone.
        """
        return revision(path) != self._revisions[os.fspath(path)]

    def unchanged(self) -> bool:
        try:
            return not any(map(self.changed, self._revisions))
        except OSError:
            return False
