import os
import re
import shutil
import subprocess
from pathlib import Path
from xml.etree import ElementTree

import pytest

from pytest_tlaplus import Contract, ToolError, TraceMismatch
from pytest_tlaplus._config import TraceConfig
from pytest_tlaplus._graph import permitted, variables, view_source
from pytest_tlaplus._reuse import load
from pytest_tlaplus._tlc import standalone, violates
from pytest_tlaplus._tools import MissingTool
from pytest_tlaplus.timing import measure_tlc
from tests.gate import gate


def test_parallel_edges_and_self_loop(tmp_path):
    module = tmp_path / "Door.tla"
    module.write_text(r"""---- MODULE Door ----
VARIABLES door, memo
Init == /\ door = FALSE
        /\ memo = [msg |-> "x, \"q\", <<", seen |-> {1, 2},
                    data |-> <<1, 2>>, f |-> [j \in {4, 5} |-> j]]
Open == ~door /\ door' = TRUE /\ UNCHANGED memo
AlsoOpen == ~door /\ door' = TRUE /\ UNCHANGED memo
Close == door /\ door' = FALSE /\ UNCHANGED memo
Wait == UNCHANGED <<door, memo>>
Next == Open \/ AlsoOpen \/ Close \/ Wait \/ Wait
IsClosed == ~door
Closed == ~door
====
""")
    graph = load(module, TraceConfig(), ("IsClosed",), ("Closed",))
    assert len(graph.nodes) == 2
    start, = graph.initial
    end, = graph.nodes.keys() - graph.initial
    assert sorted(graph.edges[start]) == [("AlsoOpen", end), ("Open", end), ("Wait", start)]
    assert sorted(graph.edges[end]) == [("Close", start), ("Wait", end)]
    assert graph.nodes[end].row == {"IsClosed": False}
    assert graph.nodes[end].failed == {"Closed"}
    memo = graph.nodes[start].values["memo"]["tla"]
    assert r'"x, \"q\", <<"' in memo and "{1, 2}" in memo and "<<1, 2>>" in memo


def test_complete_view_includes_hidden_variables(tmp_path):
    model = gate(tmp_path, invariants=("FewVisits",))
    names = variables(model.module)
    assert names == ("banned", "visits")
    source = view_source(model.module, names, model.fields, model.invariants)
    assert "PTview == {<<banned, visits, visits, FewVisits>>}" in source
    graph = load(model.module, model._settings, model.fields, model.invariants)
    assert len(graph.nodes) == 8
    assert sum(map(len, graph.edges.values())) == 16
    assert sum("FewVisits" in n.failed for n in graph.nodes.values()) == 2
    assert len(permitted(graph, frozenset({"FewVisits"})).nodes) == 6


def test_a_view_as_long_as_its_parameters_is_read(tmp_path):
    # TLC prints a tuple under variable names if it is as long as the number of constants
    # and variables behind it, here `Limit` and `sold`.
    module = tmp_path / "Seats.tla"
    module.write_text(r"""---- MODULE Seats ----
EXTENDS Naturals
CONSTANT Limit
VARIABLE sold
Init == sold = 0
Next == sold < Limit /\ sold' = sold + 1
free == Limit - sold
====
""")
    config = module.with_suffix(".cfg")
    config.write_text("INIT Init\nNEXT Next\nCONSTANT Limit = 2\n")
    seats = Contract(module, ("free",), config=config)
    seats.check([{"free": 2}, {"free": 1}])
    with pytest.raises(TraceMismatch, match="observation 2"):
        seats.check([{"free": 2}, {"free": 0}])


def test_a_state_that_tlc_prints_on_several_lines_is_read(tmp_path):
    module = tmp_path / "Wide.tla"
    names = "alpha beta gamma delta epsilon zeta eta theta iota kappa".split()
    start = r" /\ ".join(f'{name} = "{name} {name} {name}"' for name in names)
    module.write_text(f"""---- MODULE Wide ----
VARIABLES {", ".join(names)}
Init == {start}
Next == UNCHANGED <<{", ".join(names)}>>
====
""")
    node, = load(module, TraceConfig(), ("alpha", "kappa"), ()).nodes.values()
    assert node.row == {"alpha": "alpha alpha alpha", "kappa": "kappa kappa kappa"}
    assert node.values == {name: f"{name} {name} {name}" for name in names}


def test_inherited_variables_and_escaped_scalars(tmp_path):
    base = tmp_path / "Base.tla"
    base.write_text(r"""---- MODULE Base ----
EXTENDS Integers
VARIABLE i
====
""")
    module = tmp_path / "Child.tla"
    module.write_text(r"""---- MODULE Child ----
EXTENDS Base
VARIABLE name
Start == i = -5 /\ name = "a \"quotes\" and \\ \\n , <> <<"
Step == i' = 1 /\ UNCHANGED name
====
""")
    graph = load(module, TraceConfig("INIT Start\nNEXT Step\n"), ("name", "i"), ())
    start, = graph.initial
    expected = {"name": r'a "quotes" and \ \n , <> <<', "i": -5}
    assert graph.nodes[start].values == graph.nodes[start].row == expected
    assert set(graph.dependencies) == {"Base.tla"}


