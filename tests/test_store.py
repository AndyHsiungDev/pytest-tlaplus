"""Workers and later sessions reuse a graph only while nothing that shapes it has changed."""

import errno
import os
import shutil
import subprocess
import sys
import zlib
from contextlib import contextmanager
from pathlib import Path

import pytest

from pytest_tlaplus import Contract, TraceMismatch, _store, _tools
from pytest_tlaplus._graph import Dump
from pytest_tlaplus._reuse import GraphCache, caching
from pytest_tlaplus._store import Store
from pytest_tlaplus._tlc import Search
from tests.gate import gate, own_jar, visits
from tests.test_diagnostics import GATE

pytest_plugins = ["pytester"]
WALKS = GATE + """
@pytest.mark.tla(model())
@pytest.mark.parametrize("values", [(0, 1), (0, 1, 2), (0, 1, 0), (0, 2)] * 3)
def test_visits(tla, values):
    for value in values:
        tla.observe(visits=value)
"""


@pytest.fixture
def session(pytester, tmp_path_factory):
    """Runs the walks in a new process and returns their outcomes and the number of TLC runs."""
    log = tmp_path_factory.mktemp("log") / "launches"
    gate(pytester.path)
    # Every xdist worker loads this too.
    pytester.makeconftest(f"""
import sys

def note(event, arguments):
    if event == "subprocess.Popen":
        with open({str(log)!r}, "a") as file:
            print(arguments[1], file=file)

sys.addaudithook(note)
""")
    pytester.makepyfile(test_trace=WALKS)

    def run(*options):
        log.write_text("")
        outcomes = pytester.runpytest_subprocess("-q", *options).parseoutcomes()
        runs = log.read_text().count("tlc2.TLC")
        if _store.flock is None:
            # Each worker that needs the graph builds it.
            runs = min(runs, 1)
        return outcomes["passed"], outcomes["failed"], runs

    return run


@pytest.fixture
def folder(tmp_path):
    path = tmp_path / "store"
    path.mkdir()
    return path


@pytest.fixture
def tlc_runs(monkeypatch):
    runs = []
    original = _tools.tlc
    monkeypatch.setattr(_tools, "tlc", lambda *args, **kwargs: runs.append(args) or original(*args, **kwargs))
    return runs


def check(contract, store, *values):
    """Checks in what could be a new process, because only the store has the graph."""
    with caching(GraphCache(store)):
        contract.check(visits(*values))


def test_one_worker_builds_and_later_sessions_reuse(session, pytester):
    pytest.importorskip("xdist")
    module = pytester.path / "Gate.tla"
    original = module.read_text()
    assert session("-n4") == (9, 3, 1)
    assert session() == (9, 3, 0)
    module.write_text(original.replace("visits < MaxVisits", "visits < 1"))
    assert session() == (6, 6, 1)
    module.write_text(original)
    assert session("-n4") == (9, 3, 0)
    assert session("--cache-clear") == (9, 3, 1)


def test_a_session_without_a_cache_directory_keeps_graphs_in_memory(session, pytester):
    assert session("-p", "no:cacheprovider") == (9, 3, 1)
    assert not (pytester.path / ".pytest_cache").exists()
    (pytester.path / ".pytest_cache").write_text("This name is taken")
    assert session() == (9, 3, 1)


def test_evidence_rests_on_graphs_of_its_own_run(session):
    pytest.importorskip("xdist")
    assert session() == (9, 3, 1)
    for _ in range(2):
        assert session("-n2", "--tla-report=run.json") == (9, 3, 1)
    assert session() == (9, 3, 0)


def without_last_line(content):
    record = zlib.decompress(content[_store._SEAL:]).rstrip()
    return content[:_store._SEAL] + zlib.compress(record[:record.rindex(b"\n")])


@pytest.mark.parametrize("damage", [
    lambda content: b"",
    lambda content: content[:-1],
    lambda content: content[:-20] + bytes(20),
    without_last_line,
], ids=["empty", "cut off", "overwritten", "incomplete graph"])
def test_a_damaged_record_is_built_again(tmp_path, folder, tlc_runs, damage):
    contract = gate(tmp_path)
    check(contract, Store(lambda: folder, b""), 0, 1, 2)
    record, = folder.iterdir()
    record.write_bytes(damage(record.read_bytes()))
    for _ in range(2):
        check(contract, Store(lambda: folder, b""), 0, 1, 2)
    assert len(tlc_runs) == 2


