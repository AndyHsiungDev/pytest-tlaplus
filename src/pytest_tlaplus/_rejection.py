"""Explain what is wrong with an observation. Only `hidden_text` shows what the test did not observe."""

from __future__ import annotations

import re
import reprlib
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from typing import TYPE_CHECKING, NamedTuple

from ._projection import Scalar, Trace

if TYPE_CHECKING:
    from ._recorder import Origin

_WIDTH = 80
_EARLIER = 8
_ALTERNATIVES = 5
_VALUES = 4
_PATH = 4


def _show(value: Scalar) -> str:
    """Leaves out the quotes of a string that cannot be taken for anything else."""
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, int):
        return str(int(value))
    if isinstance(value, str):
        # An enum member would show its own name.
        value = str.__str__(value)
        if re.fullmatch(r"[A-Za-z_][\w./:@-]*", value) and value not in ("True", "False"):
            return value
    return repr(value)


def unwrap(text: str) -> str:
    """Puts a value that TLC wraps on one line."""
    return re.sub(r"\n\s*", " ", text)


def _any(names: Iterable[str]) -> str:
    return " or ".join(sorted(names))


def _brief(names: Sequence[str]) -> str:
    return _any(names) if len(names) < 3 else f"{min(names)} or {len(names) - 1} others"


def _subject(details: dict) -> str | None:
    if details["label"] is not None:
        return repr(details["label"])
    return f"{details['call']}()" if details["call"] else None


def _place(lines: Sequence[str]) -> str:
    line, *helper = lines
    return line + (f", through line {helper[0].rpartition(':')[2]}" if helper else "")


def _source(details: dict) -> str:
    """The place in the test, as its own line."""
    if not details["lines"]:
        return ""
    return f"\n  {'Called from' if details['call'] else 'Recorded at'} {_place(details['lines'])}"


def origin_text(origin: Origin) -> str:
    """Says where an observation comes from if the message above names no call. Can be empty."""
    if not origin.call:
        return f"  Recorded at {_place(origin.lines)}" if origin.lines else ""
    return f"  After {origin.call}()" + (f", called from {_place(origin.lines)}" if origin.lines else "")


def type_conflict(field: str, value: Scalar, kinds: Collection[str], observed: str) -> str:
    """
    Explains why TLC cannot compare a value of the type `observed` with model values of the
    types `kinds`.
    """
    articles = {"boolean": "a boolean", "integer": "an integer", "string": "a string"}
    model = f"the model has {' or '.join(articles[kind] for kind in sorted(kinds))} here"
    if observed in kinds:
        return (f"{model}, which TLA+ cannot compare. "
                f"List a field that tells them apart before {field}")
    shown = reprlib.repr(str.__str__(value)) if isinstance(value, str) else _show(value)
    text = f"got the {observed} {shown}, but {model}"
    # Other conversions would hide a wrong value, such as bool("False").
    if kinds == {"boolean"} and shown in ("0", "1"):
        return f"{text}. Convert it with bool()"
    if kinds == {"integer"} and (observed == "boolean" or re.fullmatch(r"-?\d+", value)):
        return f"{text}. Convert it with int()"
    return text


def _headline(model: str, details: dict) -> str:
    index = details["observation"]
    subject = _subject(details)
    what = f"{subject} at observation {index}" if subject else f"observation {index}"
    if index == 1:
        return f"{model} does not allow {what} as an initial state"
    path = [_brief(names) for names in details["possible_actions"]]
    if len(path) > _PATH:
        path = ["...", *path[-_PATH:]]
    return f"{model} does not allow {what}, after {' > '.join(path) or 'the initial state'}"


class _Step(NamedTuple):
    number: str
    name: str
    state: Mapping[str, str]


def _texts(row: Mapping[str, Scalar]) -> dict[str, str]:
    return {field: _show(value) for field, value in row.items()}


def _closest(details: dict, rows: Trace) -> list[dict]:
    """A test usually gets most fields right, so the closest state shows the wrong ones."""
    observed = _texts(rows[details["observation"] - 1])
    return sorted(details["alternatives"], key=lambda item: sum(
        text != observed[field] for field, text in _texts(item["row"]).items()))


