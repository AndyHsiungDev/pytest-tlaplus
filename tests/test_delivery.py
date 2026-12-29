from itertools import product
from pathlib import Path

import pytest

from pytest_tlaplus import Contract, TraceMismatch

DELIVERY = Contract(
    Path(__file__).parents[1] / "examples" / "Delivery.tla",
    fields=("callbackDone", "retryDone", "writes"),
    invariants=("WriteOnce",),
)
STATES = {
    "S": {"callbackDone": False, "retryDone": False, "writes": 0},
    "C": {"callbackDone": True, "retryDone": False, "writes": 1},
    "R": {"callbackDone": False, "retryDone": True, "writes": 1},
    "B": {"callbackDone": True, "retryDone": True, "writes": 1},
}
LEGAL_PREFIXES = {"S", "SC", "SR", "SCB", "SRB"}
HISTORIES = [
    "".join(symbols)
    for length in (2, 3)
    for symbols in product(STATES, repeat=length)
]


@pytest.mark.parametrize("history", HISTORIES)
def test_delivery_history(history):
    rows = [STATES[symbol] for symbol in history]
    if history in LEGAL_PREFIXES:
        DELIVERY.check(rows)
        return

    first_bad_prefix = next(
        i for i in range(1, len(history) + 1) if history[:i] not in LEGAL_PREFIXES
    )
    with pytest.raises(TraceMismatch) as exc:
        DELIVERY.check(rows)
    assert exc.value.observation == first_bad_prefix


def test_missing_middle_field_is_incomplete_evidence():
    partial = {"callbackDone": True, "retryDone": False}
    with pytest.raises(ValueError, match="Observation 2: missing field writes"):
        DELIVERY.check([STATES["S"], partial, STATES["B"]])
