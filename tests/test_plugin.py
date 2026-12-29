import json
from pathlib import Path


pytest_plugins = ["pytester"]
EXAMPLES = Path(__file__).parents[1] / "examples"


def test_missing_decision_fails_even_when_the_original_assertion_passes(pytester):
    pytester.makefile(".tla", Approval=(EXAMPLES / "Approval.tla").read_text())
    source = (EXAMPLES / "test_approval.py").read_text()
    pytester.makepyfile(test_mutant=source.replace("self.decision = actor", "pass"))
    result = pytester.runpytest_subprocess("-q")
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["Approval does not allow approve() at observation 2, after the initial state"])


def test_async_watch_observes_the_result_after_await(pytester):
    pytester.makefile(".tla", Approval=(EXAMPLES / "Approval.tla").read_text())
    pytester.makepyfile("""
        import asyncio
        from pathlib import Path
        import pytest
        from pytest_tlaplus import Contract

        class Request:
            status = "pending"

            async def approve(self):
                self.status = "approved"
                return 200

        @pytest.mark.tla(Contract(Path("Approval.tla"), fields=("status",)))
        def test_approve(tla):
            item = Request()
            tla.watch(item, "approve", lambda: {"status": item.status})
            assert asyncio.run(item.approve()) == 200
    """)
    pytester.runpytest_subprocess("-q").assert_outcomes(passed=1)


def test_manual_observations_are_isolated_and_unmarked_tests_need_no_tlc(pytester):
    pytester.makefile(".tla", Approval=(EXAMPLES / "Approval.tla").read_text())
    pytester.makepyfile("""
        from pathlib import Path
        from pytest_tlaplus import Contract
        import pytest

        contract = Contract(Path("Approval.tla"), fields=("status", "decided"))

        @pytest.mark.tla(contract)
        def test_explicit(tla):
            tla.observe(status="pending", decided=False)
            tla.observe(status="approved", decided=True)

        @pytest.mark.tla(contract)
        def test_no_observations():
            pass

        def test_unmarked(monkeypatch):
            monkeypatch.delenv("TLA2TOOLS_JAR")
    """)
    result = pytester.runpytest_subprocess("-q")
    result.assert_outcomes(passed=2, failed=1)
    result.stdout.fnmatch_lines(["*ValueError*at least two observations*"])


def test_multiple_contracts_cannot_silently_shadow_each_other(pytester):
    pytester.makefile(".tla", Approval=(EXAMPLES / "Approval.tla").read_text())
    pytester.makepyfile("""
        from pathlib import Path
        from pytest_tlaplus import Contract
        import pytest

        contract = Contract(Path("Approval.tla"), fields=("status",))

        @pytest.mark.tla(contract)
        @pytest.mark.tla(contract)
        def test_duplicate(tla):
            tla.observe(status="pending")
            tla.observe(status="approved")
    """)
    result = pytester.runpytest_subprocess("-q")
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["*exactly one*"])


def test_watch_is_restored_for_an_unmarked_test(pytester):
    pytester.makefile(".tla", Approval=(EXAMPLES / "Approval.tla").read_text())
    pytester.makepyfile("""
        from pathlib import Path
        import pytest
        from pytest_tlaplus import Contract

        class Request:
            status = "pending"

            def approve(self):
                self.status = "approved"

        item = Request()
        original = item.approve

        @pytest.mark.tla(Contract(Path("Approval.tla"), fields=("status",)))
        def test_marked(tla):
            tla.watch(item, "approve", lambda: {"status": item.status})
            item.approve()

        def test_unmarked():
            assert item.approve == original
    """)
    pytester.runpytest_subprocess("-q").assert_outcomes(passed=2)


def test_plain_test_can_request_the_recorder_during_its_call(pytester):
    pytester.makefile(".tla", Approval=(EXAMPLES / "Approval.tla").read_text())
    pytester.makepyfile("""
        from pathlib import Path
        import pytest
        from pytest_tlaplus import Contract

        @pytest.mark.tla(Contract(Path("Approval.tla"), fields=("status",)))
        def test_dynamic(request):
            recorder = request.getfixturevalue("tla")
            recorder.observe(status="pending")
            recorder.observe(status="approved")
    """)
    pytester.runpytest_subprocess("-q").assert_outcomes(passed=1)


def test_setup_watch_is_restored_before_teardown_even_on_failure(pytester):
    pytester.makefile(".tla", Approval=(EXAMPLES / "Approval.tla").read_text())
    pytester.makepyfile(test_scope="""
        from pathlib import Path
        import pytest
        from pytest_tlaplus import Contract

        class Request:
            status = "pending"

            def approve(self):
                self.status = "approved"

        @pytest.fixture
        def item(tla):
            request = Request()
            tla.watch(request, "approve", lambda: {"status": request.status})
            tla.writer("setup.py")
            yield request
            assert request.approve.__func__ is Request.approve
            tla.writer("teardown.py")

        @pytest.mark.tla(Contract(Path("Approval.tla"), fields=("status",)))
        @pytest.mark.parametrize("fail", [False, True])
        def test_approve(item, fail):
            item.approve()
            if fail:
                raise AssertionError("application failure")
    """)
    result = pytester.runpytest_subprocess("-q", "--tla-report=scope.json")
    result.assert_outcomes(passed=1, failed=1)
    result.stdout.fnmatch_lines(["*AssertionError: application failure*"])
    evidence = json.loads((pytester.path / "scope.json").read_text())["evidence"]
    assert list(evidence) == ["test_scope.py::test_approve[False]"]
    assert evidence["test_scope.py::test_approve[False]"]["writers"] == ["setup.py"]


def test_public_recorder():
    import pytest_tlaplus as package
    from pytest_tlaplus._recorder import Recorder
    assert "Recorder" in package.__all__
    assert package.Recorder is Recorder
