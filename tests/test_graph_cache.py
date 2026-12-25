"""A session reuses TLC graphs only while every input that shapes them is unchanged."""

import os
import pickle
import shlex
import shutil
import subprocess
import tempfile
from collections import Counter
from contextlib import nullcontext
from pathlib import Path

import pytest

from examples.test_decision_audit import approval
from pytest_tlaplus import Contract, ToolError, TraceMismatch, _diagnostics, _reuse, _tlc, _tools
from pytest_tlaplus._recorder import Recording
from pytest_tlaplus._reuse import GraphCache, caching, identify
from pytest_tlaplus._tlc import standalone
from pytest_tlaplus._watch import Watch
from pytest_tlaplus.coverage import explore
from pytest_tlaplus.timing import measure_tlc
from tests.gate import gate, key, own_jar, visits
from tests.test_diagnostics import GATE
from tests.test_model_failures import APPROVED, PENDING, wrap_tlc

pytest_plugins = ["pytester"]
OBSERVE = GATE + """
GATE_TLA = Path("Gate.tla")
ORIGINAL = GATE_TLA.read_text()


def walk(tla, *values):
    for value in values:
        tla.observe(visits=value)
"""


@pytest.fixture
def launches(monkeypatch):
    counts = Counter()
    for name in ("tlc", "export_declarations"):
        original = getattr(_tools, name)

        def counted(*args, _name=name, _original=original, **kwargs):
            counts[_name] += 1
            return _original(*args, **kwargs)

        monkeypatch.setattr(_tools, name, counted)
    return counts


def run(pytester, source):
    gate(pytester.path)
    pytester.makepyfile(test_trace=OBSERVE + source)
    return pytester.runpytest_inprocess("-q", "-p", "no:cacheprovider")


def failures(result):
    # Read the reports, since how much of a message the terminal summary repeats depends
    # on the environment.
    return {report.nodeid.rpartition("::")[2]: report.longreprtext
            for report in result.reprec.getreports("pytest_runtest_logreport") if report.failed}


def test_a_session_builds_each_graph_once(pytester, launches):
    result = run(pytester, """
with_ban = Contract(GATE_TLA, ("visits", "banned"), config=Path("Gate.cfg"))


@pytest.mark.tla(model())
@pytest.mark.parametrize("values", [(0, 1), (0, 1, 2), (0, 1, 0)])
def test_visits(tla, values):
    walk(tla, *values)


@pytest.mark.tla(with_ban)
def test_ban(tla):
    tla.observe(visits=0, banned=False)
    tla.observe(visits=1, banned=True)
""")
    result.assert_outcomes(passed=4)
    # One graph per projection, however many contract objects name it. SANY parses the
    # module once for both.
    assert launches == {"tlc": 2, "export_declarations": 1}


def test_edited_and_broken_models_are_checked_again(pytester, launches):
    result = run(pytester, """
@pytest.mark.tla(model())
def test_1_original(tla):
    walk(tla, 0, 1, 2)


@pytest.mark.tla(model())
def test_2_unchanged(tla):
    walk(tla, 0, 1)


@pytest.mark.tla(model())
def test_3_tightened(tla):
    GATE_TLA.write_text(ORIGINAL.replace("visits < MaxVisits", "visits < 1"))
    walk(tla, 0, 1, 2)


@pytest.mark.tla(model())
def test_4_broken(tla):
    GATE_TLA.write_text(ORIGINAL.replace("Next ==", "Next == ("))
    walk(tla, 0, 1)


@pytest.mark.tla(model())
def test_5_still_broken(tla):
    walk(tla, 0, 1)


@pytest.mark.tla(model())
def test_6_restored(tla):
    GATE_TLA.write_text(ORIGINAL)
    walk(tla, 0, 1, 2)
""")
    result.assert_outcomes(passed=3, failed=3)
    failed = failures(result)
    assert failed.keys() == {"test_3_tightened", "test_4_broken", "test_5_still_broken"}
    assert "TraceMismatch: Gate: no matching TLA+ path at observation 3" in failed["test_3_tightened"]
    for name in ("test_4_broken", "test_5_still_broken"):
        assert "ToolError: Gate.tla\n***Parse Error***" in failed[name]
    # The unchanged and restored models reuse the first graph. A broken model is parsed
    # again every time.
    assert launches == {"tlc": 2, "export_declarations": 4}


