"""Extract complete finite state graphs annotated by TLC."""

import json
import re
import threading
from collections import OrderedDict, defaultdict
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import MappingProxyType
from xml.etree import ElementTree

from . import _tlc, _tools
from ._config import TraceConfig
from ._projection import Projection, Scalar
from ._tlc import Search
from ._tools import ToolError


def plain(value: Scalar | Mapping[str, str]) -> Scalar | dict[str, str]:
    """Returns a node value as a new JSON-ready object."""
    return dict(value) if isinstance(value, Mapping) else value


# Tests in a session share graphs, so a graph is read-only once built.
@dataclass(frozen=True)
class Node:
    values: Mapping[str, Scalar | Mapping[str, str]]
    row: Mapping[str, Scalar]
    failed: frozenset[str]

    def __post_init__(self):
        values = {name: MappingProxyType(dict(value)) if isinstance(value, Mapping) else value
                  for name, value in self.values.items()}
        object.__setattr__(self, "values", MappingProxyType(values))
        object.__setattr__(self, "row", MappingProxyType(dict(self.row)))

    def copy_values(self) -> dict[str, Scalar | dict[str, str]]:
        return {name: plain(value) for name, value in self.values.items()}

    def __reduce__(self):
        # Read-only mappings cannot be pickled, and exceptions carry graphs.
        return Node, (self.copy_values(), dict(self.row), self.failed)


@dataclass(frozen=True)
class Graph:
    nodes: Mapping[str, Node]
    initial: frozenset[str]
    edges: Mapping[str, tuple[tuple[str, str], ...]]
    dependencies: Mapping[str, str]

    def __post_init__(self):
        object.__setattr__(self, "nodes", MappingProxyType(dict(self.nodes)))
        object.__setattr__(self, "edges", MappingProxyType({k: tuple(v) for k, v in self.edges.items()}))
        object.__setattr__(self, "dependencies", MappingProxyType(dict(self.dependencies)))

    def __reduce__(self):
        return Graph, (dict(self.nodes), self.initial, dict(self.edges), dict(self.dependencies))


def _declarations(xml: str, name: str) -> tuple[str, ...]:
    """
    Reads the state variables from SANY's symbol table. The root module also lists the
    declarations it inherits.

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
    names = [variables[uid] for uid in seen if uid in variables]
    if not names or len(names) != len(set(names)):
        raise ValueError("expected distinct state variables")
    return tuple(sorted(names))


def variables(module: Path, *, timeout: float = 30) -> tuple[str, ...]:
    """
    Lists every state variable of the module, including inherited ones.

    Raises
        MissingTool: the jar or Java is absent.
        ToolError: the module does not parse, or SANY's metadata is incomplete.
    """
    xml = _tools.export_declarations(module, timeout=timeout)
    try:
        return _declarations(xml, module.stem)
    except (ValueError, ElementTree.ParseError) as exc:
        raise ToolError(f"Invalid SANY variable metadata: {exc}", transcript=xml) from exc


def view_source(
    module: Path, settings: TraceConfig, variables: tuple[str, ...], fields: tuple[str, ...],
    rules: tuple[str, ...],
) -> str:
    # TLC uses VIEW for fingerprinting. Omitting any variable could merge states.
    expressions = ", ".join((*variables, *fields, *rules))
    return f"""---- MODULE PytestTrace ----
