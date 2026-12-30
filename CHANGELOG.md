# Changelog

All notable changes to Cbench are documented here.
See `cbench/CHANGES` for the v1.x Perl toolchain history.

---

## [Unreleased]

### Breaking changes — read first

**Results from earlier runs are not comparable.** The tests below measure something
different now, so re-run your baseline with this release before comparing against old
numbers. (Each is described under *Changed*.)
- **IOR** (`io_ior*`): `-t` follows the IO profile (8m on parallel filesystems) instead of
  a fixed 128m, and `-b` scales with node RAM instead of a fixed 1024m. `iosanity` keeps
  `-t 1m`.
- **bonnie++**: one instance per IO thread (was always 3), sized to write 2× RAM in
  aggregate (was ~6×), and run in the configured IO target when one is set. Create and
  delete rates are labelled `/s`, not `K/s` (the numbers were always per second).
- **fio** (snb and gen-jobs): metrics are reported per job under new names (below), jobs are
  time-capped at `fio_runtime_s`, files are 256 MiB with O_DIRECT, and the sequential job
  uses the profile block size. The old `read_iops`/`write_iops` were the sequential job's.
- **Random (IOPS) tests** in iozone and gpfsperf use 4k transfers (they used the
  profile's 4m–16m, which measured large-block random bandwidth).
- **HPL `N`** from `compute_n` / `find-n` is about 2% smaller (a true floor, no Perl ×1.02).
- **Single-node IO jobs** are generated once at their real concurrency
  (`<bench>-<T>ppn-<T>`), not as `…-1ppn-1`.
- **mdtest** is reported as the *Mean* column, IOR as *Max*. Both are unchanged, but compare
  like with like.

**Renamed.** Old names keep working unless noted.
- cluster.yaml `fio_profile` / `fio_seq_bs` → `io_profile` / `io_seq_bs` (the old names print
  a deprecation warning; setting both is an error). `snb run --fio-profile` →
  `--io-profile`.
- snb fio metrics: `read_iops`, `write_iops`, … → `seq_{read,write}_bw_MiB_s`,
  `rand_{read,write}_{iops,bw_MiB_s,lat_avg_us,lat_p99_us}`, `create_ops`, `stat_ops`,
  `delete_ops`. **No alias**: old snb fio rows keep their old names in the database.
- gpfsperf metrics, when one job runs several operations, are prefixed `<op>_<pattern>_`
  (`read_rand_iops`). A single operation keeps the plain names.
- **Parser names** `bandwidth`, `latency`, `collective`, `shakedown` and `mpisanity` no
  longer resolve a parser. They were testset names, not benchmark names, and each name now has
  one owner. Generated jobs are unaffected (a job directory is named for its benchmark); a
  hand-made directory such as `latency-1ppn-2` now parses as `NO_PARSER`.

**Behaviour that now fails or reports differently.**
- `snb run` no longer runs fio by default; select it with `--tests` and give `--fs-target`.
- `gen-jobs` needs a memory source (`--nodefacts`, or `memory_per_node_mb` set in
  cluster.yaml) for the `io`, `iometadata`, `linpack`, `hpcc` and `shakedown` testsets.
- `start-jobs`: a failed submission, a failed Slurm/Torque queue query in throttled mode, and
  a failing interactive job are errors (they used to count as success, or as "0 jobs queued").
- `cbench parse` statuses: a failed MPI launch is `FILTER_ERROR` (was `NOTSTARTED`); an
  unfinished fio, gpfsperf or iozone job is `ERROR(STARTED)`; a failed fio job is
  `ERROR(FIO)`; a gpfsperf job missing an operation is `ERROR(INCOMPLETE)` (was `PASSED`).
  `parse` reads each job's newest output, not whichever file the directory listing returned first.
- `query --limit N` counts runs, so it returns more rows than before; `--until DATE` now
  includes that day.
- Open MPI jobs launch with `--map-by ppr:N:node` (Open MPI 1.8 or newer) through
  `${CBENCH_OMPI_RUN:-orterun}`, which picks `mpirun` on Open MPI 5.

**Packaging.**
- **Every package before this release installed a `cbench` command that did nothing**
  (exit 0, no output). Upgrade rather than work around it.
- Releases carry two builds of each format: `cbench-bundled-…` (Python dependencies included;
  for RHEL/Rocky 9 and 10) and `cbench-…` (the distribution's Python packages; for Fedora,
  Debian 13, Ubuntu 24.04+). Both used to be uploaded under the same file name, so one
  replaced the other.
- Pre-release tags are packaged as `2.1.0~rc1` so RPM and APT sort them before `2.1.0`.
- RPMs are signed in the format every rpm reads (rpm 6's default is invisible to rpm 4.x, so
  EL8/EL9 saw them as unsigned), and DEBs are signed too; see the README.
- Python 3.9 or newer, as before. RHEL 8 (Python 3.6) cannot install either build.

**Node hardware tests.**
- **`nodehwtest start-jobs` runs `cbench` on the nodes instead of the Perl `node_hw_test`.** They need
  Cbench installed or on a shared filesystem (`--remote-cbench PATH`). `--perl` still runs the old script.
- A test whose program is missing or fails now gives the node `ERROR(RUNTIME)`. Select the tests you have
  built with `--match`, `--exclude` or `--class`.


### Added
- **`cbench nodehwtest run`: the node hardware tests without Perl.** It runs the tests on the node it is
  started on and writes the same run file as `node_hw_test`, so `parse` and saved baselines work with both.
  - All 25 tests that ran in Perl are ported, with the same options (`--class`, `--match`, `--exclude`,
    `--iterations`, `--burnin`, `--small`, `--maxmem`, `--numcpus`, ...) and a new `--list`.
  - One missing or crashing program no longer ends the run. It is recorded, and the other tests run.
  - `memtester`, `stress` and `iozone` can come from the distribution's packages.
  - Disk tests no longer fill a small disk: they use at most 90% of its free space. They also find ext4,
    btrfs and LVM filesystems now.
  - Linpack and HPCC are sized from the node's own memory unless `cluster.yaml` sets `memory_per_node_mb`.
  - `ibport` no longer passes a port that never came up.
  - `start-jobs` gains `--small`, `--iterations`, `--maxmem`, `--remote-cbench` and `--perl`.
- **`cbench mcp`: an MCP server** (stdio; optional `cbench[mcp]` extra, Python 3.10+) that lets an
  MCP client such as Claude drive cbench.
  - Read-only tools: `status`, `get_config`, `list_testsets`, `node_facts`, `watch_jobs`,
    `query_results`, `task_status`, `check_deps`, `check_updates`.
  - Tools that need `confirm=true`: `set_config`, `run_nodecheck`, `gen_jobs`, `start_jobs`,
    `build_benchmark`. Without it they return the command or the `cluster.yaml` diff.
  - `parse_results` needs no confirm; it is idempotent.
  - `set_config` validates against the schema before writing and keeps a `.bak`.
  - `check_deps` suggests system packages and never installs them.
  - Interactive runs and builds are detached tasks, polled with `task_status`.
  - The tools live in `cbench.mcp_tools`, which has no MCP dependency, so they are tested on
    Python 3.9 too.
- `python -m cbench` runs the CLI.
- `config.config_path()` / `check_config_data()`: the cluster.yaml search and validation
  `load_config()` uses, now reusable.
- **`cbench watch --testset X --ident Y [--follow [SECONDS]]`** shows each job's state from
  its `.heartbeat` file.
  - States: running (elapsed, last update), stale (no update for 3 heartbeat intervals,
    probably SIGKILLed), finished or failed (exit code), and not started.
  - `--follow` redraws until everything is done and exits 1 if any job failed or went
    stale.
  - The heartbeat line now records its interval (`, every 60s`); older lines still parse.
- **`cbench build check-updates [BENCH ...]`** reports newer upstream versions of
  benchmark sources without downloading anything.
  - Git sources: whether the default branch has moved past your local clone, and the
    newest release tag.
  - Pinned tarballs (bonnie++, hpl, iozone, npb, osu): whether the project's download
    page lists a newer version.
  - A lookup that fails shows as "couldn't check"; it never aborts the command.
  - On its first run it found NPB 3.4.4 (pinned 3.4.2) and OSU micro-benchmarks 7.5.2
    (pinned 7.3).
- **Per-node gpfsperf** (`io-default` group `gpfs-node`, also in the `iogpfs` testset), to
  compare GPFS clients.
  - gen-jobs writes one single-node gpfsperf job per node, from the nodecheck facts' hosts
    or `--nodelist`. Each job is pinned to its node (Slurm `-w`, Torque `nodes=`); without
    a scheduler it runs over ssh.
  - Jobs run one node at a time by default (Slurm `--dependency=singleton`; interactive
    runs one by one). `gen-jobs --concurrent` and `start-jobs --interactive --concurrent`
    run them together.
  - Each job uses direct I/O (`-dio`) on a bounded file (`gpfsperf_node_size_mib`, default
    4 GiB) with 256 MiB of 4k random ops, so a node takes minutes.
  - `cbench parse` prints a per-node table and flags nodes more than `--outlier-pct`
    (default 10%) worse than the median.
- **Multi-node gpfsperf-mpi** (`io-default` group `gpfs-mpi`, also in the `iogpfs`
  testset). gen-jobs creates one job per node count (1, 2, 4 … `max_nodes`).
  - Each job runs one MPI rank per IO thread on every node (`-th 1`), through the
    same four operations as gpfsperf.
  - The shared file is 2× the RAM of all the job's nodes, placed in a per-job scratch
    dir on the GPFS target and capped to free space.
  - `--group gpfs` stays single-node gpfsperf; `--group all` now includes the
    multi-node sweep.
  - GPFS doesn't ship `gpfsperf-mpi`, so `cbench build run gpfsperf` now also builds it
    when `mpicc` is found. It passes `MPLIBS=` because the makefile's `-lmpich` is
    MPICH-only. `--extra mpi=no|yes` and `--extra mplibs=...` control this.
- **Custom IO profiles in cluster.yaml** (`io_profiles`): named bundles for
  `gen-jobs --profile`, with groups of `<testset>_<benchmark>` members, an optional
  `suffix` for job names and optional `default_groups`. In a custom group, the group's
  `target` decides where every member writes (e.g. fio on GPFS, or IOR on an extra
  `io_targets.nvme`), with sizing, free-space caps and the block-aware `auto` profile
  taken from that target. Built-in profiles are unchanged. A custom profile can't reuse
  a built-in name; a missing template, unknown default group or clashing job names are
  reported before anything is generated.
- **IO profile discovery:** `cbench nodecheck` records each IO target's block size
  (statfs; the file system block size on GPFS) and, on Lustre, its stripe size (facts
  schema v4). It prints which IO profile `io_profile: auto` will use for each target,
  and warns when an explicit `io_profile`/`io_seq_bs` isn't a whole multiple of the
  block size.
  - `auto` is now block-size aware in gen-jobs and `snb`: it moves up to the smallest
    profile that is a whole multiple of the block size, so sequential transfers never
    split a block. For example, 16 MiB GPFS blocks get `streaming` (16m) instead of
    `hpc` (8m).
  - gen-jobs prints a `NOTE` when `auto` moved. Explicit settings are never changed,
    and facts without block sizes behave as before.
- **Job heartbeat:** gen-jobs job scripts rewrite `<jobdir>/<jobname>.heartbeat`
  every `job_heartbeat_s` seconds (default 60) with "still running, elapsed …", and
  interactive runs also print it to the terminal, so a long silent benchmark is visibly
  alive. On exit the file records `exited rc=N`. Batch output is untouched: the line
  never goes to stdout or a batch job's stderr, which schedulers often merge into
  the parsed output. `gen-jobs --heartbeat SECONDS` or `CBENCH_HEARTBEAT` in the job's
  environment override it; `0` turns it off.
- **Interconnect check in nodecheck** (facts schema v3), without needing root. Each node
  records its interconnect and GPFS transport:
  - **Interconnect:** `ib`, `roce` or `tcp`, from the active RDMA ports in
    `/sys/class/infiniband`.
  - **GPFS transport:** `rdma` or `tcp`, from `verbsRdma`/`verbsPorts` in
    `/var/mmfs/gen/mmfs.cfg`. This is the configured setting, not a live check.

  A node that differs from the rest, such as one fallen back to TCP, fails the check
  unless `--allow-heterogeneous` is set. Jobs generated with `--nodefacts` print
  `CBENCH LABEL: interconnect=… gpfs_transport=…`, and `cbench parse` keeps it in
  `status_detail`. Facts files from v1/v2 still load (no label).
- **io500 profile:** `cbench gen-jobs --profile io500` runs IO500 on the parallel target.
  - It generates one job per node count (1, 2, 4, … up to `max_nodes`) at ppn equal to
    the IO thread count.
  - Each job writes its own `io500.ini`; the stonewall is set by `io500_stonewall_s`
    (default 300) or `gen-jobs --io500-stonewall`.
  - A new `io500` builder clones IO500 and runs its `prepare.sh`.
- **iozone in the `io-default` profile's `node-local` group**, run in iozone's throughput
  mode with one thread per IO thread. Each thread writes its share of 2× RAM, and
  the record size comes from the fio profile. A new `iozone` parser reads the
  results; the nodehwtest parser is unchanged.
- **gpfsperf as the `gpfs` group:** sequential create, sequential and random read,
  and random write on one file of 2× RAM, with `-th` set to the IO thread count.
  - It runs on `io_targets.gpfs`, or on `io_targets.parallel` when nodecheck saw
    that it's GPFS.
  - It uses the `gpfsperf` binary GPFS ships. A new optional `gpfsperf` builder
    compiles one from the GPFS samples for variants such as RDMA, and
    `build all` skips it on hosts without GPFS.
- `gen-jobs --fio-runtime SECONDS` sets the fio time cap for one generation, so
  cluster.yaml doesn't need editing.
- `start-jobs --interactive --echo-output` streams each job's output to the terminal
  as it runs. It sets `CBENCH_ECHO_OUTPUT=YES`, and output still goes to the job's
  `.o` file.
- **IO profiles:** `cbench gen-jobs --profile io-default [--group node-local|parallel|gpfs|all]`
  generates a bundle of IO benchmarks into one testset directory
  (`$CBENCHTEST/io-default/<ident>/`), which you then start and parse with
  `--testset io-default`.
  - `node-local` (fio, bonnie) is the default group.
  - `parallel` (ior, mdtest) is opt-in.
  - Groups whose `io_targets` entry is missing are skipped.
  - Job names carry the group, for example `fio-local-1ppn-1`.
- **One IO thread rule for every IO benchmark:** all CPUs on the smallest node, with an
  optional `io_threads_max` cap and `io_threads_basis: logical|physical`.
- `cbench nodecheck` records physical cores (facts schema v2; v1 files still load) and
  flags nodes whose SMT setting differs.
- **fio is the default node-local IOPS and metadata test.** gen-jobs `iometadata` now
  generates one `fio` job instead of `fileop`, which is skipped by default; select it with
  the new `gen-jobs --match REGEX`. snb and gen-jobs share one fio job set:
  - sequential read/write;
  - 4k random read/write with one job per core (max 16);
  - file create/stat/delete via fio's metadata engines (fio ≥ 3.23).
  The data jobs are time-capped (`fio_runtime_s`, default 300 s). With O_DIRECT
  each job uses a 256 MiB file, because fio writes its files out before the timed
  run starts.
- **fio workload profiles** set the sequential block size: `ai` 1m, `general` 4m,
  `hpc` 8m, `streaming` 16m. `auto` (the default) picks `hpc` on parallel
  filesystems and `general` elsewhere. Set it with cluster.yaml `io_profile` or
  `snb run --io-profile`; `io_seq_bs` sets an exact size. The profile used is
  recorded with each result.
- Packages now `Recommend` `fio` (RPM and DEB).
- **Node-aware fio I/O testing in `cbench snb`.** New repeatable `--fs-target PATH`
  option targets fio at explicit filesystem(s). For each target, snb detects the
  filesystem type (gpfs/lustre/nfs/panfs/local, via `/proc/self/mountinfo`) and
  probes O_DIRECT support; when O_DIRECT is unavailable it falls back to buffered
  I/O sized to 2× RAM to defeat the page cache (capped to free space, with a
  cache-influenced caveat recorded). Results are stored per target
  (`benchmark = snb_fio_{fstype}_{basename}`) with provenance in `status_detail`.
  The random-I/O job's `--numjobs` tracks node cores (`min(numcores, 16)`) so
  each node is driven proportional to its core count; the sequential job stays
  single-stream.
- `fio` single-node `hw_test` parser (`hw_tests/fio.py`, `test_class=disk`) —
  produces the same four throughput metrics as `iozone`
  (`fio_read/write/randomread/randomwrite`), so fio can stand in for iozone.
- **Progress heartbeat for `cbench snb run`.** Each running test now emits a
  "still running (elapsed)" line every 30 s (tunable via `--heartbeat SECONDS`,
  `<=0` disables), so a long test (fio, linpack, hpcc) is visibly alive instead
  of indistinguishable from a hang.
- **`cbench nodecheck` node precheck.** Probes every node in a pool (`--nodelist`
  or Slurm `--partition`) via pdsh (`-R ssh` or `-R exec`) or ssh, collects
  logical CPU count, MemTotal, CPU model, and each configured IO target's fstype
  and free space, verifies the pool is homogeneous (CPUs exact, MemTotal within
  2%, every target mounted with the same fstype, every node reachable), and
  writes `$CBENCHTEST/nodefacts/<name>.json` for job generation. Exits nonzero on
  failure; `--allow-heterogeneous` and `--ignore` cover mixed pools.
- New `cluster.yaml` keys: `io_targets` (named IO target directories),
  `remotecmd_rcmd` (`ssh`|`exec`), `remotecmd_exec_cmd` (exec template with `%h`).
- **Node-aware IO sizing in `gen-jobs`** (`--nodefacts NAME|PATH`). IOR throughput
  jobs size `-b` so each node writes at least 2× its RAM (rounded up to a multiple
  of the transfer size); bonnie++ gets explicit `-s`/`-r` so its 3 concurrent
  instances write 2× RAM in aggregate. Sizes that won't fit the target's free
  space are capped with a gen-time warning and a `CBENCH CAVEAT:` line. IOR and
  mdtest run on `io_targets.parallel`, bonnie on `io_targets.node-local`.
- **Runtime space preflight for IO jobs**: sized IO jobs check free space on their
  target immediately before running and exit with `CBENCH NOTICE: insufficient
  space` instead of failing mid-run with ENOSPC.
- `cbench utils find-n --nodefacts` sizes HPL N from the smallest node's MemTotal.
- **`gen-jobs` writes HPL.dat / hpccinf.txt** for linpack (`xhpl`, `xhpl2`, `xhplintel`)
  and `hpcc` jobs, as the Perl tool did: N per `memory_util_factors` entry from the
  smallest node's MemTotal (`--nodefacts`) or `memory_per_node_mb`, P×Q from the
  proc count (P:Q within 1:3; counts with no such grid are skipped with a warning).
  The `shakedown` testset uses a single 0.45 factor.
- `cbench parse` keeps `CBENCH CAVEAT:` lines from job output (e.g. "IO size capped
  to free space") in the result's `status_detail`, so capped runs stay flagged.
- mdtest results now include `directory_rename`, `file_read`, `tree_create` and
  `tree_remove`; bonnie++ results include an `instances` count.

### Fixed
- **`nodehwtest parse` read nothing from real `node_hw_test` output** and still reported
  "parsed N files" and saved an empty baseline, so no node was ever flagged. It looked for
  `CBENCH MARK:`, which nothing writes. It now reads the real marker, and a run file with no
  measurements, or from a run that did not finish, is an error (exit 1) that names the file. **Parse earlier runs again, and save
  new baselines.**
- **`nodehwtest parse --store` recorded every node as `PASSED`**, even one with bad memory, a
  killed test or an unfinished run. The status now comes from the node's own pass/fail metrics
  and run files: `ERROR(FAILED VERIFICATION)`, `ERROR(RUNTIME)`, `ERROR(INCOMPLETE)` or
  `ERROR(NO RESULTS)`, with the cause in `status_detail`. **Store earlier runs again** to correct
  their rows.
- **`query --status ERROR`, the dashboard's ERROR filter and the MCP `query_results` tool found
  nothing**, because stored errors are `ERROR(<reason>)`. `ERROR` now matches all of them.
- **`nodehwtest start-jobs --remote` reported success when the tests failed on the nodes.** pdsh is now
  started with `-S`, so its exit status is the nodes'.
- `nodehwtest --class` selected `dmidecode` and `matmult` by another class when parsing (`info`, `cpu`)
  than when running (`system`, `memory`). It is the latter for both.
- `nodehwtest parse` gave each module's running time to the wrong module when it was the last
  one in the run.
- memtester 4.3.0 did not build with GCC 10 or later (EL9, Ubuntu 22.04).
- **`nodehwtest`: bad memory was reported as `memtester_fail=0`.** The parser looked for
  `FAILED`, but memtester prints `FAILURE`. A memtester that was killed now counts as
  `memtester_incomplete`, and one that could not start (memlock limit) as the new
  `memtester_error`. Re-check nodes accepted on earlier results.
- **Linpack passed with `gflops=0` on HPL 2.x output.** The parser waited for the three checks
  per result that HPL 1.x prints; HPL 2.x prints one. A run without a readable Gflops value is
  now `ERROR(NO RESULT)`. **Parse earlier runs again**: the zeros are in stored averages and trends.
- **Good `com` runs were `ERROR(STARTED)`, and `rm-failed --force` deleted them.** The spaces in
  com's summary line are now read. The latency test reports `latency` (the smallest, in us).
- **OSU, IMB and HPCC output that was cut off passed**, with whatever had been measured by then
  (13.7 MB/s for a 1557 MB/s link). It is now `ERROR(INCOMPLETE)`, and for OSU and IMB
  `status_detail` says where it stopped. OSU has to reach 4 MiB, as in the Perl parser.
- **A job whose benchmark crashed ended with exit status 0**, so `start-jobs`, `cbench watch` and
  the batch system showed it as finished. Job scripts now end with the benchmark's status (the
  first one that is not 0), and print it. **Copy `cbench_functions` to `$CBENCHTEST` again and
  re-run `gen-jobs`**; existing job scripts still end with 0.
- **`nodehwtest`: `npb`, `xhpl2`, `nodeperf`, `fpck`, `ctcs_memtst` and `ibport` reported no
  problem when they had not run**, or on some CPUs only. Each now has an `<name>_incomplete`
  flag, also when the test wrote nothing at all (`xhpl2` without `mpirun`), and such a node is
  stored as `ERROR(INCOMPLETE)`. `parse` prints every pass/fail flag that is set and that the
  baseline cannot show, such as one that all baseline nodes had. **Parse and store earlier runs
  again.**
- `nodehwtest`: every good `nodeperf` run set `nodeperf_error`, because its closing line is
  "Number of errors found=0".
- **`nodehwtest parse --load-targets` never checked a metric that was identical on every
  baseline node**, which includes every pass/fail flag and the CPU count. Any change above
  0.1% is now flagged; its Delta% shows `n/a` (`null` in JSON) because there is no spread
  to compare with. How long a test took is exempt. Save a new baseline to include `memtester_error`.
- **The installed `cbench` command printed nothing.** `/usr/bin/cbench` ran
  `python3 -m cbench.cli.main`, a module with no `__main__` guard, so every package exited 0 without
  running the CLI. It runs `python3 -m cbench` now, and the test suite runs the wrapper's target.
- **Silent wrong numbers in the fio parser.** p99 latency was never converted from the unit of its
  own `clat percentiles (<unit>)` block: a msec run reported p99 12 "us" beside an average of
  5200 us. `BW=800B/s` was read as 800 MiB/s and `1TiB/s` as 1 MiB/s. Both are converted, and
  an unrecognised unit is `ERROR(FIO)` instead of a guess.
- **A gpfsperf job with one failed operation was `PASSED`** with the others' results. It is
  `ERROR(INCOMPLETE)` and names the missing operation.
- **`query --since D --until D` always returned nothing:** a date-only `--until` excluded its
  own day.
- **`parse` per-node comparison ranked CPU percentages** as "higher is better", flagging a node
  for doing more work and never flagging high I/O wait. They are context, not compared.
- **Release pipeline:**
  - The RPM signature was invisible to rpm 4.x (EL8, EL9), and the signing macro broke on
    rpm 6 ("no command supplied"), so the signing job failed.
  - The native RPM required `/venv/bin/python3` (a pip console script's shebang) and could
    not be installed.
  - The bundled packages were built on Python 3.12 and carried `click` 8.2+ (needs 3.10) and a
    compiled `rpds-py`, so they failed with a `SyntaxError` on Python 3.9 and with
    `No module named 'rpds.rpds'` on any other Python. They are built on 3.9 with
    `jsonschema<4.18` and smoke-tested on 3.9 and 3.13.
  - Pruning old releases deleted their git tags (`--cleanup-tag`). Tags are kept.
  - CI change detection piped `echo` into `grep -q`; under pipefail that can read as "no match" and
    skip every check while `ci-ok` passes.
- **Man pages:** every page's footer showed `None` for the version (`gen_manpages.py` never
  passed one), and 28 of 33 NAME lines were cut at 45 characters with "...". Pages now carry
  the package version and each command's full first sentence. Click's `\b` no-rewrap marker
  is kept out of them.
- **Package builds fail instead of shipping something broken:**
  - The RPM spec and `debian/rules` stop with an error when the man pages haven't been
    generated (`make man`). They used to warn and build a package without them.
  - `make native-deb` fails when `dpkg-buildpackage` produced no `.deb`. It used to print
    "Built DEB" anyway.
  - `debian/rules` no longer runs `pytest ... 2>/dev/null || true`, which could never fail;
    the suite runs in CI before packages are built.
- `cbench build update` fails when `git rev-parse HEAD` does in a source checkout. Two
  failed lookups compared equal and reported "Already up to date".
- **gen-jobs refuses node names that aren't plain host names** for per-node jobs (from
  `--nodelist`, the facts file, or the MCP `gen_jobs` tool). Each name is written into the
  job script (`NODE="..."`) and Slurm's `-w`, so one with shell syntax would have run as
  part of the job.
