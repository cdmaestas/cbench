"""Cbench nodehwtest CLI subcommands.

Subcommands:
  gen-jobs    -- write nodelist file for a test identifier
  start-jobs  -- submit per-node batch scripts or run via pdsh
  run         -- run the tests on this node (what start-jobs starts on each one)
  parse       -- parse the run files and report outliers
"""

from __future__ import annotations

import os
import random
import re
import shlex
import socket
import statistics
import subprocess
import sys
from pathlib import Path

import click
from rich.console import Console
from rich.table import Table

from cbench import hw_run
from cbench.config import config_path, load_config
from cbench.db import ParseResult as DBResult, ResultsDB
from cbench.hw_tests import REGISTRY, get_hw_test

console = Console()

CBENCH_MARK = hw_run.CBENCH_MARK

# How long a test took, not how the node did. These come in steps of a second or
# more, so the baseline nodes often agree exactly and a healthy node does not.
_DURATION_METRICS = {f"{name}_elapsed" for name in REGISTRY} | {
    "memtester_elapsed_minutes",
    "stress_cpu_minutes",
    "stress_disk_minutes",
}


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _testset_path(cbenchtest: str) -> Path:
    return Path(cbenchtest) / "nodehwtest"


def _ident_path(cbenchtest: str, ident: str) -> Path:
    base = _testset_path(cbenchtest)
    resolved = (base / ident).resolve()
    if not resolved.is_relative_to(base.resolve()):
        raise click.UsageError(
            f"Path traversal detected: ident '{ident}' escapes nodehwtest directory"
        )
    return resolved


def _parse_run_file(path: Path) -> tuple[dict[str, list[float]], dict[str, str], list[float]]:
    """Parse a single *.node_hw_test.run#### file.

    Returns:
        numeric  — {metric_key: [values]}
        strings  — {metric_key: value}
        elapsed  — [elapsed_minutes_per_module]
    """
    lines = path.read_text(errors="replace").splitlines()
    numeric: dict[str, list[float]] = {}
    strings: dict[str, str] = {}
    elapsed_times: list[float] = []

    in_header = True
    linegrab = False
    buf: list[str] = []
    silent: list[str] = []  # modules that wrote nothing before the next mark
    waiting = ""  # the module whose first line of output is still to come
    current_module = ""
    timed_module = ""  # the module that was starting at the last timestamp
    last_elapsed = 0.0
    timestamp_count = 0

    for line in lines:
        if CBENCH_MARK in line:
            in_header = False

            if linegrab:
                # end of a section — dispatch to hw_test parser
                _dispatch(current_module, buf, numeric, strings)
                linegrab = False
                buf = []

            if waiting and "TIMESTAMP" not in line:
                silent.append(waiting)
                waiting = ""

            if "ITERATION" in line:
                pass  # iteration markers just delimit runs

            elif "MODULE" in line:
                m = re.search(r"MODULE\s+(\S+)", line)
                if m:
                    current_module = waiting = m.group(1)

            elif "TIMESTAMP" in line:
                m = re.search(r"elapsed=([\d.]+)\s+min", line)
                if m:
                    this_elapsed = float(m.group(1))
                    delta = this_elapsed - last_elapsed
                    last_elapsed = this_elapsed
                    timestamp_count += 1
                    if timestamp_count > 1:
                        elapsed_times.append(delta)
                        if timed_module:
                            numeric.setdefault(f"{timed_module}_elapsed", []).append(delta)
                    timed_module = current_module

        elif in_header:
            continue
        else:
            if not linegrab:
                linegrab = True
                waiting = ""
            buf.append(line)

    # flush last section
    if linegrab and buf:
        _dispatch(current_module, buf, numeric, strings)
    if waiting:
        silent.append(waiting)

    # Say so for a test that has a flag for not finishing. Not when every test was
    # silent, as in a --dryrun: such a file has no measurements, which is its own error.
    if strings or numeric.keys() - _DURATION_METRICS:
        for module in silent:
            hw = get_hw_test(module)
            flag = f"{module}_incomplete"
            if hw is not None and hw.parse([]).get(flag):
                numeric.setdefault(flag, []).append(1.0)

    return numeric, strings, elapsed_times


