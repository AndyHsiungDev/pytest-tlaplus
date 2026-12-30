"""Extract complete finite state graphs annotated by TLC."""

import json
import re
from collections import defaultdict, deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from functools import cache, cached_property
from pathlib import Path
from tempfile import TemporaryDirectory
from types import MappingProxyType
from typing import NamedTuple
from xml.etree import ElementTree

from . import _tlc, _tools
from ._config import TraceConfig
from ._projection import Projection, Scalar, literal
from ._tlc import PropertyViolation, Search
from ._tools import ToolError
from ._watch import Revision


def _value(text: str) -> Scalar | dict[str, str]:
    if text in ("TRUE", "FALSE"):
        return text == "TRUE"
    if re.fullmatch(r"-?\d+", text):
        return int(text)
    if text.startswith('"'):
        return json.loads(text, strict=False)
    return {"tla": text}


class ModelValue(str):
    """The literal of a string that an observation holds in place of a model value."""


class Node(NamedTuple):
    """
    One model state, kept as TLA+ text. A check only compares text, so values are parsed
    when a report asks for them.
    """

    names: tuple[str, ...]
    texts: tuple[str, ...]
    fields: tuple[str, ...]
    key: tuple[str, ...]
    failed: frozenset[str]

    @property
    def values(self) -> dict[str, Scalar | dict[str, str]]:
        return {name: _value(text) for name, text in zip(self.names, self.texts)}

    @property
    def row(self) -> dict[str, Scalar]:
        return {field: _value(text) for field, text in zip(self.fields, self.key)}


# The action into each state and the state itself. The first action is None.
Steps = tuple[tuple[str | None, Node], ...]


# Tests in a session share graphs, so a graph is read-only once built. A traceback prints the
# arguments of each frame, and the states of a graph hold hidden values.
@dataclass(frozen=True, repr=False)
class Graph:
    nodes: Mapping[str, Node]
    initial: frozenset[str]
    edges: Mapping[str, tuple[tuple[str, str], ...]]
    dependencies: Mapping[str, str]
    # The path that TLC found to a state that breaks an invariant. The graph can lack that state.
    violation: Steps | None = None

    def __post_init__(self):
        object.__setattr__(self, "nodes", MappingProxyType(dict(self.nodes)))
        object.__setattr__(self, "edges", MappingProxyType({k: tuple(v) for k, v in self.edges.items()}))
        object.__setattr__(self, "dependencies", MappingProxyType(dict(self.dependencies)))

    @cached_property
    def actions(self) -> frozenset[str]:
        return frozenset(action for edges in self.edges.values() for action, _ in edges)

    @cached_property
    def named(self) -> frozenset[str]:
        """The fields that hold a model value in some state."""
        return frozenset(field for node in self.nodes.values() for field, text in zip(node.fields, node.key)
                         if isinstance(text, ModelValue))

    @cached_property
    def _permitted(self) -> dict[frozenset[str], "Graph"]:
        return {}

    @cached_property
    def _counterexamples(self) -> dict[frozenset[str], "Steps | None"]:
        return {}

    def __reduce__(self):
        # Read-only mappings cannot be pickled, and exceptions carry graphs.
        return Graph, (dict(self.nodes), self.initial, dict(self.edges), dict(self.dependencies), self.violation)


class Symbols(NamedTuple):
    """
    What SANY knows about a module, by SANY's own identifiers. The variables are in the
    order of their declaration, with inherited ones last.
    """

    entries: dict[str, ElementTree.Element]
    module: ElementTree.Element
    variables: dict[str, str]


