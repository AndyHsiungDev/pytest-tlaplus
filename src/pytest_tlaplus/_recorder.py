"""Capture a single execution, including any observations made during setup."""

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import wraps
from inspect import iscoroutinefunction

import pytest

from ._projection import Scalar


@dataclass(frozen=True)
class Recording:
    rows: list[dict[str, Scalar]]
    writers: list[str]
    labels: list[str | None] = field(default_factory=list)
    calls: list[str | None] = field(default_factory=list)

    def as_dict(self) -> dict:
        # Predicates receive the trace during verification. Keep the export independent.
        return dict(steps=len(self.rows) - 1, rows=[row.copy() for row in self.rows],
                    writers=self.writers, labels=self.labels.copy())


@dataclass
class _Execution:
    rows: list[dict[str, Scalar]] = field(default_factory=list)
    labels: list[str | None] = field(default_factory=list)
    calls: list[str | None] = field(default_factory=list)
    writers: set[str] = field(default_factory=set)
    patch: pytest.MonkeyPatch = field(default_factory=pytest.MonkeyPatch)

    def recording(self) -> Recording:
        return Recording(self.rows, sorted(self.writers), self.labels, self.calls)

    def add(self, fields: Mapping[str, Scalar], *, label: str | None = None, call: str | None = None) -> None:
        self.rows.append(fields)
        self.labels.append(label)
        self.calls.append(call)


class Recorder:
    def __init__(self):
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
        self._current.add(fields, label=label)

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

        def capture(call=None):
            # A caller can retain a wrapped method after the watch is restored.
            if self._current is current:
                current.add(dict(**snapshot()), call=call)

        if not current.rows:
            capture()

        if iscoroutinefunction(original):
            @wraps(original)
            async def observed_async(*args, **kwargs):
                result = await original(*args, **kwargs)
                capture(method)
                return result

            current.patch.setattr(target, method, observed_async)
            return

        @wraps(original)
        def observed(*args, **kwargs):
            result = original(*args, **kwargs)
            capture(method)
            return result

        current.patch.setattr(target, method, observed)