def test_changed_launch_settings_and_java_overrides_build_again(pytester, launches):
    result = run(pytester, """
@pytest.mark.tla(model())
def test_1_original(tla):
    walk(tla, 0, 1)


@pytest.mark.tla(model())
def test_2_options(tla, monkeypatch):
    monkeypatch.setenv("JAVA_TOOL_OPTIONS", "-XX:+NoSuchOption")
    walk(tla, 0, 1)


@pytest.mark.tla(model())
def test_3_override(tla):
    Path("Other.CLASS").write_bytes(b"not loaded")
    walk(tla, 0, 1)


@pytest.mark.tla(model())
def test_4_override_again(tla):
    walk(tla, 0, 1)
""")
    result.assert_outcomes(passed=3, failed=1)
    failed = failures(result)
    assert failed.keys() == {"test_2_options"}
    assert "ToolError" in failed["test_2_options"]
    # Java overrides can read anything at run time, so no check reuses a graph beside them.
    assert launches == {"tlc": 3, "export_declarations": 4}


def test_an_untracked_nested_session_runs_tlc_itself(pytester, launches):
    gate(pytester.path)
    nested = pytester.path / "nested"
    nested.mkdir()
    (nested / "conftest.py").write_text(f"""
from pathlib import Path
from pytest_tlaplus import Contract

Contract(Path({str(pytester.path / "Gate.tla")!r}), ("visits",),
         config=Path({str(pytester.path / "Gate.cfg")!r})).check([{{"visits": 0}}, {{"visits": 1}}])
""")
    (nested / "test_direct.py").write_text(f"""
from pathlib import Path
from pytest_tlaplus import Contract

gate = Contract(Path({str(pytester.path / "Gate.tla")!r}), ("visits",),
                config=Path({str(pytester.path / "Gate.cfg")!r}))
gate.check([{{"visits": 0}}, {{"visits": 1}}])


def test_direct():
    gate.check([{{"visits": 0}}, {{"visits": 1}}])
""")
    pytester.makepyfile(test_trace=GATE + f"""
pytest_plugins = ["pytester"]
here = Path(__file__).parent
outer = Contract(here / "Gate.tla", ("visits",), config=here / "Gate.cfg")


@pytest.mark.tla(outer)
def test_outer(tla, pytester):
    # The pytester fixture changes the working directory, so every path is absolute.
    outer.check([{{"visits": 0}}, {{"visits": 1}}])
    pytester.runpytest_inprocess({str(nested)!r}, "-p", "no:cacheprovider").assert_outcomes(passed=1)
    tla.observe(visits=0)
    tla.observe(visits=1)
""")
    pytester.runpytest_inprocess("-q", "-p", "no:cacheprovider", "test_trace.py").assert_outcomes(passed=1)
    # The outer test builds once and reuses it for its trace. The nested session builds
    # again in its conftest, while it collects and while its test runs.
    assert launches["tlc"] == 4


def test_runtime_operators_and_argument_files_are_not_cached(tmp_path, monkeypatch):
    contract = gate(tmp_path)
    settings = contract._settings
    assert identify(contract.module, settings, ["visits"], []) is not None
    assert identify(contract.module, settings, ("visits", "JavaTime"), ()) is None
    monkeypatch.setenv("JDK_JAVA_OPTIONS", "@options.txt")
    assert identify(contract.module, settings, ("visits",), ()) is None


