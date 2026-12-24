"""One execution of a selected item, from its first report to its teardown."""

from collections.abc import Iterator
from contextlib import contextmanager

import pytest

from . import _obligations
from ._session import Outcome, Phase, Run
from ._verification import Verification


class Attempt:
    """The only writer of an item's Outcome once pytest starts to report on it."""

    def __init__(self, item: pytest.Item, previous: Outcome | None = None):
        self.outcome = Outcome(_obligations.identify(item).nodeid)
        self.verification: Verification | None = None
        self._previous = previous
        self._started = False
        self._body_ended = False
        self._concluded = False

    @property
    def closed(self) -> bool:
        return "teardown" in self.outcome.phases

    @contextmanager
    def body(self) -> Iterator[None]:
        try:
            yield
        finally:
            self._body_ended = True

    def record(self, run: Run, report: pytest.TestReport, error: BaseException | None) -> None:
        """
        Applies one report. Subtests report a call of their own, possibly from a fixture.
        Such a report can revoke credit but never ends the test's own call.
        """
        phases = self.outcome.phases
        if not self._started:
            self._started = True
            run.start(self.outcome, replaces=self._previous)
        phase = Phase.of(report)
        if report.when != "call":
            phases[report.when] = phase
            return

        if self._body_ended and not self._concluded:
            self._concluded = True
            if self.verification:
                self.verification.conclude(error, report)
                self.verification = None
            if report.failed or "call" not in phases:
                phases["call"] = phase
        elif report.failed:
            phases["call"] = phase
        if "call" in phases and phases["call"].status != "passed":
            self.outcome.revoke()


_attempt = pytest.StashKey[Attempt]()


def current(item: pytest.Item) -> Attempt | None:
    """
    Returns the open attempt of an item that needs a verdict. A test that runs again after
    its teardown gets a new attempt, which replaces the earlier outcome.
    """
    if not _obligations.tracked(item):
        return None
    attempt = item.stash.get(_attempt, None)
    if attempt is None or attempt.closed:
        attempt = item.stash[_attempt] = Attempt(item, attempt.outcome if attempt else None)
    return attempt
