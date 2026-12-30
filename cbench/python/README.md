# Cbench Python Toolchain

Modern Python replacement for the core Cbench Perl scripts. Installable as a package; coexists with the original Perl tools.

## Install

```bash
pip install -e .
pip install -e ".[dev]"   # includes pytest
```

## Package layout

```
cbench/
├── config.py           # ClusterConfig dataclass + load_config()
├── launchers.py        # MPI launch command builders (openmpi, mpiexec, slurm, alps, yod)
├── schedulers.py       # Batch scheduler adapters (slurm, torque, pbspro, lsf, moab)
├── templates.py        # Template assembly + TOKEN_HERE → Jinja2 substitution; RUN_SIZES list
├── db.py               # SQLite results store (ResultsDB, ParseResult)
├── utils.py            # Pure-math sizing helpers (filter_run_sizes, find_pq, compute_n, ...)
├── hostlist.py         # pdsh/Slurm hostlist expand/compress (n[1-3],m[01-02])
├── nodecheck.py        # node probe, homogeneity analysis, nodefacts JSON (schema v2)
├── iosizing.py         # node-aware IO sizing tokens + io_threads (the IO concurrency rule)
├── hplsizing.py        # HPL.dat / hpccinf.txt generation for gen-jobs
├── fioprofile.py       # fio job set, IO profiles (sequential sizes), 4k IOPS size
├── profiles.py         # IO profile bundles for gen-jobs --profile (io-default, io500)
├── parsers/            # benchmark output parsers (incl. iozone, gpfsperf, io500)
│   ├── base.py         # BenchmarkParser ABC + REGISTRY (auto-registered via __init_subclass__)
│   └── *.py            # xhpl, hpcc, imb, npb, ior, osu, amg, beff, bonnie, com, fileop,
│                       # graph500, hpccg, irs, lammps, laten, mdtest, miranda, mpibench,
│                       # mpigraph, phdmesh, rotate, rotlat, routecheck, sppm, sqmr, stress,
│                       # sweep3d, trilinos, io500, mlperf, elbencho, gpfsperf, fio
├── parse_filters/      # Error-detection filters applied during cbench parse
│   ├── __init__.py     # build_filter_set(), apply_filters()
│   └── *.py            # openmpi, slurm, torque, mvapich, mpiexec, cray, misc
├── hw_run.py           # runs the node hardware tests (cbench nodehwtest run)
├── hw_tests/           # the node hardware tests: run() and parse() for each
│   ├── __init__.py     # HwTest ABC + REGISTRY + get_hw_test()
│   └── *.py            # cpuinfo, meminfo, streams, stream2, stress_cpu, stress_disk,
│                       # iozone, hpcc, npb, xhpl, xhpl2, nodeperf, memtester, dmidecode,
│                       # cachebench, ctcs_memtst, fpck, ibport, idle, matmult, mpqc,
│                       # numa_gpu, numa_mem, omdiag, psnap, stride, topspin
├── builders/           # Benchmark build framework
│   ├── __init__.py     # BenchmarkBuilder ABC + REGISTRY + BuildConfig
│   ├── _util.py        # Shared helpers: git_clone, wget_tarball, run, install_bins
│   └── *.py            # stream, imb, osu, ior, hpl, npb, hpcc, amg, hpccg, mpibench,
│                       # mpigraph, graph500, bonnie, iozone, fio, io500, gpfsperf (optional)
└── cli/
    ├── main.py         # Top-level click group; gen-jobs | start-jobs | parse | query | make-skel | rm-failed
    ├── nodecheck.py    # cbench nodecheck: probe nodes, write nodefacts/<name>.json
    ├── nodehwtest.py   # cbench nodehwtest: gen-jobs | start-jobs | run | parse
    ├── utils_cmd.py    # cbench utils: run-sizes | find-pq | find-n | npb-procs
    ├── diag.py         # cbench diag: apply parse filters, aggregate error counts
    ├── snb.py          # cbench snb: run | report | store | compare (single-node benchmarks)
    ├── build.py        # cbench build: list | run <name> | all | check | update
    └── serve.py        # cbench serve: Flask web dashboard + Prometheus /metrics endpoint
```

