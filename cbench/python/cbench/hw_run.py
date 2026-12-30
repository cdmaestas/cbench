"""Run side of the node hardware tests: `cbench nodehwtest run`.

Port of the Perl ``tools/node_hw_test`` driver and the helpers it used from
``cbench.pl``. It writes the same run file, so ``cbench nodehwtest parse`` and saved
baselines work with runs from either one. Each test is the ``run(ctx)`` method of its
``HwTest`` class in ``cbench/hw_tests/``; ``ctx`` is the :class:`HwRun` below.

Unlike the Perl driver, a test that cannot run, or whose program fails, does not stop
the run and is not silent: it leaves an ``ERROR: <test>: ...`` line, which ``parse``
turns into ``<test>_run_error``.
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import signal
import socket
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import TextIO

#: Starts every line that delimits a run file ($cbench_mark_prefix in cbench.pl).
CBENCH_MARK = "=====<Cbench>==========>"

#: Follows "ERROR: <test>: " when the test never started, so it has no output to parse.
DID_NOT_RUN = "did not run: "

DEFAULT_CLASS = "cpu|memory|disk"

_LOCAL_FSTYPES = {"ext2", "ext3", "ext4", "xfs", "btrfs", "reiserfs"}
_FREE_FRACTION = 0.9  # never plan to fill more than this much of a filesystem's free space
_KILL_WAIT = 5.0      # seconds between SIGTERM and SIGKILL
_SBIN = "/usr/sbin:/sbin"


class CannotRun(Exception):
    """A test can't be started here: a program, permission or resource is missing."""


class Interrupted(Exception):
    """A signal asked for the run to stop."""

    def __init__(self, signum: int) -> None:
        super().__init__(signal.Signals(signum).name)
        self.signum = signum


def date() -> str:
    return time.strftime("%a %b %e %H:%M:%S %Z %Y")