def _dispatch(
    module: str,
    buf: list[str],
    numeric: dict[str, list[float]],
    strings: dict[str, str],
) -> None:
    """Call the hw_test parser for *module* and accumulate results."""
    if not module:
        return
    hw = get_hw_test(module)
    if hw is None:
        return
    errors = [ln for ln in buf if ln.startswith(f"ERROR: {module}: ")]
    never_ran = any(hw_run.DID_NOT_RUN in ln for ln in errors)
    if never_ran and all(ln in errors or not ln.strip() for ln in buf):
        # Its parser would take the missing output for a failed test, or for zeros.
        numeric.setdefault(f"{module}_run_error", []).append(1.0)
        return
    try:
        data = hw.parse(buf)
    except Exception as exc:
        # A crashing parser is a bug, not messy input (parsers skip bad lines
        # themselves); dropping the module's results would hide it.
        raise AssertionError(f"hw_test parser '{module}' failed: {exc}") from exc
    if errors:
        data[f"{module}_run_error"] = 1
    for k, v in data.items():
        if isinstance(v, str):
            strings[k] = v
        else:
            try:
                numeric.setdefault(k, []).append(float(v))
            except (TypeError, ValueError):
                strings[k] = str(v)


# Target files hold four decimals, so a mean read back can be off by this much, and
# a stddev that reads 0.0000 can have been this large.
_TARGET_ROUNDING = 0.00015
# Where every target node agreed, ignore a drift below 0.1%: a kernel update moves
# MemTotal by a few kB. A lost DIMM or CPU is far larger.
_IDENTICAL_TOLERANCE = 0.001


def _finished(path: Path) -> bool:
    """node_hw_test ends every complete run with a FINISHED mark. A crash (say, a
    missing test binary) or an interrupt skips the tests that were still to come."""
    return f"{CBENCH_MARK} FINISHED" in path.read_text(errors="replace")


# What a nonzero pass/fail metric from a hw_test parser says about the node, worst
# first. npb_error means a kernel failed its verification, not that npb didn't run.
_FLAG_STATUS = (
    ("ERROR(FAILED VERIFICATION)", re.compile(r"_(fail|failed)$|^npb_error$")),
    ("ERROR(RUNTIME)", re.compile(r"_(error|notloaded|notworking)$")),
    ("ERROR(INCOMPLETE)", re.compile(r"_(incomplete|hung)$")),
)
_STATUS_ORDER = [status for status, _ in _FLAG_STATUS] + ["ERROR(NO RESULTS)"]


def _flag_problems(numeric: dict[str, list[float]]) -> list[tuple[str, str]]:
    """(status, metric) for every pass/fail metric that reports a problem."""
    problems = []
    for key, vals in sorted(numeric.items()):
        if any(v > 0 for v in vals):
            for status, pattern in _FLAG_STATUS:
                if pattern.search(key):
                    problems.append((status, key))
                    break
    return problems


def _node_status(problems: list[tuple[str, str]]) -> tuple[str, str]:
    """The status and status_detail to store: the worst problem, and all of them."""
    if not problems:
        return "PASSED", ""
    status = min((s for s, _ in problems), key=_STATUS_ORDER.index)
    return status, "; ".join(dict.fromkeys(detail for _, detail in problems))


def _report_bad_runs(unread: list[Path], unfinished: list[Path]) -> None:
    for f in unread:
        console.print(f"[red]ERROR: no measurements in {f.name}; its node was not checked[/red]")
    for f in unfinished:
        console.print(f"[red]ERROR: {f.name} did not finish; its later tests were not checked[/red]")


def _load_targets(target_file: Path) -> dict[str, dict[str, float]]:
    """Read a target values file → {key: {mean, max, min, stddev}}."""
    targets: dict[str, dict[str, float]] = {}
    if not target_file.exists():
        return targets
    for lineno, line in enumerate(target_file.read_text().splitlines(), start=1):
        if line.startswith("#") or not line.strip():
            continue
        parts = line.split(",")
        if len(parts) < 5:
            raise AssertionError(
                f"Corrupt target values file {target_file}:{lineno}: "
                f"expected >=5 comma-separated fields, got {len(parts)}: {line!r}"
            )
        key = parts[0].strip()
        try:
            targets[key] = {
                "mean": float(parts[1]),
                "max": float(parts[2]),
                "min": float(parts[3]),
                "stddev": float(parts[4]),
            }
        except ValueError as e:
            raise AssertionError(
                f"Corrupt target values file {target_file}:{lineno}: "
                f"non-numeric field in {line!r}: {e}"
            ) from e
    return targets