def test_a_record_under_another_name_is_not_used(tmp_path, folder):
    wide = gate(tmp_path)
    check(wide, Store(lambda: folder, b""), 0, 1, 2)
    allows_two, = folder.iterdir()
    narrow = tmp_path / "Narrow.cfg"
    narrow.write_text(wide.config.read_text().replace("MaxVisits = 3", "MaxVisits = 1"))
    narrow = Contract(wide.module, wide.fields, config=narrow)
    check(narrow, Store(lambda: folder, b""), 0, 1)
    allows_one, = set(folder.iterdir()) - {allows_two}
    shutil.copy(allows_two, allows_one)
    with pytest.raises(TraceMismatch):
        check(narrow, Store(lambda: folder, b""), 0, 1, 2)


class Waiting(Store):
    """Finds the records of `folder` only after a wait, during which `event` happens."""

    def __init__(self, folder, event):
        super().__init__(lambda: folder, b"")
        self.event = event

    def read(self, key):
        return super().read(key) if self.event is None else None

    @contextmanager
    def turn(self, key, timeout):
        event, self.event = self.event, None
        if event:
            event()
        yield event is not None


def test_a_process_that_waited_reads_the_graph_of_the_builder(tmp_path, folder, tlc_runs):
    contract = gate(tmp_path)
    check(contract, Store(lambda: folder, b""), 0, 1)
    check(contract, Waiting(folder, lambda: None), 0, 1)
    assert len(tlc_runs) == 1


def test_an_import_that_changes_while_a_process_waits_is_checked_as_it_is_now(tmp_path, folder, tlc_runs):
    imported = gate(tmp_path)
    module = tmp_path / "Public.tla"
    module.write_text("---- MODULE Public ----\nEXTENDS Gate\n====\n")
    contract = Contract(module, ("visits",), config=imported.config)
    check(contract, Store(lambda: folder, b""), 0, 1, 2)
    tightened = imported.module.read_text().replace("visits < MaxVisits", "visits < 1")
    with pytest.raises(TraceMismatch):
        check(contract, Waiting(folder, lambda: imported.module.write_text(tightened)), 0, 1, 2)
    assert len(tlc_runs) == 2


def test_tools_that_change_while_a_process_waits_are_the_ones_that_run(tmp_path, folder, tlc_runs, monkeypatch):
    jar = own_jar(monkeypatch, tmp_path / "tools")
    contract = gate(tmp_path)
    check(contract, Store(lambda: folder, b""), 0, 1)
    check(contract, Waiting(folder, jar.with_name("CommunityModules.jar").touch), 0, 1)
    assert len(tlc_runs) == 2


@pytest.mark.parametrize("standard", ["Randomization", "Toolbox"])
def test_a_graph_that_can_differ_between_runs_is_not_kept(tmp_path, folder, tlc_runs, standard):
    config = gate(tmp_path).config
    module = tmp_path / "Public.tla"
    module.write_text(f"---- MODULE Public ----\nEXTENDS Gate, {standard}\n====\n")
    contract = Contract(module, ("visits",), config=config)
    with caching(GraphCache(Store(lambda: folder, b""))):
        for _ in range(2):
            contract.check(visits(0, 1))
    assert len(tlc_runs) == 2
    assert not list(folder.iterdir())


@pytest.mark.parametrize("module", ["_graph", "_store"])
def test_an_upgrade_while_the_plugin_loads_leaves_no_graph_for_either_version(session, tmp_path, monkeypatch, module):
    # The settings of coverage know the package under a folder of this name.
    site = tmp_path / "site-packages"
    package = shutil.copytree(Path(_store.__file__).parent, site / "pytest_tlaplus")
    code = package / "_graph.py"
    old = code.read_bytes()
    # Python runs this module before any other one.
    upgrade = site / "sitecustomize.py"
    upgrade.write_text(f"""
import sys

def replace(event, arguments):
    if event == "import" and arguments[0] == "pytest_tlaplus.{module}":
        with open({str(code)!r}, "a") as file:
            file.write("# Another version")

sys.addaudithook(replace)
""")
    monkeypatch.setenv("PYTHONPATH", str(site))
    assert session() == (9, 3, 1)
    upgrade.unlink()
    for version in (code.read_bytes(), old):
        code.write_bytes(version)
        assert session() == (9, 3, 1)
    assert session() == (9, 3, 0)


