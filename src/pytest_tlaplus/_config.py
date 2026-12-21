"""Translate a small, closed subset of TLC configurations for trace checks."""

import re
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

_TOKEN = re.compile(r'\\\*[^\n]*|"(?:[^"\\\n]|\\["\\])*"|[A-Za-z][A-Za-z0-9_]*|[0-9]+|<-|\S')
_SCALAR = re.compile(r'TRUE|FALSE|[0-9]+|"(?:[^"\\\n]|\\["\\])*"')
_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]*")
_DIRECTIVES = {"INIT", "NEXT", "CHECK_DEADLOCK", "CONSTANT", "CONSTANTS", "INVARIANT", "INVARIANTS"}


@dataclass(frozen=True)
class TraceConfig:
    init: str = "Init"
    next: str = "Next"
    constants: str = ""
    invariants: tuple[str, ...] = ()
    digest: str | None = None


def read_config(path: Path) -> TraceConfig:
    try:
        content = path.read_bytes()
        tokens = [m[0] for m in _TOKEN.finditer(content.decode("utf-8"))
                  if not m[0].startswith("\\*")]
    except (OSError, UnicodeError) as exc:
        raise ValueError(f"Cannot read {path}: {exc}") from exc

    def unsupported(setting):
        raise ValueError(f"{path.name}: unsupported or malformed {setting}. "
                         "Use a trace wrapper or run --tla-model-check.")

    single = {}
    constants = {}
    invariants = []
    i = 0
    while i < len(tokens):
        key = tokens[i]
        i += 1
        if key not in _DIRECTIVES or i == len(tokens):
            unsupported(key)
        if key in ("INIT", "NEXT", "CHECK_DEADLOCK"):
            value = tokens[i]
            if key in single or not _NAME.fullmatch(value) or value in _DIRECTIVES:
                unsupported(key)
            if key == "CHECK_DEADLOCK" and value not in ("TRUE", "FALSE"):
                unsupported(key)
            single[key] = value
            i += 1
            continue
        if tokens[i] in _DIRECTIVES:
            unsupported(key)
        while i < len(tokens) and tokens[i] not in _DIRECTIVES:
            name = tokens[i]
            i += 1
            if not _NAME.fullmatch(name):
                unsupported(key)
            if key in ("INVARIANT", "INVARIANTS"):
                # Other TLC sections must never become trace predicates.
                if name in {"CONSTRAINT", "CONSTRAINTS", "ACTION_CONSTRAINT", "ACTION_CONSTRAINTS",
                            "PROPERTY", "PROPERTIES", "SPECIFICATION", "SYMMETRY", "VIEW",
                            "ALIAS", "POSTCONDITION", "TYPE", "TYPE_CONSTRAINT"}:
                    unsupported(name)
                invariants.append(name)
            else:
                if i < len(tokens) and tokens[i] == "<-":
                    unsupported(f"override {name} <-")
                if (i + 1 >= len(tokens) or tokens[i] != "=" or name in constants
                        or not _SCALAR.fullmatch(tokens[i + 1])):
                    unsupported(f"{key} {name}")
                constants[name] = tokens[i + 1]
                i += 2
    for key in ("INIT", "NEXT"):
        if key not in single:
            unsupported(key)
    bindings = "".join(f"CONSTANT {name} = {value}\n" for name, value in constants.items())
    return TraceConfig(single["INIT"], single["NEXT"], bindings, tuple(invariants),
                       sha256(content).hexdigest())
