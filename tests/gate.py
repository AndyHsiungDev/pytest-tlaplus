from pathlib import Path

from pytest_tlaplus import Contract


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


def visits(*values: int) -> list[dict[str, int]]:
    return [{"visits": v} for v in values]