class HwRun:
    """What a test's run() works with: its output, the node's resources, and programs."""

    def __init__(
        self,
        out: TextIO,
        cfg,
        cbenchtest: str | Path,
        *,
        testbin: str = "bin",
        small: bool = False,
        numcpus: int | None = None,
        maxmem_mb: int | None = None,
        echo: Callable[[str], None] = lambda _msg: None,
        proc: Path = Path("/proc"),
        sys_block: Path = Path("/sys/class/block"),
    ) -> None:
        self.out = out
        self.cfg = cfg
        self.bindir = Path(cbenchtest).absolute() / testbin
        self.small = small
        self.maxmem_mb = maxmem_mb
        self.hostname = socket.gethostname()
        self.module = ""
        self.problems: list[str] = []
        self.once: set[str] = set()  # tests that run only once however many iterations
        self._numcpus = numcpus
        self._echo = echo
        self._proc = proc
        self._sys_block = sys_block
        self._hold_signals = False
        self._held_signal: int | None = None

    # -- output -------------------------------------------------------------

    def write(self, text: str) -> None:
        self.out.write(text)
        self.out.flush()

    def error(self, message: str) -> None:
        """Record a problem in the run file, where parse finds it."""
        message = " ".join(message.split())
        self.problems.append(f"{self.module}: {message}")
        self.write(f"ERROR: {self.module}: {message}\n")
        self._echo(f"ERROR: {self.module}: {message}")

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)

    # -- signals ------------------------------------------------------------

    def interrupt(self, signum: int) -> None:
        """Stop the run: now, or once the programs are in hand if it is starting or
        stopping them. In between, one could be left running and its output lost."""
        if self._hold_signals:
            self._held_signal = signum
        else:
            raise Interrupted(signum)

    @contextmanager
    def _signals_held(self, hold: bool) -> Iterator[None]:
        """Hold signals back during the block, or with *hold* False let them through."""
        def switch(value: bool) -> None:
            self._hold_signals = value
            if not value and self._held_signal is not None:
                signum, self._held_signal = self._held_signal, None
                raise Interrupted(signum)

        try:
            switch(hold)
            yield
        finally:
            switch(not hold)

    # -- the node -----------------------------------------------------------

    def read_proc(self, name: str) -> str:
        try:
            return (self._proc / name).read_text(errors="replace")
        except OSError as e:
            raise CannotRun(f"cannot read {self._proc / name}: {e.strerror}") from e

    def _cpuinfo(self) -> tuple[int, int, int]:
        """(sockets, cores, logical CPUs). Without physical ids, as on many VMs and
        on Arm, every logical CPU counts as a core and as a socket."""
        logical = 0
        cores: dict[str, int] = {}
        socket_id = None
        for line in self.read_proc("cpuinfo").splitlines():
            key, _, value = (part.strip() for part in line.partition(":"))
            if key == "processor":
                logical += 1
            elif key == "physical id":
                socket_id = value
                cores.setdefault(value, 0)
            elif key == "cpu cores" and socket_id is not None:
                cores[socket_id] = int(value)
        if not logical:
            raise CannotRun(f"no processors found in {self._proc / 'cpuinfo'}")
        if not cores:
            return logical, logical, logical
        return len(cores), sum(cores.values()) or logical, logical

    def cores(self) -> int:
        return self._numcpus or self._cpuinfo()[1]

    def logical_cpus(self) -> int:
        return self._numcpus or self._cpuinfo()[2]

    def sockets(self) -> int:
        return self._cpuinfo()[0]

    def _meminfo(self) -> dict[str, int]:
        pairs = re.findall(r"^(\S+):\s+(\d+)", self.read_proc("meminfo"), re.MULTILINE)
        return {key: int(kb) for key, kb in pairs}

    def total_memory_kb(self) -> int:
        return self._meminfo()["MemTotal"]

    def usable_memory_kb(self) -> int:
        """Free memory a test can take without pushing the node into swap."""
        if self.maxmem_mb is not None:
            return self.maxmem_mb * 1024
        mem = self._meminfo()
        reserve = 256 * 1024
        with suppress(CannotRun):
            min_free = int(self.read_proc("sys/vm/min_free_kbytes"))
            if min_free > reserve:
                reserve = min_free + 100 * 1024
        usable = mem["MemFree"] - reserve
        usable -= max(0, 100 * 1024 - mem.get("SwapFree", 0))  # little or no swap
        usable += mem.get("Buffers", 0) // 10
        return usable - usable % 2

    def usable_memory_mb(self, share: float = 1.0, per_cpu: bool = False) -> int:
        mb = int(self.usable_memory_kb() * share / 1024)
        if per_cpu:
            mb //= self.cores()
        if mb < 1:
            raise CannotRun("not enough free memory to test")
        return mb

    def node_memory_mb(self) -> int:
        """Memory to size Linpack with: --maxmem, else cluster.yaml, else what is here.
        A built-in config default never sizes a job."""
        if self.maxmem_mb is not None:
            return self.maxmem_mb
        if "memory_per_node_mb" in self.cfg.explicit_keys:
            return self.cfg.memory_per_node_mb
        return self.total_memory_kb() // 1024

    # -- filesystems --------------------------------------------------------

    def _mounts(self) -> list[tuple[str, str, str, str]]:
        """(device, mount point, fstype, options), in mount order."""
        mounts = []
        for line in self.read_proc("self/mounts").splitlines():
            dev, point, fstype, opts = line.split()[:4]
            # spaces and such are written as octal escapes
            point = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), point)
            mounts.append((dev, point, fstype, opts))
        return mounts

    def _disks(self, device: str) -> frozenset[str]:
        """The physical disks under a block device, through partitions and LVM/RAID."""
        name = os.path.basename(os.path.realpath(device))
        node = self._sys_block / name
        slaves = sorted(p.name for p in (node / "slaves").glob("*"))
        if slaves:
            return frozenset().union(*(self._disks(s) for s in slaves))
        if (node / "partition").exists():
            return frozenset({node.resolve().parent.name})
        return frozenset({name})

    def _on_local_disk(self, path: str) -> bool:
        real = os.path.realpath(path)
        best = ("", "")
        for _, point, fstype, _ in self._mounts():
            inside = real == point or real.startswith(point.rstrip("/") + "/")
            if inside and len(point) >= len(best[0]):
                best = (point, fstype)
        return best[1] in _LOCAL_FSTYPES

    @staticmethod
    def _writable(path: str) -> bool:
        try:
            with tempfile.TemporaryFile(prefix=".cbench_hw_test_", dir=path) as fh:
                fh.write(b"testing 1 2 3\n")
        except OSError:
            return False
        return True

    def local_filesystems(self) -> list[str]:
        """Writable directories on local disks, one per disk: cluster.yaml's
        nodehwtest_local_filesystems, else the mounted filesystems, else /tmp."""
        found: list[str] = []
        if self.cfg.nodehwtest_local_filesystems:
            for path in self.cfg.nodehwtest_local_filesystems:
                if self._on_local_disk(path) and self._writable(path):
                    found.append(path)
                else:
                    self.error(f"{path} is not a writable directory on a local disk")
        else:
            used: set[str] = set()
            for dev, point, fstype, opts in self._mounts():
                if fstype not in _LOCAL_FSTYPES or "rw" not in opts.split(",") or point.startswith("/boot"):
                    continue
                disks = self._disks(dev)
                if used.isdisjoint(disks) and self._writable(point):
                    used |= disks
                    found.append(point)
        if not found and self._on_local_disk("/tmp") and self._writable("/tmp"):  # noqa: S108  # nosec B108
            found.append("/tmp")  # noqa: S108  # nosec B108
        return found

    def capped_mb(self, path: str, want_mb: int) -> int:
        """*want_mb*, or less when *path* hasn't the room. Says so in the run file."""
        room = int(shutil.disk_usage(path).free * _FREE_FRACTION) >> 20
        if want_mb <= room:
            return want_mb
        self.write(f"NOTE: {path} has room for {room} MB of the {want_mb} MB wanted\n")
        return room

    # -- programs -----------------------------------------------------------

    def program(self, name: str, *, system: bool = False) -> str:
        """Path of a test program that Cbench built, or with *system* one on PATH."""
        for directory in (self.bindir / "hwtests", self.bindir):
            path = directory / name
            if path.is_file() and os.access(path, os.X_OK):
                return str(path)
        if system:
            found = shutil.which(name) or shutil.which(name, path=_SBIN)
            if found:
                return found
        where = f"{self.bindir}/hwtests or {self.bindir}" + (" or on PATH" if system else "")
        raise CannotRun(f"{name} not found in {where}")

    def available(self, names: Iterable[str]) -> list[str]:
        """Paths of the programs that are there, with an error for each missing one."""
        paths, missing = [], []
        for name in names:
            try:
                paths.append(self.program(name))
            except CannotRun as e:
                missing.append(str(e))
        if not paths:
            raise CannotRun("; ".join(missing))
        for message in missing:
            self.error(message)
        return paths

    def programs(self, pattern: str) -> list[str]:
        """Test programs that match a glob, without editor backups and MPI builds."""
        found: dict[str, str] = {}
        for directory in (self.bindir / "hwtests", self.bindir):
            for path in sorted(directory.glob(pattern)):
                if path.name.endswith("~") or "mpi" in path.name or not os.access(path, os.X_OK):
                    continue
                found.setdefault(path.name, str(path))
        if not found:
            raise CannotRun(f"no {pattern} found in {self.bindir}/hwtests or {self.bindir}")
        return [found[name] for name in sorted(found)]

    def mpirun(self, ranks: int) -> tuple[list[str], dict[str, str]]:
        """Command and environment to start *ranks* processes on this node. Open MPI
        would tie a rank to one core, and with it all the threads of its BLAS."""
        root = self.bindir.parent
        for path in (root / "openmpi/bin/mpirun", root / "mpich/bin/mpirun"):
            if os.access(path, os.X_OK):
                mpirun: str | None = str(path)
                break
        else:
            mpirun = shutil.which("mpirun")
        if mpirun is None:
            raise CannotRun("mpirun not found")
        env = {
            "OMPI_MCA_hwloc_base_binding_policy": "none",
            "PRTE_MCA_hwloc_default_binding_policy": "none",
        }
        return [mpirun, "-np", str(ranks)], env

    def per_cpu(self, argv: list[str], **kwargs) -> list[str]:
        """Run one copy per core at the same time. Each one's output goes to the run
        file between "====> process i/N begin" and "end" marks."""
        return self._run(argv, self.cores(), marks=True, **kwargs)

    def single(self, argv: list[str], **kwargs) -> str:
        """Run one process and write its output to the run file."""
        return self._run(argv, 1, marks=False, **kwargs)[0]

    def _run(
        self,
        argv: list[str],
        copies: int,
        *,
        marks: bool,
        env: dict[str, str] | None = None,
        cwd: str | Path | None = None,
        timeout: float | None = None,
    ) -> list[str]:
        """Raises subprocess.TimeoutExpired after killing the processes. Whatever they
        printed is written in every case, also when a signal ends the run."""
        procs: list[subprocess.Popen] = []
        readers: list[threading.Thread] = []
        chunks: list[list[bytes]] = []

        def read(stream, into: list[bytes]) -> None:
            for block in iter(lambda: stream.read1(65536), b""):
                into.append(block)

        complete = False
        deadline = None if timeout is None else time.monotonic() + timeout
        with self._signals_held(True):
            try:
                for _ in range(copies):
                    proc = subprocess.Popen(
                        argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                        start_new_session=True, cwd=cwd, env={**os.environ, **(env or {})},
                    )
                    procs.append(proc)
                    chunks.append([])
                    readers.append(threading.Thread(target=read, args=(proc.stdout, chunks[-1]), daemon=True))
                    readers[-1].start()
                with self._signals_held(False):
                    for proc in procs:
                        proc.wait(None if deadline is None else max(0.0, deadline - time.monotonic()))
                complete = True
            except OSError as e:
                raise CannotRun(f"cannot start {argv[0]}: {e.strerror}") from e
            finally:
                self._stop(procs)
                outputs = []
                for i, (reader, parts) in enumerate(zip(readers, chunks), start=1):
                    reader.join(_KILL_WAIT)
                    text = b"".join(parts).decode(errors="replace")
                    if text and not text.endswith("\n"):
                        text += "\n"
                    outputs.append(text)
                    if marks:
                        text = f"====> process {i}/{copies} begin\n{text}====> process {i}/{copies} end\n"
                    self.write(text)
            if complete:
                name = os.path.basename(argv[0])
                for i, proc in enumerate(procs, start=1):
                    if proc.returncode:
                        who = f"{name} (process {i} of {copies})" if marks else name
                        how = (f"was killed by signal {-proc.returncode}" if proc.returncode < 0
                               else f"exited with status {proc.returncode}")
                        self.error(f"{who} {how}")
            return outputs

    @staticmethod
    def _stop(procs: list[subprocess.Popen]) -> None:
        """End what is left of each process and of the ones it started."""
        def send(proc: subprocess.Popen, signum: int) -> None:
            with suppress(ProcessLookupError, PermissionError):
                os.killpg(proc.pid, signum)

        running = [p for p in procs if p.poll() is None]
        for proc in running:
            send(proc, signal.SIGTERM)
        deadline = time.monotonic() + _KILL_WAIT
        for proc in running:
            with suppress(subprocess.TimeoutExpired):
                proc.wait(max(0.0, deadline - time.monotonic()))
        for proc in procs:
            send(proc, signal.SIGKILL)
            proc.wait()


