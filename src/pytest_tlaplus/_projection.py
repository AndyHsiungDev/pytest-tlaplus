"""Ordered, scalar projections shared by TLC checks and bounded histories."""

import re
from collections.abc import Mapping, Sequence

Scalar = str | int | bool
Trace = Sequence[Mapping[str, Scalar]]


def literal(value: Scalar) -> str:
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, int):
        return str(int(value))
    if isinstance(value, str) and value.isascii() and value.isprintable():
        return '"' + value.replace('\\', '\\\\').replace('"', '\\"') + '"'
    raise ValueError(f"Unsupported TLA+ scalar: {type(value).__name__}")


def validate_identifiers(*names: str) -> None:
    for name in names:
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", name):
            raise ValueError(f"Invalid TLA+ identifier: {name!r}")


class Projection:
    def __init__(self, fields: Sequence[str]):
        self.fields = tuple(fields)
        validate_identifiers(*self.fields)
        self._names = frozenset(self.fields)
        if not self.fields or len(self._names) != len(self.fields):
            raise ValueError("Expected distinct, nonempty contract fields")

    def state(self, row: Mapping[str, Scalar]) -> tuple[str, ...]:
        """Use TLA+ literals as keys so TRUE, 1 and "1" stay distinct."""
        try:
            return tuple([literal(row[field]) for field in self.fields])
        except KeyError as exc:
            raise ValueError("Expected projected fields in every state") from exc

    def trace(self, rows: Trace) -> tuple[tuple[str, ...], ...]:
        if len(rows) < 2:
            raise ValueError("Expected at least two observations (initial state and one step)")
        keys = []
        for index, row in enumerate(rows, 1):
            if not isinstance(row, Mapping) or row.keys() != self._names:
                raise ValueError(f"Observation {index} requires exactly these fields: {self.fields}")
            keys.append(self.state(row))
        return tuple(keys)
