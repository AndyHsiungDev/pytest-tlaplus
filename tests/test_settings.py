import subprocess
from pathlib import Path

import pytest

from pytest_tlaplus import Contract, ToolError
from pytest_tlaplus._models import Model
from pytest_tlaplus._tlc import standalone
from tests.test_models import ENTRY, TRACE, project, run


@pytest.mark.parametrize("bad", [False, 0, -1, "2", float("nan"), float("inf"), 10**400])
def test_bad_timeout(bad):
    with pytest.raises(ValueError, match="timeout"):
        Contract(Path("Order.tla"), ("status",), timeout=bad)


@pytest.mark.parametrize("bad", [True, 0, -1, "auto", 2.5, 2**31])
def test_bad_workers(project, bad):
    with pytest.raises(ValueError, match="workers"):
        Model.resolve(project / "settings.toml", "order",
                      {"order": {"module": "specs/Order.tla", "workers": bad}})


def test_independent_settings(project, monkeypatch):
    entry = dict(module="specs/Order.tla", trace=dict(fields=["status"]))
    profiles = dict(custom=dict(entry, timeout=120, workers=4), default=entry)
    calls = []
    real = subprocess.run

    def capture(command, **kwargs):
        workers = command[command.index("-workers") + 1] if "-workers" in command else None
        calls.append((kwargs["timeout"], workers))
        return real(command, **kwargs)

    monkeypatch.setattr(subprocess, "run", capture)
    for name in profiles:
        model = Model.resolve(project / "settings.toml", name, profiles)
        search = standalone(model.module, model.config, timeout=model.timeout, workers=model.workers)
        assert search.distinct == 3
        model.contract().check([{"status": "new"}, {"status": "paid"}])
    assert calls == [(120, "4"), (120, None), (120, "1"), (30, "1"), (30, None), (30, "1")]


def test_misplaced_setting_and_parallel_violation(project):
    inventory = project / "pytest-tlaplus.toml"
    inventory.write_text(ENTRY + "workers = 4\n" + TRACE + "timeout = 5\n")
    assert "unknown setting timeout" in run(project, "-m", "tla", ok=False)
    assert "3 distinct" in run(project, "--tla-model-check")
    config = project / "specs/Order.cfg"
    config.write_text(config.read_text().replace("PaymentBeforeShipping", "NeverShip"))
    output = run(project, "--tla-model-check", ok=False)
    assert "PropertyViolation" in output and "Ship" in output


def test_fractional_timeout(project, monkeypatch):
    def timeout(command, **kwargs):
        assert kwargs["timeout"] == 0.25
        raise subprocess.TimeoutExpired(command, kwargs["timeout"])

    monkeypatch.setattr(subprocess, "run", timeout)
    with pytest.raises(ToolError, match="0.25"):
        Contract(project / "specs/Order.tla", ("status",), timeout=0.25).check(
            [{"status": "new"}, {"status": "paid"}]
        )