def _save_targets(
    target_file: Path,
    targets: dict[str, dict[str, float]],
    total_nodes: int,
    total_iterations: int,
) -> None:
    lines = [
        "# Cbench nodehwtest target value file",
        f"# Generated from {total_iterations} iterations across {total_nodes} nodes",
        "# Format: TESTNAME, MEAN, MAX, MIN, STDDEVIATION, SAMPLECOUNT",
    ]
    for k in sorted(targets):
        t = targets[k]
        lines.append(
            f"{k}, {t['mean']:.4f}, {t['max']:.4f}, {t['min']:.4f}, "
            f"{t['stddev']:.4f}, {int(t.get('count', 0))},"
        )
    target_file.write_text("\n".join(lines) + "\n")


# ---------------------------------------------------------------------------
# CLI group
# ---------------------------------------------------------------------------

@click.group("nodehwtest")
def nodehwtest_group() -> None:
    """Node hardware testing commands."""


# ---------------------------------------------------------------------------
# gen-jobs
# ---------------------------------------------------------------------------

@nodehwtest_group.command("gen-jobs")
@click.option("--nodelist", required=True, help="Pdsh-style node list, e.g. n[1-10]")
@click.option("--ident", default=None, help="Test identifier (default: <cluster>1)")
@click.option("--cbenchtest", default=None, envvar="CBENCHTEST")
@click.option("--config", default=None)
def gen_jobs(nodelist: str, ident: str | None, cbenchtest: str | None, config: str | None) -> None:
    """Create a nodehwtest identifier directory and record the node list."""
    cfg = load_config(config)
    cbenchtest = cbenchtest or os.environ.get("CBENCHTEST", ".")
    if ident is None:
        ident = f"{cfg.cluster_name}1"

    ident_dir = _ident_path(cbenchtest, ident)
    ident_dir.mkdir(parents=True, exist_ok=True)

    nodelist_file = ident_dir / "nodelist"
    nodelist_file.write_text(f"nodelist={nodelist}\n")

    console.print(f"[green]Created nodehwtest identifier '{ident}' at {ident_dir}[/green]")
    console.print(f"  Node list: {nodelist}")


# ---------------------------------------------------------------------------
# run
# ---------------------------------------------------------------------------

@nodehwtest_group.command("run")
@click.option("--ident", default=None, help="Test identifier (default: <cluster>1)")
@click.option("--class", "test_class", default=hw_run.DEFAULT_CLASS, show_default=True,
              help="Run the tests whose class matches this regex")
@click.option("--match", default=None, help="Run the tests whose name matches this regex, whatever their class")
@click.option("--exclude", default=None, help="Don't run tests whose name matches this regex")
@click.option("--iterations", type=click.IntRange(min=1), default=1, show_default=True)
@click.option("--burnin", is_flag=True, help="Repeat the tests until stopped")
@click.option("--random", "shuffle", is_flag=True, help="Run the tests in a random order")
@click.option("--small", is_flag=True, help="Shorter and smaller runs, for the tests that have one")
@click.option("--numcpus", type=click.IntRange(min=1), default=None, help="CPU cores to use (default: detected)")
@click.option("--maxmem", type=click.IntRange(min=1), default=None, metavar="MB",
              help="Memory to use (default: from what is free)")
@click.option("--memory-util-factors", default=None, metavar="F1,F2",
              help="Shares of memory for Linpack and HPCC (default: cluster.yaml memory_util_factors)")
