"""Action names constrain incoming edges, independently of projected fields."""

from collections.abc import Collection, Mapping, Sequence

ActionMap = Mapping[str, Collection[str]]
Labels = Sequence[str | None]


def normalize(actions: ActionMap) -> dict[str, tuple[str, ...]]:
    if not isinstance(actions, Mapping):
        raise ValueError("Expected an action map")
    result = {}
    for name, names in actions.items():
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Expected a nonempty action label")
        if (not isinstance(names, (list, tuple, set, frozenset)) or not names
                or any(not isinstance(n, str) or not n.strip() for n in names)):
            raise ValueError(f"Expected nonempty action names for label {name!r}")
        result[name] = tuple(sorted(set(names)))
    return result


def resolve(actions: ActionMap, labels: Labels | None, size: int) -> tuple[frozenset[str] | None, ...]:
    if labels is None:
        return (None,) * size
    if (not isinstance(labels, Sequence) or isinstance(labels, (str, bytes))
            or len(labels) != size or not size or labels[0] is not None):
        raise ValueError("Expected one label per observation, with no label on the initial row")
    allowed = []
    for label in labels:
        if label is not None and (not isinstance(label, str) or label not in actions):
            raise ValueError(f"Unknown action label {label!r}")
        allowed.append(None if label is None else frozenset(actions[label]))
    return tuple(allowed)
