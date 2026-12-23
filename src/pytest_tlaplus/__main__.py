import argparse
import json
import os
import re
import subprocess
import sys
import tomllib
from importlib.metadata import entry_points
from pathlib import Path
from tempfile import TemporaryDirectory

from ._models import Model, entries, project_file, sibling_config
from ._projection import validate_identifiers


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
        return json.dumps(Path(os.path.relpath(file, path.parent)).as_posix(), ensure_ascii=False)

    entry = f"[models.{name}]\nmodule = {relative(module)}\nconfig = {relative(config)}\n"
    original = path.read_bytes() if path.exists() else b""
    addition = (b"\n\n" if original else b"") + entry.encode()
    # Check the complete document first, including conflicts with inline TOML tables.
    tomllib.loads((original + addition).decode())
    if not args.dry_run:
        with path.open("ab") as file:
            file.write(addition)
    print(entry, end="")


def _java(work, *args, statuses=(0,)):
    try:
        result = subprocess.run(
            ["java", f"-Djava.io.tmpdir={work}", *args], cwd=work, timeout=15,
            text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f"Install Java and check PATH: {exc}") from exc
    if result.returncode not in statuses:
        raise ValueError("Java failed. Check PATH and TLA2TOOLS_JAR for TLA+ tools 1.7.4")
    return result.stdout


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
        version = _java(work, "-version")
        print(next((line for line in version.splitlines() if "version" in line.lower()), "Java found"))
    except ValueError as exc:
        print(exc)
        ready = False
    jar = Path(os.environ.get("TLA2TOOLS_JAR", "")).resolve()
    if not jar.is_file():
        print("Set TLA2TOOLS_JAR to the absolute path of tla2tools.jar from TLA+ tools 1.7.4")
        return None
    if ready:
        # TLC 2.19 exits with status 1 after printing its help banner.
        version = _java(work, "-cp", str(jar), "tlc2.TLC", "-help", statuses=(0, 1))
        if "Version 2.19 of 08 August 2024" not in version:
            print("Unsupported TLC version. Set TLA2TOOLS_JAR to TLA+ tools 1.7.4")
            return None
        print("TLA+ tools 1.7.4 (TLC 2.19)")
        return jar
    return None


def _parse_error(output: str, filename: str) -> str:
    module = re.search(r"(?im)^\s*In module\s+(\w+)", output)
    if module:
        filename = module[1] + ".tla"
    if filename == "PytestTrace.tla":
        filename += " (generated trace wrapper)"
    useful = ("***Parse Error", "Was expecting", "Encountered", "Cannot find",
              "Unknown operator", "Could not find", "Lexical error")
    details = [line.strip() for line in output.splitlines() if any(k in line for k in useful)]
    return "\n".join([filename, *details, "Check operator names, module syntax and sibling imports."])


def _parse(jar, module, contract=None):
    with TemporaryDirectory(prefix="pytest-tlaplus-") as directory:
        work = Path(directory)
        target = module
        if contract:
            target = work / "PytestTrace.tla"
            from ._graph import view_source
            view = view_source(module, contract._settings, (), contract.fields, contract.invariants)
            target.write_text(view.rsplit("====", 1)[0] +
                              f"PTinit == {contract._settings.init}\n"
                              f"PTnext == {contract._settings.next}\n====\n")
        output = _java(work, f"-DTLA-Library={module.parent}", "-cp", str(jar),
                       "tla2sany.SANY", target.name, statuses=(0, 255))
    if (f"Semantic processing of module {target.stem}" not in output
            or "*** Errors:" in output or "*** Abort" in output):
        raise ValueError(_parse_error(output, target.name))


def _doctor(path):
    with TemporaryDirectory(prefix="pytest-tlaplus-") as directory:
        jar = _environment(Path(directory))
    models = entries(path) if path.is_file() else {}
    if not models:
        raise ValueError(f"No models in {path}. Run pytest-tlaplus init --model PATH")
    ready = jar is not None
    for name in models:
        try:
            model = Model.resolve(path, name, models)
            if jar:
                _parse(jar, model.module)
        except ValueError as exc:
            print(f"{name} standalone and trace unavailable. {exc}")
            ready = False
            continue
        if not jar:
            print(f"{name} standalone and trace blocked by environment")
            continue
        print(f"{name} standalone ready")
        if model.trace is None:
            print(f"{name} trace disabled. Add [models.{name}.trace] with fields")
            continue
        try:
            _parse(jar, model.module, model.contract())
        except ValueError as exc:
            print(f"{name} trace unavailable. {exc}")
            ready = False
        else:
            print(f"{name} trace ready")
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
