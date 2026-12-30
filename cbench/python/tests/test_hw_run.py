"""The run side of the node hardware tests: cbench.hw_run and HwTest.run().

The test programs are stand-in shell scripts that print what the parsers look for, and
/proc and /sys are directories in tmp_path, so nothing here needs Linux or a benchmark.
"""

import io
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
from click.testing import CliRunner

from cbench import hw_run
from cbench.cli import nodehwtest as nhwt
from cbench.cli.main import cli
from cbench.config import ClusterConfig
from cbench.hw_run import CannotRun, HwRun
from cbench.hw_tests import REGISTRY, get_hw_test

CPUINFO = "".join(
    f"processor\t: {cpu}\nphysical id\t: {cpu // 4}\nsiblings\t: 4\ncore id\t\t: {cpu % 4 // 2}\n"
    f"cpu cores\t: 2\ncpu MHz\t\t: 1000.0\nbogomips\t: 2000.0\n\n" for cpu in range(8)
)  # 2 sockets x 2 cores x 2 threads
MEMINFO = "MemTotal: 16777216 kB\nMemFree: 8388608 kB\nBuffers: 1000 kB\nSwapFree: 4194304 kB\n"


class Node:
    def __init__(self, tmp_path, monkeypatch):
        self.root = tmp_path
        self.proc = tmp_path / "proc"
        self.sys_block = tmp_path / "sys"
        self.sys_block.mkdir()
        (self.proc / "self").mkdir(parents=True)
        (self.proc / "sys/vm").mkdir(parents=True)
        (self.proc / "cpuinfo").write_text(CPUINFO)
        (self.proc / "meminfo").write_text(MEMINFO)
        (self.proc / "sys/vm/min_free_kbytes").write_text("67584\n")
        self.disk = tmp_path / "disk"
        self.disk.mkdir()
        self.mounts(f"/dev/sda1 {self.disk.resolve()} xfs rw,relatime 0 0")
        self.path = tmp_path / "path"
        self.path.mkdir()
        monkeypatch.setenv("PATH", f"{self.path}:/usr/bin:/bin")
        monkeypatch.setattr(hw_run, "_SBIN", str(self.path))
        self.cfg = ClusterConfig()
        self.slept = []
        monkeypatch.setattr(HwRun, "sleep", lambda _ctx, seconds: self.slept.append(seconds))

    def mounts(self, *lines):
        (self.proc / "self/mounts").write_text("\n".join(lines) + "\n")

    def program(self, where, body):
        """A script that logs its arguments and OMP_NUM_THREADS, then runs *body*."""
        path = self.root / where
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f'#!/bin/sh\necho "$0 $* omp=$OMP_NUM_THREADS" >> "{self.root}/calls"\n{body}\n')
        path.chmod(0o755)
        return path

    def calls(self):
        log = self.root / "calls"
        return [c.replace(f"{self.root}/", "") for c in log.read_text().splitlines()] if log.exists() else []

    def ctx(self, **kwargs):
        return HwRun(io.StringIO(), self.cfg, self.root, proc=self.proc, sys_block=self.sys_block, **kwargs)

    def run(self, *tests, **kwargs):
        """Run tests as the command does. Returns (exit status, run file text, metrics)."""
        ctx_args = {k: kwargs.pop(k) for k in ("small", "maxmem_mb", "numcpus") if k in kwargs}
        ctx = self.ctx(**ctx_args)
        status = hw_run.run_tests(ctx, list(tests), run_id=1, selection=["Test Match: x"], **kwargs)
        text = ctx.out.getvalue()
        path = self.root / "n1.node_hw_test.run0001"
        path.write_text(text)
        numeric, _, _ = nhwt._parse_run_file(path)
        return status, text, numeric


@pytest.fixture
def node(tmp_path, monkeypatch):
    return Node(tmp_path, monkeypatch)


# --- each test, from its programs to the metrics ---------------------------