def _declarations(xml: str, name: str) -> Symbols:
    """
    Reads SANY's symbol table. The root module also lists the declarations it inherits.

    Raises
        ValueError: the table is incomplete or contradicts itself.
    """
    root = ElementTree.fromstring(xml)
    if root.tag != "modules" or [n.text for n in root.findall("RootModule")] != [name]:
        raise ValueError("unexpected root module")
    context, = root.findall("context")
    entries = {}
    for entry in context.findall("entry"):
        uid, node = entry
        if uid.tag != "UID" or not uid.text or not uid.text.isdecimal() or uid.text in entries:
            raise ValueError("invalid symbol table")
        entries[uid.text] = node
    module, = (n for n in entries.values()
               if n.tag == "ModuleNode" and n.findtext("uniquename") == name)
    variables = {}
    for uid, decl in entries.items():
        if decl.tag != "OpDeclNode":
            continue
        kind, = decl.findall("kind")
        level, = decl.findall("level")
        identifier, = decl.findall("uniquename")
        if not identifier.text or (kind.text, level.text) not in (("2", "0"), ("3", "1")):
            raise ValueError("invalid declaration")
        if kind.text == "3":
            if not re.fullmatch(r"[A-Za-z0-9_]+", identifier.text):
                raise ValueError("invalid state variable")
            variables[uid] = identifier.text

    for ref in root.iter("OpDeclNodeRef"):
        uid, = ref.findall("UID")
        decl = entries.get(uid.text)
        if decl is None or decl.tag != "OpDeclNode":
            raise ValueError("unresolved declaration")
    refs = [uid.text for uid in module.findall("OpDeclNodeRef/UID")]
    seen = set(refs)
    if len(seen) != len(refs):
        raise ValueError("duplicate declaration")
    # Only the formal variable of an INSTANCE substitution may be absent.
    # References inside the replacement expression still need root entries.
    substituted = {uid.text for uid in context.findall(".//Subst/OpDeclNodeRef/UID")}
    if variables.keys() - seen - substituted:
        raise ValueError("incomplete state variable declarations")
    declared = {uid: variables[uid] for uid in seen if uid in variables}
    if len(declared) != len(set(declared.values())):
        raise ValueError("expected distinct state variables")

    def position(uid):
        file = entries[uid].findtext("location/filename", "")
        line, column = (int(entries[uid].findtext(f"location/{axis}/begin", "0")) for axis in ("line", "column"))
        return file != name, file, line, column

    return Symbols(entries, module, {uid: declared[uid] for uid in sorted(declared, key=position)})


def symbols(module: Path, *, timeout: float) -> Symbols:
    """
    Reads the declarations and definitions of the module, including inherited ones.

    Raises
        MissingTool: the jar or Java is absent.
        ToolError: the module does not parse or has no variables, or SANY's metadata is
            incomplete.
    """
    xml = _tools.export_declarations(module, timeout=timeout)
    try:
        found = _declarations(xml, module.stem)
    except (ValueError, ElementTree.ParseError) as exc:
        raise ToolError(f"Invalid SANY variable metadata: {exc}", transcript=xml) from exc
    if not found.variables:
        raise ToolError(f"{module.name} declares no variables")
    return found


def variables(module: Path, *, timeout: float = 30) -> tuple[str, ...]:
    """
    Lists every state variable of the module, including inherited ones.

    Raises
        MissingTool: the jar or Java is absent.
        ToolError: the module does not parse or has no variables, or SANY's metadata is
            incomplete.
    """
    return tuple(sorted(symbols(module, timeout=timeout).variables.values()))


def view_source(
    module: Path, variables: tuple[str, ...], fields: tuple[str, ...], rules: tuple[str, ...],
) -> str:
    # TLC uses VIEW for fingerprinting. Omitting any variable could merge states. A tuple
    # that is not in a set can come out under the wrong variable names instead.
    expressions = ", ".join((*variables, *fields, *rules))
    return f"""---- MODULE PytestTrace ----
EXTENDS {module.stem}
PTview == {{<<{expressions}>>}}
====
"""


# The label of a state, which TLC pads if it takes several lines.
_VIEW = re.compile(r"\{ ?<<(.*)>> ?\}")
_TOKENS = re.compile(r'"(?:\\.|[^"\\])*"|<<|>>|[][{}(),"]')
_CLOSE = {"<<": ">>", "[": "]", "(": ")", "{": "}"}


