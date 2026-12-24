import os
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path

from . import _labels
from ._projection import Projection
from .contract import Contract, ToolError


def portable(path: Path, root: Path) -> str:
    """
    Names a file by its POSIX path from `root`, or by its absolute path when Windows has
    them on different drives.
    """
    try:
        return Path(os.path.relpath(path, root)).as_posix()
    except ValueError:
        return path.absolute().as_posix()


def _revision(module: Path) -> tuple[str, int, int, int]:
    try:
        stat = module.stat()
        return sha256(module.read_bytes()).hexdigest(), stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns
    except OSError as exc:
        raise ToolError(f"Cannot read TLA+ module {module}: {exc}") from exc


@contextmanager
def model_profile(contract: Contract, root: Path):
    module = contract.module.absolute()
    revision = _revision(module)
    profile = dict(
        model=portable(module, root),
        sha256=revision[0],
        fields=list(contract.fields),
        invariants=list(contract.invariants),
    )
    if contract.actions:
        profile["actions"] = {name: list(names) for name, names in contract.actions.items()}
    if contract.config:
        config_revision = _revision(contract.config)
        if contract._settings.digest != config_revision[0]:
            raise ToolError(f"TLC configuration changed before verification: {contract.config}")
        profile.update(config=portable(contract.config, root), config_sha256=config_revision[0])
    yield profile
    if contract.config and _revision(contract.config) != config_revision:
        raise ToolError(f"TLC configuration changed during verification: {contract.config}")
    if _revision(module) != revision:
        raise ToolError(f"TLA+ module changed during verification: {module}")


def rejection(record, profile, *, fault=None) -> str | None:
    if not isinstance(record, dict):
        return "invalid evidence record"
    for key in ("model", "sha256", "fields", "invariants"):
        if record.get(key) != profile[key]:
            return f"missing or mismatched {key}"
    for key in ("config", "config_sha256"):
        if record.get(key) != profile.get(key):
            return f"missing or mismatched {key}"
    imports = record.get("dependencies")
    if not isinstance(imports, dict):
        return "missing dependencies"
    if imports != profile["dependencies"]:
        paths = imports.keys() | profile["dependencies"].keys()
        changed = sorted(str(name) for name in paths if imports.get(name) != profile["dependencies"].get(name))
        return f"mismatched dependencies: {', '.join(changed)}"
    if "fault" not in record:
        return "missing fault classification"
    if record["fault"] != fault:
        return "fault run" if fault is None else "mismatched fault"
    rows = record.get("rows")
    if not isinstance(rows, list) or len(rows) < 2:
        return "invalid rows"
    if type(record.get("steps")) is not int or record["steps"] != len(rows) - 1:
        return "invalid steps"
    try:
        actions = _labels.normalize(profile.get("actions", {}))
        if _labels.normalize(record.get("actions", {})) != actions:
            return "mismatched actions"
        if actions and ("labels" not in record or "kind" not in record):
            return "missing labels or case classification"
        if "labels" in record:
            if not isinstance(record["labels"], list):
                return "invalid labels"
            _labels.resolve(actions, record["labels"], len(rows))
    except ValueError:
        return "invalid actions or labels"
    expected = "fault" if fault is not None else "control"
    if record.get("kind", expected) != expected or record.get("violates") is not None:
        return "invalid case classification"
    try:
        Projection(profile["fields"]).trace(rows)
    except ValueError:
        return "invalid row fields or values"
    writers = record.get("writers")
    if not isinstance(writers, list) or any(not isinstance(path, str) for path in writers):
        return "invalid writers"
    return None


def histories(node, record):
    """Expand a generated node without interpreting empty groups as evidence."""
    if isinstance(record, dict) and "examples" in record:
        examples = record["examples"]
        if len(record) != 1 or not isinstance(examples, list) or not examples:
            yield node, None
            return
        for index, example in enumerate(examples, 1):
            yield f"{node}::example[{index}]", example
    else:
        yield node, record


def controls(run, profile):
    if not isinstance(run, dict) or not isinstance(run.get("evidence"), dict):
        raise ValueError("Expected a decoded pytest-tlaplus report with evidence")
    if type(run.get("exitstatus")) is not int or run["exitstatus"] != 0:
        raise ValueError("Expected a successful pytest run")
    if run.get("complete", True) is not True:
        raise ValueError("Expected a complete successful pytest run")
    traces, excluded, labels = {}, {}, {}
    for parent, entry in run["evidence"].items():
        for node, record in histories(parent, entry):
            reason = rejection(record, profile)
            if reason:
                excluded[node] = reason
            else:
                traces[node] = record["rows"]
                labels[node] = record.get("labels")
    return traces, excluded, labels