EXTENDS {module.stem}
PTview == <<{expressions}>>
====
"""


_TOKENS = re.compile(r'"(?:\\.|[^"\\])*"|<<|>>|[][{}(),"]')
_CLOSE = {"<<": ">>", "[": "]", "(": ")", "{": "}"}


def _components(text: str) -> list[str]:
    """
    Splits a printed VIEW tuple at its outer commas.

    Raises
        ValueError: the text is not one balanced tuple.
    """
    if not text.startswith("<<") or not text.endswith(">>"):
        raise ValueError("expected a VIEW tuple")
    contents = text[2:-2]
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


def _value(text: str) -> Scalar | dict[str, str]:
    if text in ("TRUE", "FALSE"):
        return text == "TRUE"
    if re.fullmatch(r"-?\d+", text):
        return int(text)
    if text.startswith('"'):
        return json.loads(text)
    return {"tla": text}


def _node(
    label: str, names: tuple[str, ...], projection: Projection, rules: tuple[str, ...],
) -> Node:
    parts = _components(json.loads(label))
    first = len(names)
    last = first + len(projection.fields)
    if len(parts) != last + len(rules):
        raise ValueError("wrong VIEW arity")
    values = {name: _value(text) for name, text in zip(names, parts)}
    row = {}
    for field, text in zip(projection.fields, parts[first:last]):
        value = _value(text)
        if isinstance(value, dict):
            raise ValueError(f"expected a scalar projection for {field}")
        if field in values and (type(values[field]) is not type(value) or values[field] != value):
            raise ValueError(f"contradictory projection for {field}")
        row[field] = value
    projection.state(row)
    truth = parts[last:]
    if not all(v in ("TRUE", "FALSE") for v in truth):
        raise ValueError("expected Boolean rule results")
    failed = frozenset(rule for rule, value in zip(rules, truth) if value == "FALSE")
    return Node(values, row, failed)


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


def _decode(
    search: Search, lines: list[str], names: tuple[str, ...], projection: Projection,
    rules: tuple[str, ...],
) -> Graph:
    if not search.initial or lines[:1] != ["strict digraph DiskGraph {"] or lines[-2:] != ["}", "}"]:
        raise ToolError("Incomplete TLC graph or no initial states")
    nodes, initial = {}, set()
    edges = defaultdict(list)
    for line in lines:
        node = re.fullmatch(r'(-?\d+) \[label=(".*")(,style = filled)?\];?', line)
        edge = re.fullmatch(r'(-?\d+) -> (-?\d+) \[label="([^"\\]+)",.*\];', line)
        if node:
            key, label, start = node.groups()
            if key in nodes:
                raise ToolError("Duplicate TLC graph node")
            try:
                nodes[key] = _node(label, names, projection, rules)
            except ValueError as exc:
                raise ToolError(f"Invalid TLC graph node: {exc}") from exc
            if start:
                initial.add(key)
        elif edge:
            source, target, action = edge.groups()
            edges[source].append((action, target))
        elif "->" in line or "[label=" in line:
            raise ToolError("Unsupported TLC graph entry")
    generated = search.generated_initial + sum(map(len, edges.values()))
    if (len(initial), generated, len(nodes)) != (search.initial, search.generated, search.distinct):
        raise ToolError("Incomplete TLC graph or missing action labels")
    if edges.keys() - nodes.keys() or any(t not in nodes for group in edges.values() for _, t in group):
        raise ToolError("Unknown TLC graph endpoint")
    graph = Graph(nodes, frozenset(initial), {
        k: tuple(dict.fromkeys(group)) for k, group in edges.items()
    }, search.dependencies)
    reachable, depth = _reachable(graph, set())
    if reachable != nodes.keys() or depth != search.depth:
        raise ToolError("Inconsistent TLC graph reachability or depth")
    return graph


# A model that reads the clock, randomness or TLC registers can explore differently on
# every run, so each check keeps its own TLC run.
_RUNTIME = re.compile(rb"\b(?:RandomElement|RandomSubset|RandomSetOfSubsets|RandomSubsetSet"
                      rb"|TLCGet|TLCSet|JavaTime|IOExec|IOEnv)\b")


class GraphCache:
    """
    Graphs that one pytest session has built, keyed by every input that shapes them.
    The least recently used graph goes first once `capacity` is reached.
    """

    def __init__(self, capacity: int = 16):
        self.capacity = capacity
        self._graphs: OrderedDict[tuple, Graph] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: tuple) -> Graph | None:
        with self._lock:
            graph = self._graphs.get(key)
            if graph is not None:
                self._graphs.move_to_end(key)
            return graph

    def put(self, key: tuple, graph: Graph) -> None:
        with self._lock:
            self._graphs[key] = graph
            self._graphs.move_to_end(key)
            while len(self._graphs) > self.capacity:
                self._graphs.popitem(last=False)


_cache = ContextVar[GraphCache | None]("graph_cache", default=None)


@contextmanager
def caching(cache: GraphCache | None) -> Iterator[None]:
    """Lets graph loads in this context reuse and fill `cache`, or none if it is None."""
    token = _cache.set(cache)
    try:
        yield
    finally:
        _cache.reset(token)


def _revision(path: Path) -> tuple:
    stat = path.stat()
    return str(path), stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def _loadable(path: Path) -> bool:
    """Whether TLC can load the file as a module or as a Java override of one."""
    return path.suffix.lower() in (".tla", ".class") and path.is_file()


def _identity(
    module: Path, settings: TraceConfig, fields: tuple[str, ...], rules: tuple[str, ...],
    timeout: float,
) -> tuple | None:
    """
    Names the graph that TLC would build now. Returns None when the graph may differ
    between runs or its inputs cannot be read, so the caller runs TLC as if there were no
    cache and reports any error the same way.
    """
    fields, rules = tuple(fields), tuple(rules)
    expressions = " ".join((*fields, *rules, settings.init, settings.next, settings.constants))
    launch = _tools.launch_settings()
    java = _tools.java_executable()
    if java is None or _RUNTIME.search(expressions.encode()) or not _tools.reproducible_launch():
        return None
    try:
        jar = Path(_tools.jar())
        sources = []
        for path in sorted(module.absolute().parent.resolve().iterdir()):
            if not _loadable(path):
                continue
            # Java overrides of module operators can read anything at run time.
            if path.suffix != ".tla":
                return None
            content = path.read_bytes()
            if _RUNTIME.search(content):
                return None
            sources.append((path.name, sha256(content).hexdigest()))
        tools = (_revision(jar), _revision(Path(java).resolve()))
    except (OSError, ToolError):
        return None
    return module.absolute().resolve(), tuple(sources), (settings, fields, rules, timeout, tools, launch)


def load(
    module: Path, settings: TraceConfig, fields: tuple[str, ...], rules: tuple[str, ...],
    *, timeout: float = 30,
) -> Graph:
    if module.suffix != ".tla" or not module.is_file():
        raise ToolError(f"Cannot find TLA+ module {module}")
    cache = _cache.get()
    key = None if cache is None else _identity(module, settings, fields, rules, timeout)
    if key is not None and (graph := cache.get(key)) is not None:
        return graph
    graph, copied = _build(module, settings, fields, rules, timeout=timeout)
    # TLC read only the copied files, so the graph belongs to the key that names them, as
    # long as the tools and options stayed the same.
    if key is not None and key[1] == copied:
        again = _identity(module, settings, fields, rules, timeout)
        if again is not None and again[2] == key[2]:
            cache.put(key, graph)
    return graph


def _stage(source: Path, target: Path) -> tuple[tuple[str, str], ...]:
    """
    Copies the files that TLC can load from `source` into `target`, and returns the name
    and digest of each copied module. A file that cannot be read is left out, so TLC
    reports a missing module only if it needs that one.
    """
    copied = []
    for path in sorted(source.iterdir()):
        if not _loadable(path):
            continue
        try:
            content = path.read_bytes()
        except OSError:
            continue
        (target / path.name).write_bytes(content)
        if path.suffix == ".tla":
            copied.append((path.name, sha256(content).hexdigest()))
    return tuple(copied)


def _confirm(source: Path, names: Iterable[str], copied: tuple[tuple[str, str], ...]) -> None:
    """
    Checks that every module TLC read still holds the copied text in `source`.

    Raises
        ToolError: such a module changed or can no longer be read.
    """
    digests = dict(copied)
    for name in names:
        path = source / name
        try:
            content = path.read_bytes()
        except OSError as exc:
            raise ToolError(f"Cannot read imported module {path}: {exc}") from exc
        if sha256(content).hexdigest() != digests.get(name):
            raise ToolError(f"Imported module changed during verification: {path}")


def _build(
    module: Path, settings: TraceConfig, fields: tuple[str, ...], rules: tuple[str, ...],
    *, timeout: float,
) -> tuple[Graph, tuple[tuple[str, str], ...]]:
    """
    Runs SANY and TLC on a copy of the module's directory, so the graph comes from exactly
    the copied text, whatever happens to the directory meanwhile. Also returns the name
    and digest of each copied module.

    Raises
        ToolError: the graph cannot be built, or a module that TLC read changed in the
            directory before TLC finished.
    """
    projection = Projection(fields)
    source = module.absolute().parent.resolve()
    with TemporaryDirectory(prefix="pytest-tlaplus-") as directory:
        library, work = Path(directory, "model"), Path(directory, "work")
        try:
            library.mkdir()
            work.mkdir()
            copied = _stage(source, library)
        except OSError as exc:
            raise ToolError(f"Cannot stage TLA+ modules: {exc}") from exc
        copy = library / module.name
        names = variables(copy, timeout=timeout)
        try:
            (work / "PytestTrace.tla").write_text(view_source(copy, settings, names, fields, rules))
            (work / "PytestTrace.cfg").write_text(
                f"INIT {settings.init}\nNEXT {settings.next}\nVIEW PTview\n{settings.constants}"
            )
            search = _tlc._run(copy, work, "PytestTrace", None,
                               "-view", "-dump", "dot,actionlabels", "graph.dot",
                               timeout=timeout, jvm=_tools.QUICK)
            lines = (work / "graph.dot").read_text().splitlines()
        except (OSError, UnicodeError) as exc:
            raise ToolError(f"Cannot stage or read TLC graph: {exc}") from exc
    _confirm(source, (module.name, *search.dependencies), copied)
    return _decode(search, lines, names, projection, rules), copied


def permitted(graph: Graph, required: frozenset[str]) -> Graph:
    """
    Keeps only the states that are reachable without visiting one that breaks a required
    rule.

    Raises
        ToolError: every initial state breaks a required rule.
    """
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