def _components(contents: str) -> list[str]:
    """
    Splits the contents of a printed VIEW tuple at their outer commas.

    Raises
        ValueError: the brackets are not balanced, or a component is empty.
    """
    parts, stack = [], []
    start = 0
    for token in _TOKENS.finditer(contents):
        item = token[0]
        if item == ",":
            if not stack:
                parts.append(contents[start:token.start()].strip())
                start = token.end()
        elif item in _CLOSE:
            stack.append(_CLOSE[item])
        elif item == '"' or (not item.startswith('"') and (not stack or stack.pop() != item)):
            raise ValueError("unbalanced VIEW value")
    parts.append(contents[start:].strip())
    if stack or not all(parts):
        raise ValueError("incomplete VIEW tuple")
    return parts


# A scalar as a label holds it, without a comma, an inner quote or an escape. If every piece
# between two ", " is one of these, no comma was part of a value.
_SIMPLE = re.compile(r'-?\d+|[A-Za-z0-9_]+|\\"[^"\\,\x00-\x1f]*\\"')
_MODEL_VALUE = re.compile(r"[A-Za-z0-9_]+")


def _simple(piece: str) -> str:
    if not _SIMPLE.fullmatch(piece):
        raise LookupError(piece)
    return piece.replace('\\"', '"')


def observed(field: str, text: str) -> str:
    """
    Returns the literal with which an observation holds a value of the model.

    Raises
        ValueError: an observation cannot hold the value.
    """
    value = _value(text)
    if not isinstance(value, dict):
        try:
            return literal(value)
        except ValueError as exc:
            raise ValueError(f"field {field}: {exc}") from None
    if _MODEL_VALUE.fullmatch(text):
        return ModelValue(literal(text))
    raise ValueError(f"expected a scalar projection for {field}")


def _node_reader(
    names: tuple[str, ...], projection: Projection, rules: tuple[str, ...],
) -> Callable[[str], Node]:
    """
    Returns a function that reads one graph label. States repeat the same few values, so it
    checks each distinct text once. It raises a ValueError for a label that does not hold
    exactly these variables, scalar fields and Boolean rules.
    """
    fields = projection.fields
    first = len(names)
    last = first + len(fields)
    # A field can also be a variable. Both columns must then agree.
    twins = [(field, names.index(field), i) for i, field in enumerate(fields, first) if field in names]
    simple = cache(_simple)
    origins = {}

    @cache
    def valid(text: str) -> str:
        _value(text)
        return text

    @cache
    def projected(field: str, text: str) -> str:
        result = observed(field, text)
        if origins.setdefault((field, result), text) != text:
            raise ValueError(f'{field} holds both {result} and {result[1:-1]}, which an observation cannot tell apart')
        return result

    @cache
    def failed(truth: tuple[str, ...]) -> frozenset[str]:
        if not all(v in ("TRUE", "FALSE") for v in truth):
            raise ValueError("expected Boolean rule results")
        return frozenset(rule for rule, value in zip(rules, truth) if value == "FALSE")

    def read(label: str) -> Node:
        view = _VIEW.fullmatch(label)
        if not view:
            raise ValueError("expected a VIEW tuple")
        try:
            texts = tuple(map(simple, view[1].split(", ")))
        except LookupError:
            texts = tuple(map(valid, _components(json.loads(f'"{view[1]}"'))))
        if len(texts) != last + len(rules):
            raise ValueError("wrong VIEW arity")
        for field, variable, column in twins:
            if texts[variable] != texts[column]:
                raise ValueError(f"contradictory projection for {field}")
        return Node(names, texts[:first], fields, tuple(map(projected, fields, texts[first:last])),
                    failed(texts[last:]))

    return read


def _reachable(graph: Graph, excluded: set[str]) -> tuple[set[str], int]:
    frontier = set(graph.initial) - excluded
    seen, depth = set(), 0
    while frontier:
        depth += 1
        seen.update(frontier)
        frontier = {
            target for source in frontier for _, target in graph.edges.get(source, ())
            if target not in seen and target not in excluded
        }
    return seen, depth


