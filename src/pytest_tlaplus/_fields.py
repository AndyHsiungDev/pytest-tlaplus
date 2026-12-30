"""Relate the variables of a model to the fields that a trace observes."""

import re
from collections import defaultdict
from collections.abc import Collection, Iterator
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree.ElementTree import Element

from . import _tlc, _tools
from ._config import TraceConfig, read_config
from ._graph import _components, observed, symbols, view_source
from ._projection import validate_identifiers
from ._tools import ToolError

_OVERRIDE = re.compile(r"(\w+) <- (\w+)")
_FIRST_STATE = re.compile(r"is violated by the initial state:\n\{ ?<<(.*)>> ?\}\nFinished in ", re.S)


def _first_state(module: Path, settings: TraceConfig, names: tuple[str, ...], *, timeout: float) -> list[str]:
    """
    Returns the value of each variable in one initial state.

    Raises
        ToolError: TLC refuses the configuration or computes no initial state.
    """
    with TemporaryDirectory(prefix="pytest-tlaplus-") as directory:
        work = Path(directory)
        # Every state breaks the invariant, so TLC stops at the first one, however large the
        # model is. TLC would not check an invariant that mentions no variable.
        view = view_source(module, names, (), ()).rsplit("====", 1)[0]
        (work / "PytestTrace.tla").write_text(f"{view}PTnone == PTview = {{}}\n====\n")
        (work / "PytestTrace.cfg").write_text(f"{settings.behavior}VIEW PTview\nINVARIANT PTnone\n")
        result, _ = _tools.tlc("PytestTrace", "-deadlock", "-view", library=module.absolute().parent,
                               work=work, timeout=timeout, jvm=_tools.QUICK)
    _tlc.check_accepted(result, module)
    if not (state := _FIRST_STATE.search(result.stdout)):
        raise ToolError(f"TLC finds no initial state of {module.stem}", transcript=result.stdout)
    return _components(state[1])


def _fits(name: str, text: str) -> bool:
    try:
        validate_identifiers(name)
        observed(name, text)
    except ValueError:
        return False
    return True


def candidates(module: Path, config: Path, *, timeout: float) -> tuple[list[str], list[str]]:
    """
    Splits the variables of the model into those that can be fields and the rest, judged by
    their values in one initial state.

    Raises
        ValueError: a trace check cannot read the configuration.
        ToolError: the model does not parse, or has no variables or no initial state.
    """
    names = tuple(symbols(module, timeout=timeout).variables.values())
    values = _first_state(module, read_config(config), names, timeout=timeout)
    fit = dict(zip(names, map(_fits, names, values), strict=True))
    return [name for name in names if fit[name]], [name for name in names if not fit[name]]


def _references(node: Element, ignored: Collection[Element] = ()) -> Iterator[str]:
    """Yields the identifiers of the declarations and definitions that an expression names."""
    for tag in ("OpDeclNodeRef", "UserDefinedOpKindRef"):
        yield from (ref.findtext("UID") for ref in node.iter(tag) if ref not in ignored)


def unread(
    module: Path, settings: TraceConfig, fields: Collection[str], *, timeout: float,
) -> list[str]:
    """
    Lists the variables that no field reads, neither by name nor through the definition of
    an operator or its override in the configuration.

    Raises
        ToolError: the module does not parse or has no variables.
    """
    table = symbols(module, timeout=timeout)
    operators = (uid.text for uid in table.module.findall("UserDefinedOpKindRef/UID"))
    names = table.variables | {uid: table.entries[uid].findtext("uniquename") for uid in operators}
    known = {name: uid for uid, name in names.items()}
    overrides = {known[old]: known[new] for old, new in _OVERRIDE.findall(settings.behavior)
                 if old in known and new in known}
    pending = [uid for uid, name in names.items() if name in fields]
    read, replaced = set(), defaultdict(set)
    while pending:
        uid = pending.pop()
        node = table.entries.get(uid)
        if uid in read or node is None:
            continue
        read.add(uid)
        if uid in overrides:
            pending.append(overrides[uid])
            continue
        # An INSTANCE lists a replacement for each declaration of its module, also for those
        # that the definition does not read.
        listed = set()
        for declaration, value in node.iter("Subst"):
            listed.update(declaration.iter(), value.iter())
            replaced[declaration.findtext("UID")].update(_references(value))
        pending.extend(_references(node, listed))
        pending.extend(new for old in read for new in replaced[old])
    return [name for uid, name in table.variables.items() if uid not in read]
