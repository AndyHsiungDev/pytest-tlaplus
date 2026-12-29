"""Explain what is wrong with an observation from what the test observed. Hidden model values stay out."""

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
    state: Mapping[str, Scalar]


def _align(rows: Sequence[Sequence[str]], marks: Sequence[str]) -> list[str]:
    widths = [max(map(len, column)) for column in zip(*rows)]
    lines = ("  ".join(cell.ljust(width) for cell, width in zip(row, widths)) for row in rows)
    return [f"{line}  {mark}".rstrip() for line, mark in zip(lines, marks)]


def _fits(lines: list[str]) -> bool:
    return max(map(len, lines)) <= _WIDTH


def _by_step(before: list[_Step], rejected: _Step, allowed: list[_Step], mark: str) -> list[str]:
    steps = [*before, rejected, *allowed]
    width = len(rejected.number)
    return _align(
        [["".rjust(width), "step", *rejected.state],
         *([step.number.rjust(width), step.name, *(_show(step.state[field]) for field in rejected.state)]
           for step in steps)],
        ["", *("" for _ in before), "<- not allowed", *(mark for _ in allowed)],
    )


def _wrong(rejected: _Step, allowed: list[_Step]) -> set[str]:
    """The fields with a value that no allowed step gives."""
    if not allowed:
        return set()
    return {field for field, value in rejected.state.items()
            if _show(value) not in {_show(step.state[field]) for step in allowed}}


def _by_field(
    before: list[_Step], rejected: _Step, allowed: list[_Step], wrong: set[str]
) -> tuple[list[str], int]:
    """Also returns how many of the allowed steps have room. The closest one always does."""
    def table(before, allowed):
        steps = [*before, rejected, *allowed]
        rows, marks = [["observation", *(step.number or "allowed" for step in steps)],
                       ["step", *(step.name for step in steps)]], ["", ""]
        for field in rejected.state:
            rows.append([field, *(_show(step.state[field]) for step in steps)])
            marks.append("<- not allowed" if field in wrong else "")
        return _align(rows, marks)

    shown, first = len(allowed), max(0, len(before) - 1)
    while shown > 1 and not _fits(table(before[first:], allowed[:shown])):
        shown -= 1
    while first and _fits(table(before[first - 1:], allowed[:shown])):
        first -= 1
    return table(before[first:], allowed[:shown]), shown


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


def rejection_text(details: dict, rows: Trace) -> str:
    """
    Shows the steps up to the rejected one and what the model allows instead. The text
    continues the first line of a message.
    """
    index = details["observation"]
    names = ["start", *(_brief(names) for names in details["possible_actions"])]
    before = [_Step(str(i + 1), name, row) for i, (name, row) in enumerate(zip(names, rows[:index - 1]))]
    rejected = _Step(str(index), _subject(details) or "observed", rows[index - 1])
    # A test usually gets most fields right, so the closest state shows the wrong ones.
    allowed = [_Step("", item["action"] or "start", item["row"]) for item in details["alternatives"]]
    allowed.sort(key=lambda step: sum(value != rejected.state[field] for field, value in step.state.items()))
    kind = "initial state" if index == 1 else "step"
    mark = f"<- the only {kind}{'' if index == 1 else ' allowed'}" if len(allowed) == 1 else "<- allowed"

    earlier, shown = max(0, len(before) - _EARLIER), min(len(allowed), _ALTERNATIVES)
    lines = _by_step(before[earlier:], rejected, allowed[:shown], mark)
    if not _fits(lines):
        # A state that only breaks a rule or a label has no wrong value.
        wrong = _wrong(rejected, allowed) if details["reason"] in ("transition", "initial") else set()
        lines, shown = _by_field(before[earlier:], rejected, allowed[:shown], wrong)
    elif earlier:
        lines.insert(1, " " * (len(rejected.number) + 2) + f"{earlier} earlier observations")
    if more := len(allowed) - shown:
        lines.append(f"{more} more {kind}{'s are' if more > 1 else ' is'} allowed")
    if notes := _reasons(details):
        lines += ["", *notes]
    return _source(details) + "\n\n" + "\n".join(f"  {line}" if line else "" for line in lines)


def explain(model: str, details: dict, rows: Trace) -> str:
    """The message of a TraceMismatch."""
    return _headline(model, details) + rejection_text(details, rows)