class Dump(NamedTuple):
    """A state graph as TLC printed it, with the variables behind its labels."""

    variables: tuple[str, ...]
    search: Search
    text: str


_NODE = re.compile(r'(-?\d+) \[label="(.*)"(,style = filled)?\];?')
_EDGE = re.compile(r'(-?\d+) -> (-?\d+) \[label="([^"\\]+)",.*\];')


# The search summary follows the last state.
_STEP = re.compile(r"\d+: <(\w+) [^\n]*>\n(.+?)(?:\n\d+ states generated, .*)?", re.S)


def _steps(states: tuple[str, ...], read: Callable[[str], Node]) -> Steps | None:
    """
    Reads a counterexample whose states are printed as their view, like the graph labels.

    Raises
        ToolError: a state cannot be read, or the last one breaks no rule.
    """
    steps = []
    for state in states:
        step = _STEP.fullmatch(state.strip())
        try:
            if not step:
                raise ValueError("expected an action and a state")
            # A graph label is the same text with escapes.
            steps.append((step[1] if steps else None, read(json.dumps(step[2])[1:-1])))
        except ValueError as exc:
            raise ToolError(f"Invalid TLC counterexample: {exc}") from exc
    if steps and not steps[-1][1].failed:
        raise ToolError("Invalid TLC counterexample: no broken rule")
    return tuple(steps) or None


def decode(
    dump: Dump, fields: tuple[str, ...], rules: tuple[str, ...], *, bounded: bool = False,
) -> Graph:
    """
    Reads a dump whose view holds the variables, `fields` and `rules`. TLC counts the states
    that a constraint excludes but does not print them, so a `bounded` dump can lack edges.

    Raises
        ToolError: the dump is incomplete or contradicts itself or the search summary.
    """
    search, lines = dump.search, dump.text.splitlines()
    if not search.initial or lines[:1] != ["strict digraph DiskGraph {"] or lines[-2:] != ["}", "}"]:
        raise ToolError("Incomplete TLC graph or no initial states")
    nodes, initial = {}, set()
    edges = defaultdict(list)
    read = _node_reader(dump.variables, Projection(fields), rules)
    for line in lines:
        if edge := _EDGE.fullmatch(line):
            source, target, action = edge.groups()
            edges[source].append((action, target))
        elif node := _NODE.fullmatch(line):
            key, label, start = node.groups()
            if key in nodes:
                raise ToolError("Duplicate TLC graph node")
            try:
                nodes[key] = read(label)
            except ValueError as exc:
                raise ToolError(f"Invalid TLC graph node: {exc}") from exc
            if start:
                initial.add(key)
        elif "->" in line or "[label=" in line:
            raise ToolError("Unsupported TLC graph entry")
    absent = search.generated - search.generated_initial - sum(map(len, edges.values()))
    if ((len(initial), len(nodes)) != (search.initial, search.distinct)
            or absent < 0 or absent and not bounded):
        raise ToolError("Incomplete TLC graph or missing action labels")
    if edges.keys() - nodes.keys() or any(t not in nodes for group in edges.values() for _, t in group):
        raise ToolError("Unknown TLC graph endpoint")
    graph = Graph(nodes, frozenset(initial), {
        k: tuple(dict.fromkeys(group)) for k, group in edges.items()
    }, search.dependencies, _steps(search.counterexample, read))
    reachable, depth = _reachable(graph, set())
    if reachable != nodes.keys() or depth != search.depth:
        raise ToolError("Inconsistent TLC graph reachability or depth")
    return graph