MPIRUN = 'while [ "$1" != "${1#-}" ]; do shift 2; done; exec "$@"'  # drop "-np N"
HPL = r"""grep -q "[0-9].*Ps" HPL.dat || exit 9
echo "T/V                N    NB     P     Q               Time                 Gflops"
echo "WR00L2L2        1000   192     1     1              10.00              1.500e+02"
echo "||Ax-b||_oo/(eps*(||A||_oo*||x||_oo+||b||_oo)*N)=        0.0038205 ...... PASSED"
echo "Finished      1 tests with the following results:" """
STRESS = 'echo "stress: info: [1] successful run completed in 5s"'
STREAM = 'echo "Copy:  10000.0  0.1"; echo "Triad:  12000.0  0.1"'

# test -> ({program: script}, a metric it must give, its value)
PROGRAMS = {
    "cpuinfo": ({}, "cpuinfo_num", 8),
    "meminfo": ({}, "meminfo_mem_total", 16777216),
    "idle": ({"path/uptime": 'echo " 10:00:00 up 5 days, 1 user,  load average: 0.50, 0.10, 0.05"',
              "path/vmstat": "echo procs"}, "idle_load", 0.5),
    "cachebench": ({"bin/hwtests/cachebench": 'echo "1024 5000.5"'}, "cachebench_memcpy", 5000.5),
    "ctcs_memtst": ({"bin/hwtests/memtst": "echo OK."}, "ctcs_memtst_incomplete", 0),
    "fpck": ({"bin/hwtests/fpck": "echo test 1 PASS"}, "fpck_incomplete", 0),
    "hpcc": ({"path/mpirun": MPIRUN,
              "bin/hpcc": 'grep -q "[0-9].*Ps" hpccinf.txt || exit 9\n'
                          'printf "HPC Challenge Benchmark\\nBegin of Summary\\nStarDGEMM_Gflops=9.5\\n" > hpccoutf.txt'},
             "hpcc_dgemm_gflops", 9.5),
    "xhpl": ({"path/mpirun": MPIRUN, "bin/xhpl": HPL}, "xhpl_gflops", 150),
    "xhpl2": ({"path/mpirun": MPIRUN, "bin/xhpl2": HPL}, "xhpl2_gflops", 150),
    "iozone": ({"bin/hwtests/iozone": 'echo "Parent sees throughput for 1 readers = 250000.00 KB/sec"'},
               "iozone_read", 250),
    "matmult": ({"bin/mmc": "echo Average speedup is 3.5", "bin/mmf": "echo Average speedup is 3.6",
                 "path/numactl": 'shift 2; exec "$@"'}, "matmult_4threads_anycore_mmc128_speedup", 3.5),
    "stride": ({**{f"bin/{p}": "echo ok" for p in REGISTRY["stride"]._PROGRAMS},
                "path/numactl": 'shift 2; exec "$@"'}, "stride_socket1_cache.Opt_elapsed", None),
    "memtester": ({"path/memtester": 'echo "Loop 1/1:"; echo "Done."'}, "memtester_incomplete", 0),
    "mpqc": ({"bin/hwtests/mpqc/bin/mpqcrun": 'echo "mpqc:  1.0 2.5"', "bin/hwtests/mpqc/input/h2o.in": ""},
             "mpqc_walltime_total", 2.5),
    "nodeperf": ({"bin/nodeperf2-nompi":
                  'echo "(0 of 1): NN lda= 1 ldb= 1 ldc= 1 1 1 1 4000.5"'}, "nodeperf_mflops", 4000.5),
    "npb": ({"bin/npb/ep.A": 'echo " Mop/s total     =   55.5"; echo " Verification    =  SUCCESSFUL"'},
            "npb_epA", 55.5),
    "omdiag": ({"path/omdiag": 'echo "Result : Passed"'}, "omdiag_system_pci_fail", None),
    "psnap": ({"path/mpirun": MPIRUN, "bin/psnap": 'echo "0 100 5 n1"'}, "psnap_ave", 100),
    "stream2": ({"bin/hwtests/stream2-1": 'echo "  100  10  1.0  2.0  3.0  4.0"'}, "stream2_sum", 4),
    "streams": ({"bin/hwtests/stream-10m": STREAM}, "streams_triad", 12),
    "stress_cpu": ({"path/stress": STRESS}, "stress_cpu_fail", 0),
    "stress_disk": ({"path/stress": STRESS}, "stress_disk_fail", 0),
    "dmidecode": ({"path/dmidecode": 'echo "System Information"; echo " Product Name: X"'}, None, None),
}


