import os
import shutil
from pathlib import Path

from pytest_tlaplus import Contract
from pytest_tlaplus._reuse import Key, identify


def gate(tmp_path: Path, **options) -> Contract:
    module = tmp_path / "Gate.tla"
    module.write_text(r"""---- MODULE Gate ----
EXTENDS Naturals
CONSTANT MaxVisits
VARIABLES visits, banned
Init == visits = 0 /\ banned = FALSE
Enter == visits < MaxVisits /\ visits' = visits + 1 /\ banned' \in BOOLEAN
Reset == banned /\ visits' = 0 /\ UNCHANGED banned
Next == Enter \/ Reset
FewVisits == visits < 3
====
""")
    config = module.with_suffix(".cfg")
    config.write_text("INIT Init\nNEXT Next\nCONSTANT MaxVisits = 3\n")
    return Contract(module, ("visits",), config=config, **options)


def own_jar(monkeypatch, folder: Path) -> Path:
    """Configures a copy of the jar in the new `folder`, so that a test can change what is there."""
    folder.mkdir()
    jar = Path(shutil.copy(os.environ["TLA2TOOLS_JAR"], folder))
    monkeypatch.setenv("TLA2TOOLS_JAR", str(jar))
    return jar


def key(contract: Contract) -> Key | None:
    """What a check of the contract would look for among the kept graphs."""
    return identify(contract.module, contract._settings, contract.fields, ())


def visits(*values: int) -> list[dict[str, int]]:
    return [{"visits": v} for v in values]