- The MCP server passes option values to the CLI as `--flag=value`, so a value that looks
  like an option (`--dry-run`) can't be taken for one.
- `cbench query --limit` (and the MCP `query_results` tool) limited metric rows, not runs: with 20 metrics per run, `--limit 20` returned one run. The limit now counts runs, each with all its metrics.
- **`cbench snb`'s NPB test failed on SMT nodes and reported only one suite.**
  - It ran `mpirun -np <logical CPUs>`, which Open MPI 4 refuses when there are fewer
    cores than hardware threads.
  - Its output parser expected one dash in `NAS Parallel Benchmarks … - EP Benchmark`,
    while NPB 3.4 prints `--`, so EP and CG were stored under one key and CG overwrote
    EP.
  - snb's MPI tests (npb, mpistreams) now default to the physical core count
    (`--numcores` overrides), and NPB CG runs at the largest power of two that fits.
  - The report and stored results now keep `ep_mops` and `cg_mops` separately.
  - Validated on zimabg1 (4 cores / 8 threads): EP 363.6 and CG 3,265.4 Mop/s with no
    `--numcores`.
- **The NPB builder couldn't build the Fortran suites or install anything.**
  - Its hand-written `config/make.def` set `MPIF77`, but NPB 3.4 uses `MPIFC` (so BT,
    CG, EP, FT, LU, MG and SP had no compiler), and it had no `BINDIR`.
  - It looked for `EP.B.x`, but NPB 3.4 builds `ep.B.x`.
  - `make.def` is now generated from NPB's own `make.def.template`, with only the
    compiler and flag lines overridden, and the lowercase binaries are installed.
  - `cbench snb` finds NPB binaries in either case.
  - Validated on zimabg1: all 8 suites built; EP and CG class B ran with verification
    SUCCESSFUL.