def test_relative_path_entries_skip_reuse_and_a_versioned_java_home_does_not(tmp_path, monkeypatch):
    contract = gate(tmp_path)
    settings = contract._settings
    path = os.environ["PATH"]
    monkeypatch.setenv("JAVA_HOME", str(tmp_path / "openjdk@23"))
    assert identify(contract.module, settings, ("visits",), ()) is not None
    monkeypatch.setenv("PATH", "../bin" + os.pathsep + path)
    assert identify(contract.module, settings, ("visits",), ()) is None


def test_a_graph_comes_from_the_modules_as_they_were_when_the_build_began(tmp_path, monkeypatch):
    contract = gate(tmp_path)
    module = contract.module
    original = module.read_text()
    swapped = tmp_path.with_name(tmp_path.name + "-swapped")
    tight = original.replace("visits < MaxVisits", "visits < 1")
    real_run = _tlc._run

    def run_while_swapped(*args, **kwargs):
        # Another process replaces the whole directory and restores it before TLC returns.
        tmp_path.rename(swapped)
        tmp_path.mkdir()
        (tmp_path / "Gate.tla").write_text(tight)
        try:
            return real_run(*args, **kwargs)
        finally:
            (tmp_path / "Gate.tla").unlink()
            tmp_path.rmdir()
            swapped.rename(tmp_path)

    monkeypatch.setattr(_tlc, "_run", run_while_swapped)
    cache = GraphCache()
    with caching(cache):
        contract.check([{"visits": 0}, {"visits": 1}, {"visits": 2}])
        monkeypatch.undo()
        contract.check([{"visits": 0}, {"visits": 1}, {"visits": 2}])
    assert module.read_text() == original


def test_a_graph_comes_from_the_tools_as_they_were_when_the_build_began(tmp_path, monkeypatch, launches):
    contract = gate(tmp_path)
    jar = own_jar(monkeypatch, tmp_path / "tools")
    released = jar.read_bytes()
    with caching(GraphCache()):
        with monkeypatch.context() as patch:
            # Another process replaces the jar and restores it before SANY or TLC returns.
            wrap_tlc(patch, before=lambda: jar.write_bytes(b"replaced"),
                     after=lambda result, work: jar.write_bytes(released))
            contract.check(visits(0, 1, 2))
        contract.check(visits(0, 1, 2))
    assert launches["tlc"] == 1


def test_a_jvm_that_does_not_know_the_exit_option_still_checks(tmp_path, monkeypatch):
    contract = gate(tmp_path)
    java = tmp_path / "bin" / "java"
    java.parent.mkdir()
    java.write_text(f"""#!/bin/sh
for option in "$@"; do
    case $option in
        {_tools.PROMPT_EXIT}) echo "Unrecognized VM option '${{option#-XX:}}'"; exit 1 ;;
    esac
done
exec {shlex.quote(shutil.which("java"))} "$@"
""")
    java.chmod(0o755)
    monkeypatch.setenv("PATH", str(java.parent) + os.pathsep + os.environ["PATH"])
    contract.check([{"visits": 0}, {"visits": 1}])
    with pytest.raises(TraceMismatch):
        contract.check([{"visits": 0}, {"visits": 2}])


def test_a_mismatch_with_a_shared_graph_can_be_pickled(tmp_path):
    contract = Contract(gate(tmp_path).module, ["visits"], config=tmp_path / "Gate.cfg")
    with caching(GraphCache()), pytest.raises(TraceMismatch) as mismatch:
        contract.check([{"visits": 0}, {"visits": 2}])
    copy = pickle.loads(pickle.dumps(mismatch.value))
    assert copy.result.graph == mismatch.value.result.graph
    with pytest.raises(AttributeError):
        copy.result.graph.nodes.clear()