@click.option("--binident", default=None, help="Use the test programs in $CBENCHTEST/bin.<BINIDENT>")
@click.option("--dump", is_flag=True, help="Write to stdout instead of a run file")
@click.option("--list", "list_tests", is_flag=True, help="List the selected tests and exit")
@click.option("--dry-run", is_flag=True, help="Write the run file without running the tests")
@click.option("--quiet", is_flag=True, help="Print errors only")
@click.option("--cbenchtest", default=None, envvar="CBENCHTEST")
@click.option("--config", default=None)
def run_cmd(
    ident: str | None,
    test_class: str,
    match: str | None,
    exclude: str | None,
    iterations: int,
    burnin: bool,
    shuffle: bool,
    small: bool,
    numcpus: int | None,
    maxmem: int | None,
    memory_util_factors: str | None,
    binident: str | None,
    dump: bool,
    list_tests: bool,
    dry_run: bool,
    quiet: bool,
    cbenchtest: str | None,
    config: str | None,
) -> None:
    """Run the hardware tests on this node.

    Writes <host>.node_hw_test.run<NNNN> in $CBENCHTEST/nodehwtest/<ident>/ for
    `parse` to read. A test that can't run here is recorded as an error and the others
    still run. Exits 1 if any test had a problem.
    """
    for option, pattern in (("--class", test_class), ("--match", match), ("--exclude", exclude)):
        try:
            re.compile(pattern or "")
        except re.error as e:
            raise click.UsageError(f"{option}: {pattern!r} is not a valid regex: {e}") from e
    tests = hw_run.select_tests(match, exclude, test_class)
    if not tests:
        raise click.UsageError("No hardware test matches. `--class . --list` shows them all.")
    if list_tests:
        for name in tests:
            click.echo(f"{name:<12} {REGISTRY[name].test_class}")
        return

    cfg = load_config(config)
    if memory_util_factors:
        try:
            cfg.memory_util_factors = [float(f) for f in memory_util_factors.split(",")]
        except ValueError as e:
            raise click.UsageError(f"--memory-util-factors: {e}") from e
        if not all(0 < f <= 1 for f in cfg.memory_util_factors):
            raise click.UsageError("--memory-util-factors must be above 0 and at most 1")
    if binident and not re.fullmatch(r"[A-Za-z0-9_.\-]+", binident):
        raise click.UsageError(f"--binident: {binident!r} is not a plain name")
    cbenchtest = cbenchtest or "."
    ident_dir = _ident_path(cbenchtest, ident or f"{cfg.cluster_name}1")

    selection = [f"Test Match: {match}" if match else f"Test Classes Run: {test_class}"]
    selection += [f"Test Exclude: {exclude}"] if exclude else []
    selection += ["DRY RUN"] if dry_run else []
    selection += ["BURN IN MODE"] if burnin else []
    selection += ["SMALL MODE"] if small else []

    def say(message: str) -> None:
        click.echo(message, err=True)

    path: Path | None = None
    number = 1
    if dump:
        out = sys.stdout
    else:
        out, path, number = hw_run.open_run_file(ident_dir, socket.gethostname())
    try:
        ctx = hw_run.HwRun(
            out, cfg, cbenchtest, testbin=f"bin.{binident}" if binident else "bin", small=small,
            numcpus=numcpus, maxmem_mb=maxmem, echo=say,
        )
        status = hw_run.run_tests(
            ctx, tests, run_id=number, selection=selection, iterations=None if burnin else iterations,
            shuffle=random.shuffle if shuffle else None, dry_run=dry_run,
            progress=(lambda _msg: None) if quiet else say,
        )
    finally:
        if path:
            out.close()
    if path and not quiet:
        say(f"Wrote {path}")
    if status:
        sys.exit(status)


# ---------------------------------------------------------------------------
# start-jobs
# ---------------------------------------------------------------------------

@nodehwtest_group.command("start-jobs")
@click.option("--ident", default=None)
@click.option("--nodelist", default=None, help="Override node list from ident dir")
@click.option("--remote", is_flag=True, help="Run via pdsh remote execution")
@click.option("--batch", is_flag=True, help="Submit per-node batch jobs")
@click.option("--nodebatch", is_flag=True, help="Alias for --batch")
@click.option("--batchargs", default="", help="Extra arguments for batch submission")
@click.option("--match", default=None, help="Only run modules matching this regex")
@click.option("--exclude", default=None, help="Exclude modules matching this regex")
@click.option("--class", "test_class", default=None, help="Run only tests of this class")
@click.option("--iterations", type=click.IntRange(min=1), default=None, help="Number of test iterations")
@click.option("--small", is_flag=True, help="Shorter and smaller runs, for the tests that have one")
@click.option("--maxmem", type=click.IntRange(min=1), default=None, metavar="MB",
              help="Memory to use on each node (default: from what is free)")
@click.option("--preamble", default=None, help="Shell command to run before the tests")
@click.option("--remote-cbench", default="cbench", show_default=True,
              help="Path to the cbench binary on the nodes")
@click.option("--perl", is_flag=True,
              help="Run the old Perl $CBENCHTEST/nodehwtest/node_hw_test instead (to compare)")