- **OSU latency was wrong with OSU 7.x.** The parser reported the 0-byte latency
  (like the Perl parser), but OSU 7.x starts its table at 1 byte, so it fell back to the
  largest message's latency (35,889 µs instead of 44.04 µs on zimabg). It now reports
  the smallest message size measured.
- **A job whose MPI launches all failed looked "not started".** Found on zimabg1/2,
  where firewalld blocked Open MPI's remote daemons:
  - A gpfsperf(-mpi) job that reaches its end line without any result is now
    `ERROR(NO RESULTS)`.
  - The Open MPI parse filter now matches "ORTE/PRTE was unable to reliably start one
    or more daemons".
  - Filter hits now turn a NOTSTARTED result into `FILTER_ERROR`, as they already did
    for PASSED. A parser's own error keeps its status, with the filter hits appended to
    `status_detail`.
- **A killed IO job left its data on the target**, so later jobs' space preflights
  found less free space. IO job scripts now create their data dirs with
  `cbench_scratch_dir` (in `common_header.in`), and an `EXIT` trap removes them on a
  normal end, `exit`, or SIGINT/SIGTERM/SIGHUP (scheduler time limit, `scancel`,
  Ctrl-C), first stopping background instances such as bonnie++. SIGKILL can't be
  trapped. Covers fio, iozone, bonnie++, mdtest, gpfsperf, io500, the IOR jobs,
  miranda and fileop.