def _steps(details: dict, rows: Trace) -> tuple[list[_Step], _Step, list[_Step]]:
    """The steps before the rejected one, the rejected one and those that the model allows."""
    index = details["observation"]
    width = len(str(index))
    names = ["start", *(_brief(names) for names in details["possible_actions"])]
    return (
        [_Step(str(i).rjust(width), name, _texts(row))
         for i, (name, row) in enumerate(zip(names, rows[:index - 1]), 1)],
        _Step(str(index), _subject(details) or "observed", _texts(rows[index - 1])),
        [_Step(" " * width, item["action"] or "start", _texts(item["row"])) for item in _closest(details, rows)],
    )


def _align(rows: Sequence[Sequence[str]], marks: Sequence[str]) -> list[str]:
    widths = [max(map(len, column)) for column in zip(*rows)]
    lines = ("  ".join(cell.ljust(width) for cell, width in zip(row, widths)) for row in rows)
    return [f"{line}  {mark}".rstrip() for line, mark in zip(lines, marks)]


def _fits(lines: list[str]) -> bool:
    return max(map(len, lines)) <= _WIDTH


def _by_step(before: list[_Step], rejected: list[_Step], allowed: list[_Step], mark: str) -> list[str]:
    steps = [*before, *rejected, *allowed]
    return _align(
        [[" " * len(steps[0].number), "step", *steps[0].state],
         *([step.number, step.name, *step.state.values()] for step in steps)],
        ["", *("" for _ in before), *("<- not allowed" for _ in rejected), *(mark for _ in allowed)],
    )


def _wrong(rejected: _Step, allowed: list[_Step]) -> set[str]:
    """The fields with a value that no allowed step gives."""
    if not allowed:
        return set()
    return {field for field, text in rejected.state.items()
            if text not in {step.state[field] for step in allowed}}


def _by_field(
    before: list[_Step], rejected: list[_Step], allowed: list[_Step], wrong: Collection[str]
) -> tuple[list[str], int]:
    """Also returns how many of the allowed steps have room. The closest one always does."""
    def table(before, allowed):
        steps = [*before, *rejected, *allowed]
        rows, marks = [["observation", *(step.number.strip() or "allowed" for step in steps)],
                       ["step", *(step.name for step in steps)]], ["", ""]
        for field in steps[0].state:
            rows.append([field, *(step.state[field] for step in steps)])
            marks.append("<- not allowed" if field in wrong else "")
        return _align(rows, marks)

    shown, first = len(allowed), max(0, len(before) - 1)
    while shown > 1 and not _fits(table(before[first:], allowed[:shown])):
        shown -= 1
    while first and _fits(table(before[first - 1:], allowed[:shown])):
        first -= 1
    return table(before[first:], allowed[:shown]), shown


def _by_variable(before: list[_Step], rejected: list[_Step], allowed: list[_Step]) -> list[str]:
    """Gives every value a line of its own, so it starts at the last step before the rejected one."""
    steps = [*before[-1:], *rejected, *allowed]
    lines = []
    for name in steps[0].state:
        rows = _align([[step.number, step.name, step.state[name]] for step in steps], [""] * len(steps))
        lines += [name, *(f"  {row}" for row in rows)]
    return lines


def _table(
    before: list[_Step], rejected: list[_Step], allowed: list[_Step], wrong: Collection[str], *, hidden: bool = False
) -> list[str]:
    """
    Picks the layout with room for the steps. Hidden values can be long, so they get lines
    of their own if they do not fit in a table.
    """
    first = not before
    kind = "initial state" if first else "step"
    mark = f"<- the only {kind}{'' if first else ' allowed'}" if len(allowed) == 1 else "<- allowed"
    if hidden:
        # The table above already says which steps are allowed.
        mark = ""
    earlier, shown = max(0, len(before) - _EARLIER), min(len(allowed), _ALTERNATIVES)
    before, room = before[earlier:], shown
    lines = _by_step(before, rejected, allowed[:shown], mark)
    if not _fits(lines):
        lines, shown = _by_field(before, rejected, allowed[:shown], wrong)
        if hidden and (shown < room or not _fits(lines)):
            lines, shown = _by_variable(before, rejected, allowed[:room]), room
    elif earlier:
        lines.insert(1, " " * (len(before[0].number) + 2) + f"{earlier} earlier observations")
    if more := len(allowed) - shown:
        lines.append(f"{more} more {kind}{'s are' if more > 1 else ' is'} allowed")
    return lines


