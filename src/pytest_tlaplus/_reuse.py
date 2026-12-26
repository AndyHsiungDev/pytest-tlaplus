"""Reuse a TLC graph while every input that shapes it is unchanged."""

import os
import re
import threading
from collections import OrderedDict
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import NamedTuple

from . import _graph, _tools
from ._config import TraceConfig
from ._graph import Graph
from ._store import Store
from ._tlc import Search
from ._tools import ToolError
from ._watch import Watch

Sources = tuple[tuple[str, str], ...]


class Key(NamedTuple):
    """Every input that shapes a graph."""

    module: str
    sources: Sources
    tools: tuple
    behavior: str
    bounds: tuple[str, ...]
    checked: tuple[str, ...]
    fields: tuple[str, ...]
    rules: tuple[str, ...]


class GraphCache:
    """
    Graphs that one pytest session has used, and the store that it shares with other
    processes. The least recently used graph goes first once `capacity` is reached.
    """

    def __init__(self, store: Store | None = None, *, capacity: int = 16):
        self.store = store
        self.capacity = capacity
        # The state variables of each module that SANY has parsed.
        self.names: dict[tuple, tuple[str, ...]] = {}
        self._graphs: OrderedDict[Key, Graph] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: Key) -> Graph | None:
        with self._lock:
            graph = self._graphs.get(key)
            if graph is not None:
                self._graphs.move_to_end(key)
            return graph

    def put(self, key: Key, graph: Graph) -> None:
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


# A model that reads the clock, randomness or TLC registers can explore differently on
# every run, so each check keeps its own TLC run. TLA+ needs no space before a name, as in
# `\leqJavaTime`, so a name counts wherever it occurs.
_RUNTIME = re.compile(rb"RandomElement|RandomSubset|RandomSetOfSubsets|TLCGet|TLCSet|JavaTime")
# The standard modules that hold no other operator of that kind. TLC tells which modules it
# took from its jar. One that is not listed here can differ on every run, as Randomization does.
_STANDARD = {"Bags", "FiniteSets", "Integers", "Naturals", "RealTime", "Reals", "Sequences", "TLC"}
# Java code can replace operators. TLC looks for it in the model's directory, in a class named
# like a module and in this index.
_OVERRIDES = "tlc2/overrides/TLCOverrides.class"
_LOADABLE = re.compile(r"(?i).*\.(tla|class)|tlc2")
# How often a check looks at its inputs before it gives up on a kept graph. Other files next to
# them can come and go all the time, and another look is much shorter than a TLC run.
_LOOKS = 10


# Each check reads the models again. Only the work on a text that it has seen is saved.
@lru_cache(maxsize=1024)
def _digest(text: bytes) -> str | None:
    """Returns None for TLA+ text that uses runtime operators."""
    return None if _RUNTIME.search(text) else sha256(text).hexdigest()


def _plain(folder: Path) -> bool:
    """
    Whether Java takes the path as it is. It splits paths at the path separator, decodes
    them with the locale and prints them resolved.
    """
    paths = str(folder), os.path.realpath(folder)
    return all(path.isascii() and os.pathsep not in path for path in paths)


def _sources(library: Path, watch: Watch, copy: Path | None = None) -> Sources | None:
    """
    Returns the name and digest of each module in `library`, and writes the same text to
    `copy` if given. Returns None if a file cannot be read or written, or if TLC could load
    something there that a digest cannot pin: Java code, which can read anything at run
    time, a module whose name differs only in letter case, a link or a folder in place of a
    module, or a module that uses runtime operators.
    """
    sources = []
    try:
        watch.add(library)
        with os.scandir(library) as entries:
            for entry in entries:
                if not _LOADABLE.fullmatch(entry.name):
                    continue
                if not entry.name.endswith(".tla") or not entry.is_file(follow_symlinks=False):
                    return None
                content = watch.read(entry)
                digest = _digest(content)
                if digest is None:
                    return None
                if copy is not None:
                    # Two names can be the same one where the copy goes.
                    with open(copy / entry.name, "xb") as file:
                        file.write(content)
                sources.append((entry.name, digest))
    except OSError:
        return None
    return tuple(sorted(sources))


def identify(
    module: Path, settings: TraceConfig, fields: tuple[str, ...], rules: tuple[str, ...],
) -> Key | None:
    """
    Names the graph that TLC would build from the inputs of one moment. Returns None when
    the graph may differ between runs or its inputs cannot be read, so the caller runs TLC
    as if there were no cache and reports any error the same way.
    """
    library = module.absolute().parent
    expressions = " ".join((settings.behavior, *fields, *rules)).encode()
    for _ in range(_LOOKS):
        watch = Watch()
        sources, tools, plain = _sources(library, watch), _tools.toolchain(watch), _plain(library)
        if watch.unchanged():
            if sources is None or tools is None or not plain or _digest(expressions) is None:
                return None
            # The requested name, not the target of a link, so SANY still checks the module name.
            return Key(module.name, sources, tools, settings.behavior, settings.bounds,
                       settings.checked, tuple(fields), tuple(rules))
    return None