- **Open MPI 5 jobs failed to launch:** gen-jobs' `openmpi` launcher called `orterun`,
  which Open MPI 5 removed. The job script now picks the launcher on the compute node:
  `orterun` when present (Open MPI 4.x and earlier), else `mpirun`, with a
  `CBENCH CAVEAT` if that `mpirun` isn't Open MPI's. `CBENCH_OMPI_RUN` in the
  environment, or `joblaunch_cmd` in cluster.yaml, overrides it. Processes per node
  are now set with `--map-by ppr:N:node` instead of `-npernode` (deprecated in 5).
  The Open MPI parse filters also match `mpirun`/`prterun` "noticed that … rank" and
  "killing job" messages. The `skeleton_*` templates quote the launch command, which
  was assigned unquoted.
- **Parsers claimed testset names, and some clashed.** `imb`, `mpibench`, `osu` and
  `routecheck` also registered `bandwidth`, `latency`, `collective`, `shakedown`,
  `mpisanity` or `mpioverhead`; `collective`, `mpisanity` and `mpioverhead` were each
  claimed twice, so the last import won. Lookups use the benchmark part of the job
  name, never the testset, so those entries are removed (`mpioverhead` stays with the
  mpioverhead parser), and a second claim on a parser name now fails at import.
- **Rebuilding a tarball-based benchmark failed with `Permission denied`** (seen with
  iozone, whose tarball has read-only files): the source was re-extracted over the
  previous tree on every build.
  - An already-extracted tree is now reused.
  - `--force` removes it first, read-only files included.
  - Extraction uses Python's `filter="data"` where available.
