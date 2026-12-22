import ast
import subprocess
import tomllib
from hashlib import sha256
from pathlib import Path

from ._evidence import histories, rejection


def _writes(source: str, fields: set[str]) -> bool:
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, (ast.Attribute, ast.Subscript)) and isinstance(node.ctx, ast.Store):
            if isinstance(node, ast.Attribute) and node.attr in fields:
                return True
            if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant):
                if node.slice.value in fields:
                    return True
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr in {
                "update", "bulk_update", "create", "bulk_create",
                "get_or_create", "update_or_create", "save",
            }:
                if any(isinstance(k, ast.keyword) and k.arg in fields for k in ast.walk(node)):
                    return True
                if any(isinstance(n, ast.Constant) and n.value in fields for n in ast.walk(node)):
                    return True
    return False


def _dependency_names(nodes, evidence):
    names = set()
    for node in nodes:
        for _, record in histories(node, evidence.get(node)):
            if isinstance(record, dict) and isinstance(record.get("dependencies"), dict):
                names.update(record["dependencies"])
    return names


def assess(root: Path, base: str, head: str, evidence: dict) -> dict:
    def git(*args):
        return subprocess.check_output(["git", "-C", root, *args]).decode()

    def resolve(ref):
        return git("rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}").strip()

    def read(revision, name):
        return git("show", f"{revision}:{name}")

    def inventory(revision):
        path = "pytest-tlaplus.toml"
        if not git("ls-tree", revision, "--", path):
            return {}
        return tomllib.loads(read(revision, path)).get("contracts", {})

    base, head = resolve(base), resolve(head)
    before, after = inventory(base), inventory(head)
    files = set(git("ls-tree", "-rz", "--name-only", head).split("\0")) - {""}
    changed = git("diff", "--no-renames", "--name-only", "-z", base, head).split("\0")[:-1]
    impacted = any(not path.endswith((".md", ".rst")) for path in changed)
    gaps, selected, profiles = [], [], {}
    if not after:
        gaps.append("Missing contract inventory")
    for name in before.keys() - after.keys():
        gaps.append(f"Removed contract {name}")
    sources = {}
    digests = {}

    def digest(path):
        if path not in digests:
            content = subprocess.check_output(["git", "-C", root, "show", f"{head}:{path}"])
            digests[path] = sha256(content).hexdigest()
        return digests[path]

    for name, profile in after.items():
        previous = before.get(name)
        if previous and profile != previous:
            gaps.append(f"Review changed contract {name}")
        model = profile["model"]
        if model not in files:
            gaps.append(f"Missing model {model}")
            continue
        if previous and model in changed:
            gaps.append(f"Review changed model {model}")
        profiles[name] = dict(profile, sha256=digest(model), dependencies={})
        if "config" in profile:
            config = profile["config"]
            if config not in files:
                gaps.append(f"Missing configuration {config}")
                continue
            profiles[name]["config_sha256"] = digest(config)
            if previous and config in changed:
                gaps.append(f"Review changed configuration {config}")
        if not impacted:
            continue
        protected = set(profile["protected"])
        writers = set(profile["writers"])
        nodes = profile["nodes"]
        if not nodes or not protected or not writers or profile["steps"] < 1:
            gaps.append(f"Incomplete contract {name}")
        for path in sorted(files):
            if path in writers or not path.endswith(".py"):
                continue
            if path not in sources:
                sources[path] = read(head, path)
            try:
                if _writes(sources[path], protected):
                    gaps.append(f"Unknown writer for {name}: {path}")
            except SyntaxError:
                gaps.append(f"Unresolved writer analysis: {path}")
        for filename in _dependency_names(nodes, evidence):
            if not isinstance(filename, str) or Path(filename).name != filename or not filename.endswith(".tla"):
                gaps.append(f"Invalid dependency path for {name}")
                continue
            path = (Path(model).parent / filename).as_posix()
            if path not in files:
                gaps.append(f"Missing dependency {path} for {name}")
                continue
            profiles[name]["dependencies"][filename] = digest(path)
            if path in changed and previous:
                gaps.append(f"Review changed dependency {path}")

        witnessed = set()
        for node in nodes:
            selected.append(node)
            if not evidence.get(node):
                gaps.append(f"No verified test for {name}: {node}")
                continue
            fault = profile.get("faults", {}).get(node)
            for identity, record in histories(node, evidence[node]):
                reason = rejection(record, profiles[name], fault=fault)
                if reason:
                    gaps.append(f"Invalid evidence for {identity}: {reason}")
                elif record["steps"] < profile["steps"]:
                    gaps.append(f"Insufficient steps for {identity}")
                elif "scenario" in profile and record.get("scenario") != profile["scenario"]:
                    gaps.append(f"Missing scenario for {identity}")
                elif fault is None:
                    witnessed.update(record["writers"])
        for path in set(profile.get("required_writers", [])) - witnessed:
            gaps.append(f"Missing control witness for {path}")
        for parent, entry in evidence.items():
            for node, record in histories(parent, entry):
                if not isinstance(record, dict) or record.get("model") != model:
                    continue
                observed = record.get("writers")
                if not isinstance(observed, list) or any(not isinstance(path, str) for path in observed):
                    gaps.append(f"Invalid writers for {node}")
                    continue
                for path in set(observed) - writers:
                    gaps.append(f"Unknown observed writer {path} in {node}")
    return dict(
        base=base, head=head, changed=changed, profiles=profiles, selected=sorted(set(selected)),
        evidence=evidence, gaps=sorted(gaps),
        decision="review" if gaps else "checked" if impacted else "unaffected",
    )
