"""Locate and run the Java tools. Every failure becomes a ToolError that is safe to print."""

import os
import re
import shutil
import stat
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from . import timing
from ._watch import Revision, Watch, read

_VERSION = "Version 2.19 of 08 August 2024"
_JAR = "Set TLA2TOOLS_JAR to the path of tla2tools.jar from TLA+ tools 1.7.4"
# The digest of that file. Another build can print the same version.
_RELEASE = "936a262061c914694dfd669a543be24573c45d5aa0ff20a8b96b23d01e050e88"
# The jar that takes the place of the configured one in this context.
_replacement = ContextVar[str | None]("jar_replacement", default=None)


class ToolError(RuntimeError):
    """
    A check that ended without a verdict. The message never holds tool output. The
    transcript does, and can contain complete model states.
    """

    def __init__(self, message: str, *, transcript: str = ""):
        super().__init__(message)
        self.transcript = transcript


class MissingTool(ToolError):
    """The configured jar or Java executable is absent."""


def _whole(path: str, name: str) -> str:
    """
    Returns a path that Java can search as one.

    Raises
        ToolError: the path holds a path separator, where Java would split it.
    """
    if os.pathsep in path:
        raise ToolError(f"Move {name}. Java cannot load it while its path contains {os.pathsep!r}")
    return path


def jar() -> str:
    """
    Resolves the jar that a launch would use, which TLA2TOOLS_JAR names outside `using`.

    Raises
        MissingTool: the variable is unset or names no file.
        ToolError: the path is not a regular file, cannot be read or holds a path separator.
    """
    if replacement := _replacement.get():
        return replacement
    configured = os.environ.get("TLA2TOOLS_JAR")
    if not configured:
        raise MissingTool(_JAR)
    try:
        path = Path(configured)
        if not stat.S_ISREG(path.stat().st_mode):
            raise ToolError(_JAR)
        resolved = str(path.resolve())
    except FileNotFoundError as exc:
        raise MissingTool(_JAR) from exc
    except OSError as exc:
        raise ToolError(f"Cannot access TLA2TOOLS_JAR: {exc}") from exc
    return _whole(resolved, "tla2tools.jar")


def copy_released_jar(folder: Path) -> str | None:
    """
    Copies the configured jar to the empty `folder`, where no change to the original and no
    file next to it can reach a launch. Returns None if it is not the released jar.
    """
    copy = folder / "tla2tools.jar"
    try:
        content, _ = read(jar())
        copy.write_bytes(content)
    except (OSError, ToolError):
        return None
    return str(copy) if sha256(content).hexdigest() == _RELEASE else None


@contextmanager
def using(path: str) -> Iterator[None]:
    """Launches the tools of this context from the jar at `path`."""
    token = _replacement.set(path)
    try:
        yield
    finally:
        _replacement.reset(token)


@contextmanager
def _launch_errors(operation: str, timeout: float) -> Iterator[None]:
    try:
        yield
    except FileNotFoundError as exc:
        raise MissingTool("Install Java and put java on PATH") from exc
    except subprocess.TimeoutExpired as exc:
        raise ToolError(
            f"{operation} timed out after {timeout} seconds. Check the model bounds and search size."
        ) from exc
    except (OSError, UnicodeError) as exc:
        raise ToolError(f"Could not run {operation}: {exc}") from exc


def java(
    *arguments: str, work: Path, timeout: float, operation: str, stderr: int = subprocess.STDOUT,
) -> subprocess.CompletedProcess:
    """
    Runs one JVM in `work`, which also receives its temporary files. The caller judges
    the exit status.

    Raises
        MissingTool: no java executable is on PATH.
        ToolError: the process cannot run, times out or prints undecodable text.
    """
    command = ["java", f"-Djava.io.tmpdir={work}", *arguments]
    with _launch_errors(operation, timeout):
        # Without `env`, Java would also see changes that os.environ does not show. A graph
        # is identified by what it shows.
        return subprocess.run(command, cwd=work, env=os.environ.copy(), stdout=subprocess.PIPE,
                              stderr=stderr, text=True, timeout=timeout)


