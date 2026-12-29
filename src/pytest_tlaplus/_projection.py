"""Ordered, scalar projections shared by TLC checks and bounded histories."""

import re
import reprlib
from collections.abc import Mapping, Sequence

Scalar = str | int | bool
Trace = Sequence[Mapping[str, Scalar]]


def literal(value: Scalar) -> str:
    """
    Writes a value as TLA+ does.

    Raises
        ValueError: an observation cannot hold the value.
    """
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, int):
        return str(int(value))
    if isinstance(value, str):
        if value.isascii() and value.isprintable():
            return '"' + value.replace('\\', '\\\\').replace('"', '\\"') + '"'
        # An enum member would show its own name.
        text = str.__str__(value)
        character = next(c for c in text if not (c.isascii() and c.isprintable()))
        raise ValueError(f"unsupported character {character!r} in {reprlib.repr(text)}. Use printable ASCII")
    # Printing an application object can run a query or fail.
    what = "value None" if value is None else f"type {type(value).__name__}"
    raise ValueError(f"unsupported {what}. Use a string, an integer or a boolean")


def unusable(kind: type[Exception], index: int, problem: str, field: str | None = None) -> Exception:
    """An error about one observation. It holds the number as `observation`, like a TraceMismatch."""
    error = kind(f"Observation {index}{f', field {field}' if field else ''}: {problem}")
    error.observation = index
    return error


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

    def _difference(self, row: object) -> str:
        if not isinstance(row, Mapping):
            return f"expected a mapping of fields to values, got {type(row).__name__}"
        missing = [field for field in self.fields if field not in row]
        unknown = [str(name) for name in row if name not in self._names]
        return " and ".join(
            f"{what} field{'s' if len(names) > 1 else ''} {', '.join(names)}"
            for what, names in (("missing", missing), ("unknown", unknown)) if names)

    def trace(self, rows: Trace) -> tuple[tuple[str, ...], ...]:
        """
        Returns the literals of each observation in contract order.

        Raises
            ValueError: there are fewer than two observations, or one has other fields or an
                unsupported value.
        """
        if len(rows) < 2:
            raise ValueError("Expected at least two observations (initial state and one step)")
        keys = []
        for index, row in enumerate(rows, 1):
            if not isinstance(row, Mapping) or row.keys() != self._names:
                raise unusable(ValueError, index, self._difference(row))
            key = []
            for field in self.fields:
                try:
                    key.append(literal(row[field]))
                except ValueError as exc:
                    raise unusable(ValueError, index, str(exc), field) from None
            keys.append(tuple(key))
        return tuple(keys)