## Adding a new parser

1. Create `cbench/parsers/myapp.py`:

```python
from cbench.parsers.base import BenchmarkParser, ParseResult

class MyAppParser(BenchmarkParser):
    names = ["myapp"]   # benchmark name(s) from jobname convention

    def parse(self, stdout: str, stderr: str = "") -> ParseResult:
        # return ParseResult(status="PASSED", metrics={"throughput": 1234.5})
        # return ParseResult(status="ERROR(NOTSTARTED)")
        # return ParseResult(status="NOTICE", status_detail="reason")
        ...

    def metric_units(self) -> dict[str, str]:
        return {"throughput": "MB/s"}
```

2. Import it in `cbench/parsers/__init__.py` — the class registers itself automatically via `__init_subclass__`.

## SQLite schema

```sql
runs    (id, cluster, testset, ident, jobname, benchmark,
         numprocs, ppn, numnodes, status, status_detail, parsed_at)

metrics (id, run_id → runs.id, metric, value, units)
```

Query from Python:

```python
from cbench.db import ResultsDB

db = ResultsDB("/path/to/cbench_results.db")
rows = db.query(benchmark="xhpl", status="PASSED", since="2025-01-01", until="2025-12-31")
print(db.export_json(cluster="mycluster"))
```

## Running tests

```bash
python -m pytest tests/ -v --cov=cbench --cov-report=term-missing --cov-fail-under=80
```

500 tests covering config loading, all 34 MPI parsers, parse filters, the node hardware tests, the SQLite store, template substitution, sizing utilities, diag, snb, build, rm-failed, and the web dashboard/Prometheus endpoints. CI enforces ≥80% coverage.

## Linting and git hooks

Ruff is configured in `pyproject.toml` (correctness + security rules: F, E, B, S).
Pre-commit hooks live in `.pre-commit-config.yaml` at the repo root:

```bash
pip install pre-commit
pre-commit install --install-hooks -t pre-commit -t pre-push   # from the repo root
```

- **pre-commit**: ruff (with autofix), bandit (same skips as CI), shellcheck on the
  packaged `cbench` wrapper, actionlint on the workflows, YAML checks, private-key
  detection, whitespace fixers. Job templates aren't shell until rendered; the test
  suite renders them and runs `shellcheck -S error` on the result.
- **pre-push**: the full pytest suite
- **CI**: every pull request runs `.github/workflows/ci.yml`, whose `ci-ok` job is the
  required check. It calls `test.yml` (pytest, Python 3.9–3.12, coverage ≥ 80%),
  `security.yml` (ruff + bandit + pip-audit) and `package-build.yml` when their paths
  changed. CI pins ruff and bandit to the hook versions; bump both places together.
  Workflows run with a read-only `GITHUB_TOKEN` unless a job asks for more.

## Error behavior

Failures are loud by design. Conditions that indicate corrupt state raise
`AssertionError` instead of being silently skipped: corrupt `target_hw_values`
files, malformed `parsed_at` timestamps in the results DB, failed batch
submissions (`start-jobs` and `nodehwtest`), a failed scheduler queue query in
throttled mode (it used to report "0 jobs" and submit everything), a crashing
hw_test parser, and a missing `jsonschema` install (which would otherwise skip
`cluster.yaml` validation entirely). Commands also exit nonzero when an
interactive job fails, or when a remote pdsh run fails. `cbench build update` fails when
git can't read a checkout's HEAD (it used to report "Already up to date"), gen-jobs
refuses per-node names that aren't plain host names, and the package builds fail
without man pages or a produced `.deb`. Generated job scripts stop with a
`CBENCH NOTICE` if they cannot `cd` into their job directory or the IO target
lacks space. Benchmark *output* parsing remains
tolerant — unparseable lines in third-party benchmark output are skipped, as
that output is inherently messy.

## Python version

Requires Python 3.9+. All type annotations use `from __future__ import annotations` for 3.9 compatibility.