def check_version(*, work: Path, timeout: float) -> None:
    """
    Confirms that the configured jar is the supported release.

    Raises
        MissingTool: the jar or Java is absent.
        ToolError: the jar holds another TLC version or does not run.
    """
    # TLC 2.19 exits with status 1 after printing its help banner.
    result = java("-cp", jar(), "tlc2.TLC", "-help", work=work, timeout=timeout, operation="TLC")
    if _VERSION not in result.stdout:
        raise ToolError("Unsupported TLC version. Set TLA2TOOLS_JAR to TLA+ tools 1.7.4")


def _semantic_errors(output: str) -> tuple[list[str], str | None]:
    """
    Collects located errors. SANY repeats the errors of an import for each module that
    extends it, and lists warnings after the errors.
    """
    details, module = {}, None
    blocks = re.findall(r"^\*\*\* Errors: \d+$(.*?)(?=^\*\*\* |^Semantic processing |^Error: |\Z)",
                        output, re.M | re.S)
    for block in blocks:
        for line in filter(None, map(str.strip, block.splitlines())):
            located = re.fullmatch(r"line \d+, col \d+ to line \d+, col \d+ of module (\w+)", line)
            if not located and not details:
                continue
            details[line] = None
            module = module or located[1]
    return list(details), module


def parse_error(output: str, filename: str) -> str | None:
    """
    Reduces a SANY transcript to the offending file, the positions and the reasons.
    Returns None when the transcript does not report a parsing problem.
    """
    details, module = _semantic_errors(output)
    if not details:
        useful = ("***Parse Error", "Was expecting", "Encountered", "Cannot find",
                  "Unknown operator", "Could not find", "Lexical error")
        details = [line.strip() for line in output.splitlines() if any(k in line for k in useful)]
        named = re.search(r"(?im)^\s*In module\s+(\w+)", output)
        module = named[1] if named else None
    if not details:
        return None
    if module:
        filename = module + ".tla"
    if filename == "PytestTrace.tla":
        filename += " (generated trace wrapper)"
    return "\n".join([filename, *details, "Check operator names, module syntax and sibling imports."])


def check_syntax(name: str, *, library: Path, work: Path, timeout: float) -> None:
    """
    Asks SANY to parse the module `name` from `work` or `library`.

    Raises
        MissingTool: the jar or Java is absent.
        ToolError: the module does not parse, or SANY gives no answer.
    """
    result = java(f"-DTLA-Library={library}", "-cp", jar(), "tla2sany.SANY", f"{name}.tla",
                  work=work, timeout=timeout, operation="SANY")
    output = result.stdout
    if (f"Semantic processing of module {name}" in output
            and "*** Errors:" not in output and "*** Abort" not in output):
        return
    if problem := parse_error(output, f"{name}.tla"):
        raise ToolError(problem)
    raise ToolError(f"SANY gave no answer for {name}.tla (exit {result.returncode}). "
                    "Check that TLA2TOOLS_JAR is TLA+ tools 1.7.4", transcript=output)


def export_declarations(module: Path, *, timeout: float) -> str:
    """
    Returns SANY's XML symbol table for a module.

    Raises
        MissingTool: the jar or Java is absent.
        ToolError: the module cannot be read or does not parse, or the export fails.
    """
    library = module.absolute().parent
    folder = _whole(str(library), module.name)
    with TemporaryDirectory(prefix="pytest-tlaplus-sany-") as directory:
        work = Path(directory)
        result = java(*QUICK, "-cp", jar(), "tla2sany.xml.XMLExporter", "-o", "-I", folder,
                      module.name, work=work, timeout=timeout, operation="SANY variable discovery",
                      stderr=subprocess.PIPE)
        if result.stdout and not result.returncode:
            return result.stdout
        # The exporter drops the position of a syntax error, and says nothing about a module
        # that it cannot open. SANY itself names both.
        check_syntax(module.stem, library=library, work=work, timeout=timeout)
    raise ToolError(f"SANY variable discovery failed (exit {result.returncode})",
                    transcript=(result.stderr or "") + result.stdout)


# A short run finishes sooner with only the C1 compiler, and concurrent xdist workers stop
# competing for C2 compiler threads. Long state searches still need C2.
QUICK = ("-XX:TieredStopAtLevel=1",)

# TLC's fingerprint set is an RMI object, so a listener thread stays in native code. At exit
# HotSpot waits at least 300 ms for such threads unless told otherwise.
PROMPT_EXIT = "-XX:UserThreadWaitAttemptsAtExit=0"