def test_quick_jvms_build_graphs_and_full_jvms_search(tmp_path, monkeypatch):
    calls = []
    original = _tools.java

    def recorded(*arguments, **options):
        calls.append((options["operation"], arguments))
        return original(*arguments, **options)

    monkeypatch.setattr(_tools, "java", recorded)
    contract = gate(tmp_path)
    contract.check([{"visits": 0}, {"visits": 1}])
    free = tmp_path / "Free.cfg"
    free.write_text(contract.config.read_text() + "CHECK_DEADLOCK FALSE\n")
    standalone(contract.module, free)
    assert [(operation, "-XX:TieredStopAtLevel=1" in arguments, _tools.PROMPT_EXIT in arguments)
            for operation, arguments in calls] == [
        ("SANY variable discovery", True, False), ("TLC", True, True), ("TLC", False, True),
    ]


@pytest.mark.parametrize("definition", [
    "Flip == RandomElement({TRUE, FALSE})",
    # TLA+ needs no space between an operator and a name.
    r"Late(deadline) == deadline \leqJavaTime",
])
def test_models_that_depend_on_the_run_launch_tlc_every_time(tmp_path, launches, definition):
    contract = gate(tmp_path)
    source = contract.module.read_text()
    contract.module.write_text(source.replace("Naturals", "Naturals, TLC").replace("====", definition + "\n===="))
    with caching(GraphCache()):
        for _ in range(2):
            contract.check(visits(0, 1))
    assert launches["tlc"] == 2


def _scribble(value):
    if isinstance(value, dict):
        for item in value.values():
            _scribble(item)
        value.clear()
    elif isinstance(value, list):
        for item in value:
            _scribble(item)
        value.clear()


def _snapshot(graph):
    nodes = {key: (node.values, node.row, node.failed) for key, node in graph.nodes.items()}
    return nodes, graph.initial, dict(graph.edges), dict(graph.dependencies)


def test_reports_cannot_change_a_shared_graph(tmp_path):
    module = tmp_path / "Bag.tla"
    module.write_text(r"""---- MODULE Bag ----
EXTENDS Naturals
VARIABLES n, items
Init == n = 0 /\ items = {}
Next == n < 2 /\ n' = n + 1 /\ items' = items \cup {n}
====
""")
    bag = Contract(module, ("n",))
    rows = [{"n": n} for n in range(3)]
    with caching(GraphCache()):
        result = bag._match(rows, labels=None, monitor=None)
        shared = _snapshot(result.graph)
        with pytest.raises(TraceMismatch) as mismatch:
            bag.check([{"n": 0}, {"n": 2}])
        exposed = mismatch.value.result.graph
        assert exposed is result.graph
        for change in (exposed.nodes, exposed.edges, exposed.dependencies):
            with pytest.raises(AttributeError):
                change.clear()
        for node in exposed.nodes.values():
            _scribble(node.row)
            _scribble(node.values)
        _scribble(mismatch.value.details)
        record = _diagnostics.describe(result, Recording(rows, [], [None] * 3), {}, scenario=None,
                                       fault=None, error=None, explain=True)
        assert record["witness"]["states"][-1]["items"] == {"tla": "{0, 1}"}
        _scribble(record)
        inventory = explore(bag, steps=2)
        for path in inventory.paths:
            for state in path.states:
                _scribble(state)
        _scribble(inventory.profile)
        again = bag._match(rows, labels=None, monitor=None)
    assert again.graph is result.graph
    assert _snapshot(result.graph) == shared


def test_an_unreadable_unrelated_module_does_not_break_a_check(tmp_path):
    contract = gate(tmp_path)
    unrelated = tmp_path / "Unrelated.tla"
    unrelated.write_text("---- MODULE Unrelated ----\n====\n")
    unrelated.chmod(0)
    try:
        with caching(GraphCache()):
            contract.check([{"visits": 0}, {"visits": 1}])
    finally:
        unrelated.chmod(0o644)


