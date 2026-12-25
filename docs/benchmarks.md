# Benchmarks

How long does a suite of hundreds of trace-checked tests take, and what does it
cost in CPU and memory? The [benchmark harness](https://github.com/AndyHsiungDev/pytest-tlaplus/tree/main/benchmarks)
runs the same tests with and without trace checks and records each test's
latency, the time spent inside TLC and the resources of the whole process tree.

## The workload

A purchase order model with line items, several approvers, partial receipts
and invoice matching. Each test is a seeded walk of up to 40 operations, and
every operation is watched, so a trace has up to 41 observations. Three
profiles change the constants and therefore the reachable state space.

| Profile | Distinct states | Graph depth |
| --- | --- | --- |
| medium | 492 | 50 |
| large | 4,945 | 133 |
| xlarge | 41,986 | 335 |

The plain baseline runs the same test bodies without the marker or the watches.

## Baseline

Measured on pytest-tlaplus 0.2.1 (commit 94c3a0e) on an 11-core Apple
Silicon Mac with 36 GB of memory, Python 3.13, Java 23 and TLC 1.7.4. Every
run passed all of its tests. Each figure comes from one run. Latency, CPU and
memory columns come from the largest run in each row.

### Serial

| Profile | Tests | Wall time | Per test p50 | p99 | CPU time | Peak RSS |
| --- | --- | --- | --- | --- | --- | --- |
| plain | 100 / 300 | 0.2 s / 0.6 s | 0.5 ms | 0.7 ms | 0.2 s | 39 MB |
| medium | 100 / 300 | 110 s / 330 s | 1,103 ms | 1,138 ms | 360 s | 184 MB |
| large | 100 / 300 | 124 s / 374 s | 1,246 ms | 1,285 ms | 462 s | 235 MB |
| xlarge | 100 / 300 | 223 s / 672 s | 2,239 ms | 2,282 ms | 880 s | 473 MB |

Wall time grows linearly with the number of tests and p99 stays within 5% of
the median. Nothing accumulates between tests, and nothing is reused either.

Where one large test's 1.25 seconds go, by median:

| Step | Time |
| --- | --- |
| JVM creation for TLC | 13 ms |
| TLC startup and parsing, up to the first state | 314 ms |
| State search | 139 ms |
| Graph dump and JVM exit after the search | 453 ms |
| Outside TLC: a second JVM for SANY variable discovery, graph decoding and matching | 341 ms |

Only about a tenth of the time is the state search. The rest is fixed per test.

### Parallel with pytest-xdist

With `-n auto` (11 workers):

| Profile | 100 / 300 / 500 tests | Per test p50 | Overhead per test | CPU use | Peak RSS |
| --- | --- | --- | --- | --- | --- |
| plain | 0.8 s / 0.8 s / 1.0 s | 1.3 ms | | 3.4 cores | 490 MB |
| medium | 20 s / 58 s / 96 s | 2,070 ms | 190 ms | 9.6 cores | 2.0 GB |
| large | 25 s / 74 s / 123 s | 2,658 ms | 244 ms | 9.7 cores | 2.3 GB |
| xlarge | 48 s / 134 s / 223 s | 4,836 ms | 444 ms | 9.8 cores | 4.3 GB |

Overhead per test is wall time minus the plain baseline, divided by the number of
tests. Eleven workers give a 5 to 5.7 times speedup. Each test takes about
twice as long as in a serial run, mostly because TLC startup grows from 314 ms
to about 900 ms when eleven JVMs compete for the cores.

## With graph reuse

Three changes remove most of the fixed cost. A session builds each graph once
and later tests reuse it (see [how TLC is used](runtime.md#how-tlc-is-used)).
TLC exits as soon as it finishes instead of waiting about 300 ms for an RMI
listener thread. Trace graph builds and SANY use only the C1 compiler, which
finishes short runs sooner and keeps xdist workers from competing for C2
compiler threads.

Each column adds one change, on the same machine. The last column adds the
safety checks that the final cache keeps: reusable builds from a copy of the
model's modules, Java overrides and JVM options in the key, and read-only graphs. Every run passed all of its tests.
Each figure is the median of two runs.

| Large profile | Baseline | Graph reuse | Prompt TLC exit | C1 graph builds | Final |
| --- | --- | --- | --- | --- | --- |
| 300 tests, serial | 374 s | 2.0 s | 1.5 s | 1.4 s | 1.4 s |
| 500 tests, `-n auto` | 123 s | 4.1 s | 3.9 s | 2.8 s | 2.9 s |
| Per test p50, serial | 1,246 ms | 1.1 ms | 1.1 ms | 1.1 ms | 1.1 ms |
| First test, serial | 1,246 ms | 1,220 ms | 770 ms | 640 ms | 690 ms |

### Serial

| Profile | 100 / 300 / 500 tests | Per test p50 | First test | CPU time at 500 | Peak RSS |
| --- | --- | --- | --- | --- | --- |
| medium | 0.9 s / 1.3 s / 1.7 s | 1.0 ms | 540 ms | 1.5 s | 150 MB |
| large | 1.1 s / 1.4 s / 1.8 s | 1.1 ms | 690 ms | 1.8 s | 190 MB |
| xlarge | 2.7 s / 3.7 s / 4.6 s | 4.1 ms | 1,940 ms | 4.8 s | 320 MB |

The plain baseline takes 0.3 s, 0.7 s and 1.1 s for the same test counts.
Only the first test runs TLC. On xlarge most of that first test is decoding
the 41,986-state graph in Python.

### Parallel with pytest-xdist

| Profile | 100 / 300 / 500 tests with `-n auto` | CPU time at 500 | Peak RSS |
| --- | --- | --- | --- |
| medium | 2.3 s / 2.4 s / 2.6 s | 18 s | 1.5 GB |
| large | 2.7 s / 2.7 s / 2.9 s | 22 s | 1.7 GB |
| xlarge | 5.0 s / 5.4 s / 5.7 s | 51 s | 3.6 GB |

Every worker builds the graph itself, so eleven builds start together and the
first test of each worker takes about 1.8 s on large. For this workload a
serial run is now faster than xdist. Use xdist when the test bodies themselves
are slow.

## Run it

```sh
python -m pip install -e '.[benchmark]'
export TLA2TOOLS_JAR=/absolute/path/to/tla2tools.jar
python benchmarks/run.py --tests 100 300 --sizes medium large --workers 0 auto
```

Each invocation writes `benchmarks/results/<timestamp>/summary.md` and
`results.json`, plus a pytest log, per-test records and a resource timeline
for every run. Pass `--resume` with a results folder to continue an interrupted
matrix. The [harness README](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/benchmarks/README.md)
describes every column. Close other workloads and use `--repeat` before
comparing two revisions.