def test_filter_removes_unreachable_valid_states_and_retains_terminals(tmp_path):
    module = tmp_path / "Filter.tla"
    module.write_text(r"""---- MODULE Filter ----
VARIABLE x
Init == x = 0
Next == (x = 0 /\ x' = 1) \/ (x = 1 /\ x' = 2)
Healthy == x # 1
Started == x # 0
====
""")
    graph = load(module, TraceConfig(), ("x",), ("Healthy", "Started"))
    filtered = permitted(graph, frozenset({"Healthy"}))
    assert filtered.nodes.keys() == graph.initial
    assert not any(filtered.edges.values())
    with pytest.raises(ToolError, match="Started"):
        permitted(graph, frozenset({"Healthy", "Started"}))


@pytest.mark.parametrize("damage", [
    "missing value", "missing edge", "dangling target", "invalid rule", "unreachable",
    "zero initials", "duplicate node", "inconsistent projection", "invalid escape", "control character",
])
def test_corrupt_graph_is_unresolved(tmp_path, monkeypatch, damage):
    module = tmp_path / "Flag.tla"
    module.write_text(r"""---- MODULE Flag ----
VARIABLES x, note
Init == x = FALSE /\ note = "a"
Next == ~x /\ x' = TRUE /\ UNCHANGED note
Valid == ~x
====
""")
    run = subprocess.run

    def corrupt(command, **kwargs):
        result = run(command, **kwargs)
        if "graph.dot" not in command:
            return result
        graph = Path(kwargs["cwd"]) / "graph.dot"
        text = graph.read_text()
        start = re.search(r"(?m)^(-?\d+) \[label=", text)[1]
        damaged = {
            "missing value": text.replace(", FALSE, TRUE>>", ", TRUE>>"),
            "missing edge": re.sub(r"(?m)^.* -> .*$", "", text),
            "dangling target": re.sub(r"(?<= -> )-?\d+", "999", text),
            "invalid rule": text.replace(", TRUE>>", ", 1>>"),
            "unreachable": re.sub(r"(?<= -> )-?\d+", start, text),
            "zero initials": text.replace(",style = filled", ""),
            "duplicate node": re.sub(r"(?m)^.*style = filled.*$", r"\g<0>\n\g<0>", text),
            "inconsistent projection": text.replace("FALSE, FALSE,", "FALSE, TRUE,"),
            "invalid escape": text.replace(r'\"a\"', r'\"\\q\"'),
            "control character": text.replace(r'\"a\"', '\\"a\t\\"'),
        }[damage]
        assert damaged != text
        graph.write_text(damaged)
        return result

    monkeypatch.setattr(subprocess, "run", corrupt)
    with pytest.raises(ToolError):
        load(module, TraceConfig(), ("x",), ("Valid",))


@pytest.mark.parametrize("damage", ["duplicate", "missing", "partial", "wrong kind", "unresolved", "invalid"])
def test_unreliable_variable_metadata_is_unresolved(tmp_path, monkeypatch, damage):
    model = gate(tmp_path)
    run = subprocess.run

    def corrupt(command, **kwargs):
        result = run(command, **kwargs)
        root = ElementTree.fromstring(result.stdout)
        module = root.find(".//ModuleNode[uniquename='Gate']")
        refs = module.findall("OpDeclNodeRef")
        if damage == "duplicate":
            module.append(refs[0])
        elif damage == "missing":
            for ref in refs:
                module.remove(ref)
        elif damage == "partial":
            module.remove(refs[-1])
        elif damage == "wrong kind":
            root.find(".//OpDeclNode[kind='3']/kind").text = "2"
        elif damage == "unresolved":
            refs[0].find("UID").text = "999999999"
        else:
            root.find(".//OpDeclNode[kind='3']/kind").text = "bad"
        result.stdout = ElementTree.tostring(root, encoding="unicode")
        return result

    monkeypatch.setattr(subprocess, "run", corrupt)
    with pytest.raises(ToolError, match="SANY"):
        variables(model.module)


@pytest.mark.parametrize("name", ["Gate.tla", "Base.tla"])
def test_changed_source_during_discovery_is_unresolved(tmp_path, monkeypatch, name):
    model = gate(tmp_path)
    base = tmp_path / "Base.tla"
    base.write_text("---- MODULE Base ----\nEXTENDS Naturals\n====\n")
    model.module.write_text(model.module.read_text().replace("EXTENDS Naturals", "EXTENDS Base"))
    run = subprocess.run

    def change(command, **kwargs):
        result = run(command, **kwargs)
        if "tla2sany.xml.XMLExporter" in command:
            source = tmp_path / name
            source.write_bytes(source.read_bytes() + b"\n")
        return result

    monkeypatch.setattr(subprocess, "run", change)
    with pytest.raises(ToolError, match="changed"):
        load(model.module, model._settings, model.fields, ())


