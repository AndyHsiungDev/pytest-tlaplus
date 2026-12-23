"""Project-local model declarations, independent of pytest collection."""

import tomllib
from dataclasses import dataclass
from pathlib import Path

from ._projection import Projection, validate_identifiers
from .contract import Contract, validate_timeout

FILENAME = "pytest-tlaplus.toml"


def project_file(directory: Path) -> Path:
    return next((base / FILENAME for base in (directory, *directory.parents)
                 if (base / FILENAME).is_file()), directory / FILENAME)


def entries(path: Path) -> dict:
    try:
        models = tomllib.loads(path.read_text(encoding="utf-8")).get("models", {})
    except (ValueError, OSError) as exc:
        raise ValueError(f"Cannot read {path}: {exc}") from exc
    if not isinstance(models, dict):
        raise ValueError(f"{path}: expected [models.<name>] tables")
    return models


def _file(base, value, suffix):
    if not isinstance(value, str) or not value.endswith(suffix):
        raise ValueError(f"expected a {suffix} path, got {value!r}")
    path = base / value
    if not path.is_file():
        raise ValueError(f"cannot find {path}")
    return path


def sibling_config(module: Path) -> Path:
    sibling = module.with_suffix(".cfg")
    if sibling.is_file():
        return sibling
    ambiguous = len(list(module.parent.glob("*.cfg"))) > 1
    reason = "ambiguous configurations" if ambiguous else f"missing {sibling.name}"
    raise ValueError(f"{reason} for {module.name}, set config explicitly or use init --config")


def _table(data, allowed):
    if not isinstance(data, dict):
        raise ValueError("expected a TOML table")
    unknown = data.keys() - allowed
    if unknown:
        raise ValueError(f"unknown setting {sorted(unknown)[0]}")


@dataclass(frozen=True)
class Model:
    name: str
    module: Path
    config: Path
    trace: dict | None
    timeout: float = 30
    workers: int = 1

    @classmethod
    def resolve(cls, path: Path, name: str, models: dict):
        try:
            if name not in models or not name:
                raise ValueError(f"declare [models.{name}] in {path}")
            entry = models[name]
            _table(entry, {"module", "config", "trace", "timeout", "workers"})
            timeout = validate_timeout(entry.get("timeout", 30))
            workers = entry.get("workers", 1)
            if type(workers) is not int or not 1 <= workers <= 2**31 - 1:
                raise ValueError("workers must be a positive 32-bit integer")
            module = _file(path.parent, entry.get("module"), ".tla")
            validate_identifiers(module.stem)
            config = (_file(path.parent, entry["config"], ".cfg") if "config" in entry
                      else sibling_config(module))
            return cls(name, module, config, entry.get("trace"), timeout, workers)
        except ValueError as exc:
            raise ValueError(f"models.{name}: {exc}") from exc

    def contract(self) -> Contract:
        try:
            trace = self.trace if self.trace is not None else {}
            _table(trace, {"fields", "invariants", "actions"})
            fields = trace.get("fields")
            if not isinstance(fields, list) or not fields:
                raise ValueError("set fields to a nonempty list of observed names")
            Projection(fields)
            invariants = trace.get("invariants", [])
            if not isinstance(invariants, list):
                raise ValueError("invariants must be a list of names")
            validate_identifiers(*invariants)
            return Contract(self.module, tuple(fields), tuple(invariants), config=self.config,
                            actions=trace.get("actions", {}), timeout=self.timeout)
        except ValueError as exc:
            raise ValueError(f"models.{self.name}.trace: {exc}") from exc
