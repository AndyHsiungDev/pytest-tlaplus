import argparse
import json
import os
import re
import sys
import tomllib
from contextlib import suppress
from importlib.metadata import entry_points
from pathlib import Path
from tempfile import TemporaryDirectory

from . import _tools
from ._evidence import portable
from ._fields import candidates, unread
from ._models import Model, entries, project_file, sibling_config
from ._projection import validate_identifiers
from ._tools import ToolError

_TIMEOUT = 15


def _init(args, path):
    module = args.model.resolve()
    if not module.is_file() or module.suffix != ".tla":
        raise ValueError(f"Supply an existing .tla file with --model: {module}")
    validate_identifiers(module.stem)
    name = args.name or module.stem.lower()
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", name):
        raise ValueError("Use letters, digits, underscores or hyphens in --name")
    models = entries(path) if path.exists() else {}
    config = args.config.resolve() if args.config else None
    if name in models:
        existing = Model.resolve(path, name, models)
        if existing.module.resolve() != module or (config and existing.config.resolve() != config):
            raise ValueError(f"models.{name} conflict. Review the existing entry or choose --name")
        print(f"[models.{name}] already configured")
        return
    config = config or sibling_config(module)
    if config.suffix != ".cfg" or not config.is_file():
        raise ValueError(f"Supply an existing .cfg file with --config: {config}")

    def relative(file):
        return json.dumps(portable(file, path.parent), ensure_ascii=False)

    entry = f"[models.{name}]\nmodule = {relative(module)}\nconfig = {relative(config)}\n"
    original = path.read_bytes() if path.exists() else b""
    addition = (b"\n\n" if original else b"") + entry.encode()
    # Check the complete document first, including conflicts with inline TOML tables.
    tomllib.loads((original + addition).decode())
    if not args.dry_run:
        with path.open("ab") as file:
            file.write(addition)
    print(entry, end="")


def _environment(work):
    ready = True
    registered = entry_points(group="pytest11", name="pytest_tlaplus")
    if os.getenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD") or not any(
        ep.value == "pytest_tlaplus.plugin" for ep in registered
    ):
        print("Enable pytest plugin autoload and install pytest-tlaplus in this Python environment")
        ready = False
    else:
        print("pytest plugin registered")
    try:
        version = _tools.java("-version", work=work, timeout=_TIMEOUT, operation="Java")
        if version.returncode:
            raise ToolError("Java failed. Check PATH")
        print(next((line for line in version.stdout.splitlines() if "version" in line.lower()), "Java found"))
    except ToolError as exc:
        print(exc)
        ready = False
    try:
        _tools.jar()
        if not ready:
            return False
        _tools.check_version(work=work, timeout=_TIMEOUT)
    except ToolError as exc:
        print(exc)
        return False
    print("TLA+ tools 1.7.4 (TLC 2.19)")
    return True


def _parse(module, contract=None):
    with TemporaryDirectory(prefix="pytest-tlaplus-") as directory:
        work = Path(directory)
        name = module.stem
        if contract:
            from ._graph import view_source
            name = "PytestTrace"
            view = view_source(module, (), contract.fields, contract.invariants)
            operators = "".join(f"PToperator{i} == {operator}\n"
                                for i, operator in enumerate(contract._settings.operators))
            (work / f"{name}.tla").write_text(f"{view.rsplit('====', 1)[0]}{operators}====\n")
        _tools.check_syntax(name, library=module.absolute().parent, work=work, timeout=_TIMEOUT)


def _suggest(model, *heading):
    """
    Prints a `fields` setting for the model, below `heading`.

    Raises
        ValueError: a trace check cannot read the configuration.
        ToolError: the variables of the model cannot be determined.
    """
    fields, others = candidates(model.module, model.config, timeout=_TIMEOUT)
    if fields:
        print(*heading, f"  fields = {json.dumps(fields)}", sep="\n")
    if others:
        print(f"  Cannot be fields: {', '.join(others)}. Define an operator for the single value "
              "to observe and name that instead")


def _table(name):
    key = name if re.fullmatch(r"[A-Za-z0-9_-]+", name) else json.dumps(name, ensure_ascii=False)
    return f"[models.{key}.trace]"


def _doctor(path):
    with TemporaryDirectory(prefix="pytest-tlaplus-") as directory:
        environment = _environment(Path(directory))
    models = entries(path) if path.is_file() else {}
    if not models:
        raise ValueError(f"No models in {path}. Run pytest-tlaplus init --model PATH")
    ready = environment
    for name in models:
        try:
            model = Model.resolve(path, name, models)
            if environment:
                _parse(model.module)
        except (ValueError, ToolError) as exc:
            print(f"{name} standalone and trace unavailable. {exc}")
            ready = False
            continue
        if not environment:
            print(f"{name} standalone and trace blocked by environment")
            continue
        print(f"{name} standalone ready")
        if model.trace is None:
            print(f"{name} trace disabled. Add {_table(name)} with fields that a test can observe")
            try:
                _suggest(model, f"  {_table(name)}")
            except (ValueError, ToolError) as exc:
                print(f"  No suggestion. {exc}")
            continue
        try:
            contract = model.contract()
            _parse(model.module, contract)
            hidden = unread(model.module, contract._settings, contract.fields, timeout=_TIMEOUT)
        except (ValueError, ToolError) as exc:
            print(f"{name} trace unavailable. {exc}")
            ready = False
            if isinstance(model.trace, dict) and not model.trace.get("fields"):
                with suppress(ValueError, ToolError):
                    _suggest(model)
        else:
            print(f"{name} trace ready" + (f". No field reads {', '.join(hidden)}" if hidden else ""))
    return 0 if ready else 1


def main():
    parser = argparse.ArgumentParser(prog="pytest-tlaplus")
    commands = parser.add_subparsers(dest="command", required=True)
    init = commands.add_parser("init", help="Add one standalone profile to pytest-tlaplus.toml")
    init.add_argument("--model", required=True, type=Path)
    init.add_argument("--config", type=Path)
    init.add_argument("--name")
    init.add_argument("--dry-run", "--preview", action="store_true", help="Only preview the TOML addition")
    commands.add_parser("doctor", help="Check tool availability, imports and trace setup")
    args = parser.parse_args()
    path = project_file(Path.cwd())
    try:
        if args.command == "doctor":
            return _doctor(path)
        _init(args, path)
        return 0
    except (ValueError, OSError) as exc:
        print(exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
