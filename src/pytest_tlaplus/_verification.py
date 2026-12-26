"""Verify recordings locally. A session decides credit only after teardown."""

from collections.abc import Iterator

import pytest

from . import _diagnostics
from ._evidence import model_profile
from ._recorder import Recording
from ._session import Outcome, policy
from ._tools import MissingTool
from .contract import Contract, ObligationError, PropertyViolation, ToolError, TraceMismatch


def _leaves(exc: BaseException | None) -> Iterator[BaseException]:
    if isinstance(exc, BaseExceptionGroup):
        for nested in exc.exceptions:
            yield from _leaves(nested)
    elif exc is not None:
        yield exc


class Verification:
    def __init__(self, item: pytest.Item, contract: Contract, case, generated: bool, outcome: Outcome):
        self.contract = contract
        self.scenario = case.scenario if case else None
        self.fault = case.fault if case else None
        self.generated = generated
        self.outcome = outcome
        self.root = item.config.invocation_params.dir
        self.explain = item.config.getoption("tla_explain")
        self.export = bool(item.config.getoption("tla_report"))
        self.collect = self.explain or self.export
        self.evidence = self.export or bool(item.config.getoption("tla_base"))
        self.allow_missing = policy(item.config).skip_missing_tools
        self.missing = None
        self.ordinal = 0
        self.bodies = {}
        self.rejections = {}

    def _describe(self, result, recording, profile, error=None):
        return dict(_diagnostics.describe(
            result, recording, profile, scenario=self.scenario, fault=self.fault,
            error=error, explain=self.explain,
        ), ordinal=self.ordinal)

    def _coverage(self, result, profile, reason=""):
        if not self.collect:
            return
        profile = profile or {"model": str(self.contract.module)}
        if result is None:
            facts = dict(status="unresolved", reason=reason)
        else:
            facts = _diagnostics.actions(result, frozenset(self.contract.invariants))
        self.outcome.actions.append(dict(profile=profile, **facts))

    def check(self, recording: Recording) -> None:
        """
        Verifies one recording and keeps the result for the end of the call.

        Raises
            pytest.fail.Exception: verification failed in a test without generated examples.
            TraceMismatch: a generated example has no matching path.
            ObligationError: a generated example misses its scenario or fault.
            ValueError: a generated example recorded unusable observations.
            PropertyViolation: a generated example uses a model that breaks its invariant.
            ToolError: there is no verdict for a generated example.
        """
        self.ordinal += 1
        outcome = self.outcome
        profile = None
        result = None
        snapshot = recording.as_dict()
        try:
            with model_profile(self.contract, self.root) as profile:
                result = self.contract._verify(
                    recording.rows, scenario=self.scenario, fault=self.fault, labels=recording.labels
                )
                profile["dependencies"] = dict(result.graph.dependencies)
            if outcome.profile is not None and outcome.profile != profile:
                raise ToolError("Model revision changed between generated examples")
        except (ObligationError, TraceMismatch, PropertyViolation, ValueError, ToolError) as exc:
            if self.allow_missing and isinstance(exc, MissingTool):
                self.missing = str(exc)
                self._coverage(None, profile, str(exc))
                return
            result = getattr(exc, "result", None)
            if result is not None:
                outcome.violation = result.violation
                if profile is not None:
                    profile["dependencies"] = dict(result.graph.dependencies)
            record = self._describe(result, recording, profile, exc)
            self._coverage(result, profile, record["message"])
            if self.generated and not isinstance(exc, (PropertyViolation, ToolError)):
                self.rejections[id(exc)] = exc, record
                raise
            text = _diagnostics.render(record)
            if self.generated:
                kind = PropertyViolation if isinstance(exc, PropertyViolation) else ToolError
                error = kind(text.removeprefix(f"{kind.__name__}: "))
            else:
                error = pytest.fail.Exception(text, pytrace=False)
            self.rejections[id(error)] = error, record
            # The causes hold process details that the rendered record leaves out.
            raise error from None

        outcome.profile = profile
        outcome.kind = result.kind
        if result.rejection:
            outcome.bounds = result.rejection.get("bounds", outcome.bounds)
        if self.collect:
            outcome.diagnostics.append(self._describe(result, recording, profile))
            self._coverage(result, profile)
        if self.evidence and result.kind != "known_violation":
            data = dict(profile, **snapshot, scenario=self.scenario, fault=self.fault, kind=result.kind)
            if self.generated:
                if outcome.evidence is None:
                    outcome.evidence = {"examples": []}
                outcome.evidence["examples"].append(data)
            else:
                outcome.evidence = data

    def remember(self, recording: Recording, exc: BaseException) -> None:
        if isinstance(exc, (Exception, pytest.fail.Exception)):
            self.bodies[id(exc)] = (exc, recording)

    def confirm(self) -> None:
        """
        Closes a call whose body returned normally.

        Raises
            pytest.fail.Exception: the test hid the verification failure of an example.
        """
        if self.rejections:
            _, record = list(self.rejections.values())[-1]
            pytest.fail(_diagnostics.render(record), pytrace=False)

    def conclude(self, exc: BaseException | None, report: pytest.TestReport) -> None:
        """
        Publishes the failures behind the exception that reached pytest. Hypothesis tries
        many others while it shrinks. If none of them match, the last rejection counts.
        """
        known = [id(leaf) for leaf in _leaves(exc)]
        records = [self.rejections[key][1] for key in known if key in self.rejections]
        if report.failed:
            records += [self._body(*self.bodies[key], report) for key in known if key in self.bodies]
        if self.rejections and not records:
            _, record = list(self.rejections.values())[-1]
            records.append(record)
        self.outcome.failures.extend(records)

    def _body(self, exc: BaseException, recording: Recording, report: pytest.TestReport) -> dict:
        try:
            trace, message = self._prefix(recording)
        except Exception as secondary:
            message = f"TLA+ diagnosis unavailable ({type(secondary).__name__})"
            trace = dict(verdict="unavailable", message=message)
        report.sections.append(("TLA+ trace", message))
        return dict(kind=type(exc).__name__, message=str(exc), scenario=self.scenario,
                    fault=self.fault, trace=trace)

    def _prefix(self, recording):
        count = len(recording.rows)
        if count < 2:
            message = f"Only {count} observations available. At least two are required."
            record = self._describe(None, recording, None, ValueError(message))
            return dict(record, verdict="unavailable", count=count), message
        profile = None
        try:
            scenario = self.contract.scenario(self.scenario)
            with model_profile(self.contract, self.root) as profile:
                result = self.contract._match(
                    recording.rows, labels=recording.labels,
                    monitor=scenario.violates if scenario else None,
                )
                self.outcome.violation = result.violation
                profile["dependencies"] = dict(result.graph.dependencies)
        except (ValueError, ToolError) as exc:
            record = self._describe(None, recording, profile, exc)
            self._coverage(None, profile, record["message"])
            return dict(record, verdict="unavailable"), _diagnostics.render(record)
        self._coverage(result, profile)
        if details := result.rejection:
            from ._matching import rejection_text
            index = details["observation"]
            mismatch = TraceMismatch(
                f"{self.contract.module.stem}: no matching TLA+ path at observation {index}"
                + rejection_text(details), observation=index, details=details,
            )
            record = self._describe(result, recording, profile, mismatch)
            return dict(record, verdict="rejected"), _diagnostics.render(record)
        record = self._describe(result, recording, profile)
        message = f"{count} observations matched before the application failure."
        if self.explain:
            message += "\n" + _diagnostics.render(record)
        return dict(record, verdict="matched", count=count), message
