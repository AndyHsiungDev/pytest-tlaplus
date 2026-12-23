"""Verification credit belongs to a complete pytest lifecycle."""

import json

import pytest

from pytest_tlaplus import _session as s
from tests.test_obligations import BASE, EXAMPLES

pytest_plugins = ["pytester"]


@pytest.fixture
def run(pytester):
    pytester.makefile(".tla", Approval=(EXAMPLES / "Approval.tla").read_text())

    def execute(source, *args):
        pytester.makepyfile(test_flow=BASE + source)
        result = pytester.runpytest_subprocess("-q", "--tla-report=run.json", *args)
        return result, json.loads((pytester.path / "run.json").read_text())

    return execute


def test_distinct_reasons_in_order(run):
    result, report = run("""
approval = contract(*(Scenario(name, activated=approved)
                      for name in ("error", "rejected", "skip", "healthy", "other")))

@pytest.mark.tla(approval, scenario="error")
def test_error():
    assert False

@pytest.mark.tla(approval, scenario="rejected")
def test_rejected(tla):
    tla.observe(status="approved", decided=True)
    tla.observe(status="approved", decided=True)

@pytest.mark.tla(approval, scenario="skip")
def test_skip():
    pytest.skip("offline")

@pytest.mark.tla(approval, scenario="healthy")
def test_healthy(tla):
    tla.observe(status="pending", decided=False)
    tla.observe(status="approved", decided=True)

@pytest.mark.tla(approval, scenario="other")
def test_other():
    pass
""", "-k", "not other")
    result.assert_outcomes(failed=2, passed=1, skipped=1, deselected=1)
    assert [o["status"] for o in report["obligations"]] == [
        "FAILED", "FAILED", "SKIPPED", "PASS", "NOT SELECTED"]
    assert "offline" in report["obligations"][2]["reason"]
    assert report["obligations"][-1]["nodeid"] is None
    assert (report["verified"], report["required"], report["complete"]) == (1, 5, False)
    assert list(report["evidence"]) == ["test_flow.py::test_healthy"]
    result.stdout.fnmatch_lines(["*Verification incomplete: 1 of 5 obligations verified*"])


def test_setup_and_teardown_failure_revoke_credit(run):
    result, report = run("""
approval = contract(Scenario("approve", activated=approved))

@pytest.fixture(params=["setup", "teardown"])
def broken(request):
    if request.param == "setup":
        pytest.fail("setup broke")
    yield
    pytest.fail("teardown broke")

@pytest.mark.tla(approval, scenario="approve")
def test_approve(tla, broken):
    tla.observe(status="pending", decided=False)
    tla.observe(status="approved", decided=True)
""")
    result.assert_outcomes(errors=2, passed=1)
    assert [o["status"] for o in report["obligations"]] == ["FAILED", "FAILED"]
    assert not report["evidence"] and report["exitstatus"] == 1


def test_xfail_cases(run):
    result, report = run("""
approval = contract(Scenario("approve", activated=approved))

@pytest.mark.tla(approval, scenario="approve")
@pytest.mark.parametrize("ok", [
    pytest.param(False, marks=pytest.mark.xfail(reason="bug")),
    pytest.param(True, marks=pytest.mark.xfail(strict=True, reason="fixed")),
    pytest.param(True, marks=pytest.mark.xfail(strict=False, reason="fixed")),
])
def test_approve(tla, ok):
    assert ok
    tla.observe(status="pending", decided=False)
    tla.observe(status="approved", decided=True)
""")
    result.assert_outcomes(xfailed=1, failed=1, xpassed=1)
    assert [o["status"] for o in report["obligations"]] == ["SKIPPED", "FAILED", "MISSING"]
    assert not report["evidence"]


def test_plain_and_named_skips_follow_pytest(run):
    result, report = run("""
@pytest.mark.tla(contract())
def test_plain():
    pytest.skip("offline")

@pytest.mark.skip(reason="offline")
@pytest.mark.tla("named")
def test_named():
    pass
""")
    result.assert_outcomes(skipped=2)
    assert report["obligations"] == [] and report["exitstatus"] == 0
    assert not report["complete"] and not report["evidence"]


