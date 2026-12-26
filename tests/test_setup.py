import os
import tomllib

from tests.test_models import project, run


def cli(root, *args, **kw):
    return run(root, *args, module="pytest_tlaplus", **kw)


def test_init_appends_once_without_touching_project(project):
    inventory = project / "pytest-tlaplus.toml"
    original = '# keep this\n[contracts.other]\nsteps = 2\n'
    inventory.write_text(original)
    sources = {f: f.read_bytes() for f in project.rglob("*") if f.suffix in {".py", ".tla", ".cfg"}}
    args = ["init", "--model", "specs/Order.tla"]
    assert "[models.order]" in cli(project, *args, "--dry-run")
    assert inventory.read_text() == original
    cli(project, *args)
    saved = inventory.read_text()
    assert saved.startswith(original)
    assert tomllib.loads(saved)["models"] == {
        "order": {"module": "specs/Order.tla", "config": "specs/Order.cfg"}
    }
    cli(project / "tests", "init", "--model", "../specs/Order.tla")
    assert inventory.read_text() == saved
    assert all(f.read_bytes() == data for f, data in sources.items())
    output = cli(project, "doctor")
    assert "standalone ready" in output and "trace" in output and "fields" in output


def test_explicit_choice_required_and_conflicts_preserved(project):
    cfg = project / "specs/Order.cfg"
    cfg.rename(project / "specs/small.cfg")
    cfg.with_name("large.cfg").write_text("INIT Init\nNEXT Next\n")
    inventory = project / "pytest-tlaplus.toml"
    inventory.unlink()
    args = ["init", "--model", "specs/Order.tla"]
    assert "--config" in cli(project, *args, ok=False)
    assert not inventory.exists()
    cli(project, *args, "--config", "specs/small.cfg")
    before = inventory.read_bytes()
    assert "conflict" in cli(project, *args, "--config", "specs/large.cfg", ok=False)
    assert inventory.read_bytes() == before


def test_doctor_dependencies_and_trace_compatibility(project):
    def contents():
        return {p: p.read_bytes() for p in project.rglob("*") if p.is_file()}

    before = contents()
    output = cli(project / "tests", "doctor")
    assert "standalone ready" in output and "trace ready" in output and "1.7.4" in output
    assert before == contents()
    cfg = project / "specs/Order.cfg"
    original = cfg.read_text()
    cfg.write_text(original + "CONSTRAINT PaymentBeforeShipping\n")
    assert "trace ready" in cli(project, "doctor")
    cfg.write_text(original + "CONSTRAINT Missing\n")
    output = cli(project, "doctor", ok=False)
    assert "standalone ready" in output and "Missing" in output and "trace ready" not in output
    cfg.write_text(original + "ALIAS Short\n")
    output = cli(project, "doctor", ok=False)
    assert "standalone ready" in output and "ALIAS" in output and "trace ready" not in output
    cfg.write_text(original)
    (project / "specs/OrderStates.tla").unlink()
    output = cli(project, "doctor", ok=False)
    assert "OrderStates" in output and "standalone ready" not in output


def test_doctor_environment_repairs(project):
    env = os.environ.copy()
    env.pop("TLA2TOOLS_JAR", None)
    assert "TLA2TOOLS_JAR" in cli(project, "doctor", env=env, ok=False)
    assert "PATH" in cli(project, "doctor", env=dict(os.environ, PATH=""), ok=False)
    assert "autoload" in cli(project, "doctor", env=dict(os.environ, PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"), ok=False)
    fake = project / "java"
    fake.write_text('#!/bin/sh\necho "Version 2.10"\n')
    fake.chmod(0o755)
    output = cli(project, "doctor", env=dict(os.environ, PATH=str(project)), ok=False)
    assert "1.7.4" in output and "standalone ready" not in output


def test_doctor_checks_operator_references(project):
    cfg = project / "specs/Order.cfg"
    cfg.write_text(cfg.read_text().replace("NEXT Next", "NEXT MissingStep"))
    output = cli(project, "doctor", ok=False)
    assert "MissingStep" in output and "trace ready" not in output


def test_parser_location():
    from pytest_tlaplus._tools import parse_error
    text = '***Parse Error***\nEncountered "=" at line 2, column 11\nIn module OrderStates'
    message = parse_error(text, "Order.tla")
    assert "OrderStates.tla" in message
    assert "line 2, column 11" in message


def test_doctor_names_broken_sibling_and_continues(project):
    sibling = project / "specs/OrderStates.tla"
    sibling.write_text(sibling.read_text().replace("Paid ==", "Paid == ="))
    (project / "specs/Good.tla").write_text("---- MODULE Good ----\nValue == TRUE\n====\n")
    (project / "specs/Good.cfg").write_text("")
    with (project / "pytest-tlaplus.toml").open("a") as stream:
        stream.write('\n[models.good]\nmodule = "specs/Good.tla"\n')
    output = cli(project, "doctor", ok=False)
    assert "OrderStates.tla" in output and "line 2, column 11" in output
    assert "***Parse Error***" in output and "Encountered" in output
    assert "good standalone ready" in output
    assert "Residual stack" not in output and "java.io.tmpdir" not in output