@pytest.mark.parametrize(("event", "message"), [
    ("appears", "Cannot find source file for module Approval"),
    ("changes", "Imported module changed during verification"),
    ("is restored", "Imported module changed during verification"),
    ("disappears", "Cannot read imported module"),
    ("shadows a standard module", "Unexpected imported module"),
    ("gets a Java override", "Unexpected Java override"),
    ("gets an index of Java overrides", "Unexpected Java override"),
])
def test_a_reusable_build_earns_no_verdict_when_a_module_moves(tmp_path, monkeypatch, event, message):
    module = tmp_path / "Public.tla"
    module.write_text("---- MODULE Public ----\nEXTENDS Approval, Naturals\n====\n")
    imported = tmp_path / "Approval.tla"
    source = approval.module.read_text()
    if event == "appears":
        wrap_tlc(monkeypatch, before=lambda: imported.write_text(source))
    else:
        imported.write_text(source)
        move = {
            "changes": lambda: imported.write_text(source + "\n"),
            "is restored": lambda: imported.write_text(source),
            "disappears": imported.unlink,
            "shadows a standard module": lambda: (tmp_path / "Naturals.tla").write_text("broken"),
            "gets a Java override": (tmp_path / "Approval.class").touch,
            "gets an index of Java overrides": lambda: put(tmp_path / "tlc2/overrides/TLCOverrides.class"),
        }[event]
        wrap_tlc(monkeypatch, after=lambda result, work: move())
    with caching(GraphCache()), pytest.raises(ToolError, match=message):
        Contract(module, ("status", "decided")).check([PENDING, APPROVED])


@pytest.mark.parametrize("name", ["Unrelated.tla", "Unrelated.class", "notes.txt"])
def test_an_unrelated_file_that_appears_during_a_build_does_not_matter(tmp_path, monkeypatch, name):
    contract = gate(tmp_path)
    # A model that holds this from the start would not be reused.
    text = "---- MODULE Unrelated ----\nClock == JavaTime\n====\n"
    wrap_tlc(monkeypatch, after=lambda result, work: put(tmp_path / name, text))
    with caching(GraphCache()):
        contract.check(visits(0, 1))


def test_an_import_that_changes_while_a_check_looks_is_checked_as_it_is_now(tmp_path, monkeypatch):
    imported = gate(tmp_path)
    original = imported.module.read_text()
    module = tmp_path / "Public.tla"
    module.write_text("---- MODULE Public ----\nEXTENDS Gate\n====\n")
    contract = Contract(module, ("visits",), config=imported.config)
    toolchain = _tools.toolchain

    def tighten(watch):
        # The files have been read by now.
        imported.module.write_text(original.replace("visits < MaxVisits", "visits < 1"))
        return toolchain(watch)

    with caching(GraphCache()):
        contract.check(visits(0, 1, 2))
        with monkeypatch.context() as patch, pytest.raises(TraceMismatch):
            patch.setattr(_tools, "toolchain", tighten)
            contract.check(visits(0, 1, 2))
        # The graph of the edited text must not stand for the original.
        imported.module.write_text(original)
        contract.check(visits(0, 1, 2))


def test_a_model_that_changes_before_it_is_copied_is_checked_as_it_is_now(tmp_path, monkeypatch):
    contract = gate(tmp_path)
    original, copy_jar = contract.module.read_text(), _tools.copy_released_jar

    def tighten(folder):
        # The model has been identified by now.
        contract.module.write_text(original.replace("visits < MaxVisits", "visits < 1"))
        return copy_jar(folder)

    with caching(GraphCache()):
        with monkeypatch.context() as patch, pytest.raises(TraceMismatch):
            patch.setattr(_tools, "copy_released_jar", tighten)
            contract.check(visits(0, 1, 2))
        # The graph of the edited text must not stand for the original.
        contract.module.write_text(original)
        contract.check(visits(0, 1, 2))


def test_a_module_that_vanishes_before_the_build_is_a_tool_error(tmp_path, monkeypatch):
    contract = gate(tmp_path)
    toolchain = _tools.toolchain
    # The module is gone once the inputs are listed, right after it was found.
    monkeypatch.setattr(_tools, "toolchain", lambda watch: contract.module.unlink(missing_ok=True) or toolchain(watch))
    with caching(GraphCache()), pytest.raises(ToolError):
        contract.check([{"visits": 0}, {"visits": 1}])


