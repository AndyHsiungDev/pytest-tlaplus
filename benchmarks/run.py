"""Benchmark trace-checked pytest suites against a plain baseline.

Each run launches pytest on benchmarks/suite in a fresh process, samples the
process tree (pytest, xdist workers and every JVM) and reads the per-test
timings that the suite's conftest writes. Results go to benchmarks/results/.
"""

import argparse
import json
import os
import platform
import resource
import shutil
import statistics
import subprocess
import sys
import threading
import time
from datetime import datetime
from itertools import product
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parent
SUITE = ROOT / "suite"
MS = 1_000_000


class Monitor(threading.Thread):
    """Samples RSS and process counts of a process tree until it exits."""

    def __init__(self, pid: int, interval: float):
        super().__init__(daemon=True)
        self.root = psutil.Process(pid)
        self.interval = interval
        self.samples: list[dict] = []
        self.java_pids: set[int] = set()
        self._stop = threading.Event()

    def run(self):
        start = time.perf_counter()
        while not self._stop.is_set():
            try:
                tree = [self.root, *self.root.children(recursive=True)]
            except psutil.NoSuchProcess:
                break
            rss = java = python = java_rss = 0
            for proc in tree:
                try:
                    name = proc.name().lower()
                    memory = proc.memory_info().rss
                except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                    continue
                rss += memory
                if name.startswith("java"):
                    java += 1
                    java_rss += memory
                    self.java_pids.add(proc.pid)
                else:
                    python += 1
            self.samples.append(dict(t=round(time.perf_counter() - start, 3), rss=rss,
                                     java_rss=java_rss, java=java, python=python))
            self._stop.wait(self.interval)

    def stop(self):
        self._stop.set()
        self.join()


def _children_usage():
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    # ru_maxrss is bytes on macOS and kilobytes on Linux.
    scale = 1 if sys.platform == "darwin" else 1024
    return usage.ru_utime, usage.ru_stime, usage.ru_maxrss * scale


def _percentiles(values: list[float]) -> dict:
    if not values:
        return {}
    ordered = sorted(values)

    def pick(q):
        return ordered[min(len(ordered) - 1, round(q * (len(ordered) - 1)))]

    return dict(n=len(values), mean=statistics.fmean(values), p50=pick(0.5), p90=pick(0.9),
                p95=pick(0.95), p99=pick(0.99), max=ordered[-1], min=ordered[0])


def _read_tests(out: Path) -> list[dict]:
    records = []
    for path in sorted(out.glob("tests-*.jsonl")):
        for line in path.read_text().splitlines():
            record = json.loads(line)
            # The xdist controller only relays reports and has no timings.
            if "call_ns" in record:
                records.append(record)
    return records


