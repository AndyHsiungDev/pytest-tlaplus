"""Verify recordings locally. A session decides credit only after teardown."""

import pytest

from . import _diagnostics, _session
from ._evidence import model_profile
from ._recorder import Recording
from ._tlc import MissingTool
from .contract import Contract, ObligationError, ToolError, TraceMismatch


class Verification:
    def __init__(self, item: pytest.Item, contract: Contract, case, generated: bool):
        self.contract = contract
        self.scenario = case.scenario if case else None
        self.fault = case.fault if case else None
        self.generated = generated
        self.outcome = _session.staged(item)
        self.root = item.config.invocation_params.dir
        self.explain = item.config.getoption("tla_explain")
        self.export = bool(item.config.getoption("tla_report"))
        self.collect = self.explain or self.export
        self.evidence = self.export or bool(item.config.getoption("tla_base"))
        self.allow_missing = _session.policy(item.config).skip_missing_tools
        self.missing = None
        self.ordinal = 0
        self.bodies = {}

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
                profile["dependencies"] = result.graph.dependencies
            if outcome.profile is not None and outcome.profile != profile:
                raise ToolError("Model revision changed between generated examples")
        except (ObligationError, TraceMismatch, ValueError, ToolError) as exc:
            if self.allow_missing and isinstance(exc, MissingTool):
                self.missing = str(exc)
                self._coverage(None, profile, str(exc))
                return
            result = getattr(exc, "result", None)
            if result is not None and profile is not None:
                profile["dependencies"] = result.graph.dependencies
            record = self._describe(result, recording, profile, exc)
            outcome.failures.append(record)
            self._coverage(result, profile, record["message"])
            if self.generated:
                if isinstance(exc, ToolError):
                    raise ToolError(record["message"]) from None
                raise
            pytest.fail(_diagnostics.render(record), pytrace=False)

        outcome.profile = profile
        outcome.kind = result.kind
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
        # Hypothesis may discard examples or shrink a failure. Diagnose only
        # the recording attached to the exception that actually reaches pytest.
        if isinstance(exc, (Exception, pytest.fail.Exception)):
            self.bodies[id(exc)] = (exc, recording)

    def failed_body(self, exc: BaseException, report: pytest.TestReport) -> None:
        if id(exc) not in self.bodies:
            if isinstance(exc, BaseExceptionGroup):
                for leaf in exc.exceptions:
                    self.failed_body(leaf, report)
            return
        _, recording = self.bodies[id(exc)]
        try:
            trace, message = self._prefix(recording)
        except Exception as secondary:
            message = f"TLA+ diagnosis unavailable ({type(secondary).__name__})"
            trace = dict(verdict="unavailable", message=message)
        report.sections.append(("TLA+ trace", message))
        self.outcome.failures.append(dict(
            kind=type(exc).__name__, message=str(exc), scenario=self.scenario,
            fault=self.fault, trace=trace,
        ))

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
                profile["dependencies"] = result.graph.dependencies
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