def _install(node, test, monkeypatch, prefix=""):
    for where, body in PROGRAMS[test][0].items():
        node.program(where, prefix + body)
    if test == "idle":  # its two minutes pass at once
        clock = iter(range(0, 100000, 50))
        monkeypatch.setattr("cbench.hw_tests.idle.time.monotonic", lambda: next(clock))
    monkeypatch.setattr("cbench.hw_tests.memtester.os.geteuid", lambda: 0)


def test_every_runnable_test_is_covered():
    runnable = {name for name in REGISTRY if REGISTRY[name].can_run()}
    assert runnable == set(PROGRAMS) | {"topspin", "ibport"}
    assert set(REGISTRY) - runnable == {"numa_gpu", "numa_mem", "fio"}


def test_every_perl_module_has_a_python_test():
    perl = {p.stem for p in (Path(__file__).parents[2] / "perllib/hw_test").glob("*.pm")}
    assert perl <= set(REGISTRY)


@pytest.mark.parametrize("test", PROGRAMS)
def test_good_run(node, monkeypatch, test):
    _install(node, test, monkeypatch)
    status, text, numeric = node.run(test)
    assert "ERROR" not in text
    assert status == 0
    assert f"{hw_run.CBENCH_MARK} FINISHED" in text
    metric, value = PROGRAMS[test][1:]
    if value is not None:
        assert max(numeric[metric]) == value
    elif metric:
        assert metric in numeric
    if test != "omdiag":  # its parser takes any letter of "Failed" for a failure
        assert nhwt._flag_problems(numeric) == []
    assert list(node.disk.iterdir()) == []  # nothing left on the disk


NEEDS_A_PROGRAM = [t for t in PROGRAMS if PROGRAMS[t][0] and t != "idle"]


@pytest.mark.parametrize("test", NEEDS_A_PROGRAM + ["topspin", "ibport"])
def test_missing_program_is_an_error_and_the_next_test_still_runs(node, monkeypatch, test):
    monkeypatch.setattr(REGISTRY["ibport"], "_SCRIPTS", str(node.root / "nowhere"))
    status, text, numeric = node.run(test, "meminfo")
    assert status == 1
    assert "ERROR: " in text
    problems = {metric: s for s, metric in nhwt._flag_problems(numeric)}
    assert "ERROR(RUNTIME)" in problems.values()
    assert "ERROR(FAILED VERIFICATION)" not in problems.values(), "a missing program is not a hardware fault"
    assert numeric["meminfo_mem_total"] == [16777216]
    assert f"{hw_run.CBENCH_MARK} FINISHED" in text


@pytest.mark.parametrize("test", [t for t in NEEDS_A_PROGRAM if t != "dmidecode"])
def test_crashed_program_is_an_error(node, monkeypatch, test):
    _install(node, test, monkeypatch)
    for where in PROGRAMS[test][0]:
        if os.path.basename(where) not in ("mpirun", "numactl") and not where.endswith(".in"):
            node.program(where, "kill -SEGV $$")
    status, text, numeric = node.run(test)
    assert status == 1
    assert re.search(rf"^ERROR: {test}: .* (signal 11|status 139)", text, re.MULTILINE), text
    assert numeric[f"{test}_run_error"] == [1]
    assert nhwt._node_status(nhwt._flag_problems(numeric))[0] != "PASSED"


# --- how the programs are started ------------------------------------------

