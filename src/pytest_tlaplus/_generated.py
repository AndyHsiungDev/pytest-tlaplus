"""Scope pytest's recorder to each invocation of a Hypothesis test body."""

import hmac
from collections import Counter
from contextlib import contextmanager
from functools import wraps
from inspect import iscoroutinefunction, signature

import pytest


def _key(value):
    # Keep inputs in memory only. Equality such as True == 1 must not pair
    # different examples, and the test may mutate a list after entry.
    kind = type(value)
    if kind in (bool, int, str, bytes, type(None)):
        return kind, value
    if kind is float:
        return kind, value.hex()
    if kind in (tuple, list):
        return kind, tuple(map(_key, value))
    if kind is dict:
        return kind, tuple((_key(k), _key(v)) for k, v in value.items())
    raise ValueError(f"Cannot pair generated fault inputs of type {kind.__name__}")


def input_digest(key: bytes, arguments: dict) -> str:
    """
    Identifies the inputs of one example, so that workers can pair control and fault
    examples without exchanging the values.

    Raises
        ValueError: an argument is not a supported built-in value.
    """
    return hmac.digest(key, repr(_key(arguments)).encode("utf8"), "sha256").hex()


@contextmanager
def examples(item, recorder, check, *, pair, session_key, on_error):
    handle = item.obj.hypothesis
    original = handle.inner_test
    if recorder is None or not recorder.empty:
        pytest.fail("Use the tla recorder inside each generated example", pytrace=False)
    if iscoroutinefunction(original):
        pytest.fail("Generated TLA+ examples require a synchronous test body", pytrace=False)

    inputs = Counter()
    parameters = signature(original)

    @wraps(original)
    def run(*args, **kwargs):
        key = None
        if pair:
            arguments = parameters.bind(*args, **kwargs).arguments
            key = input_digest(session_key, {k: v for k, v in arguments.items()
                        if k not in item.funcargs and (item.instance is None or v is not item.instance)})
        with recorder.execution(check, on_error=on_error):
            result = original(*args, **kwargs)
        inputs[key] += 1
        return result

    # Hypothesis reads inner_test for every @given call. Restore it even on
    # discard, failure or a retry of the same parametrized function.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(handle, "inner_test", run)
        yield inputs
    if not inputs:
        pytest.fail("No verified TLA+ examples", pytrace=False)