def run_once(*, tests: int, size: str, mode: str, workers: str, steps: int,
             interval: float, out: Path) -> dict:
    out.mkdir(parents=True)
    env = dict(os.environ, BENCH_TESTS=str(tests), BENCH_SIZE=size, BENCH_MODE=mode,
               BENCH_STEPS=str(steps), BENCH_OUT=str(out))
    command = [sys.executable, "-m", "pytest", "-q", "-p", "no:randomly"]
    if workers != "0":
        command += ["-n", workers]
    before = _children_usage()
    start = time.perf_counter()
    with (out / "pytest.log").open("w") as log:
        process = subprocess.Popen(command, cwd=SUITE, env=env, stdout=log, stderr=subprocess.STDOUT)
        monitor = Monitor(process.pid, interval)
        monitor.start()
        status = process.wait()
        monitor.stop()
    wall = time.perf_counter() - start
    after = _children_usage()

    records = _read_tests(out)
    passed = sum(r.get("call_outcome") == "passed" for r in records)
    tlc = [run for r in records for run in r["tlc"]]
    samples = monitor.samples
    (out / "timeline.json").write_text(json.dumps(samples))
    cpu = (after[0] - before[0]) + (after[1] - before[1])
    return dict(
        tests=tests, size=size, mode=mode, workers=workers, steps=steps,
        exit_status=status, passed=passed, collected=len(records), valid=status == 0 and passed == tests,
        wall_s=wall, throughput_tests_per_s=tests / wall,
        call_ms=_percentiles([r["call_ns"] / MS for r in records]),
        test_ms=_percentiles([r["total_ns"] / MS for r in records]),
        tlc=dict(
            launches=len(tlc),
            total_ms=_percentiles([run["total_ns"] / MS for run in tlc]),
            jvm_create_ms=_percentiles([run["jvm_ns"] / MS for run in tlc]),
            before_search_ms=_percentiles([run["before_search_ns"] / MS for run in tlc]),
            search_ms=_percentiles([run["search_ns"] / MS for run in tlc]),
            after_search_ms=_percentiles([
                (run["total_ns"] - run["before_search_ns"] - run["search_ns"]) / MS for run in tlc
            ]),
            # SANY, graph decoding, matching and the test body itself.
            outside_tlc_ms=_percentiles([
                (r["call_ns"] - sum(run["total_ns"] for run in r["tlc"])) / MS for r in records
            ]),
        ),
        resources=dict(
            cpu_user_s=after[0] - before[0], cpu_sys_s=after[1] - before[1],
            cpu_utilization=cpu / wall,
            peak_tree_rss_mb=max((s["rss"] for s in samples), default=0) / 2**20,
            mean_tree_rss_mb=statistics.fmean([s["rss"] for s in samples]) / 2**20 if samples else 0,
            peak_java_rss_mb=max((s["java_rss"] for s in samples), default=0) / 2**20,
            max_single_process_rss_mb=after[2] / 2**20,
            peak_concurrent_jvms=max((s["java"] for s in samples), default=0),
            jvms_observed=len(monitor.java_pids),
            samples=len(samples), sample_interval_s=interval,
        ),
    )


def _java_version() -> str:
    result = subprocess.run(["java", "-version"], capture_output=True, text=True)
    return result.stderr.splitlines()[0] if result.stderr else "unknown"


def _host() -> dict:
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT,
                            capture_output=True, text=True).stdout.strip()
    return dict(platform=platform.platform(), machine=platform.machine(),
                cpus=os.cpu_count(), memory_gb=round(psutil.virtual_memory().total / 2**30, 1),
                python=platform.python_version(), java=_java_version(), commit=commit,
                tla2tools_jar=os.environ.get("TLA2TOOLS_JAR"),
                java_tool_options=os.environ.get("JAVA_TOOL_OPTIONS"))


def _row(r: dict) -> str:
    call, tlc, res = r["call_ms"], r["tlc"], r["resources"]
    ok = "yes" if r["valid"] else f"NO ({r['passed']}/{r['tests']})"
    return (f"| {r['mode']} | {r['size']} | {r['tests']} | {r['workers']} | {r['wall_s']:.1f} | "
            f"{r['throughput_tests_per_s']:.1f} | {call.get('p50', 0):.1f} | {call.get('p95', 0):.1f} | "
            f"{call.get('p99', 0):.1f} | {call.get('max', 0):.1f} | {tlc['launches']} | "
            f"{tlc['jvm_create_ms'].get('p50', 0):.0f}/{tlc['before_search_ms'].get('p50', 0):.0f}/"
            f"{tlc['search_ms'].get('p50', 0):.0f}/{tlc['after_search_ms'].get('p50', 0):.0f} | "
            f"{tlc['outside_tlc_ms'].get('p50', 0):.0f} | "
            f"{res['cpu_user_s'] + res['cpu_sys_s']:.1f} | {res['cpu_utilization']:.2f} | "
            f"{res['peak_tree_rss_mb']:.0f} | {res['peak_concurrent_jvms']} | {ok} |")


HEADER = (
    "| mode | size | tests | workers | wall s | tests/s | call p50 ms | p95 | p99 | max | "
    "TLC runs | TLC p50 ms jvm/pre/search/post | other p50 ms | CPU s | CPU util | "
    "peak RSS MB | peak JVMs | valid |\n|" + "---|" * 18
)