@click.option("--background", is_flag=True, help="Run remote execution in background")
@click.option("--ignore-nodes", default=None, help="Pdsh-style list of nodes to exclude")
@click.option("--cbenchtest", default=None, envvar="CBENCHTEST")
@click.option("--cbenchome", default=None, envvar="CBENCHOME")
@click.option("--config", default=None)
@click.option("--dry-run", is_flag=True)
def start_jobs(
    ident: str | None,
    nodelist: str | None,
    remote: bool,
    batch: bool,
    nodebatch: bool,
    batchargs: str,
    match: str | None,
    exclude: str | None,
    test_class: str | None,
    iterations: int | None,
    small: bool,
    maxmem: int | None,
    preamble: str | None,
    remote_cbench: str,
    perl: bool,
    background: bool,
    ignore_nodes: str | None,
    cbenchtest: str | None,
    cbenchome: str | None,
    config: str | None,
    dry_run: bool,
) -> None:
    """Start nodehwtest jobs via batch scheduler or remote (pdsh) execution."""
    if not (remote or batch or nodebatch):
        raise click.UsageError("One of --remote, --batch, or --nodebatch is required.")

    cfg = load_config(config)
    # the nodes start in another directory
    cbenchtest = os.path.abspath(cbenchtest or os.environ.get("CBENCHTEST", "."))
    cbenchome = cbenchome or os.environ.get("CBENCHOME", ".")
    if ident is None:
        ident = f"{cfg.cluster_name}1"

    ident_dir = _ident_path(cbenchtest, ident)
    ident_dir.mkdir(parents=True, exist_ok=True)

    # resolve node list
    nodes: list[str] = []
    if nodelist:
        nodes = _expand_pdsh(nodelist)
    else:
        nodelist_file = ident_dir / "nodelist"
        if nodelist_file.exists():
            for line in nodelist_file.read_text().splitlines():
                m = re.match(r"nodelist=(.+)", line.strip())
                if m:
                    nodes = _expand_pdsh(m.group(1))
        if not nodes:
            raise click.UsageError(f"No node list found in {nodelist_file}. Use --nodelist.")

    # apply ignore list
    if ignore_nodes:
        ignore_set = set(_expand_pdsh(ignore_nodes))
        nodes = [n for n in nodes if n not in ignore_set]

    console.print(f"Starting nodehwtest jobs for identifier '{ident}' on {len(nodes)} nodes")

    if perl:
        argv = [f"{cbenchtest}/nodehwtest/node_hw_test"]
    else:
        argv = [remote_cbench, "nodehwtest", "run"]
        cluster_yaml = config_path(config)
        if cluster_yaml:
            argv += ["--config", os.path.abspath(cluster_yaml)]
    argv += ["--ident", ident]
    for option, value in (("--match", match), ("--exclude", exclude), ("--class", test_class),
                          ("--iterations", iterations), ("--maxmem", maxmem)):
        if value:
            argv += [option, str(value)]
    if small:
        argv.append("--small")
    node_hw_test_cmd = " ".join(shlex.quote(a) for a in argv)

    if preamble:
        # preamble is user-supplied shell code; quote the hw_test invocation
        # but leave preamble verbatim as it is intentional shell logic
        node_hw_test_cmd = f"{preamble} ; {node_hw_test_cmd}"

    submitted = 0

    if batch or nodebatch:
        # Generate and submit one batch script per node
        for node in sorted(nodes):
            jobname = f"nodehwtest-{node}"
            script = _build_batch_script(cfg, node, jobname, node_hw_test_cmd, ident, cbenchtest)
            script_path = ident_dir / f"nhwt-{node}.{cfg.batch_method}"
            if not dry_run:
                script_path.write_text(script)
                batch_exe = cfg.batch_cmd or _default_batch_cmd(cfg)
                cmd_parts = shlex.split(batch_exe)
                if batchargs:
                    cmd_parts += shlex.split(batchargs)
                cmd_parts.append(str(script_path))
                try:
                    result = subprocess.run(cmd_parts, shell=False, check=False)
                except OSError as e:
                    raise AssertionError(
                        f"Failed to invoke batch submit command "
                        f"{' '.join(cmd_parts)!r} for node {node}: {e}"
                    ) from e
                if result.returncode != 0:
                    raise AssertionError(
                        f"Batch submit for node {node} exited "
                        f"{result.returncode}: {' '.join(cmd_parts)}"
                    )
            else:
                console.print(f"  [dim]Would submit: {script_path}[/dim]")
            submitted += 1

        action = "Would submit" if dry_run else "Submitted"
        console.print(f"[green]{action} {submitted} nodehwtest batch jobs[/green]")

    elif remote:
        # Run via pdsh. No local shell is involved (argv list, shell=False);
        # the remote command string is still shell-parsed by the remote side,
        # so env var values are shell-quoted.
        env_prefix = (
            f"export CBENCHOME={shlex.quote(cbenchome)}; "
            f"export CBENCHTEST={shlex.quote(cbenchtest)};"
        )
        # -S: without it pdsh exits 0 whatever happened on the nodes
        argv = ["pdsh", "-S", "-w", ",".join(sorted(nodes)), f"{env_prefix} {node_hw_test_cmd}"]
        if dry_run:
            console.print(f"[dim]Would run: {' '.join(shlex.quote(a) for a in argv)}[/dim]")
        else:
            if background:
                subprocess.Popen(argv)
                console.print(f"[green]Backgrounded remote execution on {len(nodes)} nodes[/green]")
            else:
                result = subprocess.run(argv)
                if result.returncode != 0:
                    raise click.ClickException(
                        f"remote pdsh command exited {result.returncode} "
                        f"(one or more of {len(nodes)} nodes failed)")