- **The io500 parser never matched current IO500 output.** IO500 prints `[SCORE ]` and
  `kiops`, so every real run parsed as `ERROR(INCOMPLETE)`. It now reads both
  formats and records IO500's `[INVALID]` flag, for example when the stonewall is
  under 300 s.
- **`start-jobs --interactive` ran the batch scripts.** It looked for scripts with the
  scheduler's extension (e.g. `.slurm`) instead of the `.sh` interactive scripts
  that gen-jobs writes.
- **`cbench parse` / `rm-failed` read an arbitrary output file** when a job directory
  held more than one `*.o*` (re-runs, stray files). They now use the newest run's
  stdout and its matching `.e<id>` stderr.
- **An unfinished gen-jobs fio job parsed as PASSED** from partial output. The job
  now prints an end line, and output without it is `ERROR(STARTED)`.
- **fio average latency was never parsed** from fio 3.x output, which prints
  `clat` fields as min/max/avg/stdev instead of min/avg/stdev/max. Affects
  `snb` fio and the `fio` parser.
- **`cbench snb` fio could fill its target.** The O_DIRECT path wrote
  1 GiB × (numjobs + 1) with no free-space check, and the buffered path's
  sequential file stayed on disk during the random run, beyond the space it was
  sized for. fio now empties the target between runs, and an O_DIRECT target that
  cannot hold numjobs × 1 GiB in 90% of its free space is skipped with a warning
  and stored as a `NOTICE` result explaining why.
