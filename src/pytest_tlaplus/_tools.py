"""Locate and run the Java tools. Every failure becomes a ToolError that is safe to print."""

import os
import re
import shutil
import stat
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from . import timing

_VERSION = "Version 2.19 of 08 August 2024"
_JAR = "Set TLA2TOOLS_JAR to the path of tla2tools.jar from TLA+ tools 1.7.4"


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


def jar() -> str:
    """
    Resolves the jar named by TLA2TOOLS_JAR.

    Raises
        MissingTool: the variable is unset or names no file.
        ToolError: the path is not a regular file or cannot be read.
    """
    configured = os.environ.get("TLA2TOOLS_JAR")
    if not configured:
        raise MissingTool(_JAR)
    try:
        path = Path(configured)
        if not stat.S_ISREG(path.stat().st_mode):
            raise ToolError(_JAR)
        return str(path.resolve())
    except FileNotFoundError as exc:
        raise MissingTool(_JAR) from exc
    except OSError as exc:
        raise ToolError(f"Cannot access TLA2TOOLS_JAR: {exc}") from exc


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
        return subprocess.run(command, cwd=work, stdout=subprocess.PIPE, stderr=stderr,
                              text=True, timeout=timeout)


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
        ToolError: the module does not parse, or the export fails.
    """
    library = module.absolute().parent
    with TemporaryDirectory(prefix="pytest-tlaplus-sany-") as directory:
        work = Path(directory)
        result = java(*QUICK, "-cp", jar(), "tla2sany.xml.XMLExporter", "-o", "-I", str(library),
                      module.name, work=work, timeout=timeout, operation="SANY variable discovery",
                      stderr=subprocess.PIPE)
        if not result.returncode:
            return result.stdout
        # The exporter drops the position of a syntax error. SANY itself prints it.
        check_syntax(module.stem, library=library, work=work, timeout=timeout)
    raise ToolError(f"SANY variable discovery failed (exit {result.returncode})",
                    transcript=(result.stderr or "") + result.stdout)


# A short run finishes sooner with only the C1 compiler, and concurrent xdist workers stop
# competing for C2 compiler threads. Long state searches still need C2.
QUICK = ("-XX:TieredStopAtLevel=1",)

def java_executable() -> str | None:
    """
    Finds the java that a launch from a work directory runs. Relative PATH entries
    resolve against that directory, which never holds java.
    """
    entries = os.environ.get("PATH", os.defpath).split(os.pathsep)
    return shutil.which("java", path=os.pathsep.join(e for e in entries if os.path.isabs(e)))


def launch_settings() -> tuple[str | None, ...]:
    """
    Returns the environment that selects the JVM and adds to its options. The macOS
    launcher picks the JVM from JAVA_HOME.
    """
    return tuple(os.environ.get(name)
                 for name in ("JAVA_HOME", "JAVA_TOOL_OPTIONS", "JDK_JAVA_OPTIONS", "_JAVA_OPTIONS"))


# JVM options whose whole effect is in their text. An argument file, an agent, a flags
# file or a property that names a file can change while the option stays the same.
_STATED_OPTION = re.compile(
    r"-X(?:ms|mx|ss)\d+[kKmMgGtT]?"
    r"|-XX:[+-]\w+"
    r"|-XX:(?!\w*(?i:file|flags|path|dir))\w+=[\w.+-]*"
    r"|-D(?![\w.]*(?i:file|path|dir|properties|config|policy)=)[\w.]+=[^/\\@\s]*"
)


def reproducible_launch() -> bool:
    """
    Whether the environment alone decides which java runs and with which options. A
    relative PATH entry resolves against each launch's work directory, and some options
    read files that can change while the option stays the same.
    """
    entries = os.environ.get("PATH", os.defpath).split(os.pathsep)
    options = " ".join(filter(None, launch_settings()[1:])).split()
    return (all(os.path.isabs(e) for e in entries)
            and all(_STATED_OPTION.fullmatch(option) for option in options))


# TLC's fingerprint set is an RMI object, so a listener thread stays in native code. At exit
# HotSpot waits at least 300 ms for such threads unless told otherwise.
_PROMPT_EXIT = "-XX:UserThreadWaitAttemptsAtExit=0"
_supported: dict[tuple, bool] = {}


def _prompt_exit(timeout: float) -> tuple[str, ...]:
    """
    Returns the option that lets TLC exit as soon as it finishes, if this JVM accepts it.
    Older JVMs refuse to start with an unknown option.
    """
    java = java_executable()
    if java is None or not reproducible_launch():
        return ()
    try:
        path = Path(java).resolve()
        found = path.stat()
    except OSError:
        return ()
    key = (path, found.st_ino, found.st_mtime_ns, launch_settings())
    if key not in _supported:
        # Like any launch, the probe keeps whatever the JVM writes out of the project.
        try:
            with TemporaryDirectory(prefix="pytest-tlaplus-") as work:
                probe = subprocess.run([java, f"-Djava.io.tmpdir={work}", _PROMPT_EXIT, "-version"],
                                       cwd=work, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                       timeout=timeout)
        except (OSError, subprocess.TimeoutExpired):
            return ()
        _supported[key] = probe.returncode == 0
    return (_PROMPT_EXIT,) if _supported[key] else ()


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
    arguments = ("-XX:+UseParallelGC", *_prompt_exit(timeout), *jvm, f"-DTLA-Library={library}",
                 "-cp", jar(), "tlc2.TLC", "-workers", str(workers), *options, name)
    measurement = None
    if timing._runs.get() is None:
        result = java(*arguments, work=work, timeout=timeout, operation="TLC")
    else:
        with _launch_errors("TLC", timeout):
            result, measurement = timing._timed_run(
                ["java", f"-Djava.io.tmpdir={work}", *arguments], cwd=work, timeout=timeout,
            )
    if f"TLC2 {_VERSION}" not in result.stdout:
        raise ToolError("Cannot verify TLC version. Use TLA+ tools 1.7.4", transcript=result.stdout)
    if result.returncode and re.search(r"^Error: Parsing or semantic analysis failed\.$", result.stdout, re.M):
        if problem := parse_error(result.stdout, f"{name}.tla"):
            raise ToolError(problem)
    return result, measurement