def _expand_pdsh(spec: str) -> list[str]:
    """Expand a pdsh-style node list like n[1-3,5],m[01-02] (see cbench.hostlist)."""
    from cbench.hostlist import expand
    return expand(spec)


def _default_batch_cmd(cfg) -> str:
    return {"slurm": "sbatch", "torque": "qsub", "lsf": "bsub"}.get(cfg.batch_method, "sbatch")


def _build_batch_script(cfg, node: str, jobname: str, nodecmd: str, ident: str, cbenchtest: str) -> str:
    method = cfg.batch_method
    lines = ["#!/bin/bash"]
    if method == "slurm":
        lines += [
            f"#SBATCH --job-name={jobname}",
            f"#SBATCH -w {node}",
            "#SBATCH --nodes=1",
            f"#SBATCH --time={cfg.default_walltime}",
        ]
    elif method in ("torque", "pbspro"):
        lines += [
            f"#PBS -N {jobname}",
            f"#PBS -l nodes={node}:ppn={cfg.procs_per_node}",
            f"#PBS -l walltime={cfg.default_walltime}",
        ]
    elif method == "lsf":
        lines += [
            f"#BSUB -J {jobname}",
            f"#BSUB -m {node}",
            f"#BSUB -W {cfg.default_walltime}",
        ]
    lines += [
        "",
        f"export CBENCHTEST={shlex.quote(cbenchtest)}",
        f"export CBENCHOME={shlex.quote(cbenchtest)}",
        "",
        nodecmd,
    ]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# parse
# ---------------------------------------------------------------------------