def export(
    module: Path, settings: TraceConfig, fields: tuple[str, ...], rules: tuple[str, ...],
    work: Path, *, timeout: float, revisions: dict[Path, Revision] | None = None,
    names: tuple[str, ...] | None = None,
) -> Dump:
    """
    Runs TLC in the empty directory `work`, after SANY unless `names` already lists the
    state variables.

    Raises
        ToolError: SANY or TLC gives no complete answer, or a module changed while TLC ran.
    """
    names = names or variables(module, timeout=timeout)

    def explore(folder: Path, checked: tuple[str, ...]) -> Dump:
        (folder / "PytestTrace.tla").write_text(view_source(module, names, fields, rules))
        (folder / "PytestTrace.cfg").write_text(
            f"{settings.behavior}VIEW PTview\n" + "".join(f"INVARIANT {name}\n" for name in checked))
        search = _tlc._run(module, folder, "PytestTrace", None,
                           "-view", "-dump", "dot,actionlabels", "graph.dot", checked=bool(checked),
                           timeout=timeout, revisions=revisions, jvm=_tools.QUICK)
        return Dump(names, search, (folder / "graph.dot").read_text())

    try:
        try:
            return explore(work, settings.checked)
        except PropertyViolation as exc:
            # TLC stops there, but the trace still needs a verdict from the whole graph.
            whole = work / "whole"
            whole.mkdir()
            dump = explore(whole, ())
            return dump._replace(search=replace(dump.search, counterexample=exc.states))
    except (OSError, UnicodeError) as exc:
        raise ToolError(f"Cannot stage or read TLC graph: {exc}") from exc


def build(
    module: Path, settings: TraceConfig, fields: tuple[str, ...], rules: tuple[str, ...],
    *, timeout: float,
) -> Graph:
    """
    Runs SANY and TLC on the module where it is.

    Raises
        ToolError: the graph cannot be built, or a module changed while TLC ran.
    """
    revisions = _tlc._snapshot(module)
    with TemporaryDirectory(prefix="pytest-tlaplus-") as directory:
        dump = export(module, settings, fields, rules, Path(directory),
                      timeout=timeout, revisions=revisions)
    return decode(dump, fields, rules, bounded=bool(settings.bounds))


def permitted(graph: Graph, required: frozenset[str]) -> Graph:
    """
    Keeps only the states that are reachable without visiting one that breaks a required
    rule.

    Raises
        ToolError: every initial state breaks a required rule.
    """
    # Every test of a report asks for it, and a large graph takes milliseconds to walk.
    if required not in graph._permitted:
        graph._permitted[required] = _permit(graph, required)
    return graph._permitted[required]


def _permit(graph: Graph, required: frozenset[str]) -> Graph:
    excluded = {k for k, node in graph.nodes.items() if node.failed & required}
    if not excluded:
        return graph
    initial = graph.initial - excluded
    if not initial:
        failed = {rule for k in graph.initial for rule in graph.nodes[k].failed & required}
        raise ToolError(f"No initial state satisfies {', '.join(sorted(failed))}")
    reachable, _ = _reachable(graph, excluded)
    nodes = {k: node for k, node in graph.nodes.items() if k in reachable}
    edges = {
        k: tuple(edge for edge in group if edge[1] in reachable)
        for k, group in graph.edges.items() if k in reachable
    }
    return Graph(nodes, initial, edges, graph.dependencies)


def counterexample(graph: Graph, required: frozenset[str]) -> Steps | None:
    """
    Finds a shortest path from an initial state to one that breaks a required rule.
    Returns None if every reachable state satisfies the rules.
    """
    # Every check of a session asks for it.
    if required not in graph._counterexamples:
        graph._counterexamples[required] = _shortest(graph, required)
    return graph._counterexamples[required]


def _shortest(graph: Graph, required: frozenset[str]) -> Steps | None:
    nodes = graph.nodes
    if graph.violation:
        return graph.violation
    if not any(node.failed & required for node in nodes.values()):
        return None
    # The order follows state contents, because fingerprints differ between runs.
    parents = {key: None for key in sorted(graph.initial, key=lambda key: nodes[key].texts)}
    pending = deque(parents)
    while not nodes[key := pending.popleft()].failed & required:
        for action, target in sorted(graph.edges.get(key, ()), key=lambda edge: (edge[0], nodes[edge[1]].texts)):
            if target not in parents:
                parents[target] = action, key
                pending.append(target)
    path = []
    while step := parents[key]:
        path.append((step[0], nodes[key]))
        key = step[1]
    return ((None, nodes[key]), *reversed(path))
