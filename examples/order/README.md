# Adopt the order project

Use Python 3.11+, Java, and the pinned TLA+ tools 1.7.4 JAR. From the repository root with the built 0.2.0 wheel installed in an activated environment, run

```sh
export TLA2TOOLS_JAR=/absolute/path/to/tla2tools.jar
python examples/order/verify.py
```

[verify.py](verify.py) copies [project](project/) to a temporary directory. Its original test checks shipping status. The service stores the payment flag separately from the status. The [finite model](project/specs/Order.tla) imports a local module and reads a constant from [Order.cfg](project/specs/Order.cfg).

The runner compares direct TLC and pytest on three states, a deliberate `NeverShip` violation at state 3 and a missing constant. It restores the configuration, adds the [trace settings](integration/trace.toml) and [integration test](integration/trace.py), then checks the original files byte for byte. The healthy trace has exactly three committed observations.

For a manual run, copy the project outside the repository. Keep the virtual environment active.

```sh
example="$PWD/examples/order"
work=$(mktemp -d)
cp -R "$example/project" "$work/order"
cd "$work/order"
python -m pytest -q
pytest-tlaplus init --model specs/Order.tla
pytest-tlaplus doctor
python -m pytest --tla-model-check
cat "$example/integration/trace.toml" >> pytest-tlaplus.toml
cp "$example/integration/trace.py" tests/test_trace.py
python -m pytest -q --tla-report=report.json
```

Each of the following commands should exit 1 with `TraceMismatch` at observation 2 while the original shipping assertion succeeds.

```sh
ORDER_FAULT=implementation python -m pytest -m tla
ORDER_FAULT=observer python -m pytest -m tla
```

The first suppresses the payment write. The second hides an actual payment in the observer. A separate database read identifies the layer. Each command starts from a clean fixture.

## Introduce a retry writer

```sh
cp "$example/maintenance/retry.py" .
python -m pytest -q --tla-report=before.json
cp "$example/maintenance/retry_trace.py" tests/test_retry.py
python -m pytest -q --tla-report=after.json
```

The first report has no writer witness for `retry.py`. The [new case](maintenance/retry_trace.py) interrupts a payment after its write and checks rollback before observing the retry and shipment. Repeat both fault commands. Each now rejects two cases at observation 2. Replays on an already paid order, overlapping retries, and effects outside the selected columns remain unobserved.

For a separate compatibility check, [BoundOrder.tla](integration/BoundOrder.tla) binds the constant via INSTANCE. See the [adoption guide](../../docs/existing-project.md) for the wrapper configuration, skill installation and CI.

## A separate disagreement

The original service permits a second payment after shipping. It changes
`status` back to `paid` while `shipped` stays true. The model disables `Pay`
once paid. The [separate regression](integration/repay.py) reproduces the
mismatch at observation 4. This is a limitation of the example service.
Resolve the intended business rule before changing either implementation
or specification.

```sh
cp "$example/integration/repay.py" tests/repay.py
python -m pytest -q tests/repay.py
```
