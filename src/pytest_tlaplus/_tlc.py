import os
import re
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from . import timing
from ._config import TraceConfig
from ._projection import Scalar


class ToolError(RuntimeError):
    pass


@dataclass(frozen=True)
class Search:
    initial: int
    generated_initial: int
    depth: int
    generated: int
    distinct: int
    counterexample: tuple[str, ...]
    dependencies: dict[str, str]


def _read_search(
    result: subprocess.CompletedProcess, invariant: str | None, dependencies: dict[str, str],
    *, violation: str | None = None,
) -> Search:
    output = result.stdout
    lines = output.splitlines()
    invalid = ToolError(f"Unexpected TLC result (exit {result.returncode})\n{output}")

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
    if not initial and (generated_initial or generated or distinct):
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
        if completed or errors != expected or not initial or len(states) < 2 or depth != len(states):
            raise invalid
        for index, state in enumerate(states, start=1):
            assignment = re.search(r"^(?:/\\ )?\w+ = .+", state, re.M)
            if not state.startswith(f"{index}: <") or not assignment:
                raise invalid
    else:
        raise invalid
    return Search(initial, generated_initial, depth, generated, distinct, states, dependencies)


class PropertyViolation(AssertionError):
    """A standalone counterexample, independent of application observations."""


def _standalone_failure(result: subprocess.CompletedProcess, config: Path):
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
            if re.search(r"^(?:/\\ )?\w+ = .+", state, re.M):
                raise PropertyViolation(f"{heading}\nState 1: <Initial predicate>\n{state}")
        if result.returncode == 13 and errors == [
            "Error: Temporal properties were violated.",
            "Error: The following behavior constitutes a counter-example:",
        ] and "State 1: <" in output:
            names = re.findall(r"^ *PROPERT(?:Y|IES)\s+(\w+)", config.read_text(), re.M)
            if len(names) == 1:
                heading += f" ({names[0]})"
            raise PropertyViolation(heading + "\nState 1: <" + output.split("State 1: <", 1)[1])
        if (result.returncode == 11 and heading == "Deadlock reached.") or (
            result.returncode == 12 and re.fullmatch(r"Invariant \w+ is violated\.", heading)
        ):
            search = _read_search(result, None, {}, violation=first)
            states = "".join(f"State {state}" for state in search.counterexample)
            raise PropertyViolation(f"{heading}\n{states.rstrip()}")
    raise ToolError(f"Unresolved standalone check (exit {result.returncode}). "
                    f"Check the model and configuration with TLC.\n{output}")


def standalone(module: Path, config: Path) -> Search:
    with TemporaryDirectory(prefix="pytest-tlaplus-") as directory:
        work = Path(directory)
        try:
            (work / module.name).write_bytes(module.read_bytes())
            (work / f"{module.stem}.cfg").write_bytes(config.read_bytes())
        except OSError as exc:
            raise ToolError(f"Cannot stage model and configuration: {exc}") from exc
        search = _run(module, work, module.stem, None, standalone=True)
        if not search.initial:
            raise ToolError("Model has no initial states")
        return search


def _run(
    module: Path, work: Path, name: str, invariant: str | None, *options: str,
    standalone: bool = False,
) -> Search:
    jar = os.environ.get("TLA2TOOLS_JAR")
    if not jar or not Path(jar).is_file():
        raise ToolError("Set TLA2TOOLS_JAR to the path of tla2tools.jar from TLA+ tools 1.7.4")
    command = [
        "java", "-XX:+UseParallelGC", f"-Djava.io.tmpdir={work}",
        f"-DTLA-Library={module.absolute().parent}",
        "-cp", str(Path(jar).resolve()), "tlc2.TLC",
        "-workers", "1", *([] if standalone else ["-deadlock"]), *options, name,
    ]
    try:
        library = module.parent.resolve()
        siblings = {
            library / path.name: path.stat().st_ctime_ns
            for path in module.parent.glob("*.tla")
            if path != module and path.is_file()
        }
        runs = timing._runs.get()
        if runs is None:
            result = subprocess.run(
                command, cwd=work, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, timeout=30,
            )
        else:
            result, measurement = timing._timed_run(command, cwd=work, timeout=30)
    except FileNotFoundError as exc:
        raise ToolError("Install Java and put java on PATH") from exc
    except subprocess.TimeoutExpired as exc:
        raise ToolError("TLC timed out after 30 seconds. Check the model bounds and search size.") from exc
    except (OSError, UnicodeError) as exc:
        raise ToolError(f"Could not run TLC: {exc}") from exc
    dependencies = _dependencies(result.stdout, module, work, name, siblings)
    if standalone and result.returncode:
        _standalone_failure(result, work / f"{name}.cfg")
    search = _read_search(result, invariant, dependencies)
    if runs is not None:
        if measurement is None:
            raise ToolError(f"Missing or inconsistent TLC timing data\n{result.stdout}")
        runs.append(measurement)
    return search


