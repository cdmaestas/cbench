# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Repository overview

Cbench is an HPC benchmarking framework. v2.0 adds a Python toolchain alongside the original Perl scripts (which remain intact and functional). All new work goes in `cbench/python/`.

**Branch layout:**
- `main` — canonical branch with all commits
- `v2.0` — active development branch (Python toolchain)
- `v1.3.0` — tag at the original Perl-only commit

## Current work / session handoff

Read this first — it's the pointer to "where things are right now" so a new session doesn't re-derive it.

- **Active branch:** `v2.0` (all Python work lands here). `main` tracks behind; sync `v2.0` → `main` at release milestones.
- **Current focus:** _No work in flight; `main` == `v2.0` (through #65). Since the last handoff: target block-size discovery + block-aware `io_profile: auto` (#49), custom `io_profiles` (#50), multi-node gpfsperf-mpi (#52) and per-node gpfsperf with outlier report (#57), `build check-updates` (#59), NPB 3.4.4 / OSU 7.5.2 with builder and parser fixes (#61, #62, #64). All validated on zimabg1/2 (see session state for access and results); remaining backlog is in session state._
- **Open PRs / in flight:** _none._
- **Detailed state:** richer per-session notes (in-flight work, next steps, gotchas, how to run things on this machine) live in Claude's **local memory dir** — not committed to the repo. At the start of a session, check that memory; a cold session can also be told "read session state."

**Handoff protocol — before ending a session:** update the three lines above (focus / open PRs), and update `session-state.md` in the memory dir with what changed, what's next, and any gotchas found. Keep this CLAUDE.md section *short and stable* — it's a pointer, not a changelog. Durable architecture facts go in the sections below; transient "what I'm doing now" goes in memory.

## Python toolchain — development commands

```bash
# Install (editable, from repo root)
pip install -e "cbench/python[dev]"

# Run all tests
cd cbench/python && python3 -m pytest tests/

# Run a single test file
python3 -m pytest tests/test_utils.py -v

# Run a single test by name
python3 -m pytest tests/test_parsers.py::test_xhpl_parse -v

# CLI entry point (after install)
cbench --help
cbench utils run-sizes --maxprocs 512 --pof2
cbench nodehwtest gen-jobs --nodelist n[1-10] --ident run1
```

Ruff is the linter (`[tool.ruff]` in `cbench/python/pyproject.toml`; rules F/E/B/S plus UP/C4 and a few RET/SIM checks, py39 target — PEP 604 `X | None` is fine because every module has `from __future__ import annotations` (the suite also passes on Python 3.9.6) — run `ruff check .` from `cbench/python/`). Pre-commit hooks are configured in `.pre-commit-config.yaml` at the repo root (on commit: ruff `ruff-check` and bandit, both pinned to the versions CI installs in `security.yml` (bump both places together), shellcheck on `packaging/cbench.wrapper`, actionlint, and hygiene checks; full pytest on push); install with `pre-commit install --install-hooks -t pre-commit -t pre-push`. Keep `ruff check` clean — vetted false positives are annotated in-line with `noqa`/`nosec` plus a justification comment rather than disabling rules globally.

CI:
- **Pull requests:** `.github/workflows/ci.yml` runs on every PR and is the one check to require (`CI / ci-ok`; branch protection on `main` and `v2.0`). A `changes` job diffs base...head with plain git. It then calls these through `workflow_call`, each only when its paths changed:
  - `test.yml` (pytest `--cov=cbench --cov-fail-under=80` on Python 3.9–3.12) and `security.yml` (ruff + bandit + pip-audit), when `cbench/python/**`, `cbench/templates/**` or `.github/workflows/**` changed;
  - `package-build.yml` (man pages, fpm rpm/deb, native RPM/DEB), when `cbench/python/**` or workflows changed.

  `ci-ok` passes when everything it ran succeeded or was skipped, so docs-only PRs get a result too.
- **Pushes:** to `v2.0`/`main` only, path-filtered, the same workflows run directly. Feature-branch pushes no longer double-run CI.
- **Releases:** `package.yml` (push/release/dispatch) calls `package-build.yml`, then signs RPMs and attaches them to the release. Only `attach-to-release` gets `contents: write`, which is why the build jobs live in a separate callable workflow: a called workflow may not ask for more than its caller.
- **Templates:** they're rendered and checked by the suite, including `shellcheck -S error` on rendered profile scripts; the coverage artifact is uploaded on the 3.12 run.
- **Token:** all workflows default `GITHUB_TOKEN` to `contents: read`; a job that needs more declares it.
- **Validation:** check workflow edits with `actionlint`.

Keep coverage above 80% — the CI gate enforces it.

## Python package architecture (`cbench/python/cbench/`)

The package is structured around four independent layers:

### 1. Config (`config.py`)
`ClusterConfig` dataclass loaded from `cluster.yaml` (searched via `CBENCHOME`, `CBENCHTEST`, or `./`). The `$CBENCHCLUSTER` env var selects a named section. Falls back to defaults if no file found — tests rely on this.

### 2. Benchmark output parsers (`parsers/`)
Auto-registration via `__init_subclass__`: any subclass of `BenchmarkParser` that sets `names = [...]` is added to `REGISTRY` automatically. Each parser gets a `stdout: str` and returns a `ParseResult(status, metrics)`. Status values: `PASSED`, `ERROR(...)`, `NOTICE`, `NOTSTARTED`, `NO_PARSER`, `FILTER_ERROR`.

To add a new parser: create `parsers/mybench.py`, subclass `BenchmarkParser`, set `names`, import it in `parsers/__init__.py`. Each name has one owner: claiming a name another parser already registered raises `AssertionError` at import (it used to replace it silently, so import order decided). `names` are benchmark names from job dirs, never testset names. Job directories are named `<benchmark>-<ppn>ppn-<np>`; `get_parser()` tries an exact `names` match, then each parser's `alias_spec` regex (full match, ported from Perl `alias_spec()`), e.g. IOR's `(ior|ios).*` catches `ior1mNtoN`. `cbench parse` appends any `CBENCH CAVEAT:` and `CBENCH LABEL:` lines from job output to `status_detail`, and reads each job's newest run (`_job_output_files()`: newest `*.o*`/`slurm-*.out` plus its matching `.e<id>`).

### 3. Parse filters (`parse_filters/`)
Seven modules (openmpi, slurm, torque, mvapich, mpiexec, cray, misc) each expose a `FILTERS: dict[str, str]` mapping regex patterns to message templates (`$1`, `$2` for capture groups). `build_filter_set(names)` merges them; `apply_filters(filters, text)` scans line-by-line and returns matched error strings. Wired into `cbench parse` via `--customparse` or `parse_filter_include` in `cluster.yaml`. Filter hits turn a PASSED or NOTSTARTED parse into `FILTER_ERROR`. A parser's own `ERROR(...)` keeps its status, and the filter hits are appended to its `status_detail`, since they say why the job failed.

### 4. Node hardware tests (`hw_tests/`, `hw_run.py`)
One `HwTest` subclass per test, registered by `name` (same auto-registration pattern as benchmark parsers), with a `test_class` and two halves:
- **`run(ctx)`** runs the test. `ctx` is `hw_run.HwRun`, which has the output (`write`, `error`), the node's cores/memory/local filesystems, and `per_cpu()`/`single()` to start programs (own process group, killed with their children on a timeout or signal). Raise `CannotRun` when the test can't start here. A class without `run` only has a parser (`numa_gpu`, `numa_mem`, which never ran in Perl either, and `fio`).
- **`parse(lines)`** returns `dict[str, float | str]`.

`cbench nodehwtest run` (`hw_run.run_tests`) is the port of Perl `tools/node_hw_test` and writes the same file: `=====<Cbench>==========> MODULE <name>` delimiters (`CBENCH_MARK`), ending in `FINISHED` or `TERMINATED by SIG…`. `cli/nodehwtest.py:_parse_run_file()` segments it and dispatches to the right `HwTest`. A problem is an `ERROR: <test>: …` line, which `_dispatch()` turns into `<test>_run_error` → `ERROR(RUNTIME)`; if the test never started (`did not run: `), its parser is skipped, since it would read no output as a failed test. `start-jobs` runs `cbench nodehwtest run` on the nodes (`--remote-cbench`), or the Perl driver with `--perl`.

Differences from Perl, on purpose: a missing program doesn't end the run; Linpack/HPCC are sized from the node's MemTotal unless `cluster.yaml` sets `memory_per_node_mb`; disk tests cap their size at 90% of free space and know ext4/btrfs and LVM; `ibport` passes only if the port came up *and* went down; MPI binaries are run with the `mpirun` on `PATH` (no MPICH1 `-machine shmem`); `run_as_root` is gone (run the command as root).

### 5. Database (`db.py`)
`ResultsDB` wraps SQLite with WAL mode and FK cascade deletes. Schema: `runs` table + `metrics` table (one row per metric per run). `store(ParseResult)` is idempotent-safe via `INSERT OR REPLACE` on a `UNIQUE` index of `(cluster, testset, ident, jobname, benchmark)` — re-parsing overwrites rather than duplicating. `deduplicate()` migrates pre-index databases. `trend(benchmark, metric)` returns per-ident averages ordered chronologically. The DB lives at `$CBENCHTEST/cbench_results.db`.

### 6. CLI (`cli/`)
Six subgroups wired into `cli/main.py`:
- `gen-jobs` / `start-jobs` / `parse` / `query` — MPI benchmark workflow
- `gen-jobs --profile` — IO profile bundles (§15); `gen-jobs --fio-runtime` overrides `fio_runtime_s`
- `start-jobs --interactive` runs the `.sh` scripts gen-jobs writes; `--echo-output` sets `CBENCH_ECHO_OUTPUT=YES` so `cbench_functions` tees job output to the terminal
- Job heartbeat (`common_header.in`): every `job_heartbeat_s` (default 60; `gen-jobs --heartbeat`, env `CBENCH_HEARTBEAT`; 0 = off) a disowned loop rewrites `<jobdir>/<jobname>.heartbeat` and, for interactive runs only, prints to stderr. Never stdout or a batch job's stderr (Slurm without `--error`, Torque `-j oe` merge it into the parsed output). The EXIT trap stops it and writes `exited rc=N`; a file stuck on `still running` after the job is gone means SIGKILL.
- `watch` (`watch.py`) — job states from the `.heartbeat` files:
  - **States:** running, stale, finished (rc 0), failed (rc), not started (no file), or `no heartbeat` (output but no file).
  - **Stale:** still marked running with no update for 3 intervals. The line ends with `, every Ns`; older lines fall back to `job_heartbeat_s`, and `--stale-after` overrides.
  - **`--follow [SECONDS]`:** redraws until nothing is running or not started, then exits 1 if any job failed or went stale.
- `nodehwtest gen-jobs` / `start-jobs` / `run` / `parse` — single-node hw test workflow
- `snb run` / `report` / `store` / `compare` — single-node benchmark suite
- `build run` / `build all` / `build list` / `build check` / `build update` — benchmark builder framework
- `serve` — Flask web dashboard (optional `cbench[web]` extra)
- `mcp` — MCP server on stdio (optional `cbench[mcp]` extra, §16)
- `utils run-sizes` / `find-pq` / `find-n` / `npb-procs` — sizing utilities

### 7a. MPI launch command (`launchers.py`)
`build_launch_cmd()` fills `JOBLAUNCH_CMD_HERE` from `joblaunch_method`. For `openmpi` without `joblaunch_cmd` it emits `${CBENCH_OMPI_RUN:-orterun} --map-by ppr:<ppn>:node -np <np>`: `common_header.in` sets `CBENCH_OMPI_RUN` on the compute node (`orterun` if on PATH, else `mpirun`, since Open MPI 5 has no `orterun`; a non-Open-MPI `mpirun` gets a `CBENCH CAVEAT`). An environment `CBENCH_OMPI_RUN` wins. The Perl toolchain still emits `orterun -npernode`.

### 7. Templates (`templates.py`)
`_here_to_jinja(text)` converts legacy `TOKEN_HERE` syntax in `*.in` template files to `{{ TOKEN }}` at load time — existing Perl templates work without modification. `RUN_SIZES` is the canonical list of proc counts used across generation and filtering.

### 8. Benchmark builders (`builders/`)
Auto-registration via `__init_subclass__` (same pattern as parsers). `BenchmarkBuilder` base class provides `fetch()`, `build()`, `check_requires()`, and `update_source()`. `update_source()` calls `git_pull()` from `_util.py` for git-cloned sources; tarball sources always return False. `BuildLock` (in `cli/build.py`) caches successful builds in `<prefix>/build.lock` (JSON) keyed by source URL + SHA-256 config hash. Available builders: `stream`, `imb`, `osu`, `ior`, `hpl`, `hpcc`, `npb`, `amg`, `hpccg`, `mpibench`, `mpigraph`, `graph500`, `bonnie`, `iozone`, `fio`, `gpfsperf` (optional — needs GPFS; see §15), `io500`.

To add a new builder: create `builders/mybench.py`, subclass `BenchmarkBuilder`, set `name`, `description`, `source_url`, implement `fetch()` and `build()`, then import in `builders/__init__.py`. A pinned-tarball builder should also set `latest_page` and `latest_pattern`: the project's download page, and a regex whose `v` group is the version, which must also match its own `source_url` file name (a test checks this). A builder with nothing to compare sets `update_note` instead.

`cbench build check-updates [BENCH...]` (`upstream.py`) only reports; it never downloads.
- **Git sources:** `git ls-remote` HEAD is compared with the local clone under `<srcdir>`, found by its `origin` URL. It also shows the newest release tag: a dotted version at the end of the tag, with pre-releases skipped.
- **Pinned tarballs:** the newest version on `latest_page` is compared with the pinned one.
- **Failures:** a failed lookup shows as `couldn't check`.
- **Changing a pin** stays a code change and a PR.

### 9. Single-node benchmarks (`cli/snb.py`)
`cbench snb run` executes stream, cachebench, dgemm, mpistreams, linpack, npb, hpcc directly (no job scheduler). `_runcmd()` runs each test via `subprocess.Popen` with a poll loop that emits a "still running (elapsed)" heartbeat every `--heartbeat` seconds (default `_HEARTBEAT_SECS` = 30; `<=0` disables) so long tests are visibly alive, not mistakable for a hang. Linpack uses `_generate_hpl_dat()` to size HPL.dat to ~50% memory; output parsed by `XhplParser`. NPB runs `ep.B.x` and `CG.B.x`-style binaries (lowercase first, as NPB 3.4 names them), appending to a single `.npb.out` file. The output is split by "NAS Parallel Benchmarks" sections (NPB 3.4 headers read `3.4 -- EP Benchmark`) into `<suite>_mops` and parsed by `NpbParser`. MPI tests (npb, mpistreams) run `_mpi_ranks()` ranks: the physical core count unless `--numcores` is given, because Open MPI's default slot count is cores and `-np <logical>` is refused on SMT nodes. NPB suites get `_npb_ranks()`: a power of two for CG/FT/IS/LU/MG, a square for BT/SP. `--remote NODE` dispatches via ssh/pdsh using `remotecmd_method` from `cluster.yaml`; node name is validated (rejects `/`, `\\`, `..`, spaces). `--remote-cbench PATH` sets the cbench binary path on the remote.

**Node-aware fio I/O (opt-in).** fio is **not** in the default `--tests` suite — select it explicitly, and it then **requires** one or more `--fs-target PATH` (repeatable; `UsageError` otherwise). For each target, snb detects the filesystem type (`_detect_fstype()` — longest-mountpoint-prefix match in `/proc/self/mountinfo`; `unknown` off-Linux) and probes O_DIRECT support (`_supports_odirect()` — syscall probe). With O_DIRECT it uses a fixed 256 MiB per-job `--size` (`fioprofile.DATA_SIZE` — small because fio's file layout runs before `--runtime` starts) and first checks the target can hold the peak (`_fio_direct_space_shortfall()`: numjobs × 256 MiB within 90% of free) — if not, the target is skipped and recorded as a `NOTICE` row (marker `skipped=insufficient_space need_kb=.. usable_kb=..`); the target dir is emptied between the sequential and random runs (`_clean_fio_dir()`) so their files never coexist. On the buffered fallback it sizes the file to 2× `MemTotal` ÷ numjobs (`_fio_buffered_size_bytes()`), capping to 90% of free space and flagging a cache-influenced caveat. The job set comes from `fioprofile.py` (shared with gen-jobs, §14). Random-I/O and metadata jobs use `--numjobs` = the IO thread count (`iosizing.cap_threads`, §15), and the sequential job stays single-stream; `--io-profile`/`--fio-runtime` override the cluster.yaml `io_profile`/`fio_runtime_s`. Each target's fio output is written to the single `out("fio")` file preceded by a `### CBENCH FS-TARGET path=.. fstype=.. odirect=.. caveat=..` marker; `_parse_fio_targets()` splits it into one result per target with `benchmark = snb_fio_{fstype}_{basename}` (node identity stays in `jobname`) and the path/fstype/caveat recorded in `status_detail`. FS type can't be a metric — the `metrics.value` column is `REAL`-only.

### 10. Web dashboard (`cli/serve.py`)
Flask app (optional `cbench[web]`). Routes: `/` HTML dashboard, `/api/summary`, `/api/results`, `/api/trend`, `/metrics` (Prometheus text format), `/static/<file>` (local assets). `--no-cdn` avoids CDN; `--assets-dir` serves local Bootstrap/Chart.js. Dashboard JS uses `esc()` to HTML-escape all DB-sourced values before `innerHTML` assignment (XSS prevention). Prometheus label values are escaped via `_prom_label()` (`"` → `\"`, `\n` → `\\n`).

### 11. Node precheck (`nodecheck.py`, `cli/nodecheck.py`, `hostlist.py`)
`cbench nodecheck --nodelist 'zima[1-4]' | --partition P` probes every node in a pool and writes `$CBENCHTEST/nodefacts/<name>.json` (name defaults to `cluster_name`) for gen-jobs, which runs on the submit host and can't see compute nodes. Transport: pdsh with `-R <remotecmd_rcmd>` (`ssh` default; `exec` uses the `remotecmd_exec_cmd` template, which must contain `%h`), or a serial ssh loop when `remotecmd_method: ssh`; `check_pdsh_rcmd()` parses `pdsh -V` and names the missing `pdsh-rcmd-*` RPM. The probe script ships base64-encoded (`remote_shell_command()` / `exec_command_suffix()`) so it survives any login shell and pdsh's argument joining. Per node it collects logical CPUs (`processor` lines), MemTotal, CPU model, and each `io_targets` entry's fstype (`findmnt -T`, fallback `stat -f`) + free space, ending with a `cbench_probe=ok` sentinel. `analyze()`: CPU count must match exactly, MemTotal within `MEM_TOLERANCE` (2%), model mismatch warns, missing/mixed-fstype targets and unreachable/incomplete nodes are hard errors; `--allow-heterogeneous` downgrades CPU/mem mismatch to a warning (consumers: IO sizing uses max MemTotal, non-IO uses min, CPUs use min). `group_summary()` replicates `dshbak -c`. Schema v3 adds the interconnect check, which needs no root. The probe reads RDMA ports from `/sys/class/infiniband/*/ports/*` (`rdma.<dev>/<port>=link|state|rate`) and the GPFS `verbsRdma`/`verbsPorts` settings from `/var/mmfs/gen/mmfs.cfg`. That file is world-readable, unlike `mmlsconfig`. Settings under `[node,...]` sections are matched against `hostname -s`; sections naming other nodes or node classes give `gpfs.verbs_scoped=1` and a warning. `interconnect()` gives each node `ib`/`roce`/`ib+roce`/`tcp` from its ACTIVE ports, and a GPFS transport: `rdma` when verbs is enabled and a listed port (any port if none listed) is ACTIVE, else `tcp`, or `unknown` when mmfs.cfg is unreadable. A mismatch across nodes is a heterogeneity error (a warning with `--allow-heterogeneous`, and the aggregate then says `mixed`). `aggregate.interconnect`/`gpfs_transport` become `NodeValues.labels`, which gen-jobs passes as `CBENCH_LABELS`; `common_header.in` prints it as `CBENCH LABEL:`, and `cbench parse` appends that line to `status_detail` like `CBENCH CAVEAT:`. `load_facts()` refuses failed verdicts and warns past `STALE_DAYS` (30). `hostlist.expand()`/`compress()` handle multi-group pdsh/Slurm hostlists (`n[1-3],m[01-02]`); `nodehwtest._expand_pdsh` delegates to it. `ClusterConfig.explicit_keys` records which keys came from cluster.yaml (vs built-in defaults).

### 12. Node-aware IO sizing in gen-jobs (`iosizing.py`)
`gen-jobs --nodefacts NAME|PATH` loads a nodecheck facts file; `resolve_node_values()` gives IO sizing the MAX MemTotal, memory-sized work the MIN, and CPU counts the MIN. Without facts, values come from cluster.yaml only if listed in `cfg.explicit_keys` — built-in defaults are never used for sizing, and a sized testset with no memory source fails **before anything is rendered** (jinja `Undefined` would otherwise turn a missing token into an empty string). Tokens go in through `substitute(extra=...)`: `IOR_TRANSFER` (`-t`, from `io_profile`, §14) and `IOR_BLOCKSIZE` (`io_ior*`: `-b = 2×MemTotal/ppn`, rounded UP to a multiple of `-t`), `BONNIE_SIZE_MB`/`BONNIE_RAM_MB` (3 concurrent instances write 2× RAM in aggregate; `-s` up, `-r` down, `-s ≥ 2·-r`), `IO_REQUIRED_KB`, `IO_CAVEAT`, `IO_TARGET_DIR`, and `TESTDIR` for IOR. Rule of thumb: **IO rounds up, memory rounds down.** Sizes that exceed 90% of the free space nodecheck saw are capped, warned at gen time, and carry a `CBENCH CAVEAT:` line. Targets: IOR/mdtest → `io_targets.parallel`, bonnie → `io_targets.node-local`; cluster.yaml decides paths, facts only supply free space when they probed the same path. `iosanity_*` keeps its small fixed size (still uses the target dir). For testsets with an mdtest template, the measured CPU count replaces `procs_per_node` as the top ppn level and higher levels are dropped. Every sized job calls `cbench_io_preflight` (defined in `common_header.in`, **not** `cbench_functions` — that file is deployed separately and could be stale) to `df` the target right before running and exit with `CBENCH NOTICE: insufficient space` if it shrank. IO jobs make their data dirs with `cbench_scratch_dir DIR [cd]` (also `common_header.in`); an EXIT trap (INT/TERM/HUP exit 128+N to reach it) kills background jobs and removes them, so a killed job doesn't leave data that later preflights would count against. `compute_n()` rounds N down (no Perl ×1.02); `cbench utils find-n --nodefacts` uses the MIN MemTotal.

### 14. fio job set (`fioprofile.py`)
fio is the default node-local IOPS + metadata test, in both `snb` and gen-jobs (`templates/iometadata_fio.in`). Jobs, one fio invocation each, all `--group_reporting`:
- `seq_rw`: sequential read/write at the profile block size.
- `rand_rw`: 4k random read/write.
- `md_create`/`md_stat`/`md_delete`: fio `filecreate`/`filestat`/`filedelete` engines (fio ≥ 3.23; if missing, a caveat, not a failure).

Timing and job counts:
- Data jobs are `--time_based --runtime=fio_runtime_s` (default 300 s).
- Metadata jobs are bounded by `nrfiles`, because a time-based delete would run out of files.
- The metadata jobs share one file set (`--filename_format=md.$jobnum.$filenum`, `--create_on_open=1`): md_stat and md_delete act on md_create's empty files without laying out their own, so the target is **not** emptied between them (`fioprofile.MD_KEEP_FILES`). Missing files make stat/delete fail (`err=2`), and `FioParser` reports any `fio: pid=.., err=..` line as `ERROR(FIO)` (errno text from `os.strerror`; fio truncates the line).
- numjobs = `min(cpus, 16)`.
- The target is emptied between jobs, so the peak is numjobs × the per-job file: 256 MiB with O_DIRECT. That is small because `--runtime` does not cover fio's up-front file layout, which took ~2.5 min for 4 × 1 GiB on zima xfs. Buffered runs use larger files (snb: 2× MemTotal; the job script: 1 GiB).
- The job script probes O_DIRECT before its preflight, so it checks the size it will actually use.

Sequential block size comes from `io_profile` (deprecated alias `fio_profile`; snb `--io-profile`, alias `--fio-profile`):
- `ai` 1m, `general` 4m, `hpc` 8m, `streaming` 16m.
- `auto` (default) picks `hpc` on gpfs/lustre/panfs/beegfs/ceph, else `general`.
- `auto` is block-size aware (`fioprofile.auto_profile`): when a target's block size is known, it moves up to the smallest profile that is a whole multiple of it. The size is the larger of `block_kb` (statfs `f_bsize`, which on GPFS is the file system block size) and `stripe_kb` (Lustre `lfs getstripe -d -S`). nodecheck facts v4 record both per target, plus `suggested_profile`/`profile_note`. gen-jobs uses them through `iosizing.seq_profile()` and prints a `NOTE` via `NodeValues.notes` when `auto` moved. snb uses a local `os.statvfs` (`_local_block_kb`). Explicit `io_profile`/`io_seq_bs` are never moved; nodecheck's `profile_report()` warns when they aren't a multiple.
- `io_seq_bs` (deprecated alias `fio_seq_bs`) overrides it exactly.
- The same size is iozone's and gpfsperf's record size and IOR's `io_ior*` transfer size `-t`, whose `-b` rounds up to a multiple of it. `iosanity`/`shakedown` keep fixed sizes.
- `load_config` maps the deprecated aliases (`_KEY_ALIASES`) with a DeprecationWarning; setting both names is a ConfigError.

`FioParser` splits output by these job names into metrics:
- `seq_read/write_bw_MiB_s`
- `rand_{read,write}_{iops,bw_MiB_s,lat_avg_us,lat_p99_us}`
- `create/stat/delete_ops`

Other fio output falls back to generic first-block metrics.

gen-jobs specifics:
- It generates fio once per testset (`_SINGLE_INSTANCE`, `fio-<ppn>ppn-1`).
- `iosizing.fio_tokens()` needs a CPU count (facts or explicit `procs_per_node`) and warns at gen time if the node-local target is short.
- The job probes O_DIRECT itself and falls back to buffered I/O with a `CBENCH CAVEAT`.
- The job script prints `Cbench fio: profile=…` at start and `Cbench fio: finished` at end. `FioParser` returns `ERROR(STARTED)` for output with the first and not the second (snb output has neither).
- `fileop` is in `_DEFAULT_SKIP` (the Perl tools still use its template), so it is generated only via `--match`, which filters job names (Perl parity).

### 15. IO profiles and the IO thread rule (`profiles.py`, `iosizing.io_threads`)
`gen-jobs --profile NAME [--group G ...]` treats a profile as a *virtual testset*: each member renders from its home template (`<home>_<bench>.in`), but every job goes under `$CBENCHTEST/<profile>/<ident>/`, so `start-jobs`, `parse` and `query` take `--testset <profile>` unchanged.

Groups in `io-default`:
- `node-local`: fio, bonnie, iozone. This is the default group.
- `parallel`: ior1mNtoN, mdtest.
- `gpfs`: gpfsperf (single node).
- `gpfs-mpi`: gpfsperf-mpi across nodes (opt-in; `--group all` includes it).
- `gpfs-node`: gpfsperf once per node, to compare GPFS clients (opt-in).

`--group all` selects every group. Custom profiles come from cluster.yaml `io_profiles`. The config schema checks the structure, and `profiles.custom_profiles()` refuses a built-in name, a member with no `<testset>_<benchmark>.in` template, an unknown default group, or two members that would get the same job name. Their groups have `route_members=True`: gen-jobs passes `group.target` as `target=` to every `iosizing.*_tokens()`/`target_tokens()`, so that target sets `IO_TARGET_DIR`/`TESTDIR`, the free-space cap and the block-aware profile. Built-in groups pass `None`, which keeps `target_name_for(benchmark)`. A group whose target isn't available is skipped with a warning. The `gpfs` target is `io_targets.gpfs`, else `io_targets.parallel` when the node facts say it's GPFS (`iosizing._gpfs_alias`), so gen-jobs resolves node values before choosing groups. Job names are group-qualified (`fio-local-1ppn-1`), and `get_parser()` strips a trailing `-<qualifier>` when the name doesn't match exactly or via an alias.

**`io_threads(nv, cfg)`** is the single concurrency rule for every IO benchmark:
- What it sets: fio `--numjobs`, bonnie instances (`BONNIE_INSTANCES`, with sizes split across them), iozone `-t`, gpfsperf `-th`, and the mdtest top ppn level.
- The count: all CPUs on the smallest node. `io_threads_basis: logical` (the default) or `physical` uses physical cores from nodecheck facts v2, falling back to logical with a warning.
- The cap: `io_threads_max` if set. There is no built-in cap.
- snb applies the same rule locally (`_detect_physical_cores()`, `cap_threads`).

nodecheck facts **schema v2** adds per-node `cores` (distinct physical id/core id pairs) and `aggregate.cores`; v1 files still load. A physical-core mismatch at equal logical count (SMT differs) counts as heterogeneous. fio, bonnie, iozone and gpfsperf are `_SINGLE_INSTANCE`: one job per testset or profile, generated at their real concurrency as `<bench>-<T>ppn-<T>` on 1 node, where T = `io_threads`. That makes the name, the scheduler request (T tasks, not 1, which could pin the job to one core under cgroups) and the parsed ppn agree. gen-jobs renders every job through a local `emit()`; the ppn × size sweep covers the MPI members, and a second pass handles the single-node ones.

**iozone** (`templates/iolocal_iozone.in`, `parsers/iozone.py`):
- Runs throughput mode `-t N` twice, with 2× RAM ÷ N per thread. The first run is `-i 0 -i 1` at the IO profile's record size. The second is `-i 0 -i 2` (random, IOPS) at `-r 4k` (`fioprofile.IOPS_BS`); iozone needs `-i 0` to lay files out first, and the parser keeps the first value of each test, so that layout pass isn't reported.
- The parser records each test's "Children see" aggregate in MiB/s. Without `iozone test complete.`, or without the job's `Cbench iozone: finished` end line, the job is `ERROR(STARTED)`.
- The binary is looked up in `bin/`, `bin/hwtests/` (where the builder installs it), then PATH.

**gpfsperf** (`templates/iogpfs_gpfsperf.in`):
- Runs create seq and read seq over one 2× RAM file at `-r` = the profile block size (8m on GPFS). read rand and write rand use `-r 4k` with `-n` limited to IO threads × 256 MiB, at random offsets across the same file, so the cache is defeated but the run stays bounded.
- The parser prefixes metrics `<op>_<pattern>_` when one output holds several operations.
- The job uses `$CBENCHTEST/bin/gpfsperf` if you built one, else the binary GPFS ships in `/usr/lpp/mmfs/samples/perf`.
- The `gpfsperf` builder copies those samples and runs `make gpfsperf`. You only need it for a custom variant (`--extra cflags=...` replaces the makefile CFLAGS). GPFS RDMA (`verbsRdma`) is done by the GPFS daemon and needs no special gpfsperf build; nodecheck records the transport instead (§11).
- Builders with `optional = True` (gpfsperf) are SKIPPED by `build all` when their prerequisites are missing.

**gpfsperf-mpi** (`templates/iogpfs_gpfsperfmpi.in`, io-default group `gpfs-mpi`, also in the `iogpfs` testset):
- `_NODE_SWEEP` like io500: one job per node count at ppn = `io_threads`, one MPI rank per IO thread with `-th 1`, so job names are `gpfsperfmpi-<T>ppn-<T*nodes>`.
- Same four ops as gpfsperf on one shared file in a `cbench_scratch_dir` on the GPFS target. `iosizing._gpfsperf_sizing()` (shared with single-node gpfsperf) sizes it to 2× the RAM of all the job's nodes, with random ops bounded to ranks × 256 MiB. `-n` is the job's total; the samples README says all processes work on the same file at different offsets, with `-n` defaulting to the file size.
- Binary: `$CBENCHTEST/bin/gpfsperf-mpi`, else `/usr/lpp/mmfs/samples/perf/gpfsperf-mpi`. GPFS does NOT ship it prebuilt (checked on zimabg1, GPFS 5.x samples), so build it: the `gpfsperf` builder also runs `make gpfsperf-mpi MPCC=<mpicc> MPLIBS=` when mpicc exists. The makefile's `MPLIBS = -lmpich` is MPICH-only, and mpicc links its own MPI. `--extra mpi=no` skips it, `mpi=yes` requires it, and `mplibs=` overrides.
- `GpfsperfParser` takes it via `alias_spec = gpfsperfmpi` and uses the same `Cbench gpfsperf:` start/end lines; `nprocesses` is job-level. A job with the end line but no result is `ERROR(NO RESULTS)`, e.g. when every `orterun` failed (seen on zimabg1/2 with firewalld blocking ORTE's daemons; fixture `tests/fixtures/io/gpfsperfmpi_orte_daemon_failure.txt`).

**Per-node gpfsperf** (`templates/iogpfs_gpfsperfnode.in`, group `gpfs-node`, `_PER_NODE`). This isn't nodehwtest: that runs the hardware tests on all nodes at once.
- **Nodes:** gen-jobs writes one job per node, named `<bench>-<node>-<T>ppn-<T>`. The nodes come from `--nodelist`, else the facts' `hosts` (`NodeValues.hosts`). With neither, the jobs are skipped with a warning.
- **Placement:** `_pin_to_node()` sets Slurm `-w <node>` and Torque `nodes=<node>`. The job runs gpfsperf directly when `hostname -s` is its node, else over `ssh -o BatchMode=yes`.
- **One node at a time by default:**
  - Under Slurm, a shared `-J cbench-pernode-<testset>-<ident> --dependency=singleton` serializes the jobs; `gen-jobs --concurrent` drops it.
  - Interactive jobs run one by one; `start-jobs --interactive --concurrent` starts them all and waits.
- **Size:** `-dio` bypasses the pagepool and page cache, so the file is bounded at `gpfsperf_node_size_mib` (default 4096, rounded up to the record) instead of 2× RAM. Random ops move `iosizing.PERNODE_IOPS_MIB` (256 MiB) in total.
- **Comparison:** the start line carries `node=<name>`. `cbench parse` (`nodecompare`) groups PASSED per-node results and prints a per-node table. It flags metrics more than `--outlier-pct` (default 10) worse than the median: lower for throughput and IOPS, higher for latency; bookkeeping values are skipped.

**io500 profile** (`--profile io500`, group `parallel`, `templates/io500_io500.in`):
- Writes an `io500.ini` with the datadir on the parallel target and `stonewall-time` = `io500_stonewall_s` (default 300; `gen-jobs --io500-stonewall`), then runs `io500` through the MPI launcher and removes the datadir.
- io500 is `_NODE_SWEEP`: generated at ppn = `io_threads`, one job per node count (powers of two up to `max_nodes`, plus `max_nodes`), within `--maxprocs`.
- The `io500` builder clones IO500/io500 and runs its `prepare.sh`, which needs network, mpicc and autotools, and installs only `io500`.
- `Io500Parser` reads current `[SCORE ]`/`kiops` output (older `[SCORE]`/`kIOPS` too), ignores `[SCOREX]`, and puts io500's `[INVALID]` flag (stonewall < 300 s) in `status_detail`.

**IOPS tests always use 4k transfers** (`fioprofile.IOPS_BS`): fio `rand_rw`, iozone `-i 2` and gpfsperf read/write rand. The IO profile only sets *sequential* sizes.

Token gotcha: `TOKEN_HERE` must end at a word boundary. A token glued to a unit (`SIZE_HEREm`) is not substituted, so size tokens carry their unit (`IOZONE_SIZE=1668m`).

### 16. MCP server (`mcp_tools.py`, `mcp_server.py`, `cbench mcp`)
`cbench mcp` serves the tools in `mcp_tools.py` over MCP stdio. It uses the `mcp` SDK 2.x (`MCPServer`), installed via the optional extra `cbench[mcp]` (Python ≥3.10; the extra has a version marker).

- **Module split.** `mcp_tools.py` imports no MCP code, so it is tested on 3.9 too. `mcp_server.py` only registers the tools with `ToolAnnotations` (read-only vs not). Its `_tool()` wrapper re-raises expected errors (`ToolError`, `ConfigError`, `NodecheckError`, `ProfileError`, `OSError`) as the SDK's `ToolError`, because the SDK hides any other exception's text from the client.
- **Consent rule.** A tool that changes anything (`set_config`, `run_nodecheck`, `gen_jobs`, `start_jobs`, `build_benchmark`) returns a plan unless `confirm=True`. `parse_results` is exempt: it is idempotent.
- **CLI execution.** Side-effecting tools run the CLI as `python -m cbench` (`cbench/__main__.py`), never in-process.
- **Tasks.** Long ones (interactive start-jobs, builds) are detached tasks under `$CBENCHTEST/.cbench-mcp/tasks/<id>.{json,log,rc}`. A `/bin/sh` wrapper writes the exit code; the rc file and the cbench argv go in as positional args, never into the script text. `task_status` reads them back.
- **No system installs.** `check_deps` only suggests system packages (`_PACKAGES`); cbench never installs them.
- **Config writes.** `set_config` validates with `config.check_config_data()` before writing and keeps `.bak`. Comments are lost (`yaml.safe_dump`), and the result says so.
- **Names.** Testset, ident and benchmark names that become path parts must match `_NAME_RE`.

### 13. HPL input files in gen-jobs (`hplsizing.py`)
Port of Perl `xhpl_gen_innerloop`/`hpcc_gen_innerloop`. For `xhpl`, `xhpl2`, `xhplintel` (→ `HPL.dat` from `templates/xhpl_dat.in`) and `hpcc` (→ `hpccinf.txt` from `hpccinf_txt.in`), gen-jobs writes the input file into each job dir (job scripts `cd` there). N: one per `memory_util_factors` entry via `compute_n()`, from the MIN MemTotal (`--nodefacts`) or explicit `memory_per_node_mb` — same no-silent-defaults rule and fail-before-render check as IO. `shakedown` uses a single 0.45 factor (and `MEM_UTIL_FACTORS` is overridden so the job echoes it). P×Q: `utils.compute_pq()` (Perl `compute_PQ`: square, else first Q in (√n, 3√n] dividing n); a proc count with no grid is skipped with a warning (none of `RUN_SIZES` hit this). `XHPL_BIN`/`XHPL2_BIN`/`XHPLINTEL_BIN`/`HPCC_BIN` are bare binary names — templates prefix `CBENCHTEST_BIN_HERE/`.

## Key environment variables

| Variable | Purpose |
|---|---|
| `CBENCHOME` | Root of the cbench installation (contains `cluster.yaml`, `perllib/`, `templates/`) |
| `CBENCHTEST` | Root of the test output tree; also searched for `cluster.yaml` |
| `CBENCHCLUSTER` | Selects a named cluster section within `cluster.yaml` |

## Security baseline

These decisions are intentional — do not re-flag as vulnerabilities:
- `--mpi-cmd`, `--remote-cbench`, `--assets-dir` are CLI flags controlled by the cluster operator. They are trusted input; no validation beyond what the OS enforces.
- `send_from_directory(assets_dir, filename)` — Flask's `safe_join` prevents path traversal within the dir; the dir itself is operator-chosen at startup.
- Dashboard JS uses `esc()` to HTML-escape all DB-sourced values before `innerHTML` assignment.
- Prometheus label values are escaped via `_prom_label()` in `cli/serve.py`.
- Tarball downloads (`builders/_util.py:download()`) are https-only with a 120 s timeout; the zip-slip guard validates every member path *and* symlink/hardlink target with `Path.is_relative_to` before `extractall` (with `filter="data"` where Python has it). Validation runs before anything touches the filesystem. The top-level entry must be a real directory inside the destination, never `.` or `..`, before an existing tree is reused, or removed with `--force` via `_rmtree_writable`, which also clears read-only files.
- All path-containment checks use `Path.is_relative_to` (never `str.startswith`, which has a `/a/b` vs `/a/bc` prefix-collision).
- `cluster_name` in `cluster.yaml` is restricted to `[A-Za-z0-9_-]+` by JSON Schema validation.
- `--node`/`--remote` hostname arguments reject `/`, `\\`, `..`, and spaces.
- `snb.py:_runcmd()` accepts str (shell=True) only for hardcoded commands; user-derived args must be lists. Annotated `noqa: S602` / `nosec B602`.
- GitHub Actions: workflows run with a read-only `GITHUB_TOKEN` (`permissions: contents: read`; only `attach-to-release` gets `contents: write`). Event data such as the release tag reaches `run:` scripts through `env:`, never spliced in as `${{ }}`.
- Vetted scanner false positives (parameterized SQL in `db.py`, the validated `extractall`, the https-only `urlopen`) carry inline `noqa`+`nosec` markers with justifications — keep `ruff check` and `bandit` at zero findings rather than suppressing rules globally.

## Error-handling policy

Silent failures are converted to explicit errors: conditions indicating corrupt state (bad `target_hw_values` lines, malformed `parsed_at` DB timestamps, failed batch submissions, missing `jsonschema`) raise `AssertionError` at the point of failure. Benchmark-output parsers stay tolerant of unparseable lines by design — third-party benchmark output is messy; skipping a bad line there is not a silent failure.

## Adding a benchmark parser (checklist)

1. Create `cbench/python/cbench/parsers/mybench.py` with a `BenchmarkParser` subclass, `names = ["mybench"]`, and implement `parse(stdout, stderr) -> ParseResult` and `metric_units() -> dict`.
2. Add `from cbench.parsers import mybench  # noqa: F401` in `cbench/python/cbench/parsers/__init__.py`.
3. Add tests in `cbench/python/tests/test_parsers_extended.py` with a sample output fixture.

## Perl toolchain (read-only context)

The original Perl toolchain lives in `cbench/cbench.pl` (core library), `cbench/tools/*.pl` (scripts), and `cbench/perllib/` (modules). Do not modify these unless fixing a Perl-specific bug. The Python toolchain is additive — it does not replace the Perl scripts.

Key Perl concepts that have Python equivalents:
- `cluster.def` → `cluster.yaml` + `config.py`
- `perllib/output_parse/*.pm` → `cbench/python/cbench/parsers/`
- `perllib/parse_filter/*.pm` → `cbench/python/cbench/parse_filters/`
- `tools/node_hw_test` → `hw_run.py` (`cbench nodehwtest run`)
- `perllib/hw_test/*.pm` → `cbench/python/cbench/hw_tests/`
- `cbench.pl:std_substitute()` → `templates.py:substitute()`
- `cbench.pl:compute_N()` → `utils.py:compute_n()`
