import json
import sys
from functools import partial
from pathlib import Path

import pytest

from . import _attempt, _diagnostics, _distributed, _generated, _models, _obligations, _reuse, _session
from ._evidence import portable
from ._recorder import Recorder
from ._store import Store
from ._tlc import PropertyViolation, standalone
from ._tools import MissingTool, ToolError
from ._verification import Verification
from .contract import Contract
from .impact import assess

_run = pytest.StashKey[_session.Run]()
_verdict = pytest.StashKey[_session.Verdict]()
_recorder = pytest.StashKey[Recorder]()
_graphs = pytest.StashKey[_reuse.GraphCache]()


def _without_bodies(config: pytest.Config) -> bool:
    return config.option.collectonly or config.getoption("setuponly", False)


def pytest_addoption(parser):
    group = parser.getgroup("pytest-tlaplus")
    group.addoption("--tla-model-check", action="store_true", help="Run only configured standalone TLC profiles")
    group.addoption("--tla-base", help="Compare the committed pytest-tlaplus.toml inventory against this Git revision")
    group.addoption("--tla-explain", action="store_true", help="Show witnesses and hidden model values")
    group.addoption("--tla-partial", action="store_true", help="Allow unselected TLA+ obligations")
    missing = "Skip TLA+ checks when Java or the TLA+ tools jar is absent"
    group.addoption("--tla-skip-missing-tools", action="store_true", help=missing)
    parser.addini("tla_skip_missing_tools", missing, type="bool", default=False)
    group.addoption("--tla-report", type=Path, help="Write verified histories and PR evidence as JSON")


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers", "tla(contract, scenario=None): check runtime observations against TLA+"
    )
    config.stash[_run] = _session.Run()
    _distributed.configure(config)
    config.stash[_graphs] = _reuse.GraphCache(_store(config))


def _store(config: pytest.Config) -> Store | None:
    """
    Returns the graphs in pytest's cache directory, or None if this session keeps no cache.
    Evidence for a review counts only graphs that its own run has built.
    """
    if not hasattr(config, "cache"):
        return None
    evidence = config.getoption("tla_report") or config.getoption("tla_base")
    return Store(partial(config.cache.mkdir, "pytest-tlaplus"), _distributed.key(config), own=bool(evidence))


class ModelCheck(pytest.Item):
    def __init__(self, *, model, **kwargs):
        super().__init__(**kwargs)
        self.model = model

    def runtest(self):
        outcome = _attempt.current(self).outcome
        try:
            search = standalone(self.model.module, self.model.config,
                                timeout=self.model.timeout, workers=self.model.workers)
        except (PropertyViolation, ToolError) as exc:
            if isinstance(exc, MissingTool) and _session.policy(self.config).skip_missing_tools:
                outcome.missing_tool = True
                pytest.skip(str(exc))
            outcome.standalone = dict(status="violation" if isinstance(exc, PropertyViolation) else "unresolved")
            kind = "PropertyViolation" if isinstance(exc, PropertyViolation) else "ToolError"
            message = f"{self.name} {kind}: {exc}"
            # A standalone search has no application state to hide.
            if transcript := getattr(exc, "transcript", ""):
                message += "\n" + transcript
            raise pytest.fail.Exception(message, pytrace=False) from None
        outcome.standalone = dict(status="passed", generated=search.generated, distinct=search.distinct)

    def reportinfo(self):
        return self.path, None, f"standalone model {self.name}"


class ModelFile(pytest.File):
    def collect(self):
        try:
            models = _models.entries(self.path)
            if not models:
                raise ValueError(f"Declare [models.<name>] in {self.path}")
            for name in models:
                model = _models.Model.resolve(self.path, name, models)
                yield ModelCheck.from_parent(self, name=name, model=model)
        except ValueError as exc:
            raise self.CollectError(str(exc)) from exc


def pytest_collect_file(file_path: Path, parent: pytest.Collector):
    if file_path.name == _models.FILENAME and parent.config.getoption("tla_model_check"):
        return ModelFile.from_parent(parent, path=file_path)


