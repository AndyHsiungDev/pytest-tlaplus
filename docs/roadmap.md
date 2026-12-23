# Release acceptance tests

A release is ready when every case below has its required evidence, produced
with the built wheel rather than the source checkout.

| Case | Required evidence |
| --- | --- |
| Model only | Direct TLC and pytest agree on the valid model and a known invariant violation |
| Existing project | Original tests pass unchanged before integration and still pass afterward |
| Healthy trace | Initial, paid and shipped observations match one legal path |
| Missing payment write | Original status assertion passes while the trace fails at the first illegal observation |
| Faulty observer | A separate observer challenge detects the hidden write and identifies the responsible layer |
| Configuration drift | Changing a bound or imported module invalidates prior evidence |
| Missing tools | A requested verification fails with repair instructions and ordinary unrelated tests run |
| Agent maintenance | Both clients preserve the model and detect the seeded regression using the installed wheel |

Most cases use the [Order example](https://github.com/AndyHsiungDev/pytest-tlaplus/tree/main/examples/order),
which has synthetic data only. The two clients are Claude Code and Codex, each
working in its own copy of that project. The [regression workflow](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/.github/workflows/regression.yml)
installs the wheel and runs the example on every pull request.

To set up the same checks in your own project, follow
[Adopt an existing model](existing-project.md).