@pytest.mark.skipif(os.name == "nt", reason="The whole path would be too long")
def test_a_module_name_too_long_for_a_class_file_can_be_checked(tmp_path):
    contract, name = gate(tmp_path), "G" * 250
    module = tmp_path / f"{name}.tla"
    module.write_text(contract.module.read_text().replace("MODULE Gate", f"MODULE {name}"))
    contract = Contract(module, ("visits",), config=contract.config)
    contract.check(visits(0, 1))
    with caching(GraphCache()):
        contract.check(visits(0, 1))


def test_a_linked_module_is_checked_under_its_own_name(tmp_path):
    contract = gate(tmp_path)
    alias = tmp_path / "Alias.tla"
    alias.symlink_to(contract.module)
    rows = [{"visits": 0}, {"visits": 1}]
    with pytest.raises(ToolError) as fresh:
        Contract(alias, ("visits",), config=contract.config).check(rows)
    with caching(GraphCache()):
        contract.check(rows)
        with pytest.raises(ToolError) as cached:
            Contract(alias, ("visits",), config=contract.config).check(rows)
    assert str(cached.value) == str(fresh.value)
    assert "pytest-tlaplus-" not in str(cached.value) + cached.value.transcript


def test_a_model_directory_that_is_relinked_earns_no_verdict(tmp_path, monkeypatch):
    real, other = tmp_path / "real", tmp_path / "other"
    real.mkdir()
    contract = gate(real)
    shutil.copytree(real, other)
    link = tmp_path / "model"
    link.symlink_to(real)
    linked = Contract(link / "Gate.tla", ("visits",), config=link / "Gate.cfg")

    def relink():
        link.unlink()
        link.symlink_to(other)

    wrap_tlc(monkeypatch, after=lambda result, work: relink())
    with caching(GraphCache()), pytest.raises(ToolError, match="directory changed"):
        linked.check([{"visits": 0}, {"visits": 1}])
    assert contract.module.exists()


def test_a_module_linked_from_elsewhere_is_refused_as_before(tmp_path):
    shared, model = tmp_path / "shared", tmp_path / "model"
    shared.mkdir()
    model.mkdir()
    (shared / "Approval.tla").write_text(approval.module.read_text())
    (model / "Approval.tla").symlink_to(shared / "Approval.tla")
    public = model / "Public.tla"
    public.write_text("---- MODULE Public ----\nEXTENDS Approval\n====\n")
    contract = Contract(public, ("status", "decided"))
    for cache in (None, GraphCache()):
        with caching(cache), pytest.raises(ToolError, match="Unexpected imported module"):
            contract.check([PENDING, APPROVED])


def reusable(contract):
    return key(contract) is not None


def put(path, text=""):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def relink(link, target):
    link.unlink(missing_ok=True)
    link.symlink_to(target)


@pytest.mark.parametrize("name", [f"colon{os.pathsep}path", "études"])
def test_a_model_path_that_java_may_read_differently_is_not_reused(tmp_path, name):
    plain, special, link = tmp_path / "plain", tmp_path / name, tmp_path / "model"
    for folder in (plain, special):
        folder.mkdir()
        gate(folder)
    contract = Contract(link / "Gate.tla", ("visits",), config=plain / "Gate.cfg")
    for target in (plain, special, plain):
        relink(link, target)
        assert reusable(contract) is (target == plain)


def test_a_temporary_directory_that_java_would_misread_does_not_break_a_check(tmp_path, monkeypatch):
    contract = gate(tmp_path)
    folder = tmp_path / f"colon{os.pathsep}path"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    with caching(GraphCache()):
        contract.check(visits(0, 1))
        with pytest.raises(TraceMismatch):
            contract.check(visits(0, 2))


