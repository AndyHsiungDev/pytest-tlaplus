# Benchmarks

What do trace checks add to a suite of hundreds of tests? The
[benchmarks](https://github.com/AndyHsiungDev/pytest-tlaplus/tree/main/benchmarks)
run the same tests with and without them.

## Results

### By number of tests

Wall time of a whole pytest process, with the large model of 4,945 states:

| Tests | Command | Without checks | Baseline: 0.2.1 | First session | Later sessions |
| ---: | --- | ---: | ---: | ---: | ---: |
| 100 | `pytest` | 0.14 s | 80 s | 0.82 s | 0.26 s |
| 300 | `pytest` | 0.21 s | 240 s | 0.99 s | 0.43 s |
| 500 | `pytest` | 0.28 s | 401 s | 1.16 s | 0.61 s |
| 100 | `pytest -n auto` | 0.64 s | 12 s | 1.36 s | 0.78 s |
| 300 | `pytest -n auto` | 0.69 s | 32 s | 1.43 s | 0.84 s |
| 500 | `pytest -n auto` | 0.72 s | 53 s | 1.49 s | 0.91 s |

Version 0.2.1 ran TLC for every test, which took 0.8 seconds each. Since version 0.3.0,
only the first session runs TLC, and it does so once.

### By size of the model

Wall time of a whole pytest process with 300 tests:

| Model | Without checks | First session | Later sessions |
| --- | --- | --- | --- |
| medium, 492 states | 0.21 s | 0.88 s | 0.40 s |
| large, 4,945 states | 0.21 s | 0.99 s | 0.43 s |
| xlarge, 41,986 states | 0.21 s | 1.77 s | 0.68 s |

The first session runs TLC once to build the graph of the model. Later sessions
[find the graph on disk](runtime.md#where-graphs-are-kept) and start no JVM.

With `-n auto`, so with 11 pytest-xdist workers:

| Model | Without checks | First session | Later sessions |
| --- | --- | --- | --- |
| medium, 492 states | 0.69 s | 1.29 s | 0.79 s |
| large, 4,945 states | 0.69 s | 1.43 s | 0.84 s |
| xlarge, 41,986 states | 0.69 s | 2.60 s | 1.29 s |

One worker builds the graph while the others wait for it. The tests do little
more than record a trace, so the workers cost more time than they save. Use
xdist when the test bodies are slow.

A single check of a trace with 41 observations:

| Model | First check | Later checks |
| --- | --- | --- |
| medium, 492 states | 467 ms | 0.30 ms |
| large, 4,945 states | 565 ms | 0.30 ms |
| xlarge, 41,986 states | 1,277 ms | 0.30 ms |

CPU time and peak memory of pytest, its workers and every JVM together:

| First / later session | CPU time, serial | Memory, serial | CPU time, `-n auto` | Memory, `-n auto` |
| --- | --- | --- | --- | --- |
| without checks | 0.2 s | 37 MB | 2.5 s | 463 MB |
| medium | 1.1 / 0.4 s | 156 / 41 MB | 4.2 / 3.5 s | 566 / 495 MB |
| large | 1.2 / 0.5 s | 199 / 50 MB | 4.8 / 4.0 s | 627 / 591 MB |
| xlarge | 2.1 / 0.7 s | 317 / 112 MB | 10.0 / 8.8 s | 1,252 / 1,258 MB |

Measured on an 11-core Apple Silicon Mac with 36 GB of memory, Python 3.13,
Java 23 and TLC 1.7.4. Each time is the fastest of at least five runs. Those of
version 0.2.1 come from one or two runs of the release on PyPI.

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

Sessions without checks run the same test bodies without the marker or the
watches.

## What made the difference

| 300 tests, large model | TLC runs | Serial | `-n auto` |
| --- | --- | --- | --- |
| Version 0.2.1, a search for each trace | for every test | 240 s | 32 s |
| [The complete graph](https://github.com/AndyHsiungDev/pytest-tlaplus/pull/29) for each trace, never released | for every test | 374 s | 74 s |
| [Graphs shared by the tests of a process](https://github.com/AndyHsiungDev/pytest-tlaplus/pull/32) | once per worker | 1.24 s | 2.46 s |
| Graphs shared on disk, first session | once | 0.99 s | 1.43 s |
| Graphs shared on disk, later sessions | never | 0.43 s | 0.84 s |
| Without checks | never | 0.21 s | 0.69 s |

The second row comes from the measurements [before the tuning](#before-the-tuning) below.

- **Reuse.** Tests share the graph of a model instead of running TLC. In a serial
  run that is more than 99% of the gain.
- **Shorter JVM runs.** TLC exits as soon as it finishes. Before, it waited about
  300 ms for an RMI listener thread. SANY and graph builds use only the C1
  compiler, which finishes short runs sooner and leaves more of the CPU to other
  workers.
- **Less parsing.** The plugin keeps the text that TLC printed for each value and
  checks each distinct text once. It compares a trace as text and works out complete
  paths only for a report.

Tuning stops here. A later check takes less time than pytest needs to run the
same test without it, and it no longer depends on the size of the model. Most of
that time goes into reading the model files again and identifying the tools, which
keeps an outdated graph from giving a verdict. SANY and TLC take 82% to 98% of a
first check, depending on the model. To shorten them, a JVM would have to stay
alive between sessions, or TLC itself would have to change.

## Before the tuning

More detail on running TLC for every test, from commit
[94c3a0e](https://github.com/AndyHsiungDev/pytest-tlaplus/commit/94c3a0e). It came after
version 0.2.1 and already built the complete graph of the model for each trace. That
takes longer than the search for the trace in 0.2.1.

Measured on an 11-core Apple Silicon Mac with 36 GB of memory, Python 3.13, Java 23
and TLC 1.7.4. Every run passed all of its tests. Each figure comes from one run.
Latency, CPU and memory columns come from the largest run in each row. An
[earlier runner](https://github.com/AndyHsiungDev/pytest-tlaplus/tree/0d4b198/benchmarks)
measured this section and also recorded each test.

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

Overhead per test is wall time minus that of the plain profile, divided by the number of
tests. Eleven workers give a 5 to 5.7 times speedup. Each test takes about
twice as long as in a serial run, mostly because TLC startup grows from 314 ms
to about 900 ms when eleven JVMs compete for the cores.

## Run it

```sh
python -m pip install --upgrade pip  # --group needs pip 25.1 or later
python -m pip install -e . --group benchmark
export TLA2TOOLS_JAR=/absolute/path/to/tla2tools.jar
python -m pytest benchmarks -k "large and not xlarge"
```

The benchmarks use [pytest-benchmark](https://pytest-benchmark.readthedocs.io/). Leave
out `-k` to run all three profiles. The
[benchmark README](https://github.com/AndyHsiungDev/pytest-tlaplus/blob/main/benchmarks/README.md)
shows how to compare two revisions and how to read CPU time and memory.