def tlc(
    name: str, *options: str, library: Path, work: Path, timeout: float, workers: int = 1,
    jvm: tuple[str, ...] = (),
) -> tuple[subprocess.CompletedProcess, timing.Timing | None]:
    """
    Runs TLC on the module `name` in `work`, with the extra JVM options `jvm`. The timing is
    None unless a caller measures this context and the process reported every boundary.

    Raises
        MissingTool: the jar or Java is absent.
        ToolError: the module does not parse, or another TLC version answered.
    """
    def launch(*jvm: str) -> tuple[subprocess.CompletedProcess, timing.Timing | None]:
        arguments = (*jvm, "-XX:+UseParallelGC", f"-DTLA-Library={library}", "-cp", jar(),
                     "tlc2.TLC", "-workers", str(workers), *options, name)
        if timing._runs.get() is None:
            return java(*arguments, work=work, timeout=timeout, operation="TLC"), None
        with _launch_errors("TLC", timeout):
            return timing._timed_run(["java", f"-Djava.io.tmpdir={work}", *arguments],
                                     cwd=work, timeout=timeout)

    result, measurement = launch(PROMPT_EXIT, *jvm)
    # An older JVM names the option that it does not know and refuses to start.
    if result.returncode and PROMPT_EXIT.removeprefix("-XX:") in result.stdout:
        result, measurement = launch(*jvm)
    if f"TLC2 {_VERSION}" not in result.stdout:
        raise ToolError("Cannot verify TLC version. Use TLA+ tools 1.7.4", transcript=result.stdout)
    if result.returncode and re.search(r"^Error: Parsing or semantic analysis failed\.$", result.stdout, re.M):
        if problem := parse_error(result.stdout, f"{name}.tla"):
            raise ToolError(problem)
    return result, measurement


# The macOS launcher picks the JVM from JAVA_HOME. The locale decides how older JVMs decode
# a module.
_JVM_OPTIONS = ("JAVA_TOOL_OPTIONS", "JDK_JAVA_OPTIONS", "_JAVA_OPTIONS")
_SETTINGS = (*_JVM_OPTIONS, "JAVA_HOME", "LC_ALL", "LC_CTYPE", "LANG")

# JVM options whose whole effect is in their text. An argument file, an agent, a flags
# file or a property that names a file can change while the option stays the same.
_STATED_OPTION = re.compile(
    r"-X(?:ms|mx|ss)\d+[kKmMgGtT]?"
    r"|-XX:[+-]\w+"
    r"|-XX:(?!\w*(?i:file|flags|path|dir))\w+=[\w.+-]*"
    r"|-D(?![\w.]*(?i:file|path|dir|properties|config|policy)=)[\w.]+=[^/\\@\s]*"
)


@lru_cache
def _released(jar: str, revision: Revision) -> bool:
    """
    Whether this revision of the file is the released jar.

    Raises
        OSError: the file cannot be read, or another revision has taken its place.
    """
    content, found = read(jar)
    if found != revision:
        # The cache would keep the answer for a file that nobody has read.
        raise OSError(f"{jar} changed")
    return sha256(content).hexdigest() == _RELEASE


def toolchain(watch: Watch) -> tuple | None:
    """
    Identifies the java and the environment in which a launch would run the released TLC now.
    Returns None if one of the tools is missing, or if a launch can depend on something
    else: another jar, community modules, a relative PATH entry, which resolves against the
    work directory of each launch, or an option that names a file, which can change while the
    option stays the same.
    """
    folders = os.environ.get("PATH", os.defpath).split(os.pathsep)
    options = " ".join(os.environ.get(name, "") for name in _JVM_OPTIONS).split()
    if not all(map(os.path.isabs, folders)) or not all(map(_STATED_OPTION.fullmatch, options)):
        return None
    try:
        path = jar()
        folder = os.path.dirname(path)
        watch.add(folder)
        # The manifest of the jar adds this sibling to the class path.
        if (os.path.lexists(os.path.join(folder, "CommunityModules.jar"))
                or not _released(path, watch.add(path))):
            return None
        # No revision shows which java comes first on PATH, or where links in the path of the
        # jar lead. So everything else is watched when java is looked up, and the links have
        # to lead to the same place afterwards.
        java = shutil.which("java")
        if java is None:
            return None
        tools = watch.add(java), tuple(map(os.environ.get, _SETTINGS))
        return tools if jar() == path else None
    except (OSError, ToolError):
        return None