def test_only_the_released_jar_on_its_own_allows_reuse(tmp_path, monkeypatch):
    contract = gate(tmp_path)
    jar = own_jar(monkeypatch, tmp_path / "tools")
    assert reusable(contract)
    # The manifest of the jar adds this sibling to the class path.
    companion = jar.with_name("CommunityModules.jar")
    companion.touch()
    assert not reusable(contract)
    companion.unlink()
    assert reusable(contract)
    with jar.open("ab") as file:
        file.write(b"more")
    assert not reusable(contract)


@pytest.mark.parametrize("linked", ["folder", "file"])
def test_a_jar_that_is_relinked_is_looked_at_again(tmp_path, monkeypatch, linked):
    contract = gate(tmp_path)
    jar = own_jar(monkeypatch, tmp_path / "alone")
    accompanied, link = tmp_path / "accompanied", tmp_path / "link"
    accompanied.mkdir()
    # Both paths lead to the same file, so only the place tells them apart.
    os.link(jar, accompanied / jar.name)
    (accompanied / "CommunityModules.jar").touch()
    monkeypatch.setenv("TLA2TOOLS_JAR", str(link / jar.name if linked == "folder" else link))
    for folder in (jar.parent, accompanied, jar.parent):
        relink(link, folder if linked == "folder" else folder / jar.name)
        assert reusable(contract) is (folder == jar.parent)


def test_only_the_released_jar_is_copied(tmp_path, monkeypatch):
    jar = own_jar(monkeypatch, tmp_path / "tools")
    folder = tmp_path / "copy"
    folder.mkdir()
    assert Path(_tools.copy_released_jar(folder)).read_bytes() == jar.read_bytes()
    with jar.open("ab") as file:
        file.write(b"more")
    assert _tools.copy_released_jar(folder) is None
    jar.unlink()
    assert _tools.copy_released_jar(folder) is None


def test_a_graph_of_another_java_is_neither_used_nor_kept(tmp_path, monkeypatch, launches):
    contract = gate(tmp_path)
    with caching(GraphCache()):
        with monkeypatch.context() as patch:
            # The first launch is SANY, so TLC runs in the changed environment.
            wrap_tlc(patch, before=lambda: monkeypatch.setenv("JAVA_TOOL_OPTIONS", "-Xmx512m"))
            contract.check(visits(0, 1))
        assert launches["tlc"] == 2
        monkeypatch.delenv("JAVA_TOOL_OPTIONS")
        contract.check(visits(0, 1))
    assert launches["tlc"] == 3


def test_a_folder_named_like_a_standard_module_breaks_a_check_as_before(tmp_path):
    contract = gate(tmp_path)
    with caching(GraphCache()):
        contract.check(visits(0, 1))
        (tmp_path / "Naturals.tla").mkdir()
        with pytest.raises(ToolError):
            contract.check(visits(0, 1))


@pytest.mark.parametrize("moment", ["before the files are listed", "after the tools are identified"])
@pytest.mark.parametrize("known", [True, False])
def test_files_and_tools_that_change_together_are_not_mixed(tmp_path, monkeypatch, moment, known):
    contract = gate(tmp_path)
    jar = own_jar(monkeypatch, tmp_path / "tools")
    companion = jar.with_name("CommunityModules.jar")
    original = contract.module.read_text()
    launched, java, list_sources, toolchain = [], _tools.java, _reuse._sources, _tools.toolchain

    def change():
        # Another process installs another model and the community modules.
        contract.module.write_text(original.replace("visits < MaxVisits", "visits < 2"))
        companion.touch()

    def record(*arguments, **options):
        launched.append(Path(arguments[arguments.index("-cp") + 1]).with_name(companion.name).exists())
        return java(*arguments, **options)

    monkeypatch.setattr(_tools, "java", record)
    with caching(GraphCache()):
        if known:
            contract.check(visits(0, 1))
        with monkeypatch.context() as patch:
            if moment == "before the files are listed":
                patch.setattr(_reuse, "_sources", lambda *args: change() or list_sources(*args))
            else:
                patch.setattr(_tools, "toolchain", lambda watch: (toolchain(watch), change())[0])
            launched.clear()
            with pytest.raises(TraceMismatch):
                contract.check(visits(0, 1, 2, 3))
    # No launch saw the new model without the modules that came with it.
    assert launched and all(launched)