def test_a_process_that_cannot_read_its_code_shares_no_graphs(tmp_path):
    package = shutil.copytree(Path(_store.__file__).parent, tmp_path / "pytest_tlaplus")
    archive = shutil.make_archive(tmp_path / "archive", "zip", tmp_path, package.name)
    # Some editors mark a file that is open with a link that leads nowhere.
    (package / ".#_graph.py").symlink_to("nowhere")

    def name(place):
        script = "import sys; sys.path[:] = sys.argv[1:]; from pytest_tlaplus._code import identity; print(identity())"
        # Without the site module, coverage does not record these copies.
        command = [sys.executable, "-S", "-c", script, place, *sys.path]
        return subprocess.run(command, check=True, capture_output=True).stdout

    assert len({name(place) for place in (tmp_path, tmp_path, archive, archive)}) == 4


def test_a_record_holds_no_environment_variable(tmp_path, folder, monkeypatch):
    monkeypatch.setenv("JAVA_TOOL_OPTIONS", "-Dproxy.password=hunter2")
    check(gate(tmp_path), Store(lambda: folder, b""), 0, 1)
    record, = folder.iterdir()
    content = zlib.decompress(record.read_bytes()[_store._SEAL:])
    assert b"visits" in content and b"hunter2" not in content


def dump(seed):
    return Dump(("n",), Search(1, 1, 1, 1, 1, (), {}), os.urandom(500).hex() + seed)


def test_the_oldest_records_go_first(folder):
    store = Store(lambda: folder, b"")
    store.write(("old",), dump("old"))
    record, = folder.iterdir()
    os.utime(record, (1, 1))
    store = Store(lambda: folder, b"", capacity=record.stat().st_size * 5 // 2)
    for name in ("new", "newer"):
        store.write((name,), dump(name))
    assert store.read(("old",)) is None
    assert store.read(("new",)).text.endswith("new") and store.read(("newer",)).text.endswith("newer")


def test_a_lock_outlives_every_record(folder):
    pytest.importorskip("fcntl")
    store = Store(lambda: folder, b"", capacity=0)
    with store.turn(("key",), 1):
        lock, = folder.iterdir()
        os.utime(lock, (0, 0))
        store.write(("key",), dump("key"))
        assert list(folder.iterdir()) == [lock]


def test_a_file_system_without_locks_lets_every_process_build(folder, monkeypatch):
    pytest.importorskip("fcntl")

    def refuse(*args):
        raise OSError(errno.ENOLCK, "No locks available")

    monkeypatch.setattr(_store, "flock", refuse)
    with Store(lambda: folder, b"").turn(("key",), 5) as waited:
        assert not waited
    assert not list(folder.iterdir())


def test_a_process_waits_for_a_builder_only_while_it_lives(folder, monkeypatch):
    pytest.importorskip("fcntl")
    builder = subprocess.Popen([sys.executable, "-c", f"""
import sys
from pathlib import Path
from pytest_tlaplus._store import Store

with Store(lambda: Path({str(folder)!r}), b"").turn(("key",), 5) as waited:
    print(waited, flush=True)
    sys.stdin.read()
"""], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    with builder:
        assert builder.stdout.readline() == "False\n"
        patient = Store(lambda: folder, b"")
        with patient.turn(("key",), 0.05) as waited:
            assert waited
        # A model that never builds must not hold up every test that uses it.
        with patient.turn(("key",), 5) as waited:
            assert not waited

        def die(seconds):
            builder.kill()
            builder.wait()

        monkeypatch.setattr(_store.time, "sleep", die)
        with Store(lambda: folder, b"").turn(("key",), 5) as waited:
            assert waited
        with Store(lambda: folder, b"").turn(("key",), 5) as waited:
            assert not waited
    assert not list(folder.iterdir())
