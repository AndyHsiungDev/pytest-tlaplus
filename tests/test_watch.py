"""A check looks at one file after the other, but it needs all of them as they were at one moment."""

import os
import sys
from hashlib import sha256
from itertools import count
from pathlib import Path

import pytest

from pytest_tlaplus import _tools, _watch
from tests.gate import gate, key, raised

# Each pair differs in size, so that a coarse file clock cannot hide a change.
RELEASED, MODIFIED = b"released", b"modified by somebody"
ONE, TEN = b"1", b"10"


def at_every_moment(look, change):
    """
    Yields what `look` returns with `change` right before one of its calls into the
    operating system, for each of these calls. Python does not report the steps through the
    entries of a folder, so no change happens between them.
    """
    for moment in count():
        calls = count()

        def interrupt(frame, event, function):
            owner = getattr(function, "__self__", None)
            module = getattr(owner, "__name__", type(owner).__module__)
            if event == "c_call" and module in (os.name, "_io") and next(calls) == moment:
                sys.setprofile(None)
                change()

        sys.setprofile(interrupt)
        try:
            found = look()
        finally:
            sys.setprofile(None)
        if next(calls) <= moment:
            return
        yield found


def write(place, files):
    for name, content in files.items():
        (place / name).write_bytes(content)
        (place / name).chmod(0o755)


@pytest.mark.skipif(os.name == "nt", reason="An open file keeps its folder in place")
@pytest.mark.parametrize("way", ["exchanged", "rewritten"])
@pytest.mark.parametrize("home", ["tools", "model"])
@pytest.mark.parametrize(("one", "other"), [
    ({"tla2tools.jar": MODIFIED}, {}),
    ({"tla2tools.jar": MODIFIED}, {"CommunityModules.jar": b""}),
    ({"tla2tools.jar": MODIFIED}, {"early/java": b""}),
    ({"CommunityModules.jar": b""}, {"model/Gate.class": b""}),
    ({"CommunityModules.jar": b""}, {"model/tlc2": b""}),
    ({"CommunityModules.jar": b"", "model/A.tla": ONE}, {"model/A.tla": TEN}),
    ({"model/A.tla": ONE, "model/B.tla": TEN}, {"model/A.tla": TEN, "model/B.tla": ONE}),
], ids=lambda files: " and ".join(files) or "nothing")
def test_a_look_finds_the_inputs_of_one_moment(tmp_path, monkeypatch, one, other, home, way):
    monkeypatch.setattr(_tools, "_RELEASE", sha256(RELEASED).hexdigest())
    here, there, spare = (tmp_path / name for name in ("here", "there", "spare"))
    clean = {"tla2tools.jar": RELEASED, "bin/java": b""}
    clean, *states = (
        {name if "/" in name else f"{home}/{name}": content for name, content in files.items()}
        for files in (clean, clean | one, clean | other)
    )
    differing = {name for name, _ in states[0].items() ^ states[1].items()}
    for place in (here, there):
        for folder in ("model", "tools", "early", "bin"):
            (place / folder).mkdir(parents=True)
        gate(place / "model")
        write(place, clean)
    contract, clock = gate(here / "model"), count()
    monkeypatch.setenv("TLA2TOOLS_JAR", str(here / home / "tla2tools.jar"))
    monkeypatch.setenv("PATH", os.pathsep.join(str(here / folder) for folder in ("early", "bin")))

    def look():
        return key(contract)

    assert look() is not None
    write(here, states[0])
    write(there, states[1])

    def change():
        """Another process turns one state into the other."""
        states.reverse()
        for folder in {name.split("/")[0] for name in differing}:
            # The files keep their revisions when their folder is exchanged. A java has to,
            # because it is known by its revision.
            if way == "exchanged" or folder == "early":
                (here / folder).rename(spare)
                (there / folder).rename(here / folder)
                spare.rename(there / folder)
        if way == "rewritten":
            for name in differing - {"early/java"}:
                if name in states[0]:
                    (here / name).write_bytes(states[0][name])
                else:
                    (here / name).unlink()
                if name not in states[0].keys() & states[1].keys():
                    # A coarse file clock could give two changes of the folder the same time.
                    now = next(clock)
                    os.utime((here / name).parent, ns=(now, now))

    for _ in range(2):
        before = look()
        change()
        after = look()
        change()
        _tools._released.cache_clear()
        for found in at_every_moment(look, change):
            assert found in (before, after)
            # What it remembers has to be right as well.
            assert look() == after
            change()
            assert look() == before
            _tools._released.cache_clear()
        change()