@pytest.fixture
def workers():
    ids = ["test_flow.py::test_approve[control]", "test_flow.py::test_approve[lose]"]
    nodes = [s.Node(node, node, generated=True) for node in ids]
    group = s.Group("Approval", "approve", [None, "lose"], ids)
    manifest = s.Manifest(nodes, [group], [ids])
    results = []
    for node, kind in zip(ids, ["control", "fault"]):
        outcome = s.Outcome(node, kind=kind, inputs={"1" * 64: 2, "2" * 64: 1})
        outcome.phases = {p: s.Phase("passed") for p in ["setup", "call", "teardown"]}
        outcome.profile = dict(model="Approval.tla", sha256="a" * 64, fields=["status"], invariants=[], dependencies={})
        record = dict(outcome.profile, fault=None if kind == "control" else "lose", scenario="approve",
                      rows=[{"status": "pending"}, {"status": "approved"}], steps=1, writers=[])
        outcome.evidence = {"examples": [record] * 3}
        outcome.actions = [dict(profile=outcome.profile, status="resolved", reachable=["Approve"],
                                observed=["Approve"], possible=[], hidden_names=[])]
        results.append(s.Run(manifest, [outcome]))
    return results


def test_collection_order_wins(workers):
    payloads = [s.encode(w) for w in workers]
    verdict = s.finish(s.merge(payloads, lost=[]), exitstatus=0)
    assert verdict == s.finish(s.merge(payloads[::-1], lost=[]), exitstatus=0)
    assert verdict.report["verified"] == 2 and verdict.exitstatus == 0
    assert [entry["credit"] for entry in verdict.actions] == [True, False]
    assert "1" * 64 not in json.dumps(verdict.report)


def test_mismatched_draws_with_same_set(workers):
    workers[1].outcomes[0].inputs = {"1" * 64: 1, "2" * 64: 2}
    verdict = s.finish(s.merge([s.encode(w) for w in workers], lost=[]), exitstatus=0)
    assert verdict.exitstatus == 1 and not verdict.report["evidence"]
    assert [o["status"] for o in verdict.report["obligations"]] == ["FAILED", "FAILED"]
    assert not any(entry["credit"] for entry in verdict.actions)


@pytest.mark.parametrize("problem", [
    "action", "failure", "bad json", "version", "declaration", "extra node", "phase", "count", "kind", "revision",
    "dependency", "missing", "duplicate", "worker error", "worker loss",
])
def test_untrusted_transport(workers, problem):
    control, fault = workers
    data = json.loads(s.encode(control))
    row = data["outcomes"][0]
    if problem == "failure":
        row["failures"].append(dict(kind="TraceMismatch"))
    if problem == "action":
        row["actions"][0].pop("reachable")
    if problem == "version":
        data["version"] = 2
    if problem == "declaration":
        data["manifest"]["groups"][0]["scenario"] = "another"
    if problem == "extra node":
        row["nodeid"] += "unknown"
    if problem == "phase":
        row["phases"]["call"]["status"] = "ok"
    if problem == "count":
        row["inputs"]["1" * 64] = 0
    if problem == "kind":
        row["kind"] = "fault"
    if problem in ("revision", "dependency"):
        for record in [row["profile"], row["actions"][0]["profile"], *row["evidence"]["examples"]]:
            if problem == "revision":
                record["sha256"] = "b" * 64
            else:
                record["dependencies"] = {"Helper.tla": "b" * 64}
    if problem == "missing":
        data["outcomes"] = []
    if problem == "worker error":
        data["errors"] = ["invalid worker"]
    payloads = ["{" if problem == "bad json" else json.dumps(data), s.encode(fault)]
    if problem == "duplicate":
        payloads.append(s.encode(control))
    run = s.merge(payloads, lost=["gw0"] if problem == "worker loss" else [])
    verdict = s.finish(run, exitstatus=0, policy=s.Policy(partial=True))
    assert verdict.exitstatus == 1 and not verdict.report["complete"]
    if problem != "worker loss":
        assert control.outcomes[0].nodeid not in verdict.report["evidence"]
    assert s.finish(run, exitstatus=2).exitstatus == 2


def test_plain_worker_loss_but_empty_manifest_keeps_pytest_status():
    node = "test_flow.py::test_plain"
    manifest = s.Manifest([s.Node(node, node)], [], [[node]])
    run = s.merge([s.encode(s.Run(manifest))], lost=[])
    assert s.finish(run, exitstatus=0, policy=s.Policy(partial=True)).exitstatus == 1
    empty = s.merge([s.encode(s.Run())], lost=["gw1"])
    assert s.finish(empty, exitstatus=0).exitstatus == 0


def test_incomplete_tool_skip_cannot_waive_missing_teardown(workers):
    control = workers[0]
    row = control.outcomes[0]
    row.phases["call"] = s.Phase("skipped", "missing Java")
    del row.phases["teardown"]
    row.missing_tool = True
    row.kind = row.evidence = row.inputs = None
    verdict = s.finish(control, exitstatus=0, policy=s.Policy(partial=True, skip_missing_tools=True))
    assert verdict.report["obligations"][0]["status"] == "MISSING"