def load(
    module: Path, settings: TraceConfig, fields: tuple[str, ...], rules: tuple[str, ...],
    *, timeout: float = 30,
) -> Graph:
    """
    Returns the state graph of the module. Inside `caching`, TLC runs only if neither this
    session nor its store holds the graph of the current inputs.

    Raises
        ToolError: the graph cannot be built, or a module changed while TLC ran.
    """
    if module.suffix != ".tla" or not module.is_file():
        raise ToolError(f"Cannot find TLA+ module {module}")
    cache = _cache.get()
    key = None if cache is None else identify(module, settings, fields, rules)
    if key is None:
        return _graph.build(module, settings, fields, rules, timeout=timeout)
    store = cache.store
    graph = cache.get(key) or _restore(store, key)
    if graph is None:
        # SANY and TLC can take `timeout` seconds each, and TLC runs again for a broken model.
        with store.turn(key, 3 * timeout) if store else nullcontext() as waited:
            if not waited:
                graph = _restore(store, key)
                if graph is None:
                    return _build_shared(cache, key, module, settings, timeout)
        if waited:
            # Every input can have changed since.
            return load(module, settings, fields, rules, timeout=timeout)
    cache.put(key, graph)
    return graph


def _restore(store: Store | None, key: Key) -> Graph | None:
    dump = store and store.read(key)
    try:
        return dump and _graph.decode(dump, key.fields, key.rules, bounded=bool(key.bounds))
    except ToolError:
        # A damaged record. The build that follows replaces it.
        return None


def _build_shared(
    cache: GraphCache, key: Key, module: Path, settings: TraceConfig, timeout: float,
) -> Graph:
    """
    Runs SANY and TLC on a copy of the module's directory and from a copy of the jar, so
    that the graph comes from exactly what `key` names, and keeps the graph for later
    checks. If anything else could have shaped it, the tools run in place instead.

    Raises
        ToolError: the graph cannot be built, or the directory no longer holds what TLC read.
    """
    source, copied = module.absolute().parent.resolve(), Watch()
    with TemporaryDirectory(prefix="pytest-tlaplus-") as directory:
        library, tools, work = (Path(directory, name) for name in ("model", "tools", "work"))
        for folder in (library, tools, work):
            folder.mkdir()
        jar = _tools.copy_released_jar(tools)
        if _sources(source, copied, library) != key.sources or jar is None or not _plain(library):
            return _graph.build(module, settings, key.fields, key.rules, timeout=timeout)
        parsed = key.module, key.sources, key.tools
        try:
            with _tools.using(jar):
                dump = _graph.export(library / module.name, settings, key.fields, key.rules, work,
                                     timeout=timeout, names=cache.names.get(parsed))
        except ToolError as exc:
            raise _relocated(exc, library, source) from exc
    _confirm(module, source, copied, dump.search)
    if _tools.toolchain(Watch()) != key.tools:
        # The java cannot be copied, so another one can have run.
        return _graph.build(module, settings, key.fields, key.rules, timeout=timeout)
    graph = _graph.decode(dump, key.fields, key.rules, bounded=bool(key.bounds))
    cache.names[parsed] = dump.variables
    if dump.search.standard <= _STANDARD:
        cache.put(key, graph)
        if cache.store is not None:
            cache.store.write(key, dump)
    return graph


def _confirm(module: Path, source: Path, copied: Watch, search: Search) -> None:
    """
    Holds a build from a copy to the checks that a build in place gets: every module that
    TLC read is unchanged, and nothing appeared that TLC would have read instead.

    Raises
        ToolError: the directory moved, or one of these files changed, vanished or appeared.
    """
    if module.absolute().parent.resolve() != source:
        raise ToolError(f"TLA+ module directory changed during verification: {source}")
    read = {module.name, *search.dependencies}
    # TLC took these from its jar. A sibling of the same name would win now.
    standard = {f"{name}.tla" for name in search.standard}
    overrides = {str(Path(name).with_suffix(".class")) for name in read | standard} | {_OVERRIDES}
    for name in sorted(standard | overrides):
        path = source / name
        # A name that is too long for the file system is an error for Path.exists.
        if os.path.exists(path):
            kind = "Java override" if name in overrides else "imported module"
            raise ToolError(f"Unexpected {kind}: {path}")
    for name in sorted(read):
        path = source / name
        try:
            changed = copied.changed(path)
        except OSError as exc:
            raise ToolError(f"Cannot read imported module {path}: {exc}") from exc
        if changed:
            raise ToolError(f"Imported module changed during verification: {path}")


def _relocated(exc: ToolError, copy: Path, source: Path) -> ToolError:
    """Returns the error with the model's own directory in place of the deleted copy."""
    def fix(text: str) -> str:
        for name in {str(copy), str(copy.resolve())}:
            text = text.replace(name, str(source))
        return text

    return type(exc)(fix(str(exc)), transcript=fix(exc.transcript))