# ---------------------------------------------------------------------------
# helpers that more than one test uses
# ---------------------------------------------------------------------------

def run_linpack(ctx: HwRun, name: str) -> None:
    """The xhpl and xhpl2 tests: Linpack at nodehwtest_xhpl_ppn ranks."""
    from cbench import hplsizing
    from cbench.templates import _templates_dir

    binary = ctx.program(name)
    ppn = ctx.cfg.nodehwtest_xhpl_ppn
    launcher, env = ctx.mpirun(ppn)
    try:
        hpl_dat = hplsizing.render(
            hplsizing.input_spec(name), _templates_dir(), numprocs=ppn, ppn=ppn,
            mem_per_node_mb=ctx.node_memory_mb(), factors=ctx.cfg.memory_util_factors,
        )
    except hplsizing.HplSizingError as e:
        raise CannotRun(str(e)) from e
    if hpl_dat is None:
        raise CannotRun(f"no P x Q grid for nodehwtest_xhpl_ppn={ppn}")
    env["OMP_NUM_THREADS"] = str(max(1, ctx.cores() // ppn))
    with tempfile.TemporaryDirectory(prefix=f"cbench_{name}_") as rundir:
        Path(rundir, "HPL.dat").write_text(hpl_dat)
        ctx.write(f"====> {ppn}ppn\n")
        ctx.single([*launcher, binary], env=env, cwd=rundir)


def numa_cases(ctx: HwRun) -> Iterator[tuple[str, list[str]]]:
    """(name, command prefix) to run a test bound to each socket, and unbound."""
    numactl = shutil.which("numactl")
    if numactl is None:
        ctx.error("numactl not found, so the tests bound to a socket were skipped")
    else:
        for node in range(ctx.sockets()):
            yield f"socket{node}", [numactl, f"--preferred={node}", f"--cpunodebind={node}"]
    yield "anycore", []


@contextmanager
def elapsed_line(ctx: HwRun, label: str) -> Iterator[None]:
    """Write "<label> Elapsed Time: M minutes" once the block has run."""
    start = time.monotonic()
    yield
    ctx.write(f"{label} Elapsed Time: {(time.monotonic() - start) / 60:.6f} minutes\n")


# ---------------------------------------------------------------------------
# the driver
# ---------------------------------------------------------------------------

def select_tests(match: str | None, exclude: str | None, test_class: str) -> list[str]:
    """Names of the tests to run. --match picks by name, whatever the class."""
    from cbench.hw_tests import REGISTRY

    def wanted(name: str) -> bool:
        if exclude and re.search(exclude, name):
            return False
        return bool(re.search(match, name) if match else re.search(test_class, REGISTRY[name].test_class))

    return [name for name in sorted(REGISTRY) if REGISTRY[name].can_run() and wanted(name)]


def open_run_file(ident_dir: Path, hostname: str) -> tuple[TextIO, Path, int]:
    """Create <host>.node_hw_test.runNNNN with the first number after the ones there."""
    ident_dir.mkdir(parents=True, exist_ok=True)
    prefix = f"{hostname}.node_hw_test.run"
    used = [int(p.name[len(prefix):]) for p in ident_dir.iterdir()
            if p.name.startswith(prefix) and p.name[len(prefix):].isdigit()]
    number = max(used, default=0) + 1
    while True:
        path = ident_dir / f"{prefix}{number:04d}"
        try:
            return path.open("x"), path, number
        except FileExistsError:  # another run on this node got it first
            number += 1


@contextmanager
def _signals_interrupt(ctx: HwRun) -> Iterator[None]:
    """Stop the run on the first SIGINT/SIGTERM/SIGHUP, and ignore later ones
    so that they can't cut the clean-up short."""
    signals = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)

    def handler(signum: int, _frame) -> None:
        for s in signals:
            signal.signal(s, signal.SIG_IGN)
        ctx.interrupt(signum)

    previous = {s: signal.signal(s, handler) for s in signals}
    try:
        yield
    finally:
        for s, old in previous.items():
            signal.signal(s, old)


def run_tests(
    ctx: HwRun,
    tests: list[str],
    *,
    run_id: int,
    selection: Iterable[str],
    iterations: int | None = 1,
    shuffle: Callable[[list[str]], None] | None = None,
    dry_run: bool = False,
    progress: Callable[[str], None] = lambda _msg: None,
) -> int:
    """Run *tests* in order and write the run file. *iterations* None is burn-in: until
    stopped. Returns 0, 1 when a test had a problem, or 128+N after signal N."""
    from cbench.hw_tests import get_hw_test

    rule = "#" * 70 + "\n"
    uname = " ".join(platform.uname()[:5])
    ctx.write(
        f"{rule}Cbench node_hw_test run parameters\n\nHost: {ctx.hostname}\nDate: {date()}\n"
        f"Kernel: {uname}\n\nRun ID: {run_id}\n"
        f"Iterations: {'until stopped' if iterations is None else iterations}\n"
        + "".join(f"{line}\n" for line in selection) + rule
    )
    start = iter_start = time.monotonic()
    minutes = last_iteration = 0.0
    status = 0
    end = "FINISHED"
    try:
        with _signals_interrupt(ctx):
            iteration = 0
            while iterations is None or iteration < iterations:
                iteration += 1
                iter_start = time.monotonic()
                ctx.write(f"{CBENCH_MARK} ITERATION {iteration}\n")
                order = list(tests)
                if shuffle:
                    shuffle(order)
                for name in order:
                    ctx.module = name
                    ctx.write(f"{CBENCH_MARK} MODULE {name}\n"
                              f"{CBENCH_MARK} TIMESTAMP elapsed={minutes:.1f} min, {date()}\n")
                    progress(f"Running {name} (iteration {iteration}, {minutes:.1f} min so far)")
                    if not dry_run:
                        try:
                            get_hw_test(name).run(ctx)
                        except CannotRun as e:
                            ctx.error(f"{DID_NOT_RUN}{e}")
                        except Interrupted:
                            raise
                        except Exception as e:  # one broken test must not hide the others
                            ctx.error(f"stopped by {type(e).__name__}: {e}")
                        ctx.sleep(1)  # let the OS settle
                    minutes = (time.monotonic() - start) / 60
                last_iteration = (time.monotonic() - iter_start) / 60
    except Interrupted as e:
        end = f"TERMINATED by {e}"
        status = 128 + e.signum
        minutes = (time.monotonic() - start) / 60
        last_iteration = (time.monotonic() - iter_start) / 60
    ctx.write(f"{CBENCH_MARK} {end}\n{CBENCH_MARK} TIMESTAMP elapsed={minutes:.1f} min, "
              f"last_iteration={last_iteration:.1f} min, {date()}\n")
    return status or int(bool(ctx.problems))
