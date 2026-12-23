import json
from pathlib import Path

import pytest

from . import _diagnostics, _distributed, _generated, _models, _obligations, _session
from ._recorder import Recorder
from ._tlc import MissingTool, PropertyViolation, ToolError, standalone
from ._verification import Verification
from .contract import Contract
from .impact import assess

_run = pytest.StashKey[_session.Run]()
_verdict = pytest.StashKey[_session.Verdict]()
_recorder = pytest.StashKey[Recorder]()
_verification = pytest.StashKey[Verification]()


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


class ModelCheck(pytest.Item):
    def __init__(self, *, model, **kwargs):
        super().__init__(**kwargs)
        self.model = model

    def runtest(self):
        outcome = _session.staged(self)
        try:
            search = standalone(self.model.module, self.model.config,
                                timeout=self.model.timeout, workers=self.model.workers)
        except (PropertyViolation, ToolError) as exc:
            if isinstance(exc, MissingTool) and _session.policy(self.config).skip_missing_tools:
                outcome.missing_tool = True
                pytest.skip(str(exc))
            outcome.standalone = dict(status="violation" if isinstance(exc, PropertyViolation) else "unresolved")
            kind = "PropertyViolation" if isinstance(exc, PropertyViolation) else "ToolError"
            pytest.fail(f"{self.name} {kind}: {exc}", pytrace=False)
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
    if not session.config.option.collectonly:
        session.config.stash[_run] = _session.Run(_session.collect(session.items))


@pytest.fixture
def tla(request: pytest.FixtureRequest) -> Recorder:
    if request.node.get_closest_marker("tla") is None:
        pytest.fail("The tla fixture requires @pytest.mark.tla(contract)")
    recorder = request.node.stash.setdefault(_recorder, Recorder())
    # Setup can fail before the call hook, and teardown can use the fixture.
    request.addfinalizer(recorder.close)
    return recorder


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item: pytest.Item):
    markers = list(item.iter_markers("tla"))
    if not markers:
        return (yield)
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
    if isinstance(contract, str):
        if marker.kwargs:
            pytest.fail("Named models do not declare scenarios", pytrace=False)
        path = _models.project_file(item.config.invocation_params.dir)
        try:
            contract = _models.Model.resolve(path, contract, _models.entries(path)).contract()
        except ValueError as exc:
            pytest.fail(str(exc), pytrace=False)
    generated = getattr(item.obj, "is_hypothesis_test", False)
    case = _obligations.case_for(item, marker, contract)
    check = item.stash[_verification] = Verification(item, contract, case, generated)
    if generated:
        recorder = item.stash.get(_recorder, None)
        pair = case is not None and bool(contract.scenario(case.scenario).faults)
        with _generated.examples(
            item, recorder, check.check, pair=pair,
            session_key=_distributed.key(item.config), on_error=check.remember,
        ) as inputs:
            result = yield
        # An explicit Hypothesis example can suppress a verification exception.
        if check.outcome.failures:
            pytest.fail(_diagnostics.render(check.outcome.failures[0]), pytrace=False)
        if pair:
            check.outcome.inputs = dict(inputs)
    else:
        recorder = item.stash.setdefault(_recorder, Recorder())
        with recorder.execution(check.check, on_error=check.remember):
            result = yield
    if check.missing:
        check.outcome.missing_tool = True
        pytest.skip(check.missing)
    return result


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo):
    report = yield
    if report.when == "call" and _verification in item.stash:
        check = item.stash[_verification]
        del item.stash[_verification]
        if not report.passed:
            # A successful example never establishes a verdict for a failed node.
            check.outcome.kind = check.outcome.inputs = check.outcome.evidence = None
        if report.failed and call.excinfo:
            check.failed_body(call.excinfo.value, report)
    _session.record(item.config.stash[_run], item, report)
    return report


@pytest.hookimpl(tryfirst=True)
def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    config = session.config
    if config.option.collectonly:
        return
    run = config.stash[_run]
    if _distributed.is_worker(config):
        _distributed.publish(config, run)
        return
    if _distributed.is_controller(config):
        run = _distributed.receive(config)

    verdict = config.stash[_verdict] = _session.finish(
        run, exitstatus=exitstatus, policy=_session.policy(config),
    )
    session.exitstatus = verdict.exitstatus
    result = verdict.report
    base = config.getoption("tla_base")
    if base:
        result.update(assess(config.invocation_params.dir, base, "HEAD", result["evidence"]))
        if result["gaps"]:
            reporter = config.pluginmanager.get_plugin("terminalreporter")
            if reporter:
                for gap in result["gaps"]:
                    reporter.write_line(f"TLA+ review required: {gap}", red=True)
            if session.exitstatus == pytest.ExitCode.OK:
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
