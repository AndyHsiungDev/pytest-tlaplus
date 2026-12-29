"""Capture a single execution, including any observations made during setup."""

import inspect
import sys
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import wraps
from typing import NamedTuple

import pytest

from ._projection import Scalar


class Origin(NamedTuple):
    """Where an observation came from."""

    # The watched method that returned just before it.
    call: str | None = None
    # The line of the test, then the line of its helper that made the call.
    lines: tuple[str, ...] = ()


def _lines(files: Mapping[str, str]) -> tuple[str, ...]:
    """
    Looks for the closest code of the test on the stack. `files` holds the path of each
    module that counts as the test.
    """
    found, frame = [], sys._getframe(1)
    while frame:
        if path := files.get(frame.f_globals.get("__name__")):
            found.append(f"{path}:{frame.f_lineno}")
        elif found:
            break
        frame = frame.f_back
    return tuple(dict.fromkeys((found[-1], found[0]))) if found else ()


@dataclass(frozen=True)
class Recording:
    rows: list[dict[str, Scalar]]
    writers: list[str]
    labels: list[str | None] = field(default_factory=list)
    origins: list[Origin] = field(default_factory=list)

    def as_dict(self) -> dict:
        # Predicates receive the trace during verification. Keep the export independent.
        return dict(steps=len(self.rows) - 1, rows=[row.copy() for row in self.rows],
                    writers=self.writers, labels=self.labels.copy())


@dataclass
class _Execution:
    rows: list[dict[str, Scalar]] = field(default_factory=list)
    labels: list[str | None] = field(default_factory=list)
    origins: list[Origin] = field(default_factory=list)
    writers: set[str] = field(default_factory=set)
    patch: pytest.MonkeyPatch = field(default_factory=pytest.MonkeyPatch)

    def recording(self) -> Recording:
        return Recording(self.rows, sorted(self.writers), self.labels, self.origins)

    def add(self, fields: Mapping[str, Scalar], origin: Origin, *, label: str | None = None) -> None:
        self.rows.append(fields)
        self.labels.append(label)
        self.origins.append(origin)


class Recorder:
    def __init__(self, files: Mapping[str, str] | None = None):
        self._files = files or {}
        self._current = _Execution()

    @property
    def empty(self) -> bool:
        return not self._current.rows and not self._current.writers

    def close(self) -> None:
        previous, self._current = self._current, _Execution()
        previous.patch.undo()

    @contextmanager
    def execution(
        self, on_success: Callable[[Recording], None], *,
        on_error: Callable[[Recording, BaseException], None] | None = None,
    ) -> Iterator[None]:
        """Consume this execution and restore watches even on a discard or failure."""
        current = self._current
        try:
            yield
        except BaseException as exc:
            self.close()
            if on_error:
                on_error(current.recording(), exc)
            raise
        else:
            self.close()
            on_success(current.recording())

    def writer(self, path: str) -> None:
        self._current.writers.add(path)

    def observe(self, label: str | None = None, /, **fields: Scalar) -> None:
        self._current.add(fields, Origin(lines=_lines(self._files)), label=label)

    @contextmanager
    def transaction(self, snapshot: Callable[[], Mapping[str, Scalar]]) -> Iterator[None]:
        if not self._current.rows:
            self.observe(**snapshot())
        try:
            yield
        finally:
            self.observe(**snapshot())

    def watch(
        self, target: object, method: str, snapshot: Callable[[], Mapping[str, Scalar]]
    ) -> None:
        original = getattr(target, method)
        current = self._current

        def capture(origin):
            # A caller can retain a wrapped method after the watch is restored.
            if self._current is current:
                current.add(dict(**snapshot()), origin)

        if not current.rows:
            capture(Origin(lines=_lines(self._files)))

        if inspect.iscoroutinefunction(original):
            @wraps(original)
            async def complete(origin, args, kwargs):
                result = await original(*args, **kwargs)
                capture(origin)
                return result

            # A task runs without the test on the stack, so the call itself has to look for
            # the line. Python 3.11 cannot mark such a function as a coroutine function.
            if sys.version_info >= (3, 12):
                @inspect.markcoroutinefunction
                @wraps(original)
                def observed_async(*args, **kwargs):
                    return complete(Origin(method, _lines(self._files)), args, kwargs)
            else:
                @wraps(original)
                async def observed_async(*args, **kwargs):
                    return await complete(Origin(method, _lines(self._files)), args, kwargs)

            current.patch.setattr(target, method, observed_async)
            return

        @wraps(original)
        def observed(*args, **kwargs):
            result = original(*args, **kwargs)
            capture(Origin(method, _lines(self._files)))
            return result

        current.patch.setattr(target, method, observed)