- **Linpack and HPCC jobs from `gen-jobs` could not run**: no HPL.dat/hpccinf.txt
  was generated, and the binary path was doubled (`<bin>//<bin>/xhpl`; `xhpl2` and
  `xhplintel` rendered as an empty name).
- **IO jobs were not parsed.** `cbench parse` looked parsers up by exact benchmark
  name, so `ior1mNtoN`/`ior1mNto1` jobs came back `NO_PARSER`. Parsers now carry
  the Perl `alias_spec` patterns (IOR, NPB, xhpl, OSU, IMB, mpibench, hpccg,
  graph500, lammps, sweep3d, irs, trilinos), matched against the whole name.
- **IOR and mdtest parsers failed on current hpc/ior output** (IOR 3.1+ prints
  `Began`/`Finished` instead of `Run began`/`Run finished`; mdtest prints a
  `SUMMARY rate` table without colons), reporting `ERROR(NOTSTARTED)` /
  `ERROR(STARTED)` for successful runs.
- **bonnie++ parser rewritten for the 1.9x/2.x CSV layout** (older 1.03 rows still
  parse). A single `+++++` (too fast to measure) field no longer discards the
  whole row; that operation is left out of the aggregate and named in
  `status_detail`. File create/stat/delete rates are reported as `/s`, not `K/s`.
- pdsh-style hostlists with more than one bracket group (e.g. `n[1-3],m[5-6]`,
  as returned by `sinfo`) were expanded incorrectly by `nodehwtest`; hostlist
  handling now lives in `cbench.hostlist`.

### Changed
- **New pre-commit hooks:** bandit, shellcheck (the packaged wrapper) and actionlint, so
  commits get the checks CI runs. CI's ruff and bandit are now pinned to the hook versions
  (`ruff==0.16.10`, `bandit==1.9.4`); CI used to install whatever was newest.
- **CI is now one required gate, `CI / ci-ok`.**
  - `ci.yml` runs on every pull request. It calls the test, security and
    package-build workflows only when the files they cover changed, and `ci-ok`
    passes when everything it ran passed or was skipped. Docs-only PRs used to report
    no checks at all.
  - Feature-branch pushes no longer run CI twice; pushes to `v2.0`/`main` still run
    the workflows directly.
  - The package build jobs moved into `package-build.yml`, so pull requests can build
    packages without the release job's write token.
- **NPB builder updated to 3.4.4** from 3.4.2. 3.4.4 is NASA's bug-fix release (LU VEC
  free_space, MPI-2 functions in BT-IO, DT uninitialized variables, CG optimization).
- **OSU micro-benchmarks builder updated to 7.5.2** from 7.3. Same configure/make
  layout; all 63 MPI benchmarks build and install.
- **iozone builder updated to 3.511** (`iozone3_511.tgz`, iozone.org's current
  "Latest"/"Stable" tarball) from 3.506. Same `src/current` layout. On a host without
  internet, put the tarball in `<srcdir>/iozone/` and the builder uses it instead of
  downloading.
- **fio metadata jobs share one file set.** md_stat and md_delete now act on the files
  md_create made (`--filename_format=md.$jobnum.$filenum` plus `--create_on_open=1`),
  in both `snb` and gen-jobs. Before, each wrote out its own files before its timed
  phase, which doubled the setup and meant stat and delete never touched the created
  files. The target is no longer emptied between the three.
