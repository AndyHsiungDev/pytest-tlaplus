# Benchmarks

What do trace checks add to a pytest suite? These benchmarks use
[pytest-benchmark](https://pytest-benchmark.readthedocs.io/) to find out. Each one
runs on three sizes of the same model.

| Benchmark | What it times |
| --- | --- |
| [`test_session`](test_sessions.py) | A whole pytest process with 300 tests, serial and with `-n auto`. The large model also runs with 100 and 500 |
| [`test_first_check`](test_checks.py) | One check that has to build the model's graph with SANY and TLC |
| [`test_later_check`](test_checks.py) | One check in a session that already has the graph |

## Run them

```sh
uv venv -p 3.13 .venv && uv pip install -p .venv -e . --group benchmark
export TLA2TOOLS_JAR=/absolute/path/to/tla2tools.jar  # TLA+ tools 1.7.4
.venv/bin/python -m pytest benchmarks -k "large and not xlarge"
```

Each session table has three rows, with the ratio to the fastest in brackets.

| Row | Session |
| --- | --- |
| `plain` | The walks without trace checks |
| `first` | Checked walks that find no graph on disk, so TLC runs once |
| `repeated` | Checked walks that find the graph of an earlier session |

Without `-k`, all three sizes take about four minutes. A session in which a walk fails
or does not run fails its benchmark.

Close other workloads first. For a steadier result add `--benchmark-min-rounds=20`.
To see where a check spends its time, run
`python -m pytest benchmarks/test_checks.py --benchmark-cprofile=cumtime`.

## Compare two revisions

```sh
git switch main
python -m pytest benchmarks --benchmark-save=main
git switch my-change
python -m pytest benchmarks --benchmark-save=my-change --benchmark-compare='*_main'
pytest-benchmark compare --between=min,median '*_main' '*_my-change'
```

`--benchmark-compare` warns if the machine, Python or the JVM differs between the two
runs. The last command prints the change in percent. Repeat both runs in turn if the
machine is not idle. The files in `.benchmarks/` name your host, so git ignores them.

They also hold the CPU time and the peak memory of each session, over pytest, its
workers and every JVM:

```sh
jq -r '.benchmarks[] | [.name, .extra_info] | @json' .benchmarks/*/*_my-change.json
```

CPU time is what the operating system charged to the finished processes. Memory is
sampled every 20 ms and counts shared pages once for each process.

## The workload

[suite/](suite) is a pytest project of its own. [Procurement.tla](suite/models/Procurement.tla)
models a purchase order with line items, several approvers, partial receipts and
invoice matching, and [procurement.py](suite/procurement.py) implements it. Each
test is a seeded walk of up to 40 enabled operations.
[test_checked.py](suite/test_checked.py) watches every operation and checks the
trace. [test_plain.py](suite/test_plain.py) runs the same walks and nothing else, in
a session that does not load the plugin.

A profile sets the bounds of the application and the model, and with them the number
of reachable states.

| Profile | MaxLines | Quantity | Required | Distinct states | Graph depth |
| --- | --- | --- | --- | --- | --- |
| small | 2 | 2 | 1 | 35 | 15 |
| medium | 4 | 5 | 2 | 492 | 50 |
| large | 6 | 10 | 3 | 4,945 | 133 |
| xlarge | 8 | 20 | 3 | 41,986 | 335 |

To run a session by hand:

```sh
cd benchmarks/suite
python -m pytest test_checked.py --profile=large --walks=1000
```
