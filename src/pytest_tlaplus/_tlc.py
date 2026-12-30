"""Interpret complete TLC runs. A result that is not fully understood is a ToolError."""

import re
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from . import _tools, timing
from ._config import TraceConfig
from ._tools import ToolError
from ._watch import Revision, read, revision


def _snapshot(module: Path) -> dict[Path, Revision]:
    library = module.parent.resolve()
    try:
        return {
            library / path.name: revision(path)
            for path in library.glob("*.tla") if path.is_file()
        }
    except OSError as exc:
        raise ToolError(f"Cannot check model revisions: {exc}") from exc


@dataclass(frozen=True)
class Search:
    initial: int
    generated_initial: int
    depth: int
    generated: int
    distinct: int
    counterexample: tuple[str, ...]
    dependencies: dict[str, str]
    # The modules that TLC took from its jar.
    standard: frozenset[str] = frozenset()


def _read_search(
    result: subprocess.CompletedProcess, invariant: str | None, dependencies: dict[str, str],
    *, violation: str | None = None, workers: int = 1, bounded: bool = False,
) -> Search:
    output = result.stdout
    lines = output.splitlines()
    invalid = ToolError(f"Unexpected TLC result (exit {result.returncode})", transcript=output)

    def summary(pattern):
        matches = re.findall(pattern, output, re.M)
        if len(matches) != 1:
            raise invalid
        return matches[0]

    if not lines or not re.fullmatch(r"Finished in .+ at \([^)]+\)", lines[-1]):
        raise invalid
    initial_line = summary(r"^Finished computing initial states: (.+)$")
    unique = re.match(r"(\d+) distinct states? generated at ", initial_line)
    repeated = re.match(r"(\d+) states? generated, with (\d+) of them distinct at ", initial_line)
    if unique:
        generated_initial = initial = int(unique[1])
    elif repeated:
        generated_initial, initial = map(int, repeated.groups())
    else:
        raise invalid
    depth = int(summary(r"^The depth of the complete state graph search is (\d+)\.$"))
    generated, distinct, queued = map(int, summary(
        r"^(\d+) states generated, (\d+) distinct states found, (\d+) states left on queue\.$"
    ))
    if not (initial <= generated_initial <= generated and queued <= distinct):
        raise invalid
    # A constraint can exclude every initial state.
    if not initial and (distinct or generated != generated_initial):
        raise invalid
    successors = distinct - initial
    if not 0 <= successors <= generated - generated_initial:
        raise invalid
    if not 1 <= depth <= successors + 1 or (depth == 1 and successors):
        raise invalid

    errors = [line for line in lines if line.startswith("Error:")]
    completed = lines.count("Model checking completed. No error has been found.")
    states = tuple(re.split(r"^State (?=\d+: <)", output, flags=re.M)[1:])
    if result.returncode == 0:
        if completed != 1 or errors or states or queued:
            raise invalid
    elif violation or (result.returncode == 12 and invariant):
        expected = [
            violation or f"Error: Invariant {invariant} is violated.",
            "Error: The behavior up to this point is:",
        ]
        if completed or errors != expected or not initial or len(states) < 2:
            raise invalid
        # The depth leaves out a last state that a constraint excludes. Other workers can
        # finish a deeper level before TLC stops for the violation.
        if depth < len(states) - bounded or (workers == 1 and depth > len(states)):
            raise invalid
        for index, state in enumerate(states, start=1):
            if not state.startswith(f"{index}: <") or not _STATE.search(state):
                raise invalid
    else:
        raise invalid
    return Search(initial, generated_initial, depth, generated, distinct, states, dependencies)


# The variables of a state, or its view.
_STATE = re.compile(r"^(?:(?:/\\ )?\w+ = .+|\{ ?<<.+)", re.M)


class PropertyViolation(AssertionError):
    """The model breaks one of its own properties, whatever the application does."""

    result = None

    def __init__(self, message: str, states: tuple[str, ...] = ()):
        super().__init__(message)
        # As TLC numbers and prints them.
        self.states = states


def _raise_violation(result: subprocess.CompletedProcess, config: str, workers: int) -> None:
    """
    Returns if the result is anything else than a complete counterexample.

    Raises
        PropertyViolation: the model breaks a property. The exception holds the states.
        ToolError: the counterexample is not complete.
    """
    output = result.stdout
    errors = [line for line in output.splitlines() if line.startswith("Error:")]
    complete = re.search(r"^Finished in .+ at \([^)]+\)\s*\Z", output, re.M)
    if complete and errors and "Model checking completed." not in output:
        first = errors[0]
        heading = first.removeprefix("Error: ")
        if result.returncode == 12 and re.fullmatch(
            r"Invariant \w+ is violated by the initial state:", heading
        ) and len(errors) == 1:
            state = output.split(first, 1)[1].split("Finished in ")[0].strip()
            if _STATE.search(state):
                state = f"1: <Initial predicate>\n{state}"
                raise PropertyViolation(f"{heading}\nState {state}", (state,))
        if result.returncode == 13 and errors == [
            "Error: Temporal properties were violated.",
            "Error: The following behavior constitutes a counter-example:",
        ] and "State 1: <" in output:
            names = re.findall(r"^ *PROPERT(?:Y|IES)\s+(\w+)", config, re.M)
            if len(names) == 1:
                heading += f" ({names[0]})"
            raise PropertyViolation(heading + "\nState 1: <" + output.split("State 1: <", 1)[1])
        if (result.returncode == 11 and heading == "Deadlock reached.") or (
            result.returncode == 12 and re.fullmatch(r"Invariant \w+ is violated\.", heading)
        ):
            search = _read_search(result, None, {}, violation=first, workers=workers, bounded="CONSTRAINT" in config)
            states = "".join(f"State {state}" for state in search.counterexample)
            raise PropertyViolation(f"{heading}\n{states.rstrip()}", search.counterexample)


