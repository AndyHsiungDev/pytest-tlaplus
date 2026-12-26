"""Split a TLC configuration into what shapes the state graph and what a trace leaves to TLC."""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

# TLC does not know any other white space.
_TOKEN = re.compile(r'\\\*[^\n]*|\(\*|"(?:[^"\\\n]|\\.)*"|<-|[A-Za-z0-9_]+|[^ \t\n]')
_COMMENT = re.compile(r"\(\*|\*\)")
_NAME = re.compile(r"[A-Za-z0-9_]*[A-Za-z][A-Za-z0-9_]*")
_CONSTANT = re.compile(r'".*"|<-|[A-Za-z0-9_]+|[=(){}\[\],!]')
_BEHAVIOR = ("INIT", "NEXT", "SPECIFICATION")
_BOUNDS = ("CONSTRAINT", "CONSTRAINTS", "ACTION_CONSTRAINT", "ACTION_CONSTRAINTS")
_CONSTANTS = ("CONSTANT", "CONSTANTS")
_INVARIANTS = ("INVARIANT", "INVARIANTS")
# Only these shape the state graph. A trace cannot decide a temporal property or a deadlock,
# and with symmetry or a view TLC merges states that an observation can tell apart.
_SHAPING = {*_BEHAVIOR, *_BOUNDS, *_CONSTANTS}
_SINGLE = {*_BEHAVIOR, "CHECK_DEADLOCK", "SYMMETRY", "VIEW"}
# TLC 1.7.4 would take the first two for names and gives the others no meaning.
_UNKNOWN = {"ALIAS", "POSTCONDITION", "TYPE", "TYPE_CONSTRAINT"}
_SECTIONS = _SHAPING | _SINGLE | _UNKNOWN | {*_INVARIANTS, "PROPERTY", "PROPERTIES"}


@dataclass(frozen=True)
class TraceConfig:
    # The sections that shape the state graph, on their original lines.
    behavior: str = "INIT Init\nNEXT Next\n"
    # The operators that these sections name, and those of them that are constraints.
    operators: tuple[str, ...] = ("Init", "Next")
    bounds: tuple[str, ...] = ()
    invariants: tuple[str, ...] = ()
    digest: str | None = None

    @property
    def checked(self) -> tuple[str, ...]:
        """
        The invariants that TLC itself has to check. It checks the states just outside a
        constraint too, but it does not export them.
        """
        return self.invariants if self.bounds else ()


def _tokens(text: str) -> Iterator[tuple[int, str]]:
    """
    Yields the line and the text of each token outside comments, which can be nested.

    Raises
        EOFError: a comment does not end.
    """
    depth = position = 0
    while found := (_COMMENT if depth else _TOKEN).search(text, position):
        token, position = found[0], found.end()
        if token == "(*":
            depth += 1
        elif depth:
            depth -= 1
        elif not token.startswith("\\*"):
            yield text.count("\n", 0, found.start()), token
    if depth:
        raise EOFError("unfinished comment")


def _shown(token: str) -> str:
    return token if token.isprintable() else f"U+{ord(token):04X}"


def read_config(path: Path) -> TraceConfig:
    """
    Reads the sections of a configuration. TLC judges what they say, but it silently ignores
    the rest of a file after a character that it does not know, so such a file is refused.

    Raises
        ValueError: the file cannot be read, or TLC 1.7.4 would not read all of it.
    """
    def unsupported(setting, reason="TLC 1.7.4 has to accept the whole file"):
        return ValueError(f"{path.name}: unsupported or malformed {setting}. {reason}")

    try:
        content = path.read_bytes()
        # TLC ends a line at each of these.
        text = re.sub(r"\r\n?", "\n", content.decode("utf-8"))
    except (OSError, UnicodeError) as exc:
        raise ValueError(f"Cannot read {path}: {exc}") from exc

    sections = []
    try:
        for line, token in _tokens(text):
            if token in _SECTIONS:
                sections.append((token, [(line, token)]))
            elif sections:
                sections[-1][1].append((line, token))
            else:
                raise unsupported(_shown(token))
    except EOFError as exc:
        raise unsupported("comment") from exc

    names = {key: [] for key in _SECTIONS}
    lines = [[] for _ in text.split("\n")]
    for key, (_, *values) in sections:
        if key in _UNKNOWN or key in _SINGLE and (len(values) != 1 or names[key]):
            raise unsupported(key)
        for line, token in values:
            if not (_CONSTANT if key in _CONSTANTS else _NAME).fullmatch(token):
                raise unsupported(key, f"Unexpected {_shown(token)} on line {line + 1}")
            names[key].append(token)
    for key, tokens in sections:
        if key in _SHAPING:
            for line, token in tokens:
                lines[line].append(token)
    if set(names["CHECK_DEADLOCK"]) - {"TRUE", "FALSE"}:
        raise unsupported("CHECK_DEADLOCK")
    for key in ("INIT", "NEXT"):
        if not names[key] and not names["SPECIFICATION"]:
            raise unsupported(key, "A trace check needs INIT and NEXT, or SPECIFICATION")

    def listed(keys):
        return tuple(name for key in keys for name in names[key])

    behavior = "\n".join(map(" ".join, lines)).rstrip() + "\n"
    return TraceConfig(behavior, listed((*_BEHAVIOR, *_BOUNDS)), listed(_BOUNDS), listed(_INVARIANTS),
                       sha256(content).hexdigest())