@pytest.mark.parametrize(("options", "stated"), [
    ("-XX:TieredStopAtLevel=1 -Xmx512m", True),
    ("-XX:+UseSerialGC -Dfile.encoding=UTF-8", True),
    ("-XX:Flags=jvm.flags", False),
    ("-XX:VMOptionsFile=options", False),
    ("-javaagent:agent.jar", False),
    ("-Djava.util.logging.config.file=logging", False),
    ("@options", False),
])
def test_only_options_stated_in_full_allow_reuse(monkeypatch, options, stated):
    monkeypatch.setenv("JAVA_TOOL_OPTIONS", options)
    assert (_tools.toolchain(Watch()) is not None) is stated


@pytest.mark.parametrize("context", [nullcontext, measure_tlc])
def test_java_sees_only_the_environment_that_identifies_a_graph(tmp_path, context):
    name = "JAVA_TOOL_OPTIONS"
    try:
        # A change that os.environ does not show, so no kept graph takes it into account.
        os.putenv(name, "-XX:NoSuchOption=1")
        with context():
            gate(tmp_path).check(visits(0, 1))
    finally:
        os.unsetenv(name)
        if name in os.environ:
            os.putenv(name, os.environ[name])


@pytest.mark.skipif(shutil.which("javac") is None, reason="No Java compiler")
def test_a_reusable_check_uses_operators_that_java_replaces(tmp_path):
    module = tmp_path / "Counter.tla"
    module.write_text(r"""---- MODULE Counter ----
EXTENDS Naturals
VARIABLE n
Limit == 2
Init == n = 0
Next == n < Limit /\ n' = n + 1
====
""")
    counter, rows = Contract(module, ("n",)), [{"n": n} for n in range(3)]
    source = tmp_path / "TLCOverrides.java"
    source.write_text("""package tlc2.overrides;
import tlc2.value.impl.*;
public class TLCOverrides implements ITLCOverrides {
    @TLAPlusOperator(identifier = "Limit", module = "Counter", warn = false)
    public static Value limit() { return IntValue.gen(1); }
    public Class[] get() { return new Class[] {TLCOverrides.class}; }
}
""")
    with caching(GraphCache()):
        counter.check(rows)
        # This is where the package of the class ends up, next to the model.
        subprocess.run(["javac", "-cp", _tools.jar(), "-d", tmp_path, source], check=True)
        with pytest.raises(TraceMismatch):
            counter.check(rows)


def test_a_copy_of_the_model_never_overwrites_a_file(tmp_path):
    model, copy = tmp_path / "model", tmp_path / "copy"
    for folder in (model, copy):
        folder.mkdir()
        gate(folder)
    # Two names that differ only in letter case are one file on some file systems.
    assert _reuse._sources(model, Watch(), copy) is None


def test_launching_java_writes_nothing_into_the_working_directory(tmp_path, monkeypatch):
    (tmp_path / "model").mkdir()
    contract = gate(tmp_path / "model")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("JAVA_TOOL_OPTIONS", "-Xlog:gc:file=gc.log")
    contract.check([{"visits": 0}, {"visits": 1}])
    assert not (tmp_path / "gc.log").exists()


def test_a_full_cache_drops_the_least_recently_used_graph():
    cache = GraphCache(capacity=2)
    first, second, third = object(), object(), object()
    cache.put(("first",), first)
    cache.put(("second",), second)
    assert cache.get(("first",)) is first
    cache.put(("third",), third)
    assert cache.get(("second",)) is None
    assert cache.get(("first",)) is first and cache.get(("third",)) is third
