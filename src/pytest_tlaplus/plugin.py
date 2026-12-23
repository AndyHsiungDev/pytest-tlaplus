import json
import os
from pathlib import Path

import pytest

from . import _generated, _models, _obligations
from ._evidence import model_profile
from ._recorder import Recorder, Recording
from ._tlc import PropertyViolation, standalone
from .contract import Contract, ObligationError, ToolError, TraceMismatch
from .impact import assess

_models_checked = pytest.StashKey[dict]()
_evidence = pytest.StashKey[dict]()
_checked = pytest.StashKey[dict]()
_recorder = pytest.StashKey["Recorder"]()
_verified = pytest.StashKey[_obligations.Case]()
_required = pytest.StashKey[list[_obligations.Case]]()


def pytest_addoption(parser):
    group = parser.getgroup("pytest-tlaplus")
    group.addoption("--tla-model-check", action="store_true", help="Run only configured standalone TLC profiles")
    group.addoption("--tla-base", help="Compare the committed pytest-tlaplus.toml inventory against this Git revision")
    group.addoption("--tla-report", type=Path, help="Write verified histories and PR evidence as JSON")


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers", "tla(contract, scenario=None): check runtime observations against TLA+"
    )
    config.stash[_models_checked] = {}
    config.stash[_evidence] = {}
    config.stash[_required] = []


class ModelCheck(pytest.Item):
    def __init__(self, *, model, **kwargs):
        super().__init__(**kwargs)
        self.model = model

    def runtest(self):
        results = self.config.stash[_models_checked]
        try:
            search = standalone(self.model.module, self.model.config)
        except (PropertyViolation, ToolError) as exc:
            results[self.name] = dict(status="violation" if isinstance(exc, PropertyViolation) else "unresolved")
            pytest.fail(f"{self.name} {type(exc).__name__}: {exc}", pytrace=False)
        results[self.name] = dict(status="passed", generated=search.generated, distinct=search.distinct)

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
    if not session.config.getoption("tla_model_check"):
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


def pytest_collection_finish(session: pytest.Session) -> None:
    if not session.config.option.collectonly and not hasattr(session.config, "workerinput"):
        session.config.stash[_required] = _obligations.required(session.items)


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item: pytest.Item) -> None:
    _obligations.reject_distributed_scenario(item)


@pytest.fixture
def tla(request: pytest.FixtureRequest) -> Recorder:
    if request.node.get_closest_marker("tla") is None:
        pytest.fail("The tla fixture requires @pytest.mark.tla(contract)")
    recorder = request.node.stash.setdefault(_recorder, Recorder())
    # Setup can fail before the call hook, and teardown can use the fixture.
    request.addfinalizer(recorder.close)
    return recorder


def _check(item, contract, case, recording: Recording):
    scenario = case.scenario if case else None
    fault = case.fault if case else None
    rows = recording.rows
    if not (item.config.getoption("tla_base") or item.config.getoption("tla_report")):
        contract.check(rows, scenario=scenario, fault=fault)
        return None
    with model_profile(contract, item.config.invocation_params.dir) as profile:
        return dict(
            profile, **recording.as_dict(), scenario=scenario, fault=fault,
            dependencies=contract._verify(rows, scenario=scenario, fault=fault),
        )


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
    records = []

    def check(recording):
        try:
            record = _check(item, contract, case, recording)
        except (ObligationError, TraceMismatch, ValueError, ToolError) as exc:
            if generated:
                raise  # Hypothesis needs the original exception for shrinking.
            pytest.fail(f"{type(exc).__name__}: {exc}", pytrace=False)
        if record is not None:
            records.append(record)

    case = _obligations.case_for(item, marker, contract)
    if generated:
        recorder = item.stash.get(_recorder, None)
        pair = case is not None and bool(contract.scenario(case.scenario).faults)
        with _generated.examples(item, recorder, check, pair=pair) as inputs:
            result = yield
        if pair:
            _obligations.pair_inputs(item, inputs)
    else:
        # A plain test may first request the fixture during the call.
        recorder = item.stash.setdefault(_recorder, Recorder())
        with recorder.execution(check):
            result = yield
    if records:
        item.stash[_checked] = {"examples": records} if generated else records[0]
    if case is not None:
        item.stash[_verified] = case
    return result


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo):
    report = yield
    if report.when == "call" and report.passed and _verified in item.stash:
        item.stash[_verified].witnessed = True
    if report.when == "call" and report.passed and _checked in item.stash:
        root = item.config.invocation_params.dir
        node = Path(os.path.relpath(item.path, root)).as_posix()
        node += "::" + item.nodeid.split("::", 1)[1]
        item.config.stash[_evidence][node] = item.stash[_checked]
    return report


@pytest.hookimpl(tryfirst=True)
def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    required = session.config.stash[_required]
    if exitstatus == pytest.ExitCode.OK and any(not case.witnessed for case in required):
        session.exitstatus = pytest.ExitCode.TESTS_FAILED

    config = session.config
    base = config.getoption("tla_base")
    destination = config.getoption("tla_report")
    if not (base or destination):
        return
    evidence = config.stash[_evidence]
    result = assess(config.invocation_params.dir, base, "HEAD", evidence) if base else dict(evidence=evidence)
    if result.get("gaps"):
        reporter = config.pluginmanager.get_plugin("terminalreporter")
        if reporter:
            for gap in result["gaps"]:
                reporter.write_line(f"TLA+ review required: {gap}", red=True)
        if session.exitstatus == pytest.ExitCode.OK:
            session.exitstatus = pytest.ExitCode.TESTS_FAILED
    if destination:
        if config.getoption("tla_model_check"):
            result["models"] = config.stash[_models_checked]
            result["scope"] = "Configured standalone models only. No application behavior was checked."
        else:
            result["scope"] = ("Trace checks cover recorded observations only. "
                               "Untested schedules and unobserved writes remain unknown.")
        result["exitstatus"] = int(session.exitstatus)
        destination.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")


def pytest_terminal_summary(terminalreporter, config: pytest.Config) -> None:
    for name, summary in config.stash[_models_checked].items():
        if summary["status"] == "passed":
            terminalreporter.write_line(
                f"Standalone {name}: {summary['generated']} generated, {summary['distinct']} distinct states"
            )
    required = config.stash[_required]
    if not required:
        return
    terminalreporter.write_sep("=", "TLA+ obligations")
    for case in required:
        if case.witnessed:
            terminalreporter.write_line(f"PASS     {case.label}  {case.nodeid}")
        else:
            terminalreporter.write_line(f"MISSING  {case.label}  {case.nodeid}", red=True)