@pytest.hookimpl(tryfirst=True)
def pytest_collection(session: pytest.Session):
    """Collect only the project file, keeping normal selection and reporting."""
    if _distributed.is_controller(session.config) or not session.config.getoption("tla_model_check"):
        return None
    path = _models.project_file(session.config.invocation_params.dir)
    if not path.is_file():
        raise pytest.UsageError(f"Missing {path}. Run pytest-tlaplus init --model PATH")
    session.perform_collect([str(path)])
    if not session.items and not session.testsfailed:
        raise pytest.UsageError("No models selected, no tests ran. Check the pytest filters.")
    return True


def pytest_generate_tests(metafunc: pytest.Metafunc) -> None:
    _obligations.parametrize(metafunc)


@pytest.hookimpl(wrapper=True, trylast=True)
def pytest_pycollect_makeitem():
    items = yield
    if isinstance(items, list):
        _obligations.bind(items)
    return items


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(items):
    _obligations.capture(items)


def pytest_collection_finish(session: pytest.Session) -> None:
    if not _without_bodies(session.config):
        session.config.stash[_run] = _session.Run(_session.collect(session.items))


def _recorder_of(item: pytest.Item) -> Recorder:
    """The one recorder of a test. An inherited test has code in two modules."""
    if _recorder not in item.stash:
        root = item.config.invocation_params.dir
        function = getattr(item, "function", None)
        modules = getattr(item, "module", None), sys.modules.get(getattr(function, "__module__", None))
        item.stash[_recorder] = Recorder({
            module.__name__: portable(Path(module.__file__), root)
            for module in modules if getattr(module, "__file__", None)
        })
    return item.stash[_recorder]


@pytest.fixture
def tla(request: pytest.FixtureRequest) -> Recorder:
    if request.node.get_closest_marker("tla") is None:
        pytest.fail("The tla fixture requires @pytest.mark.tla(contract)")
    recorder = _recorder_of(request.node)
    # Setup can fail before the call hook, and teardown can use the fixture.
    request.addfinalizer(recorder.close)
    return recorder


def _contract(item: pytest.Item, markers: list[pytest.Mark]) -> Contract:
    """
    Resolves the one contract that a test declares, by object or by model name.

    Raises
        pytest.fail.Exception: the marker is repeated, malformed or names no usable model.
    """
    if len(markers) != 1:
        pytest.fail("Use exactly one TLA+ contract per test", pytrace=False)
    marker = markers[0]
    if (
        len(marker.args) != 1
        or marker.kwargs.keys() - {"scenario"}
        or not isinstance(marker.args[0], (str, Contract))
    ):
        pytest.fail("Expected @pytest.mark.tla(contract)", pytrace=False)
    contract = marker.args[0]
    if isinstance(contract, Contract):
        return contract
    if marker.kwargs:
        pytest.fail("Named models do not declare scenarios", pytrace=False)
    path = _models.project_file(item.config.invocation_params.dir)
    try:
        return _models.Model.resolve(path, contract, _models.entries(path)).contract()
    except ValueError as exc:
        pytest.fail(str(exc), pytrace=False)


# A session started inside a test, as pytester does, must not see that test's graphs,
# from loading its first conftest files to its end.
@pytest.hookimpl(wrapper=True)
def pytest_load_initial_conftests():
    with _reuse.caching(None):
        return (yield)