def _dependencies(output, module, work, name, siblings):
    parsed_files = re.findall(r"^Parsing file (.+)$", output, re.M)
    parsed_modules = {Path(path).stem for path in parsed_files}
    processed = set(re.findall(r"^Semantic processing of module (\w+)$", output, re.M))
    if not {name, module.stem} <= parsed_modules or parsed_modules != processed:
        raise ToolError(f"Incomplete TLC module evidence\n{output}")

    dependencies = {}
    workspace = work.resolve()
    library = module.parent.resolve()
    for parsed in parsed_files:
        path = Path(parsed)
        path = path.parent.resolve() / path.name
        if path.parent == workspace or path == library / module.name:
            continue
        if path not in siblings:
            raise ToolError(f"Unexpected imported module: {path}")
        try:
            content = path.read_bytes()
            if path.stat().st_ctime_ns != siblings[path]:
                raise ToolError(f"Imported module changed during verification: {path}")
        except OSError as exc:
            raise ToolError(f"Cannot read imported module {path}: {exc}") from exc
        dependencies[path.name] = sha256(content).hexdigest()
    return dependencies


def first_mismatch(
    module: Path, wrapper: str, sample_count: int, constants: str
) -> tuple[int | None, dict[str, str]]:
    with TemporaryDirectory(prefix="pytest-tlaplus-") as directory:
        work = Path(directory)
        (work / "PytestTrace.tla").write_text(wrapper)
        (work / "PytestTrace.cfg").write_text(
            "INIT PTinit\nNEXT PTnext\nINVARIANT PTincomplete\n" + constants
        )
        search = _run(module, work, "PytestTrace", "PTincomplete")
    # Reaching the last sample falsifies PTincomplete and witnesses a full path.
    if search.counterexample:
        if len(search.counterexample) != sample_count:
            raise ToolError("Incomplete TLC trace witness")
        for index, state in enumerate(search.counterexample, start=1):
            indices = re.findall(r"^(?:/\\ )?PTindex = (\d+)$", state, re.M)
            if indices != [str(index)]:
                raise ToolError(f"Invalid TLC trace index at observation {index}")
        return None, search.dependencies
    if search.depth >= sample_count:
        raise ToolError("Complete search contradicts the missing trace witness")
    # TLC reports depth one even when no initial state matches.
    return (search.depth + 1 if search.initial else 1), search.dependencies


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
        (work / f"{module.stem}.cfg").write_text(
            f"INIT {settings.init}\nNEXT {settings.next}\n{rules}{settings.constants}"
        )
        yield work


def violates(module: Path, invariant: str, settings: TraceConfig) -> bool:
    with _model_workspace(module, (invariant,), settings) as work:
        search = _run(module, work, module.stem, invariant)
    if not search.initial:
        raise ToolError("Model has no initial states")
    return bool(search.counterexample)


@dataclass(frozen=True)
class Graph:
    states: dict[str, dict[str, Scalar]]
    edges: dict[str, list[tuple[str, str]]]
    initial: list[str]
    dependencies: dict[str, str]


def _state(label: str) -> dict[str, Scalar]:
    row = {}
    # TLC omits the conjunction prefix for a single variable.
    prefix = r"/\\ "
    assignments = [label]
    if label.startswith(prefix):
        assignments = label.removeprefix(prefix).split(r"\n" + prefix)
    for assignment in assignments:
        match = re.fullmatch(r'(\w+) = (TRUE|FALSE|-?\d+|\\"[^"\\]*\\")', assignment)
        if not match:
            raise ToolError(f"Unsupported TLC state: {label}")
        field, value = match.groups()
        if field in row:
            raise ToolError(f"Duplicate field in TLC state: {field}")
        if value.startswith("\\"):
            row[field] = value[2:-2]
        elif value in ("TRUE", "FALSE"):
            row[field] = value == "TRUE"
        else:
            row[field] = int(value)
    return row


def _decode_graph(search: Search, lines: list[str]) -> Graph:
    if not search.initial or lines[:1] != ["strict digraph DiskGraph {"] or lines[-2:] != ["}", "}"]:
        raise ToolError("Incomplete TLC graph")
    states, edges, initial = {}, {}, []
    for line in lines:
        node = re.fullmatch(r'(-?\d+) \[label="(.*)"(,style = filled)?\];?', line)
        edge = re.fullmatch(r'(-?\d+) -> (-?\d+) \[label="(\w+)",.*\];', line)
        if node:
            key, label, start = node.groups()
            if key in states:
                raise ToolError(f"Duplicate TLC state: {key}")
            states[key] = _state(label)
            if start:
                initial.append(key)
        elif edge:
            source, target, action = edge.groups()
            edges.setdefault(source, []).append((action, target))
        elif "->" in line or "[label=" in line:
            raise ToolError(f"Unsupported TLC graph entry: {line}")
    size = search.generated_initial + sum(map(len, edges.values()))
    if (len(initial), size, len(states)) != (search.initial, search.generated, search.distinct):
        raise ToolError("Incomplete graph or missing action labels")
    for source, outgoing in edges.items():
        if source not in states:
            raise ToolError(f"Unknown TLC edge source: {source}")
        for _, target in outgoing:
            if target not in states:
                raise ToolError(f"Unknown TLC edge target: {target}")
    return Graph(states, edges, initial, search.dependencies)


def dump_graph(module: Path, invariants: tuple[str, ...], settings: TraceConfig) -> Graph:
    with _model_workspace(module, invariants, settings) as work:
        search = _run(module, work, module.stem, None, "-dump", "dot,actionlabels", "graph.dot")
        try:
            graph = (work / "graph.dot").read_text().splitlines()
        except (OSError, UnicodeError) as exc:
            raise ToolError(f"Cannot read TLC graph: {exc}") from exc
    return _decode_graph(search, graph)