def standalone(module: Path, config: Path, *, timeout: float = 30, workers: int = 1) -> Search:
    with TemporaryDirectory(prefix="pytest-tlaplus-") as directory:
        work = Path(directory)
        try:
            (work / module.name).write_bytes(module.read_bytes())
            (work / f"{module.stem}.cfg").write_bytes(config.read_bytes())
        except OSError as exc:
            raise ToolError(f"Cannot stage model and configuration: {exc}") from exc
        search = _run(module, work, module.stem, None, standalone=True,
                      timeout=timeout, workers=workers)
        if not search.initial:
            raise ToolError("Model has no initial states")
        return search


# What TLC finds wrong with a configuration or its constants, before it looks at any state.
_REFUSAL = re.compile(r"^(?:Error)?: ((?:[^\n]*configuration file|Assumption line).*?)\s*^Finished in ", re.M | re.S)


def check_accepted(result: subprocess.CompletedProcess, module: Path) -> None:
    """
    Reads whether TLC accepted the configuration of the module and began the search.

    Raises
        ToolError: TLC refused it. The message holds the reason.
    """
    if result.returncode and (refusal := _REFUSAL.search(result.stdout)):
        raise ToolError(f"TLC cannot check {module.stem}. {refusal[1]}", transcript=result.stdout)


def _run(
    module: Path, work: Path, name: str, invariant: str | None, *options: str,
    standalone: bool = False, checked: bool = False, timeout: float = 30, workers: int = 1,
    revisions: dict[Path, Revision] | None = None, jvm: tuple[str, ...] = (),
) -> Search:
    """
    Runs TLC on `name` in `work`. `invariant` is one that the model may break. A run is
    `standalone` with the project's configuration, and `checked` if that names invariants.

    Raises
        PropertyViolation: a standalone or checked run finds a counterexample.
        ToolError: TLC gives no complete answer, or a module changed while it ran.
    """
    if revisions is None:
        revisions = _snapshot(module)
    result, measurement = _tools.tlc(
        name, *([] if standalone else ["-deadlock"]), *options,
        library=module.absolute().parent, work=work, timeout=timeout, workers=workers, jvm=jvm,
    )
    check_accepted(result, module)
    dependencies, standard = _dependencies(result.stdout, module, work, name, revisions)
    config = (work / f"{name}.cfg").read_text("utf-8", errors="replace")
    if result.returncode and (standalone or checked):
        _raise_violation(result, config, workers)
    if result.returncode and standalone:
        raise ToolError(f"Unresolved standalone check (exit {result.returncode}). "
                        "Check the model and configuration with TLC", transcript=result.stdout)
    search = _read_search(result, invariant, dependencies, bounded="CONSTRAINT" in config)
    search = replace(search, standard=standard)
    runs = timing._runs.get()
    if runs is not None:
        if measurement is None:
            raise ToolError("Missing or inconsistent TLC timing data", transcript=result.stdout)
        runs.append(measurement)
    return search


def _dependencies(output, module, work, name, siblings):
    parsed_files = re.findall(r"^Parsing file (.+)$", output, re.M)
    parsed_modules = {Path(path).stem for path in parsed_files}
    processed = set(re.findall(r"^Semantic processing of module (\w+)$", output, re.M))
    if not {name, module.stem} <= parsed_modules or parsed_modules != processed:
        raise ToolError("Incomplete TLC module evidence", transcript=output)

    dependencies, standard = {}, set()
    workspace = work.resolve()
    library = module.parent.resolve()
    for parsed in parsed_files:
        path = Path(parsed)
        path = path.parent.resolve() / path.name
        if path.parent == workspace:
            # TLC unpacks the modules of its jar here.
            standard.add(path.stem)
            continue
        if path not in siblings:
            raise ToolError(f"Unexpected imported module: {path}")
        try:
            content, _ = read(path)
            if revision(path) != siblings[path]:
                raise ToolError(f"Imported module changed during verification: {path}")
        except OSError as exc:
            raise ToolError(f"Cannot read imported module {path}: {exc}") from exc
        if path != library / module.name:
            dependencies[path.name] = sha256(content).hexdigest()
    return dependencies, frozenset(standard - {name})


@contextmanager
def _model_workspace(
    module: Path, invariants: tuple[str, ...], settings: TraceConfig
) -> Iterator[Path]:
    if module.suffix != ".tla" or not module.is_file():
        raise ToolError(f"Cannot find TLA+ module {module}")
    with TemporaryDirectory(prefix="pytest-tlaplus-") as directory:
        work = Path(directory)
        (work / module.name).write_bytes(module.read_bytes())
        rules = "".join(f"INVARIANT {name}\n" for name in invariants)
        (work / f"{module.stem}.cfg").write_text(settings.behavior + rules)
        yield work


def violates(module: Path, invariant: str, settings: TraceConfig, *, timeout: float = 30) -> bool:
    with _model_workspace(module, (invariant,), settings) as work:
        search = _run(module, work, module.stem, invariant, timeout=timeout)
    if not search.initial:
        raise ToolError("Model has no initial states")
    return bool(search.counterexample)