@nodehwtest_group.command("parse")
@click.option("--ident", default=None)
@click.option("--characterize", is_flag=True, help="Compute statistical targets from parsed data")
@click.option("--save-targets", default=None, metavar="FILE", help="Save characterized targets to file")
@click.option("--load-targets", default=None, metavar="FILE", help="Load target values from file")
@click.option("--lastnruns", default=1, show_default=True, help="Parse the last N runs per node")
@click.option("--only-run", default=None, type=int, help="Parse only run number N")
@click.option("--match", default=None, help="Only parse nodes matching this regex")
@click.option("--class", "test_class", default=None, help="Only analyze tests of this class")
@click.option("--no-errors", is_flag=True, help="Skip outlier reporting")
@click.option("--iteration-analyze", is_flag=True, help="Report per-node iteration counts")
@click.option("--output", default="table", type=click.Choice(["table", "json"]))
@click.option("--store", is_flag=True, help="Store parsed results to cbench_results.db")
@click.option("--cbenchtest", default=None, envvar="CBENCHTEST")
@click.option("--config", default=None)
def parse_cmd(
    ident: str | None,
    characterize: bool,
    save_targets: str | None,
    load_targets: str | None,
    lastnruns: int,
    only_run: int | None,
    match: str | None,
    test_class: str | None,
    no_errors: bool,
    iteration_analyze: bool,
    output: str,
    store: bool,
    cbenchtest: str | None,
    config: str | None,
) -> None:
    """Parse nodehwtest output files and report statistical outliers."""
    cfg = load_config(config)
    cbenchtest = cbenchtest or os.environ.get("CBENCHTEST", ".")
    if ident is None:
        ident = f"{cfg.cluster_name}1"

    ident_dir = _ident_path(cbenchtest, ident)
    if not ident_dir.exists():
        console.print(f"[red]Identifier directory not found: {ident_dir}[/red]")
        raise SystemExit(1)

    console.print("[green]Cbench nodehwtest output parser[/green]")
    console.print(f"  Parsing identifier: {ident}")
    if characterize:
        console.print("  Running CHARACTERIZE mode")

    # -- collect all run files --
    # file naming: <node>.node_hw_test.run<NNNN>
    run_file_re = re.compile(r"^(.+)\.node_hw_test\.run(\d+)$")

    # node → {run_id: Path}
    node_runs: dict[str, dict[int, Path]] = {}
    for f in ident_dir.iterdir():
        m = run_file_re.match(f.name)
        if not m:
            continue
        node = m.group(1)
        run_id = int(m.group(2))
        if match and not re.search(match, node):
            continue
        node_runs.setdefault(node, {})[run_id] = f

    # -- parse selected run files --
    # nodehash: node → {metric: [values]}
    nodehash: dict[str, dict[str, list]] = {}
    node_iterations: dict[str, int] = {}
    # node → [(status, detail)], for the status that --store records
    problems: dict[str, list[tuple[str, str]]] = {}
    unread: list[Path] = []  # run files that held no measurement
    unfinished: list[Path] = []
    total_files = 0
    total_iterations = 0

    for node in sorted(node_runs):
        runs = node_runs[node]
        if not runs:
            continue

        if only_run is not None:
            run_ids = [only_run] if only_run in runs else []
        else:
            run_ids = sorted(runs.keys(), reverse=True)[:lastnruns]

        for run_id in run_ids:
            f = runs[run_id]
            numeric, strings, _elapsed = _parse_run_file(f)
            if not strings and not numeric.keys() - _DURATION_METRICS:
                unread.append(f)
                problems.setdefault(node, []).append(
                    ("ERROR(NO RESULTS)", f"no measurements in {f.name}"))
                continue
            if not _finished(f):
                unfinished.append(f)
                problems.setdefault(node, []).append(
                    ("ERROR(INCOMPLETE)", f"{f.name} did not finish"))
            # Before the --class filter: the database has one row per node, so
            # PASSED must not hide a failure in a test outside the class.
            problems.setdefault(node, []).extend(_flag_problems(numeric))

            # filter by test_class if requested
            if test_class:
                hw_name_map = {hw_cls().name: hw_cls().test_class for hw_cls in REGISTRY.values()}
                numeric = {
                    k: v
                    for k, v in numeric.items()
                    if any(
                        k.startswith(mod) and hw_name_map.get(mod, "") == test_class
                        for mod in hw_name_map
                    )
                }

            if node not in nodehash:
                nodehash[node] = {}

            for k, vals in numeric.items():
                nodehash[node].setdefault(k, []).extend(vals)

            total_files += 1
            total_iterations += 1

        node_iterations[node] = len(run_ids)

    # Stop before a baseline is saved from nothing.
    if not total_files:
        _report_bad_runs(unread, unfinished)
        console.print(f"[red]ERROR: no measurements found in {ident_dir}[/red]")
        raise SystemExit(1)

    # -- characterize OR load targets --
    targets: dict[str, dict[str, float]] = {}

    if characterize:
        # aggregate across all nodes
        all_vals: dict[str, list[float]] = {}
        for metrics in nodehash.values():
            for k, vals in metrics.items():
                all_vals.setdefault(k, []).extend(vals)

        for k, vals in all_vals.items():
            if len(vals) < 2:
                continue
            mean = statistics.mean(vals)
            stddev = statistics.pstdev(vals)
            targets[k] = {
                "mean": mean,
                "max": max(vals),
                "min": min(vals),
                "stddev": stddev,
                "count": len(vals),
            }

        # print characterized targets
        console.print("\n[green]CHARACTERIZED TARGET VALUES:[/green]")
        for k in sorted(targets):
            t = targets[k]
            console.print(
                f"  [magenta]{k}[/magenta]: "
                f"mean=[cyan]{t['mean']:.4f}[/cyan] "
                f"max=[cyan]{t['max']:.4f}[/cyan] "
                f"min=[cyan]{t['min']:.4f}[/cyan] "
                f"stddev=[cyan]{t['stddev']:.4f}[/cyan] "
                f"(n={int(t['count'])})"
            )

        if save_targets:
            tfile = (ident_dir / save_targets).resolve()
            if not tfile.is_relative_to(ident_dir.resolve()):
                raise click.UsageError(f"--save-targets path escapes the ident directory: {tfile}")
            _save_targets(tfile, targets, len(nodehash), total_iterations)
            console.print(f"[cyan]Saved target values to {tfile}[/cyan]")
    else:
        tfile_name = load_targets or "target_hw_values"
        tfile = (ident_dir / tfile_name).resolve()
        if not tfile.is_relative_to(ident_dir.resolve()):
            raise click.UsageError(f"--load-targets path escapes the ident directory: {tfile}")
        targets = _load_targets(tfile)
        if targets:
            console.print(f"[cyan]Loaded target values from {tfile}[/cyan]")
        else:
            console.print(
                "[yellow]No target values found — run with --characterize first.[/yellow]"
            )
            characterize = True  # switch to characterize mode silently

    # -- flag outliers --
    outliers: list[tuple[str, str, float, float, float, float | None, float, int]] = []
    if not no_errors and targets:
        console.print(
            "\n[bold red]Nodes with tests exceeding two standard deviations (95%), "
            "or differing where all target nodes agreed:[/bold red]"
        )
        for node in sorted(nodehash):
            for k, vals in sorted(nodehash[node].items()):
                if not vals or k not in targets:
                    continue
                val = statistics.mean(vals)
                t = targets[k]
                delta = abs(val - t["mean"])
                if t["stddev"] == 0:
                    if k in _DURATION_METRICS:
                        continue
                    # Every baseline node agreed: a pass/fail flag, a CPU count.
                    # Any real change is news, but there is no spread to divide by.
                    if delta > max(_TARGET_ROUNDING, abs(t["mean"]) * _IDENTICAL_TOLERANCE):
                        outliers.append((node, k, val, t["mean"], delta, None, 0.0, len(vals)))
                    continue
                if delta >= 2 * t["stddev"]:
                    pct = (delta / t["stddev"]) * 100
                    outliers.append((node, k, val, t["mean"], delta, pct, t["stddev"], len(vals)))

        if output == "table":
            if outliers:
                tbl = Table(show_header=True)
                tbl.add_column("Node")
                tbl.add_column("Test")
                tbl.add_column("Actual", justify="right")
                tbl.add_column("Expected", justify="right")
                tbl.add_column("Delta%", justify="right")
                tbl.add_column("StdDev", justify="right")
                for node, k, actual, good, _delta, pct, stddev, _n in outliers:
                    tbl.add_row(
                        node, k,
                        f"{actual:.4f}", f"{good:.4f}",
                        "n/a" if pct is None else f"{pct:.1f}%", f"{stddev:.4f}",
                    )
                console.print(tbl)
            else:
                console.print("[green]No outliers detected.[/green]")
        else:
            import json
            rows = [
                {"node": n, "test": k, "actual": a, "expected": g,
                 "delta_pct": p, "stddev": s, "samples": cnt}
                for n, k, a, g, d, p, s, cnt in outliers
            ]
            console.print(json.dumps(rows, indent=2))

    # A baseline cannot show a problem that it has too, or that it has no value for,
    # such as a flag added since it was saved.
    if not no_errors:
        shown = {(node, k) for node, k, *_ in outliers}
        for node in sorted(nodehash):
            for status, k in _flag_problems(nodehash[node]):
                if (node, k) not in shown:
                    console.print(f"[red]{node}: {k} {status}[/red]")

    # -- iteration analysis --
    if iteration_analyze and node_iterations:
        vals = list(node_iterations.values())
        if len(vals) >= 2:
            mean = statistics.mean(vals)
            console.print("\n[green]Iteration analysis:[/green]")
            console.print(f"  Mean: {mean:.2f}  Min: {min(vals)}  Max: {max(vals)}")

    # -- store to DB --
    if store:
        db_path = Path(cbenchtest) / "cbench_results.db"
        db = ResultsDB(db_path)
        stored_count = not_passed = 0
        # A node whose output could not be read is stored too, or its row from an
        # earlier parse would go on saying PASSED.
        for node, node_problems in problems.items():
            flat: dict[str, float] = {
                k: statistics.mean(vals) for k, vals in nodehash.get(node, {}).items() if vals
            }
            if not flat and not node_problems:
                continue
            status, status_detail = _node_status(node_problems)
            result = DBResult(
                cluster=cfg.cluster_name,
                testset="nodehwtest",
                ident=ident,
                jobname=node,
                benchmark="nodehwtest",
                numprocs=1,
                ppn=1,
                numnodes=1,
                status=status,
                status_detail=status_detail,
                metrics=flat,
            )
            db.store(result)
            stored_count += 1
            not_passed += status != "PASSED"
        console.print(f"[green]Stored {stored_count} node(s) to {db_path}[/green]")
        if not_passed:
            console.print(f"[red]{not_passed} of them stored as ERROR, not PASSED[/red]")

    # summary
    console.print(
        f"\n[green]Summary:[/green] parsed {total_files} files "
        f"for {len(nodehash)} nodes"
    )
    if unread or unfinished:
        _report_bad_runs(unread, unfinished)
        raise SystemExit(1)
