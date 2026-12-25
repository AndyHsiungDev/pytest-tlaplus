"""The trace contract of each model profile. Plain sessions never import this module."""

from workload import MODELS, config

from pytest_tlaplus import Contract


def contract(profile: str) -> Contract:
    return Contract(
        MODELS / "Procurement.tla",
        fields=("status", "lines", "approvals", "received", "billed"),
        config=config(profile),
        timeout=300,
    )