@pytest.mark.parametrize("operation", ["SANY", "TLC"])
def test_per_process_timeout_is_unresolved(tmp_path, monkeypatch, operation):
    model = gate(tmp_path)
    run = subprocess.run

    def timeout(command, **kwargs):
        if ("tlc2.TLC" in command) == (operation == "TLC"):
            raise subprocess.TimeoutExpired(command, kwargs["timeout"])
        return run(command, **kwargs)

    monkeypatch.setattr(subprocess, "run", timeout)
    with pytest.raises(ToolError, match=rf"{operation}.*timed out.*12.5 seconds.*bounds.*size") as exc:
        load(model.module, model._settings, model.fields, (), timeout=12.5)
    assert not isinstance(exc.value, MissingTool)


def test_missing_java_is_distinct_from_failed_verification(tmp_path, monkeypatch):
    model = gate(tmp_path)
    monkeypatch.setenv("PATH", "")
    with pytest.raises(MissingTool, match="Java"):
        variables(model.module)
    with measure_tlc() as runs, pytest.raises(MissingTool, match="Java"):
        violates(model.module, "FewVisits", model._settings)
    assert not runs


def test_standalone_worker_count_and_timeout(tmp_path, monkeypatch):
    model = gate(tmp_path)
    run = subprocess.run
    launches = []

    def observe(command, **kwargs):
        launches.append((command[command.index("-workers") + 1], kwargs["timeout"]))
        return run(command, **kwargs)

    monkeypatch.setattr(subprocess, "run", observe)
    config = tmp_path / "Check.cfg"
    config.write_text(model.config.read_text() + "\nCHECK_DEADLOCK FALSE\n")
    assert standalone(model.module, config, workers=4, timeout=40).distinct == 8
    assert launches == [("4", 40)]


def test_timed_launcher_reaps_timeout_without_recording(tmp_path):
    model = gate(tmp_path)
    with measure_tlc() as runs, pytest.raises(ToolError, match=r"TLC timed out after 0.001 seconds"):
        violates(model.module, "FewVisits", model._settings, timeout=0.001)
    assert runs == []


@pytest.mark.parametrize("case", ["directory", "corrupt", "denied"])
def test_present_or_inaccessible_jar_is_not_a_missing_tool(tmp_path, monkeypatch, case):
    model = gate(tmp_path)
    jar = tmp_path / "bad.jar"
    if case == "directory":
        jar.mkdir()
    else:
        jar.write_text("invalid jar")
    if case == "denied":
        original = Path.stat

        def denied(path, *args, **kwargs):
            if path == jar:
                raise PermissionError("Access denied")
            return original(path, *args, **kwargs)

        monkeypatch.setattr(Path, "stat", denied)
    monkeypatch.setenv("TLA2TOOLS_JAR", str(jar))
    with pytest.raises(ToolError) as exc:
        variables(model.module)
    assert not isinstance(exc.value, MissingTool)


def test_a_jar_path_that_java_would_split_is_refused(tmp_path, monkeypatch):
    folder = tmp_path / f"tools.jar{os.pathsep}old"
    folder.mkdir()
    monkeypatch.setenv("TLA2TOOLS_JAR", shutil.copy(os.environ["TLA2TOOLS_JAR"], folder))
    with pytest.raises(ToolError, match=f"path contains '{os.pathsep}'"):
        variables(gate(tmp_path).module)


def test_a_model_path_that_java_would_split_is_refused(tmp_path):
    folder = tmp_path / f"run-12{os.pathsep}30"
    folder.mkdir()
    with pytest.raises(ToolError, match=f"Move Gate.tla. .* path contains '{os.pathsep}'"):
        variables(gate(folder).module)


def test_a_module_that_sany_cannot_open_is_named(tmp_path):
    with pytest.raises(ToolError, match="Cannot find the specified file Gate.tla"):
        variables(tmp_path / "Gate.tla")


def test_wrong_tlc_version_is_not_a_missing_tool(tmp_path, monkeypatch):
    model = gate(tmp_path)
    run = subprocess.run

    def wrong_version(command, **kwargs):
        result = run(command, **kwargs)
        result.stdout = result.stdout.replace("Version 2.19", "Version 2.18")
        return result

    monkeypatch.setattr(subprocess, "run", wrong_version)
    with pytest.raises(ToolError, match="version") as exc:
        violates(model.module, "FewVisits", model._settings)
    assert not isinstance(exc.value, MissingTool)