@pytest.hookimpl(wrapper=True)
def pytest_cmdline_main(config: pytest.Config):
    with _reuse.caching(None):
        return (yield)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_protocol(item: pytest.Item, nextitem):
    # Trace checks in this session share TLC graphs. Other items, including any session
    # nested in them, run TLC each time.
    cache = item.config.stash[_graphs] if _obligations.tracked(item) else None
    with _reuse.caching(cache):
        return (yield)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item: pytest.Item):
    attempt = _attempt.current(item)
    if attempt is None:
        return (yield)
    with attempt.body():
        markers = list(item.iter_markers("tla"))
        if not markers:
            return (yield)
        contract = _contract(item, markers)
        generated = getattr(item.obj, "is_hypothesis_test", False)
        case = _obligations.case_for(item, markers[0], contract)
        check = attempt.verification = Verification(item, contract, case, generated, attempt.outcome)
        if generated:
            recorder = item.stash.get(_recorder, None)
            pair = case is not None and bool(contract.scenario(case.scenario).faults)
            with _generated.examples(
                item, recorder, check.check, pair=pair,
                session_key=_distributed.key(item.config), on_error=check.remember,
            ) as inputs:
                result = yield
            check.confirm()
            if pair:
                attempt.outcome.inputs = dict(inputs)
        else:
            recorder = _recorder_of(item)
            with recorder.execution(check.check, on_error=check.remember):
                result = yield
        if check.missing:
            attempt.outcome.missing_tool = True
            pytest.skip(check.missing)
        return result


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo):
    report = yield
    if attempt := _attempt.current(item):
        attempt.record(item.config.stash[_run], report, call.excinfo.value if call.excinfo else None)
    return report


def _stopped(session: pytest.Session) -> bool:
    completed = (pytest.ExitCode.OK, pytest.ExitCode.TESTS_FAILED, pytest.ExitCode.NO_TESTS_COLLECTED)
    return bool(session.shouldstop or session.shouldfail) or session.exitstatus not in completed


@pytest.hookimpl(tryfirst=True)
def pytest_sessionfinish(session: pytest.Session) -> None:
    config = session.config
    if _without_bodies(config):
        return
    run = config.stash[_run]
    if _distributed.is_worker(config):
        _distributed.publish(config, run)
        return
    if _distributed.is_controller(config):
        run = _distributed.receive(config)

    verdict = config.stash[_verdict] = _session.finish(
        run, stopped=_stopped(session), policy=_session.policy(config),
    )
    result = verdict.report
    base = config.getoption("tla_base")
    if base:
        verdict.review(assess(config.invocation_params.dir, base, "HEAD", result["evidence"]))
        if result["gaps"]:
            reporter = config.pluginmanager.get_plugin("terminalreporter")
            if reporter:
                for gap in result["gaps"]:
                    reporter.write_line(f"TLA+ review required: {gap}", red=True)
    # Another plugin or pytest itself may already have failed the session.
    if not verdict.met and session.exitstatus == pytest.ExitCode.OK:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
    result["exitstatus"] = int(session.exitstatus)
    if config.getoption("tla_model_check"):
        result["scope"] = "Configured standalone models only. No application behavior was checked."
    else:
        result["scope"] = ("Trace checks cover recorded observations only. "
                           "Untested schedules and unobserved writes remain unknown.")
        result["action_coverage"] = _diagnostics.summarize(
            verdict.actions, partial=bool(session.exitstatus) or not result["complete"],
        )
    destination = config.getoption("tla_report")
    if destination:
        destination.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")


def pytest_terminal_summary(terminalreporter, config: pytest.Config) -> None:
    if _verdict not in config.stash:
        return
    verdict = config.stash[_verdict]
    for name, summary in verdict.report.get("models", {}).items():
        if summary["status"] == "passed":
            terminalreporter.write_line(
                f"Standalone {name}: {summary['generated']} generated, {summary['distinct']} distinct states"
            )
    if violations := verdict.report.get("model_violations"):
        terminalreporter.write_sep("=", "TLA+ models")
        for text in violations:
            terminalreporter.write_line(text)
    if verdict.lines:
        terminalreporter.write_sep("=", "TLA+ obligations")
        for line in verdict.lines:
            terminalreporter.write_line(line)
    if config.getoption("tla_explain"):
        for node, records in verdict.report["diagnostics"].items():
            terminalreporter.write_sep("-", node)
            for record in records:
                terminalreporter.write_line(_diagnostics.render(record))
        for summary in verdict.report.get("action_coverage", []):
            terminalreporter.write_line(_diagnostics.render_summary(summary))
