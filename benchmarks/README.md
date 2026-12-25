# Benchmarks

Measure how long trace-checked pytest suites take and what they cost in CPU
and memory, at hundreds of tests, against the same suite without checks.

## The suite

[suite/](suite) is a standalone pytest project. [Procurement.tla](suite/models/Procurement.tla)
models a purchase order with line items, several approvers, partial receipts
and invoice matching. [procurement.py](suite/procurement.py) implements it.
Each test is a seeded walk of up to 40 operations through the enabled
operations, with every operation watched. Size profiles change the constants
and therefore the reachable state space.

| Profile | MaxLines | Quantity | Required | Distinct states | Graph depth |
| --- | --- | --- | --- | --- | --- |
| small | 2 | 2 | 1 | 35 | 15 |
| medium | 4 | 5 | 2 | 492 | 50 |
| large | 6 | 10 | 3 | 4,945 | 133 |
| xlarge | 8 | 20 | 3 | 41,986 | 335 |

`BENCH_MODE=plain` runs the same test bodies without the marker or watches.
That is the baseline.

## Run

```sh
uv venv -p 3.13 .venv && uv pip install -p .venv -e '.[benchmark]'
export TLA2TOOLS_JAR=/absolute/path/to/tla2tools.jar  # TLA+ tools 1.7.4
.venv/bin/python benchmarks/run.py                     # 100 and 300 tests, medium and large, serial and -n auto
.venv/bin/python benchmarks/run.py --tests 100 300 500 --sizes medium large xlarge --workers 0 4 auto --repeat 3
```

Each invocation writes `benchmarks/results/<timestamp>/` with `summary.md`,
`results.json` (all runs and percentiles) and one folder per run holding the
pytest log, the per-test records and a resource timeline.

To run the suite by hand, set `BENCH_TESTS`, `BENCH_SIZE`, `BENCH_MODE`
and `BENCH_STEPS`, then run `python -m pytest` in `benchmarks/suite`.

## What is measured

| Column | Source |
| --- | --- |
| wall s, tests/s | The whole pytest process, including collection and xdist startup |
| call p50/p95/p99/max | Per test, the call phase, which includes the trace check that runs after the body |
| TLC runs, jvm/pre/search/post | `pytest_tlaplus.timing.measure_tlc`: JVM creation, launch until TLC computes initial states, the state search, and the graph dump and exit after it |
| other | Call time outside TLC: the SANY JVM that lists the model variables, graph decoding and matching in Python, and the test body |
| CPU s, CPU util | `getrusage(RUSAGE_CHILDREN)` user and system time of every reaped descendant, divided by wall time |
| peak RSS MB, peak JVMs | Sum over the process tree, sampled every 50 ms with psutil |

Each pytest process builds a graph once, in its first test, and later tests
reuse it. Only that first test has TLC runs, so the TLC columns describe the
cold build and `max` shows its latency. Sampling can miss very short processes,
so peak RSS and JVM counts are lower bounds. CPU time is exact. Close other
workloads first, and use `--repeat` before comparing runs from different
revisions.