def test_per_cpu_starts_one_copy_per_core(node, monkeypatch):
    _install(node, "memtester", monkeypatch)
    _, text, _ = node.run("memtester")
    # 8 GiB free - 256 MiB, + a tenth of the buffers, x 0.95, over 4 cores
    assert node.calls() == ["path/memtester 1884 1 omp="] * 4
    assert text.index("process 1/4 begin") < text.index("process 1/4 end") < text.index("process 4/4 begin")


def test_one_killed_copy_is_named(node, monkeypatch):
    _install(node, "memtester", monkeypatch)
    node.program("path/memtester", f'if mkdir {node.root}/first 2>/dev/null; then kill -KILL $$; fi; echo "Done."')
    _, text, numeric = node.run("memtester")
    assert re.search(r"ERROR: memtester: memtester \(process \d of 4\) was killed by signal 9", text)
    assert numeric["memtester_incomplete"] == [1]


@pytest.mark.parametrize(("test", "expected"), [
    ("xhpl", ["path/mpirun -np 1 {root}/bin/xhpl omp=4", "bin/xhpl  omp=4"]),
    ("streams", ["bin/hwtests/stream-10m  omp=4"]),
    ("stress_cpu", ["path/stress --cpu 2 --vm 2 --vm-bytes 3952607232 --timeout 7200 omp="]),
    ("nodeperf", ["bin/nodeperf2-nompi -i 100 -s 7539 omp=4"] * 2),
])
def test_command_lines(node, monkeypatch, test, expected):
    _install(node, test, monkeypatch)
    node.run(test)
    assert node.calls() == [e.replace("{root}/", "") for e in expected]


@pytest.mark.parametrize("test", ["iozone", "stress_disk", "streams", "matmult", "nodeperf", "psnap", "memtester"])
def test_small_mode_does_less(node, monkeypatch, test):
    _install(node, test, monkeypatch)
    node.program("bin/hwtests/stream-100m", STREAM)
    node.run(test)
    full = node.calls()
    (node.root / "calls").unlink()
    assert node.run(test, small=True)[0] == 0
    assert node.calls() != full


def test_maxmem_and_numcpus_override_the_node(node, monkeypatch):
    _install(node, "memtester", monkeypatch)
    node.run("memtester", maxmem_mb=100, numcpus=2, small=True)
    assert node.calls() == ["path/memtester 47 1 omp="] * 2


def test_memtester_without_the_right_to_lock_says_so(node, monkeypatch):
    _install(node, "memtester", monkeypatch)
    memtester = sys.modules["cbench.hw_tests.memtester"]
    monkeypatch.setattr(memtester.os, "geteuid", lambda: 1000)
    monkeypatch.setattr(memtester.resource, "getrlimit", lambda _: (8 << 20, 8 << 20))
    _, text, numeric = node.run("memtester")
    assert "did not run: can lock only 8192 KB of the 1884 MB" in text
    assert node.calls() == []
    assert numeric["memtester_run_error"] == [1]
    assert node.run("memtester", maxmem_mb=20)[0] == 0


def test_linpack_memory_is_the_nodes_unless_configured(node):
    assert node.ctx().node_memory_mb() == 16384  # not the built-in 2048
    node.cfg.memory_per_node_mb = 4096
    node.cfg.explicit_keys = frozenset({"memory_per_node_mb"})
    assert node.ctx().node_memory_mb() == 4096
    assert node.ctx(maxmem_mb=512).node_memory_mb() == 512


def test_npb_uses_cbench_builds_and_skips_class_d(node, monkeypatch):
    for name in ("ep.B.x", "lu.D.x"):
        node.program(f"bin/{name}", 'echo " Mop/s total = 5"; echo " Verification = SUCCESSFUL"')
    assert node.run("npb")[2]["npb_epBx"] == [5]
    assert len(node.calls()) == 1
    node.cfg.nodehwtest_npb_longjobs = True
    assert "npb_luDx" in node.run("npb")[2]