def test_an_upgrade_during_a_look_does_not_mix_two_installations(tmp_path, monkeypatch):
    monkeypatch.setattr(_tools, "_RELEASE", sha256(RELEASED).hexdigest())
    model, old, new, link = (tmp_path / name for name in ("model", "1", "2", "current"))
    model.mkdir()
    contract = gate(model)
    for folder in (old, new):
        folder.mkdir()
        (folder / "tla2tools.jar").write_bytes(RELEASED)
    monkeypatch.setenv("TLA2TOOLS_JAR", str(link / "tla2tools.jar"))

    def install(folder):
        link.unlink(missing_ok=True)
        link.symlink_to(folder)

    def upgrade():
        install(new)
        # What is left of the old version could be reused, but it is no longer in place.
        (old / "CommunityModules.jar").unlink()

    install(old)
    assert key(contract) is not None
    for folder in (old, new):
        (folder / "CommunityModules.jar").touch()
    for found in at_every_moment(lambda: key(contract), upgrade):
        assert found is None
        install(old)
        (old / "CommunityModules.jar").touch()


def test_java_and_the_jar_belong_to_one_installation(tmp_path, monkeypatch):
    monkeypatch.setattr(_tools, "_RELEASE", sha256(RELEASED).hexdigest())
    model, old, new, link = (tmp_path / name for name in ("model", "1", "2", "current"))
    model.mkdir()
    contract = gate(model)
    for folder, jar in ((old, RELEASED), (new, MODIFIED)):
        folder.mkdir()
        write(folder, {"java": b"", "java.exe": b"", "tla2tools.jar": jar})
    monkeypatch.setenv("TLA2TOOLS_JAR", str(link / "tla2tools.jar"))
    monkeypatch.setenv("PATH", str(link))

    def install(folder):
        link.unlink(missing_ok=True)
        link.symlink_to(folder)

    install(old)
    before = key(contract)
    assert before is not None
    for found in at_every_moment(lambda: key(contract), lambda: install(new)):
        assert found in (before, None)
        install(old)


def test_bounds_that_take_turns_are_not_seen_together(tmp_path, monkeypatch):
    contract = gate(tmp_path)
    bounds = {tmp_path / "A.tla", tmp_path / "B.tla"}
    original = _watch.read

    def read(path):
        # Both files read as 10, although one of them is 1 at every moment.
        for other in bounds - {Path(path)} if Path(path) in bounds else ():
            other.write_bytes(ONE)
            Path(path).write_bytes(TEN)
        return original(path)

    for path in bounds:
        path.write_bytes(ONE)
    monkeypatch.setattr(_watch, "read", read)
    assert key(contract) is None


def test_a_change_back_is_a_change(tmp_path):
    module, extra = tmp_path / "Gate.tla", tmp_path / "Gate.class"
    module.write_text("1")

    def changed(path, *steps):
        # Files are usually older than the resolution of the file clock.
        os.utime(path, (1, 1))
        watch = _watch.Watch()
        watch.add(path)
        assert watch.unchanged()
        for step in steps:
            step()
        return not watch.unchanged()

    assert changed(module, lambda: module.write_text("2"), lambda: module.write_text("1"))
    assert changed(tmp_path, extra.touch, extra.unlink)
    assert changed(module, module.unlink)


def test_files_that_come_and_go_next_to_a_model_do_not_rule_out_reuse(tmp_path, monkeypatch):
    contract = gate(tmp_path)
    journals, toolchain = iter(["journal-1", "journal-2"]), _tools.toolchain

    def busy(watch):
        for name in journals:
            (tmp_path / name).touch()
            break
        return toolchain(watch)

    monkeypatch.setattr(_tools, "toolchain", busy)
    assert key(contract) is not None


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="Only POSIX has named pipes")
def test_a_pipe_does_not_hold_up_a_look(tmp_path):
    pipe = tmp_path / "Gate.tla"
    os.mkfifo(pipe)
    error = raised(lambda: _watch.read(pipe), timeout=10)
    assert isinstance(error, OSError) and str(error) == f"Not a regular file: {pipe}"