def _way(details: dict) -> str:
    """Tells a skipped step, a call without an effect and an impossible state apart."""
    first = details["observation"] == 1
    if not first and not details["changed"]:
        return "No observed value changed" + (", but every step allowed here changes one" if details["alternatives"] else "")
    if path := details["steps_needed"]:
        names = [*map(_brief, path[:_PATH]), *(["..."] if len(path) > _PATH else [])]
        count = f"{len(path)} step{'s' if len(path) > 1 else ''}{' from the start' if first else ''}"
        return f"The model needs {count} to get here: {' > '.join(names)}"
    if details["state_exists"]:
        return f"The model has this state, but cannot get to it from {'the start' if first else 'here'}"
    if "bounds" in details:
        return "The model has no such state within its bounds"
    return "The model never allows this state"


def _reasons(details: dict) -> list[str]:
    lines = [_way(details)] if details["reason"] in ("transition", "initial") else []
    if details["reason"] == "action":
        lines.append(f"{_any(details['matching_actions'])} leads to this state, but the label "
                     f"{details['label']!r} stands for {_any(details['allowed_actions'])}")
    rules = defaultdict(set)
    for failure in details["rule_failures"]:
        rules[tuple(failure["failed"])].add(failure["action"])
    for failed, actions in rules.items():
        how = "An initial state matches" if None in actions else f"{_any(actions)} leads to this state"
        lines.append(f"{how}, but breaks {', '.join(failed)}")
    if not details["alternatives"]:
        lines.append(f"The model allows no {'initial state' if details['observation'] == 1 else 'step'} here")
    if "bounds" in details:
        lines.append(f"Bounds: {', '.join(details['bounds'])}. TLC does not explore beyond them")
    return lines


def _indent(lines: Iterable[str]) -> str:
    return "\n".join(f"  {line}" if line else "" for line in lines)


def rejection_text(details: dict, rows: Trace) -> str:
    """
    Shows the steps up to the rejected one and what the model allows instead. The text
    continues the first line of a message.
    """
    before, rejected, allowed = _steps(details, rows)
    # A state that only breaks a rule or a label has no wrong value.
    wrong = _wrong(rejected, allowed) if details["reason"] in ("transition", "initial") else set()
    lines = _table(before, [rejected], allowed, wrong)
    if notes := _reasons(details):
        lines += ["", *notes]
    return _source(details) + "\n\n" + _indent(lines)


def _some(values: Sequence[Scalar | dict]) -> str:
    shown = [unwrap(value["tla"]) if isinstance(value, dict) else _show(value) for value in values]
    if len(shown) > _VALUES:
        shown[_VALUES - 1:] = [f"{len(shown) - _VALUES + 1} others"]
    return " or ".join(shown)


def _move(hidden: dict) -> dict[str, str]:
    return {name: f"{_some(hidden['before'][name])} -> {_some(values)}" if name in hidden["changed"] else _some(values)
            for name, values in hidden["after"].items()}


def _told_apart(steps: list[_Step]) -> list[str]:
    """The names of the steps. Equal ones get the observed values in which they differ."""
    names = []
    for step in steps:
        same = [other.state for other in steps if other.name == step.name]
        values = [f"{field}={text}" for field, text in step.state.items() if len({s[field] for s in same}) > 1]
        names.append(f"{step.name} ({', '.join(values)})" if values else step.name)
    return names


def hidden_text(record: dict) -> str:
    """
    Shows the values of the variables that the test does not observe, around the rejected
    step. Empty if the record holds none.
    """
    if not record["hidden_names"] or "hidden_values" not in record:
        return ""
    before, rejected, allowed = _steps(record, record["rows"])
    before = [step._replace(state={name: _some(values) for name, values in choices.items()})
              for step, choices in zip(before, record["hidden_values"])]
    # The model has no state for an observation that only the application can reach.
    refused = [rejected._replace(state=_move(record["rejected_hidden"]))] if "rejected_hidden" in record else []
    allowed = [step._replace(name=name, state=_move(item["hidden"])) for step, name, item in zip(
        allowed, _told_apart(allowed), _closest(record, record["rows"]))]
    if not (before or refused or allowed):
        return ""
    lines = _table(before, refused, allowed, (), hidden=True)
    return "\n" + _indent(["Not observed by the test, inferred from the model:", "", *lines])


def explain(model: str, details: dict, rows: Trace) -> str:
    """The message of a TraceMismatch."""
    return _headline(model, details) + rejection_text(details, rows)