def test_a_missing_part_of_a_test_is_an_error_but_the_rest_runs(node, monkeypatch):
    _install(node, "matmult", monkeypatch)
    (node.root / "bin/mmf").unlink()
    (node.root / "path/numactl").unlink()
    monkeypatch.setenv("PATH", str(node.path) + ":/bin")
    monkeypatch.setattr(hw_run.shutil, "which", lambda *a, **k: None)
    _, text, numeric = node.run("matmult")
    assert "ERROR: matmult: mmf not found" in text
    assert "ERROR: matmult: numactl not found" in text
    assert numeric["matmult_4threads_anycore_mmc128_speedup"] == [3.5]
    assert "socket" not in " ".join(numeric)


def test_low_memory(node):
    (node.proc / "meminfo").write_text("MemTotal: 1000000 kB\nMemFree: 200000 kB\nSwapFree: 0 kB\n")
    with pytest.raises(CannotRun, match="not enough free memory"):
        node.ctx().usable_memory_mb()


def test_cpu_counts(node):
    ctx = node.ctx()
    assert (ctx.sockets(), ctx.cores(), ctx.logical_cpus()) == (2, 4, 8)
    (node.proc / "cpuinfo").write_text("processor : 0\n\nprocessor : 1\n")  # Arm
    assert (ctx.sockets(), ctx.cores(), ctx.logical_cpus()) == (2, 2, 2)
    (node.proc / "cpuinfo").unlink()
    with pytest.raises(CannotRun):
        ctx.cores()


# --- disks -----------------------------------------------------------------

def test_one_filesystem_per_disk(node):
    dirs = {name: node.root / name for name in ("root dir", "home", "data", "ro", "nfs", "boot")}
    for d in dirs.values():
        d.mkdir()
    r = {k: str(v.resolve()).replace(" ", "\\040") for k, v in dirs.items()}
    for disk, part in (("sda", "sda2"), ("sda", "sda3"), ("sdb", "sdb1")):
        (node.sys_block / "devices" / disk / part).mkdir(parents=True)
        (node.sys_block / "devices" / disk / part / "partition").touch()
        (node.sys_block / part).symlink_to(node.sys_block / "devices" / disk / part)
    for dm in ("dm-0", "dm-1"):  # two logical volumes on sda3
        (node.sys_block / dm / "slaves" / "sda3").mkdir(parents=True)
    node.mounts(
        f"/dev/dm-0 {r['root dir']} xfs rw 0 0", f"/dev/dm-1 {r['home']} xfs rw 0 0",
        f"/dev/sdb1 {r['data']} ext4 rw 0 0", f"/dev/sdc1 {r['ro']} ext4 ro 0 0",
        f"server:/x {r['nfs']} nfs4 rw 0 0", "/dev/sda2 /boot xfs rw 0 0",
    )
    assert node.ctx().local_filesystems() == [str(dirs["root dir"].resolve()), str(dirs["data"].resolve())]


def test_configured_filesystem_that_is_not_local_is_an_error(node, monkeypatch):
    _install(node, "iozone", monkeypatch)
    nfs = node.root / "nfs"
    nfs.mkdir()
    node.mounts(f"/dev/sda1 {node.disk.resolve()} xfs rw 0 0", f"server:/x {nfs.resolve()} nfs4 rw 0 0")
    node.cfg.nodehwtest_local_filesystems = [str(node.disk), str(nfs)]
    _, text, _ = node.run("iozone")
    assert f"ERROR: iozone: {nfs} is not a writable directory on a local disk" in text
    assert len(node.calls()) == 1
    node.cfg.nodehwtest_local_filesystems = [str(nfs)]
    assert "no writable local filesystem" in node.run("iozone")[1]


@pytest.mark.parametrize("test", ["iozone", "stress_disk"])
def test_disk_tests_do_not_fill_the_disk(node, monkeypatch, test):
    _install(node, test, monkeypatch)
    monkeypatch.setattr(hw_run.shutil, "disk_usage", lambda _p: type("U", (), {"free": 1000 << 20}))
    _, text, _ = node.run(test)
    assert "has room for 900 MB of the" in text
    assert ("-s 900m" if test == "iozone" else "--hdd 2 --hdd-bytes 450M") in node.calls()[0]
    monkeypatch.setattr(hw_run.shutil, "disk_usage", lambda _p: type("U", (), {"free": 0}))
    assert "no free space" in node.run(test)[1]