- `FioParser` reports a failed fio job (`fio: pid=.., err=..`, e.g. md_stat with no
  files to stat) as `ERROR(FIO)`, with the error in `status_detail` and whatever did
  parse kept. It used to be PASSED with that job's metrics missing.
- **Failures that used to pass silently now stop with an error:**
  - `start-jobs`: a failed batch submission (submit command exits nonzero, or can't
    be run) raises an error instead of counting as submitted.
  - `start-jobs --interactive`: jobs that exit nonzero are listed at the end and the
    command exits 1. The remaining jobs still run.
  - Throttled mode (`--throttledbatch`):
    - Slurm/Torque: a failed queue query (`squeue`/`qstat`) is an error. It used to
      report 0 jobs, which made throttling submit everything at once.
    - LSF: refuses with an error, since its queue query isn't implemented and
      used to report 0.
  - `nodehwtest parse`: a crashing hw_test parser is an error instead of a warning
    that silently dropped that module's results.
  - `nodehwtest start-jobs --remote`: a nonzero pdsh exit makes the command fail.
  - Every generated job script stops with a `CBENCH NOTICE` if it can't `cd` into its
    job directory, instead of running there.
  - `snb` warns when `io_threads_basis: physical` falls back to logical CPUs.
- **Random (IOPS) tests use 4k transfers everywhere.** fio's random job already did;
  now iozone's random read/write and gpfsperf's `read rand`/`write rand` do too.
  - Before, both used the profile's sequential size (4m–16m), which measured
    large-block random bandwidth rather than IOPS.
  - iozone now runs twice: throughput at the profile's record size, then random
    read/write at `-r 4k`.
  - gpfsperf's random ops move IO threads × 256 MiB at random offsets across the
    full 2×-RAM file.
- **IOR `io_ior*` transfer size follows the IO profile.** It was a fixed `-t 128m`; it's now
  the profile's block size, which is `-t 8m` on parallel filesystems with the default
  `auto`. `-b` rounds up to a multiple of it, and `iosanity` keeps `-t 1m`. IOR results
  aren't directly comparable with runs at `-t 128m`.
- **`fio_profile` / `fio_seq_bs` renamed to `io_profile` / `io_seq_bs`**, and snb's
  `--fio-profile` to `--io-profile`, since the setting now drives iozone, gpfsperf and
  IOR as well. The old names still work: cluster.yaml prints a deprecation warning,
  and setting both is an error.
- **The gpfsperf parser handles several operations in one output.** When there's more
  than one, metrics are prefixed `<op>_<pattern>_` (for example `read_rand_iops`).
  Before, each operation overwrote the last. A single operation keeps the old names.
- **fio jobs and bonnie instances now follow the IO thread rule.** fio previously used at
  most 16 jobs and bonnie always ran 3 instances; both now use every CPU unless
  `io_threads_max` is set. bonnie's per-instance `-s`/`-r` shrink to match, so the total
  stays 2× RAM, and results on nodes with other than 3 CPUs aren't comparable with
  earlier runs.
- **Single-node IO jobs (fio, bonnie, iozone, gpfsperf) are generated once, at their real
  concurrency:** `<bench>-<T>ppn-<T>` on one node, where T is the IO thread count, for
  example `fio-local-4ppn-4`.
  - Before, fio and bonnie jobs were named `…-1ppn-1`, and the batch script asked the
    scheduler for 1 task, which can confine a multi-threaded run to one core.
  - bonnie was previously generated once per ppn × size.
- **snb fio metrics renamed and corrected.** The old `read_iops`/`write_iops` were
  the *sequential* job's IOPS from its first job block, and the bandwidth came from
  the last run. Results are now reported per job: `seq_{read,write}_bw_MiB_s`,
  `rand_{read,write}_{iops,bw_MiB_s,lat_avg_us,lat_p99_us}` (all random jobs
  aggregated), plus `create_ops`/`stat_ops`/`delete_ops`. Old snb fio results are
  not comparable.
- **snb fio runs are time-capped** at `fio_runtime_s` (default 300 s) per data job
  instead of running to completion, and O_DIRECT files are 256 MiB per job, down from 1 GiB. The sequential job now uses the profile block
  size: 4m on local filesystems and 8m on parallel ones, where it was 1m.
- **RPM and DEB packages now recommend Open MPI** (RPM `Recommends: openmpi-devel`;
  DEB `Recommends: openmpi-bin, libopenmpi-dev`), needed to build and run the MPI
  benchmarks (IOR, mdtest, IMB, OSU, HPL, …). It is a weak dependency: installed
  by default, but sites on another MPI can skip it (`--setopt=install_weak_deps=False`
  / `--no-install-recommends`). Both formats also recommend `environment-modules`
  for the `module` command (Lmod sites already have one; a conflicting weak
  dependency is skipped, not fatal). On RHEL, Open MPI installs outside PATH: use
  `module load mpi/openmpi-x86_64` or add `/usr/lib64/openmpi/bin` to PATH.
- **`gen-jobs` for the `linpack`, `hpcc` and `shakedown` testsets now needs a memory
  source** too (same rule as IO below), since HPL N is sized from node memory.
- **`gen-jobs` for the `io` and `iometadata` testsets now needs a memory source**:
  `--nodefacts` (from `cbench nodecheck`) or `memory_per_node_mb` set explicitly in
  cluster.yaml. The built-in default is no longer used to size IO jobs.
- **bonnie++ writes 2× RAM in aggregate instead of ~6×.** It previously relied on
  bonnie++'s own per-process default (2× detected RAM) times 3 concurrent
  instances; results are not directly comparable with older runs.
- **IOR `io_ior*` block size now scales with node memory** (was a fixed 1024m), so
  runs on large-memory nodes write more and take longer.
- **HPL N from `compute_n` / `find-n` is about 2% smaller**: N is now a true floor.
  The Perl `compute_N` inflated N by 2%; this intentionally diverges from it.
- Metadata testsets (`iometadata`) generated with node facts use the measured CPU
  count as the top ppn level and skip ppn levels above it.
- **`fio` is no longer part of the default `cbench snb run` suite** — it is now
  opt-in via `--tests` and, when selected, **requires** `--fs-target`. Existing
  invocations that relied on fio running by default must add `fio` to `--tests`
  and supply `--fs-target`. The rest of the suite is unaffected.