def summarize(results: list[dict], host: dict) -> str:
    lines = ["# pytest-tlaplus benchmark", "",
             "Host: " + ", ".join(f"{k}={v}" for k, v in host.items()), "",
             "Each row is one run. Plain rows run the same test bodies without trace checks.", "",
             HEADER, *map(_row, results), ""]
    # The plain suite never loads the model, so one baseline serves every size.
    plain = {(r["tests"], r["workers"]): r for r in results if r["mode"] == "plain"}
    overhead = []
    for r in results:
        base = plain.get((r["tests"], r["workers"]))
        if r["mode"] == "tla" and base:
            extra = r["wall_s"] - base["wall_s"]
            overhead.append(f"| {r['size']} | {r['tests']} | {r['workers']} | {base['wall_s']:.2f} | "
                            f"{r['wall_s']:.2f} | {extra:.2f} | {extra * 1000 / r['tests']:.0f} |")
    if overhead:
        lines += ["## Trace-check overhead vs plain baseline", "",
                  "| size | tests | workers | plain s | tla s | extra s | extra ms/test |",
                  "|---|---|---|---|---|---|---|", *overhead, ""]
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tests", type=int, nargs="+", default=[100, 300])
    parser.add_argument("--sizes", nargs="+", default=["medium", "large"],
                        choices=["small", "medium", "large", "xlarge"])
    parser.add_argument("--modes", nargs="+", default=["plain", "tla"], choices=["plain", "tla"])
    parser.add_argument("--workers", nargs="+", default=["0", "auto"],
                        help="pytest-xdist worker counts; 0 runs without xdist")
    parser.add_argument("--steps", type=int, default=40, help="Operations per test walk")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--interval", type=float, default=0.05, help="Resource sample interval, seconds")
    parser.add_argument("--out", type=Path, default=ROOT / "results")
    parser.add_argument("--resume", type=Path, metavar="DIR",
                        help="Add to an earlier results folder and skip the runs it already holds")
    args = parser.parse_args(argv)
    if not os.environ.get("TLA2TOOLS_JAR"):
        parser.error("Set TLA2TOOLS_JAR to tla2tools.jar from TLA+ tools 1.7.4")

    host = _host()
    results = []
    # Pytest runs from the suite folder, so its output path must not be relative.
    if args.resume:
        out = args.resume.resolve()
        # Invalid runs are measured again.
        results = [r for r in json.loads((out / "results.json").read_text())["runs"] if r["valid"]]
    else:
        out = args.out.resolve() / datetime.now().strftime("%Y%m%d-%H%M%S")
    done = {r["name"] for r in results}
    matrix = list(product(args.sizes, args.tests, args.workers, args.modes, range(args.repeat)))
    for i, (size, tests, workers, mode, rep) in enumerate(matrix, 1):
        if mode == "plain" and size != args.sizes[0]:
            continue
        name = f"{mode}-{size}-{tests}-w{workers}-r{rep}"
        if name in done:
            continue
        # An interrupted run leaves a partial folder behind.
        shutil.rmtree(out / name, ignore_errors=True)
        print(f"[{i}/{len(matrix)}] {name} ...", end=" ", flush=True)
        result = run_once(tests=tests, size=size, mode=mode, workers=workers, steps=args.steps,
                          interval=args.interval, out=out / name)
        result["name"] = name
        results.append(result)
        print(f"{result['wall_s']:.1f}s, p50 {result['call_ms'].get('p50', 0):.0f} ms, "
              f"{'ok' if result['valid'] else 'INVALID'}", flush=True)
        (out / "results.json").write_text(json.dumps(dict(host=host, runs=results), indent=2))
    report = summarize(results, host)
    (out / "summary.md").write_text(report)
    print(f"\n{report}\nResults: {out}")
    if invalid := [r["name"] for r in results if not r["valid"]]:
        sys.exit(f"Invalid runs, see their pytest.log: {', '.join(invalid)}")


if __name__ == "__main__":
    main()