# --- timeouts, signals and broken tests ------------------------------------

def test_a_hung_program_is_killed_with_its_children(node, monkeypatch):
    node.program("path/hang", f"sleep 60 & echo $! > {node.root}/child; echo started; wait")
    monkeypatch.setattr(hw_run, "_KILL_WAIT", 0.5)
    ctx = node.ctx()
    start = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        ctx.single([str(node.path / "hang")], timeout=0.5)
    assert time.monotonic() - start < 5
    assert ctx.out.getvalue() == "started\n"
    child = int((node.root / "child").read_text())
    for _ in range(50):
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            break
        time.sleep(0.05)
    else:
        pytest.fail("the hung program's child is still running")


def test_omdiag_that_hangs_is_reported(node, monkeypatch):
    def hang(*_a, **_k):
        raise subprocess.TimeoutExpired("omdiag", 1)

    _install(node, "omdiag", monkeypatch)
    monkeypatch.setattr(HwRun, "single", hang)
    status, _, numeric = node.run("omdiag")
    assert status == 1
    assert numeric["omdiag_hung"] == [8]


def test_a_broken_test_does_not_hide_the_others(node, monkeypatch):
    monkeypatch.setattr(REGISTRY["cpuinfo"], "run", lambda self, ctx: 1 / 0)
    status, text, numeric = node.run("cpuinfo", "meminfo")
    assert status == 1
    assert "ERROR: cpuinfo: stopped by ZeroDivisionError" in text
    assert "cpuinfo_run_error" in numeric
    assert "meminfo_mem_total" in numeric


@pytest.mark.parametrize("signum", [signal.SIGINT, signal.SIGTERM])
def test_a_signal_stops_the_run_and_its_programs(node, monkeypatch, signum):
    _install(node, "streams", monkeypatch)
    node.program("bin/hwtests/stream-10m", f"echo partial; kill -{int(signum)} {os.getpid()}; exec sleep 60")
    before = signal.getsignal(signum)
    start = time.monotonic()
    status, text, _ = node.run("streams", "meminfo", iterations=None)
    assert time.monotonic() - start < 10
    assert status == 128 + signum
    assert "partial\n" in text
    assert f"{hw_run.CBENCH_MARK} TERMINATED by {signum.name}" in text
    assert "FINISHED" not in text
    assert "MODULE meminfo" not in text
    assert signal.getsignal(signum) is before


@pytest.mark.parametrize("when", ["starting", "stopping"])
def test_a_signal_while_programs_start_or_stop_loses_nothing(node, monkeypatch, when):
    """It must neither leave a program running nor drop what the program printed."""
    _install(node, "streams", monkeypatch)
    sleep = "exec sleep 60" if when == "starting" else ""
    node.program("bin/hwtests/stream-10m", f"echo partial; echo $$ > {node.root}/pid; {sleep}")

    if when == "starting":
        class Popen(subprocess.Popen):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                for _ in range(200):
                    if (node.root / "pid").exists() and (node.root / "pid").read_text().strip():
                        break
                    time.sleep(0.05)
                os.kill(os.getpid(), signal.SIGINT)

        monkeypatch.setattr(subprocess, "Popen", Popen)
    else:
        stop = HwRun._stop

        def stop_with_signal(procs):
            os.kill(os.getpid(), signal.SIGINT)
            stop(procs)

        monkeypatch.setattr(HwRun, "_stop", staticmethod(stop_with_signal))

    status, text, _ = node.run("streams", "meminfo")
    assert status == 128 + signal.SIGINT
    assert "partial\n" in text
    assert "TERMINATED by SIGINT" in text
    assert "MODULE meminfo" not in text
    with pytest.raises(ProcessLookupError):
        os.kill(int((node.root / "pid").read_text()), 0)