---

## [2.0.0] — 2026-07-03

### Python toolchain (new)

Version 2.0 adds a modern Python toolchain (`cbench/python/`) alongside the
original Perl scripts, which remain intact and fully functional.
Install with `pip install -e cbench/python/` to get the `cbench` CLI.

#### New commands

| Command | Description |
|---|---|
| `cbench build run/all/list/check/update` | Download, compile, and cache benchmark software |
| `cbench gen-jobs` | Generate batch job scripts from cluster config and templates |
| `cbench start-jobs` | Submit jobs to SLURM, PBS, LSF, Moab, or run locally |
| `cbench parse` | Parse benchmark stdout into a SQLite DB and JSON |
| `cbench query` | Query results by benchmark, cluster, status, date range; trend analysis |
| `cbench snb run/report/store/compare` | Single-node benchmark suite (no scheduler required) |
| `cbench nodehwtest gen-jobs/start-jobs/parse` | Per-node hardware qualification |
| `cbench serve` | Flask web dashboard with Prometheus `/metrics` endpoint |
| `cbench diag` | Scan output files for known error patterns using parse filters |
| `cbench utils run-sizes/find-pq/find-n/npb-procs` | HPC sizing utilities |
| `cbench make-skel` | Generate skeleton job script templates |
| `cbench rm-failed` | Remove ERROR job directories |

#### Benchmark builders (15 total)

`cbench build run <name>` downloads source and compiles:
`stream`, `imb` (Intel MPI Benchmarks), `osu` (OSU MPI Micro-Benchmarks),
`ior` (IOR + mdtest), `hpl` (HPL Linpack), `hpcc` (HPC Challenge),
`npb` (NAS Parallel Benchmarks), `amg` (LLNL AMG), `hpccg` (Mantevo HPCCG),
`mpibench`, `mpigraph`, `graph500`, `bonnie`, `iozone`, `fio`.

`cbench build update` pulls upstream changes and rebuilds only if HEAD changed.
Build results are cached in `<prefix>/build.lock` keyed by source URL and
compiler config hash — unchanged builds are skipped on subsequent runs.

#### Benchmark output parsers

Python ports of all 31 Perl output parsing modules plus new additions:
`xhpl`, `xhpl2`, `hpcc`, `imb`, `npb`, `ior`, `io`, `iosanity`, `osu`,
`mpioverhead`, `amg`, `beff`, `bonnie`, `com`, `graph500`, `hpccg`,
`irs`, `lammps`, `mdtest`, `miranda`, `mpibench`, `mpigraph`, `phdmesh`,
`rotate`, `rotlat`, `routecheck`, `sppm`, `sqmr`, `stress`, `longstress`,
`sweep3d`, `trilinos`, `fileop`, `laten`, `fio`, `io500`, `elbencho`,
`gpfsperf`, `mlperf` (training + inference).

Auto-registration via `__init_subclass__` — new parsers self-register by
setting `names = [...]` on a `BenchmarkParser` subclass.

#### Results database

SQLite DB at `$CBENCHTEST/cbench_results.db`:
- WAL mode, FK cascade deletes, idempotent `INSERT OR REPLACE` on
  `(cluster, testset, ident, jobname, benchmark)` — re-parsing overwrites
  rather than duplicating rows.
- `cbench query --trend` — per-ident metric averages in chronological order
  with Δ% column.
- `cbench query --output csv/json/prometheus` — flexible export formats.
- `cbench query --aggregate` — mean/min/max per benchmark+metric.

#### Web dashboard (`cbench serve`)

Optional Flask app (`pip install "cbench[web]"`):
- Dark-themed single-page dashboard with summary cards, filterable results
  table (auto-refreshes every 30 s), and Chart.js metric trend chart.
- `/metrics` Prometheus text exposition endpoint for scraping.
- `--no-cdn` / `--assets-dir` for air-gapped HPC clusters.
- All DB-sourced values HTML-escaped before `innerHTML` assignment (XSS prevention).
- Prometheus label values escaped per the text format spec.

#### Single-node benchmarks (`cbench snb`)

Runs stream, cachebench, dgemm, mpistreams, linpack, npb, fio, hpcc directly
without a job scheduler. Results stored to the shared SQLite DB.

- `cbench snb run --remote NODE` dispatches via ssh/pdsh to a remote node
  (shared filesystem required); `--remote-cbench PATH` sets the binary path.
- `cbench snb compare --ident X --baseline Y` flags regressions beyond a
  configurable threshold.

#### Configuration

`cluster.yaml` replaces the Perl `cluster.def` for the Python toolchain
(Perl tools continue reading `cluster.def` unchanged). Full JSON Schema
validation with enum guards, range checks, and walltime pattern validation.
`$CBENCHCLUSTER` env var selects a named cluster section.

#### Schedulers and launchers

Batch: SLURM, Torque/PBS, PBS Pro, LSF, Moab, Cray CLE Torque,
`local` (runs scripts directly with `bash` — no scheduler required).

MPI launchers: OpenMPI (`orterun`), mpiexec, SLURM (`srun`), yod, ALPS (`aprun`).

#### Security hardening

- XSS: dashboard JS `esc()` helper escapes all DB-sourced `innerHTML` values.
- Prometheus: `_prom_label()` escapes `"` and `\n` in label values.
- Tarball downloads: zip-slip guard validates every member path before `extractall`.
- `cluster_name` restricted to `[A-Za-z0-9_-]+` by JSON Schema.
- `--remote`/`--node` hostname arguments reject `/`, `\\`, `..`, and spaces.
- HTTPS enforced for iozone download (was HTTP).

#### CI

GitHub Actions on Python 3.9–3.12; `pytest --cov-fail-under=80` coverage gate;
`.coverage` artifact uploaded on the Python 3.12 run.
RPM and DEB packages built and attached to GitHub Releases automatically.

---

## [1.3.0] — 2013

Original Perl toolchain release. See [`cbench/CHANGES`](cbench/CHANGES) for details.