def test_iterations_and_order(node):
    seen = []
    _, text, numeric = node.run("cpuinfo", "meminfo", iterations=3, shuffle=lambda order: order.reverse(),
                                progress=seen.append)
    assert numeric["cpuinfo_num"] == [8, 8, 8]
    assert re.findall(r"MODULE (\S+)", text) == ["meminfo", "cpuinfo"] * 3
    assert len(seen) == 6


# --- ibport and topspin ----------------------------------------------------

@pytest.mark.parametrize(("comes_up", "goes_down", "result"), [
    (True, True, "PASSED"), (False, True, "FAILED"), (True, False, "FAILED"),
])
def test_ibport(node, monkeypatch, comes_up, goes_down, result):
    monkeypatch.setattr(REGISTRY["ibport"], "_SCRIPTS", str(node.root / "ib"))
    state = node.root / "port"
    state.write_text("down down")
    node.program("ib/check_node_ib_port.sh", f'echo "n1 iblsw1 port $(cat {state})"')
    node.program("ib/upport-node.sh", f'echo "up up" > {state}' if comes_up else "true")
    node.program("ib/downport-node.sh", f'echo "down down" > {state}' if goes_down else "true")
    _, text, numeric = node.run("ibport", iterations=2)
    assert f"RESULT: {result}" in text
    assert numeric["ibport_fail"] == [int(result == "FAILED")]  # the second iteration is skipped
    assert "already run once" in text


def test_ibport_script_that_hangs(node, monkeypatch):
    monkeypatch.setattr(REGISTRY["ibport"], "_SCRIPTS", str(node.root / "ib"))
    monkeypatch.setattr(HwRun, "single", lambda *a, **k: (_ for _ in ()).throw(subprocess.TimeoutExpired("x", 30)))
    _, text, numeric = node.run("ibport")
    assert "still ran after 30 seconds" in text
    assert numeric["ibport_fail"] == [1]


def test_topspin(node, monkeypatch):
    calls = []
    monkeypatch.setattr("cbench.hw_tests.topspin.os.path.isdir", lambda p: True)
    monkeypatch.setattr(HwRun, "single", lambda ctx, argv, **k: calls.append(argv) or ctx.write("4000000 700.5\n"))
    _, _, numeric = node.run("topspin")
    assert numeric["topspin_pci_loopback"] == [700.5]
    assert len(calls) == 6


def test_mpirun_from_the_test_tree_comes_first(node):
    ctx = node.ctx()
    node.program("path/mpirun", "true")
    assert ctx.mpirun(4)[0] == [str(node.path / "mpirun"), "-np", "4"]
    node.program("openmpi/bin/mpirun", "true")
    assert ctx.mpirun(4)[0][0] == str(node.root / "openmpi/bin/mpirun")


# --- the commands ----------------------------------------------------------

def _cli(*args, **env):
    return CliRunner().invoke(cli, ["nodehwtest", *args], env={"COLUMNS": "200", **env})


@pytest.fixture
def fake_proc(node, monkeypatch):
    monkeypatch.setitem(HwRun.__init__.__kwdefaults__, "proc", node.proc)
    monkeypatch.setattr(hw_run.socket, "gethostname", lambda: "n1")
    return node


def test_run_command_writes_numbered_files_that_parse_reads(fake_proc, tmp_path):
    args = ("--ident", "r1", "--match", "^(cpuinfo|meminfo)$", "--cbenchtest", str(tmp_path))
    for _ in range(2):
        assert _cli("run", *args).exit_code == 0
    files = sorted(p.name for p in (tmp_path / "nodehwtest/r1").iterdir())
    assert files == ["n1.node_hw_test.run0001", "n1.node_hw_test.run0002"]
    result = _cli("parse", "--ident", "r1", "--cbenchtest", str(tmp_path), "--store")
    assert result.exit_code == 0, result.output


def test_run_command_reports_a_problem(fake_proc, tmp_path):
    result = _cli("run", "--ident", "r1", "--match", "streams|meminfo", "--quiet", "--cbenchtest", str(tmp_path))
    assert result.exit_code == 1
    assert "ERROR: streams: did not run" in result.output
    _cli("parse", "--ident", "r1", "--cbenchtest", str(tmp_path), "--store")
    from cbench.db import ResultsDB
    [row] = ResultsDB(tmp_path / "cbench_results.db").query(testset="nodehwtest")
    assert (row["status"], row["status_detail"]) == ("ERROR(RUNTIME)", "streams_run_error")


def test_run_command_dump_and_dry_run(fake_proc, tmp_path):
    result = _cli("run", "--dump", "--dry-run", "--match", "cpuinfo", "--small", "--exclude", "x", "--random",
                  "--cbenchtest", str(tmp_path))
    assert result.exit_code == 0
    assert "DRY RUN\nSMALL MODE\n" in result.output
    assert "bogomips" not in result.output
    assert not (tmp_path / "nodehwtest").exists()


@pytest.mark.parametrize(("args", "message"), [
    (["--match", "numa_mem"], "No hardware test matches"),
    (["--match", "("], "not a valid regex"),
    (["--binident", "../x"], "not a plain name"),
    (["--memory-util-factors", "a"], "could not convert"),
    (["--memory-util-factors", "1.5"], "must be above 0"),
    (["--ident", "../../x"], "Path traversal"),
])
def test_run_command_bad_options(tmp_path, args, message):
    result = _cli("run", "--cbenchtest", str(tmp_path), *args)
    assert result.exit_code == 2
    assert message in result.output
    assert not (tmp_path / "nodehwtest").exists()


def test_run_command_lists_tests():
    lines = _cli("run", "--list").output.split("\n")
    assert "memtester    memory" in lines
    assert not any("dmidecode" in ln for ln in lines)
    assert "dmidecode    system" in _cli("run", "--list", "--class", ".").output


def _started(monkeypatch, tmp_path, *args):
    seen = []
    monkeypatch.setattr(nhwt.subprocess, "run", lambda argv, **k: seen.append(argv) or type("R", (), {"returncode": 0}))
    result = _cli("start-jobs", "--ident", "r1", "--nodelist", "n[1-2]", "--cbenchtest", str(tmp_path), *args)
    assert result.exit_code == 0, result.output
    return seen


def test_start_jobs_runs_the_python_tests(monkeypatch, tmp_path):
    (tmp_path / "cluster.yaml").write_text("cluster_name: c1\n")
    [argv] = _started(monkeypatch, tmp_path, "--remote", "--match", "mem|cpu", "--small", "--iterations", "2",
                      "--maxmem", "100", "--remote-cbench", "/opt/cbench", "--config", str(tmp_path / "cluster.yaml"))
    assert argv[:4] == ["pdsh", "-S", "-w", "n1,n2"]
    assert argv[4].endswith(
        f"/opt/cbench nodehwtest run --config {tmp_path}/cluster.yaml --ident r1 --match 'mem|cpu' "
        "--iterations 2 --maxmem 100 --small")
    assert f"export CBENCHTEST={tmp_path};" in argv[4]


def test_start_jobs_batch_script(monkeypatch, tmp_path):
    assert len(_started(monkeypatch, tmp_path, "--batch")) == 2
    script = (tmp_path / "nodehwtest/r1/nhwt-n1.slurm").read_text()
    assert "\ncbench nodehwtest run --ident r1\n" in script


def test_start_jobs_can_still_run_the_perl_tests(monkeypatch, tmp_path):
    [argv] = _started(monkeypatch, tmp_path, "--remote", "--perl", "--class", "cpu")
    assert argv[4].endswith(f"{tmp_path}/nodehwtest/node_hw_test --ident r1 --class cpu")


def test_get_hw_test_run_without_a_run_side():
    with pytest.raises(NotImplementedError, match="fio only has a parser"):
        get_hw_test("fio").run(None)
