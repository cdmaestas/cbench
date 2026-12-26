"""Tests for nodehwtest hw_test parsers and CLI logic."""

import json
import textwrap
from pathlib import Path

import pytest
from cbench.hw_tests import REGISTRY, get_hw_test


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

def test_registry_populated():
    expected = {
        "cpuinfo", "meminfo", "streams", "stream2",
        "stress_cpu", "stress_disk", "iozone", "hpcc",
        "npb", "xhpl", "nodeperf", "memtester", "dmidecode",
    }
    assert expected.issubset(set(REGISTRY.keys()))


def test_get_hw_test_unknown():
    assert get_hw_test("bogus_module") is None


# ---------------------------------------------------------------------------
# cpuinfo
# ---------------------------------------------------------------------------

CPUINFO_OUTPUT = textwrap.dedent("""\
    processor       : 0
    bogomips        : 5600.00
    cpu MHz         : 2800.00
    processor       : 1
    bogomips        : 5600.00
    cpu MHz         : 2800.00
""").splitlines()

def test_cpuinfo_parse():
    hw = get_hw_test("cpuinfo")
    data = hw.parse(CPUINFO_OUTPUT)
    assert data["cpuinfo_num"] == 2
    assert abs(data["cpuinfo_bogomips_total"] - 11200.0) < 0.1
    assert abs(data["cpuinfo_cpumhz_total"] - 5600.0) < 0.1


# ---------------------------------------------------------------------------
# meminfo
# ---------------------------------------------------------------------------

MEMINFO_OUTPUT = textwrap.dedent("""\
    MemTotal:       65536000 kB
    MemFree:        32000000 kB
""").splitlines()

def test_meminfo_parse():
    hw = get_hw_test("meminfo")
    data = hw.parse(MEMINFO_OUTPUT)
    assert data["meminfo_mem_total"] == 65536000


# ---------------------------------------------------------------------------
# streams
# ---------------------------------------------------------------------------

STREAMS_OUTPUT = textwrap.dedent("""\
    ====> stream-gcc-O3
    Copy:       12345.6 MB/s
    Scale:      11000.0 MB/s
    Add:         9500.0 MB/s
    Triad:      10000.0 MB/s
    ====> endofstreams
""").splitlines()

def test_streams_parse():
    hw = get_hw_test("streams")
    data = hw.parse(STREAMS_OUTPUT)
    assert data["streams_copy"] == pytest.approx(12.3456, rel=1e-3)
    assert data["streams_triad"] == pytest.approx(10.0, rel=1e-3)
    assert data["streams_failed"] == 0


STREAMS_FAIL_OUTPUT = textwrap.dedent("""\
    ====> stream-gcc
    FAILED validation on array c
    Copy:       0.0 MB/s
    ====> endofstreams
""").splitlines()

def test_streams_fail():
    hw = get_hw_test("streams")
    data = hw.parse(STREAMS_FAIL_OUTPUT)
    assert data["streams_failed"] == 1


# ---------------------------------------------------------------------------
# stream2
# ---------------------------------------------------------------------------

STREAM2_OUTPUT = textwrap.dedent("""\
    Smallest time delta is   9.53674316E-07
    Size  Iter     FILL      COPY     DAXPY       SUM
      30    10   5890.8    9670.5   13937.3    3193.7      23.4
      43    10   6291.8   10116.5   14697.3    3331.9      17.4
""").splitlines()

def test_stream2_parse():
    hw = get_hw_test("stream2")
    data = hw.parse(STREAM2_OUTPUT)
    assert data["stream2_fill"] == pytest.approx(6291.8)
    assert data["stream2_copy"] == pytest.approx(10116.5)
    assert data["stream2_dxapy"] == pytest.approx(14697.3)


# ---------------------------------------------------------------------------
# stress_cpu
# ---------------------------------------------------------------------------

STRESS_CPU_PASS = textwrap.dedent("""\
    Stress Elapsed Time: 5.02 minutes
    stress: info: [1965] successful run completed in 301s
""").splitlines()

STRESS_CPU_FAIL = textwrap.dedent("""\
    Stress Elapsed Time: 5.02 minutes
    stress: error: [1965] something went wrong
""").splitlines()

def test_stress_cpu_pass():
    hw = get_hw_test("stress_cpu")
    data = hw.parse(STRESS_CPU_PASS)
    assert data["stress_cpu_fail"] == 0
    assert data["stress_cpu_minutes"] == pytest.approx(5.02)

def test_stress_cpu_fail():
    hw = get_hw_test("stress_cpu")
    data = hw.parse(STRESS_CPU_FAIL)
    assert data["stress_cpu_fail"] == 1


# ---------------------------------------------------------------------------
# iozone
# ---------------------------------------------------------------------------

IOZONE_OUTPUT = textwrap.dedent("""\
    Parent sees throughput for  4 writers        =   512000.00 KB/sec
    Parent sees throughput for  4 readers        =   614400.00 KB/sec
    Parent sees throughput for  4 random writers =   204800.00 KB/sec
    Parent sees throughput for  4 random readers =   256000.00 KB/sec
""").splitlines()

def test_iozone_parse():
    hw = get_hw_test("iozone")
    data = hw.parse(IOZONE_OUTPUT)
    assert data["iozone_write"] == pytest.approx(512.0)
    assert data["iozone_read"] == pytest.approx(614.4)
    assert data["iozone_randomwrite"] == pytest.approx(204.8)
    assert data["iozone_randomread"] == pytest.approx(256.0)


# ---------------------------------------------------------------------------
# fio (iozone replacement — same four throughput metrics)
# ---------------------------------------------------------------------------

FIO_OUTPUT = textwrap.dedent("""\
    seqwrite: (groupid=0, jobs=1): err= 0: pid=100: Mon Jan 1 00:00:00 2026
      write: IOPS=125k, BW=512MB/s (512MB/s)(30.0GiB/60001msec)
    seqread: (groupid=1, jobs=1): err= 0: pid=101: Mon Jan 1 00:01:00 2026
      read: IOPS=150k, BW=614.4MB/s (644MB/s)(36.0GiB/60001msec)
    randwrite: (groupid=2, jobs=1): err= 0: pid=102: Mon Jan 1 00:02:00 2026
      write: IOPS=50.0k, BW=204.8MB/s (215MB/s)(12.0GiB/60001msec)
    randread: (groupid=3, jobs=1): err= 0: pid=103: Mon Jan 1 00:03:00 2026
      read: IOPS=62.5k, BW=256MB/s (268MB/s)(15.0GiB/60001msec)
""").splitlines()


def test_fio_parse():
    hw = get_hw_test("fio")
    data = hw.parse(FIO_OUTPUT)
    assert data["fio_write"] == pytest.approx(512.0)
    assert data["fio_read"] == pytest.approx(614.4)
    assert data["fio_randomwrite"] == pytest.approx(204.8)
    assert data["fio_randomread"] == pytest.approx(256.0)


def test_fio_test_class_is_disk():
    assert get_hw_test("fio").test_class == "disk"


def test_fio_mib_unit_conversion():
    """fio reporting MiB/s is converted to decimal MB/s."""
    hw = get_hw_test("fio")
    data = hw.parse([
        "seqread: (groupid=0, jobs=1): err= 0: pid=1:",
        "  read: IOPS=1k, BW=1000MiB/s (1049MB/s)(1.0GiB/1msec)",
    ])
    # 1000 MiB/s = 1000 * 1024^2 / 1e6 = 1048.576 MB/s
    assert data["fio_read"] == pytest.approx(1048.576)
    assert data["fio_randomread"] == 0.0


def test_fio_randrw_job_maps_to_random():
    """A mixed randrw job emits both read: and write: — both are random."""
    hw = get_hw_test("fio")
    data = hw.parse([
        "randrw: (groupid=0, jobs=1): err= 0: pid=1:",
        "  read: IOPS=10k, BW=100MB/s (100MB/s)(6.0GiB/60s)",
        "  write: IOPS=10k, BW=50MB/s (50MB/s)(3.0GiB/60s)",
    ])
    assert data["fio_randomread"] == pytest.approx(100.0)
    assert data["fio_randomwrite"] == pytest.approx(50.0)
    assert data["fio_read"] == 0.0
    assert data["fio_write"] == 0.0


# ---------------------------------------------------------------------------
# hpcc
# ---------------------------------------------------------------------------

HPCC_OUTPUT = textwrap.dedent("""\
    HPC Challenge Benchmark version 1.5.0
    Begin of Summary section.
    HPL_Tflops=1.234
    StarDGEMM_Gflops=45.6
    PTRANS_GBs=7.89
    StarRandomAccess_GUPs=0.012
    StarSTREAM_Triad=12.34
    MPIFFT_Gflops=5.67
    End of Summary section.
""").splitlines()

def test_hpcc_parse():
    hw = get_hw_test("hpcc")
    data = hw.parse(HPCC_OUTPUT)
    assert data["hpcc_hpl_gflops"] == pytest.approx(1234.0)
    assert data["hpcc_dgemm_gflops"] == pytest.approx(45.6)
    assert data["hpcc_fail"] == 0

def test_hpcc_fail():
    hw = get_hw_test("hpcc")
    data = hw.parse(["HPC Challenge Benchmark version 1.5.0"])
    assert data["hpcc_fail"] == 1


# ---------------------------------------------------------------------------
# npb
# ---------------------------------------------------------------------------

NPB_OUTPUT = textwrap.dedent("""\
    ====> bt.C.1
    Mop/s total     =      234.56
    Time in seconds =       10.12
    Verification    =      SUCCESSFUL
    ====> cg.C.1
    Mop/s total     =      567.89
    Time in seconds =        5.01
    Verification    =      UNSUCCESSFUL
""").splitlines()

def test_npb_parse():
    hw = get_hw_test("npb")
    data = hw.parse(NPB_OUTPUT)
    assert data["npb_btC1"] == pytest.approx(234.56)
    assert data["npb_cgC1"] == pytest.approx(567.89)
    assert data["npb_error"] == 1


# ---------------------------------------------------------------------------
# memtester
# ---------------------------------------------------------------------------

# As node_hw_test writes it: one memtester per CPU, between begin/end marks. The
# FAILURE line is memtester 4.3.0's own format.
MEMTESTER_ONE = """\
====> process {i}/2 begin
memtester version 4.3.0 (64-bit)
got  1024MB (1073741824 bytes), trying mlock ...locked.
Loop 1/1:
  Stuck Address       : ok
  Random Value        : ok
  Compare XOR         : ok

Done.
====> process {i}/2 end
"""
MEMTESTER_OUTPUT = (
    MEMTESTER_ONE.format(i=1) + MEMTESTER_ONE.format(i=2) + "Memtester Elapsed Time: 10.5 minutes\n"
)
MEMTESTER_BAD_OUTPUT = MEMTESTER_OUTPUT.replace(
    "Random Value        : ok",
    "Random Value        : FAILURE: 0x5a5a5a5a5a5a5a5a != 0x5a5a5a5a5a5a5a5b at offset 0x01f3a2c0.",
    1,
)


def _memtester(text):
    return get_hw_test("memtester").parse(text.splitlines())


def test_memtester_pass():
    data = _memtester(MEMTESTER_OUTPUT)
    assert data["memtester_fail"] == 0
    assert data["memtester_incomplete"] == 0
    assert data["memtester_error"] == 0
    assert data["memtester_loops"] == 1
    assert data["memtester_elapsed_minutes"] == pytest.approx(10.5)


def test_memtester_reports_bad_memory():
    assert _memtester(MEMTESTER_BAD_OUTPUT)["memtester_fail"] == 1


def test_memtester_one_killed_process_is_incomplete():
    data = _memtester(MEMTESTER_OUTPUT.replace("Done.\n", "", 1))
    assert data["memtester_incomplete"] == 1


def test_memtester_without_output_is_incomplete():
    assert _memtester("")["memtester_incomplete"] == 1


def test_memtester_refused_run_is_an_error():
    data = _memtester("ERROR: memtester.run() we can only lock 64 KB out of 1024 MB required")
    assert data["memtester_error"] == 1
    assert data["memtester_incomplete"] == 0


# ---------------------------------------------------------------------------
# comparing against a saved baseline
# ---------------------------------------------------------------------------

def _write_node(ident_dir, node, cpus=64, mem_kb=263000000, memtester=MEMTESTER_OUTPUT):
    ident_dir.mkdir(parents=True, exist_ok=True)
    text = "hdr\n=====<Cbench>==========> ITERATION 1\n=====<Cbench>==========> MODULE cpuinfo\n"
    text += "bogomips : 5000.00\n" * cpus
    text += f"=====<Cbench>==========> MODULE meminfo\nMemTotal:       {mem_kb} kB\n"
    text += f"=====<Cbench>==========> MODULE memtester\n{memtester}=====<Cbench>==========> FINISHED\n"
    (ident_dir / f"{node}.node_hw_test.run0001").write_text(text)


@pytest.fixture
def baseline(tmp_path):
    """Eight identical healthy nodes and the targets saved from them."""
    ident_dir = tmp_path / "nodehwtest" / "run1"
    for i in range(1, 9):
        _write_node(ident_dir, f"n{i}")
    _parse_against(tmp_path, "--characterize", "--save-targets", "base")
    return ident_dir


def _parse_against(cbenchtest, *args):
    from click.testing import CliRunner

    from cbench.cli.nodehwtest import nodehwtest_group

    result = CliRunner().invoke(
        nodehwtest_group,
        ["parse", "--ident", "run1", "--cbenchtest", str(cbenchtest), *args],
        env={"COLUMNS": "200"},
    )
    assert result.exit_code == 0, result.output
    return result.output


def test_baseline_unchanged_nodes_are_not_outliers(tmp_path, baseline):
    assert "No outliers detected" in _parse_against(tmp_path, "--load-targets", "base")


@pytest.mark.parametrize(
    ("change", "metric"),
    [
        ({"memtester": MEMTESTER_BAD_OUTPUT}, "memtester_fail"),
        ({"memtester": MEMTESTER_OUTPUT.replace("Done.\n", "", 1)}, "memtester_incomplete"),
        ({"cpus": 32}, "cpuinfo_num"),
        ({"mem_kb": 131500000}, "meminfo_mem_total"),
    ],
    ids=["bad-memory", "memtester-killed", "lost-cpus", "lost-memory"],
)
def test_baseline_flags_a_change_where_all_nodes_agreed(tmp_path, baseline, change, metric):
    _write_node(baseline, "n4", **change)
    out = _parse_against(tmp_path, "--load-targets", "base", "--output", "json")
    rows = json.loads(out[out.index("[\n") : out.rindex("]") + 1])
    assert {"n4"} == {r["node"] for r in rows}
    row = next(r for r in rows if r["test"] == metric)
    assert row["stddev"] == 0
    assert row["delta_pct"] is None  # there is no spread to express it in
    table = _parse_against(tmp_path, "--load-targets", "base")
    assert metric in table and "n/a" in table


def test_baseline_ignores_rounding_and_tiny_drift(tmp_path, baseline):
    _write_node(
        baseline, "n4", mem_kb=263000004,
        memtester=MEMTESTER_OUTPUT.replace("10.5 minutes", "10.50004 minutes"),
    )
    assert "No outliers detected" in _parse_against(tmp_path, "--load-targets", "base")


# ---------------------------------------------------------------------------
# dmidecode
# ---------------------------------------------------------------------------

DMIDECODE_OUTPUT = textwrap.dedent("""\
    Handle 0x0000
    BIOS Information
        Vendor: American Megatrends Inc.
        Version: F12
        Release Date: 01/01/2020
    Handle 0x0001
    System Information
        Manufacturer: Dell Inc.
        Product Name: PowerEdge R640
    Handle 0x0004
    Processor Information
        Socket Designation: CPU1
        Max Speed: 3200 MHz
""").splitlines()

def test_dmidecode_parse():
    hw = get_hw_test("dmidecode")
    data = hw.parse(DMIDECODE_OUTPUT)
    assert data["dmidecode_bios_version"] == "F12"
    assert data["dmidecode_system_product"] == "PowerEdge R640"
    assert data["dmidecode_cpu_max_mhz"] == 3200.0


# ---------------------------------------------------------------------------
# parse_run_file integration
# ---------------------------------------------------------------------------

def test_parse_run_file(tmp_path):
    """Test that _parse_run_file correctly segments Cbench mark output."""
    from cbench.cli.nodehwtest import _parse_run_file

    content = textwrap.dedent("""\
        Cbench node_hw_test header line
        =====<Cbench>==========> ITERATION 1
        =====<Cbench>==========> MODULE meminfo
        MemTotal:       32768000 kB
        =====<Cbench>==========> TIMESTAMP elapsed=0.50 min, something
        =====<Cbench>==========> MODULE cpuinfo
        bogomips : 4000.00
        cpu MHz  : 2000.00
        =====<Cbench>==========> TIMESTAMP elapsed=1.00 min, something
    """)
    run_file = tmp_path / "n001.node_hw_test.run0001"
    run_file.write_text(content)

    numeric, strings, elapsed = _parse_run_file(run_file)

    assert "meminfo_mem_total" in numeric
    assert numeric["meminfo_mem_total"][0] == 32768000
    assert "cpuinfo_num" in numeric
    assert numeric["cpuinfo_num"][0] == 1


# ---------------------------------------------------------------------------
# gen-jobs CLI
# ---------------------------------------------------------------------------

def test_gen_jobs_cli(tmp_path):
    from click.testing import CliRunner
    from cbench.cli.main import cli

    runner = CliRunner()
    result = runner.invoke(cli, [
        "nodehwtest", "gen-jobs",
        "--nodelist", "n[1-3]",
        "--ident", "testrun",
        "--cbenchtest", str(tmp_path),
    ])
    assert result.exit_code == 0, result.output
    nodelist_file = tmp_path / "nodehwtest" / "testrun" / "nodelist"
    assert nodelist_file.exists()
    assert "nodelist=n[1-3]" in nodelist_file.read_text()


# ---------------------------------------------------------------------------
# pdsh expansion
# ---------------------------------------------------------------------------

def test_expand_pdsh_range():
    from cbench.cli.nodehwtest import _expand_pdsh
    nodes = _expand_pdsh("n[1-3,5]")
    assert nodes == ["n1", "n2", "n3", "n5"]

def test_expand_pdsh_plain():
    from cbench.cli.nodehwtest import _expand_pdsh
    nodes = _expand_pdsh("n001,n002")
    assert nodes == ["n001", "n002"]

def test_expand_pdsh_single():
    from cbench.cli.nodehwtest import _expand_pdsh
    assert _expand_pdsh("node42") == ["node42"]


# ---------------------------------------------------------------------------
# parse --store
# ---------------------------------------------------------------------------

def test_parse_store_with_real_metrics(tmp_path):
    from cbench.db import ResultsDB

    _real_run(tmp_path, "run1", "zima1", "healthy")
    result = _parse_real(tmp_path, "run1", "--store")
    assert result.exit_code == 0, result.output
    [row] = ResultsDB(tmp_path / "cbench_results.db").query(testset="nodehwtest")
    assert row["metrics"]["cpuinfo_num"]["value"] == 4


# ---------------------------------------------------------------------------
# real node_hw_test output (fixtures/nodehwtest: zima1, memtester 4.3.0, with only
# memtester's progress counter removed)
# ---------------------------------------------------------------------------

FIXTURES = Path(__file__).parent / "fixtures" / "nodehwtest"
MARK = "=====<Cbench>==========>"


def _real_run(cbenchtest, ident, node, name, old="", new=""):
    text = (FIXTURES / f"zima1_{name}.txt").read_text()
    if old:
        assert old in text
        text = text.replace(old, new)
    ident_dir = cbenchtest / "nodehwtest" / ident
    ident_dir.mkdir(parents=True, exist_ok=True)
    path = ident_dir / f"{node}.node_hw_test.run0001"
    path.write_text(text)
    return path


def _parse_real(cbenchtest, ident, *args):
    from click.testing import CliRunner

    from cbench.cli.nodehwtest import nodehwtest_group

    return CliRunner().invoke(
        nodehwtest_group,
        ["parse", "--ident", ident, "--cbenchtest", str(cbenchtest), *args],
        env={"COLUMNS": "200"},
    )


def test_mark_is_the_one_node_hw_test_writes():
    from cbench.cli.nodehwtest import CBENCH_MARK

    perl = (Path(__file__).parents[2] / "cbench.pl").read_text()
    assert f'$cbench_mark_prefix = "{CBENCH_MARK}";' in perl


@pytest.mark.parametrize(
    ("name", "flags"),
    [("healthy", (0, 0, 0)), ("killed", (0, 1, 0)), ("refused", (0, 0, 1))],
)
def test_real_run_file(name, flags):
    from cbench.cli.nodehwtest import _parse_run_file

    numeric, _, _ = _parse_run_file(FIXTURES / f"zima1_{name}.txt")
    assert numeric["cpuinfo_num"] == [4]
    assert numeric["meminfo_mem_total"] == [7705324]
    got = tuple(numeric[f"memtester_{k}"] for k in ("fail", "incomplete", "error"))
    assert got == tuple([f] for f in flags)


def test_module_time_goes_to_the_module_that_ran():
    from cbench.cli.nodehwtest import _parse_run_file

    numeric, _, _ = _parse_run_file(FIXTURES / "zima1_healthy.txt")
    assert numeric["memtester_elapsed"] == [pytest.approx(0.3)]
    assert numeric["meminfo_elapsed"] == [0]


def test_longer_memtester_is_not_an_outlier(tmp_path):
    for node in ("n1", "n2"):
        _real_run(tmp_path, "run1", node, "healthy")
    assert _parse_real(tmp_path, "run1", "--characterize", "--save-targets", "b").exit_code == 0
    _real_run(tmp_path, "run1", "n2", "healthy", "Time: 0.216666666666667", "Time: 0.233333333333333")
    result = _parse_real(tmp_path, "run1", "--load-targets", "b")
    assert result.exit_code == 0
    assert "No outliers detected" in result.output


def test_no_measurements_is_an_error_and_saves_nothing(tmp_path):
    _real_run(tmp_path, "run1", "n1", "healthy", MARK, "SOME OTHER MARK")
    result = _parse_real(tmp_path, "run1", "--characterize", "--save-targets", "b", "--store")
    assert result.exit_code == 1
    assert "no measurements in n1.node_hw_test.run0001" in result.output
    assert not (tmp_path / "nodehwtest" / "run1" / "b").exists()
    assert not (tmp_path / "cbench_results.db").exists()


def test_no_run_files_is_an_error(tmp_path):
    (tmp_path / "nodehwtest" / "run1").mkdir(parents=True)
    assert _parse_real(tmp_path, "run1").exit_code == 1


def test_one_unreadable_node_is_named_and_the_rest_are_parsed(tmp_path):
    _real_run(tmp_path, "run1", "n1", "healthy")
    _real_run(tmp_path, "run1", "n2", "healthy").write_text("")
    result = _parse_real(tmp_path, "run1")
    assert result.exit_code == 1
    assert "no measurements in n2.node_hw_test.run0001" in result.output
    assert "parsed 1 files for 1 nodes" in result.output


@pytest.mark.parametrize("end", ["", f"{MARK} TERMINATED by SIGINT\n"], ids=["crashed", "interrupted"])
def test_unfinished_run_is_an_error(tmp_path, end):
    """What node_hw_test leaves behind when memtester is not installed: no memtester
    result to compare, so nothing else would show that the memory was not tested."""
    path = _real_run(tmp_path, "run1", "n1", "healthy")
    path.write_text(path.read_text().split("====> process 1/4 begin")[0] + end)
    result = _parse_real(tmp_path, "run1")
    assert result.exit_code == 1
    assert "n1.node_hw_test.run0001 did not finish" in result.output


# ---------------------------------------------------------------------------
# the status `parse --store` records
# ---------------------------------------------------------------------------

def _stored(cbenchtest, **filters):
    from cbench.db import ResultsDB

    rows = ResultsDB(cbenchtest / "cbench_results.db").query(testset="nodehwtest", **filters)
    return {r["jobname"]: r for r in rows}


@pytest.mark.parametrize(
    ("name", "old", "new", "status", "detail"),
    [
        ("healthy", "", "", "PASSED", ""),
        ("killed", "", "", "ERROR(INCOMPLETE)", "memtester_incomplete"),
        ("refused", "", "", "ERROR(RUNTIME)", "memtester_error"),
        ("healthy", "Solid Bits          : ok", "Solid Bits          : FAILURE: 0x5a != 0x5b at offset 0x01f3a2c0.",
         "ERROR(FAILED VERIFICATION)", "memtester_fail"),
        ("healthy", f"{MARK} FINISHED", f"{MARK} TERMINATED by SIGINT",
         "ERROR(INCOMPLETE)", "n1.node_hw_test.run0001 did not finish"),
    ],
    ids=["healthy", "killed", "refused", "bad-memory", "unfinished"],
)
def test_store_status_is_the_nodes_own(tmp_path, name, old, new, status, detail):
    _real_run(tmp_path, "run1", "n1", name, old, new)
    _parse_real(tmp_path, "run1", "--store")
    row = _stored(tmp_path)["n1"]
    assert (row["status"], row["status_detail"]) == (status, detail)
    assert row["metrics"]["cpuinfo_num"]["value"] == 4


def test_store_replaces_the_row_of_a_node_that_became_unreadable(tmp_path):
    for node in ("n1", "n2"):
        _real_run(tmp_path, "run1", node, "healthy")
    _parse_real(tmp_path, "run1", "--store")
    assert _stored(tmp_path)["n2"]["status"] == "PASSED"

    _real_run(tmp_path, "run1", "n2", "healthy").write_text("")
    result = _parse_real(tmp_path, "run1", "--store")
    assert "1 of them stored as ERROR" in result.output
    rows = _stored(tmp_path)
    assert rows["n1"]["status"] == "PASSED"
    assert rows["n2"]["status"] == "ERROR(NO RESULTS)"
    assert rows["n2"]["metrics"] == {}
    assert list(_stored(tmp_path, status="ERROR")) == ["n2"]


def test_store_one_bad_run_of_several_is_not_passed(tmp_path):
    bad = _real_run(tmp_path, "run1", "n1", "killed")
    bad.rename(bad.with_name("n1.node_hw_test.run0002"))
    _real_run(tmp_path, "run1", "n1", "healthy")
    _parse_real(tmp_path, "run1", "--store", "--lastnruns", "2")
    assert _stored(tmp_path)["n1"]["status"] == "ERROR(INCOMPLETE)"


def test_store_with_class_keeps_a_failure_outside_it(tmp_path):
    _real_run(tmp_path, "run1", "n1", "killed")
    _parse_real(tmp_path, "run1", "--store", "--class", "cpu")
    row = _stored(tmp_path)["n1"]
    assert "memtester_incomplete" not in row["metrics"]
    assert (row["status"], row["status_detail"]) == ("ERROR(INCOMPLETE)", "memtester_incomplete")


@pytest.mark.parametrize(
    ("module", "output", "status"),
    [
        ("streams", "Validation FAILED", "ERROR(FAILED VERIFICATION)"),
        ("ibport", "RESULT: FAILED", "ERROR(FAILED VERIFICATION)"),
        ("xhpl", "FAILED", "ERROR(FAILED VERIFICATION)"),
        ("xhpl2", "Memory allocation failed", "ERROR(FAILED VERIFICATION)"),
        ("hpcc", "", "ERROR(FAILED VERIFICATION)"),
        ("mpqc", "====> water", "ERROR(FAILED VERIFICATION)"),
        ("stress_cpu", "", "ERROR(FAILED VERIFICATION)"),
        ("stress_disk", "", "ERROR(FAILED VERIFICATION)"),
        ("topspin", "HCA Firmware Check FAIL", "ERROR(FAILED VERIFICATION)"),
        ("fpck", "====> process 1/1 begin\nFAIL\n====> process 1/1 end", "ERROR(FAILED VERIFICATION)"),
        ("ctcs_memtst", "====> process 1/1 begin\nFailure\n====> process 1/1 end",
         "ERROR(FAILED VERIFICATION)"),
        ("ctcs_memtst", "====> process 1/1 begin\nCeiling\n====> process 1/1 end", "ERROR(INCOMPLETE)"),
        ("npb", "Verification = UNSUCCESSFUL", "ERROR(FAILED VERIFICATION)"),
        ("nodeperf", "error: cannot run", "ERROR(RUNTIME)"),
        ("omdiag", "====> chassis fans\nResult : Failed", "ERROR(FAILED VERIFICATION)"),
        ("omdiag", "could not locate the omdiag binary", "ERROR(RUNTIME)"),
        ("omdiag", "Error! Invalid XSL path", "ERROR(RUNTIME)"),
        ("omdiag", "====> chassis fans\nkilled by alarm", "ERROR(INCOMPLETE)"),
        # not a flag: a benchmark number, and a run that passed
        ("cpuinfo", "bogomips : 4000.00", "PASSED"),
        ("stress_cpu", "stress: info: [1] successful run completed in 5s", "PASSED"),
        ("npb", "Verification = SUCCESSFUL", "PASSED"),
        ("ibport", "STATUS: ibport already run once...skipping", "PASSED"),
    ],
)
def test_every_parsers_flags_set_the_status(module, output, status):
    from cbench.cli.nodehwtest import _dispatch, _flag_problems, _node_status

    numeric: dict = {}
    _dispatch(module, output.split("\n"), numeric, {})
    assert _node_status(_flag_problems(numeric))[0] == status


# What each test writes when it runs to its end: the formats are those of the programs'
# own printf calls and of the hw_test Perl modules.
_FPCK_CPU = "\n".join(f" test {k} PASS" for k in range(1, 5))
_CTCS_CPU = "Ceiling: 1024K\nAttempting: 1024K\nTesting: 262144 integers, 1024K\n OK."


def _per_cpu(*outputs):
    """run_process_per_cpu's format. None: a process that printed nothing gets no marks."""
    n = len(outputs)
    return "\n".join(
        f"====> process {i}/{n} begin\n{out}\n====> process {i}/{n} end"
        for i, out in enumerate(outputs, start=1) if out is not None
    )


COMPLETE = {
    "npb": (
        "====> ep.B , Thu Dec 24 10:00:00 MST 2026\n Mop/s total     =   50.12\n Verification    =   SUCCESSFUL\n"
        "====> cg.B , Thu Dec 24 10:01:00 MST 2026\n Mop/s total     =  900.50\n Verification    =   SUCCESSFUL\n"
        "====> endofnpb"
    ),
    "xhpl2": (
        "====> 4ppn\n"
        "T/V                N    NB     P     Q               Time                 Gflops\n"
        "--------------------------------------------------------------------------------\n"
        "WR11C2R4       16384   512     2     2              12.34              3.210e+02\n"
        "--------------------------------------------------------------------------------\n"
        "||Ax-b||_oo/(eps*(||A||_oo*||x||_oo+||b||_oo)*N)=        0.0023498 ...... PASSED\n"
        "Finished      1 tests with the following results:\n"
        "              1 tests completed and passed residual checks,"
    ),
    "nodeperf": "\n".join([
        "====> NORMAL nodeperf2-nompi",
        "(0 of 1): NN lda=15000 ldb= 192 ldc=15000 0 0 0 30123.456 mem=1024 MB  n1",
        "Number of errors found=0 Total Error detected=0",
    ] * 2 + ["====> endofnodeperf"]),
    "fpck": "\n".join([_per_cpu(_FPCK_CPU, _FPCK_CPU)] * 2),
    "ctcs_memtst": "\n".join([_per_cpu(_CTCS_CPU, _CTCS_CPU)] * 2),
    "ibport": "STATUS: IB port was UP/UP in initial check\nRESULT: PASSED",
}


def _module_status(module, output):
    from cbench.cli.nodehwtest import _dispatch, _flag_problems, _node_status

    numeric: dict = {}
    _dispatch(module, output.split("\n"), numeric, {})
    return _node_status(_flag_problems(numeric))


@pytest.mark.parametrize("module", COMPLETE)
def test_a_complete_run_has_no_problem(module):
    assert _module_status(module, COMPLETE[module]) == ("PASSED", "")


@pytest.mark.parametrize(
    ("module", "output"),
    [
        *((module, "sh: command not found") for module in COMPLETE),
        ("npb", "====> endofnpb"),  # no binaries installed
        ("npb", COMPLETE["npb"].replace(" Verification    =   SUCCESSFUL\n", "", 1)),
        ("xhpl2", COMPLETE["xhpl2"].split("Finished")[0]),
        ("xhpl2", "====> 4ppn\nFinished      0 tests with the following results:"),
        ("nodeperf", "====> NORMAL nodeperf2-nompi\n====> endofnodeperf"),
        ("nodeperf", COMPLETE["nodeperf"].replace("(0 of 1)", "killed", 1)),
        ("fpck", _per_cpu(_FPCK_CPU, "Allocating 1024 bytes")),
        ("fpck", _per_cpu(None, _FPCK_CPU)),
        ("fpck", _per_cpu(_FPCK_CPU, None)),
        ("fpck", _per_cpu(_FPCK_CPU, None) + "\n" + _per_cpu(_FPCK_CPU, _FPCK_CPU)),
        ("ctcs_memtst", _per_cpu(_CTCS_CPU, "Error: usage")),
        ("ctcs_memtst", _per_cpu(None, _CTCS_CPU)),
        ("ctcs_memtst", _per_cpu(_CTCS_CPU, None)),
        ("ibport", "STATUS: IB port was UP/UP in initial check"),
    ],
)
def test_a_test_that_did_not_finish_is_incomplete(module, output):
    assert _module_status(module, output) == ("ERROR(INCOMPLETE)", f"{module}_incomplete")


@pytest.mark.parametrize(
    ("module", "output", "metric"),
    [
        ("fpck", _per_cpu(" test 1 FAIL at offset 3", None), "fpck_fail"),
        ("ctcs_memtst", _per_cpu("Failure Context: ", None), "ctcs_memtst_fail"),
    ],
)
def test_a_fault_counts_when_the_last_cpu_printed_nothing(module, output, metric):
    assert get_hw_test(module).parse(output.split("\n"))[metric] == 1


@pytest.mark.parametrize(
    ("line", "error"),
    [
        ("Number of errors found=0 Total Error detected=1e-12", 0),
        ("Number of errors found=3 Total Error detected=0.5", 1),
        ("0: Error at C(1,2): Act=1 Comp=2 Err=1 Tot=1", 1),
    ],
)
def test_nodeperf_error_is_not_set_by_a_good_run(line, error):
    assert get_hw_test("nodeperf").parse([line])["nodeperf_error"] == error


def _add_module(path, module, output=""):
    """Append a module to a run file, before its FINISHED mark."""
    text = path.read_text()
    section = f"{MARK} MODULE {module}\n{MARK} TIMESTAMP elapsed=0.5 min, now\n{output}"
    path.write_text(text.replace(f"{MARK} FINISHED", f"{section}{MARK} FINISHED"))


@pytest.mark.parametrize("module", COMPLETE)
def test_a_test_that_wrote_nothing_is_stored_as_incomplete(tmp_path, module):
    """xhpl2 writes nothing to the run file when it finds no mpirun."""
    _add_module(_real_run(tmp_path, "run1", "n1", "healthy"), module)
    result = _parse_real(tmp_path, "run1", "--store")
    assert f"n1: {module}_incomplete ERROR(INCOMPLETE)" in result.output
    row = _stored(tmp_path)["n1"]
    assert (row["status"], row["status_detail"]) == ("ERROR(INCOMPLETE)", f"{module}_incomplete")
    assert {k for k in row["metrics"] if k.startswith(module)} == {f"{module}_incomplete", f"{module}_elapsed"}


def test_a_silent_test_followed_by_another_is_noticed(tmp_path):
    """The next module's mark, not only the end of the run, ends a silent test."""
    from cbench.cli.nodehwtest import _parse_run_file

    numeric, _, _ = _parse_run_file(_real_run(
        tmp_path, "run1", "n1", "healthy",
        f"{MARK} MODULE meminfo", f"{MARK} MODULE xhpl2\n{MARK} MODULE meminfo"))
    assert numeric["xhpl2_incomplete"] == [1]
    assert numeric["meminfo_mem_total"] == [7705324]
    assert "xhpl2_gflops" not in numeric  # a 0 would pull a baseline's mean down


def test_a_dry_run_has_no_measurements(tmp_path):
    path = _real_run(tmp_path, "run1", "n1", "healthy")
    path.write_text("".join(ln for ln in path.read_text().splitlines(True) if MARK in ln))
    result = _parse_real(tmp_path, "run1")
    assert result.exit_code == 1
    assert "no measurements in n1.node_hw_test.run0001" in result.output


def test_a_problem_the_baseline_cannot_show_is_printed(tmp_path):
    # The baseline has no xhpl2_incomplete: it was saved before the flag existed.
    for node in ("n1", "n2"):
        _real_run(tmp_path, "run1", node, "healthy")
    _parse_real(tmp_path, "run1", "--characterize", "--save-targets", "old")
    _add_module(tmp_path / "nodehwtest" / "run1" / "n2.node_hw_test.run0001", "xhpl2")
    out = _parse_real(tmp_path, "run1", "--load-targets", "old").output
    assert "n2: xhpl2_incomplete ERROR(INCOMPLETE)" in out
    assert "n1: " not in out

    # Every baseline node had the problem, so no node differs from it.
    _add_module(tmp_path / "nodehwtest" / "run1" / "n1.node_hw_test.run0001", "xhpl2")
    _parse_real(tmp_path, "run1", "--characterize", "--save-targets", "bad")
    out = _parse_real(tmp_path, "run1", "--load-targets", "bad").output
    assert "n1: xhpl2_incomplete" in out and "n2: xhpl2_incomplete" in out


def test_status_is_the_worst_problem_and_the_detail_names_them_all():
    from cbench.cli.nodehwtest import _flag_problems, _node_status

    problems = _flag_problems({"a_incomplete": [1.0], "b_error": [1.0], "c_fail": [0.0, 1.0], "d_fail": [0.0]})
    assert _node_status(problems) == ("ERROR(FAILED VERIFICATION)", "a_incomplete; b_error; c_fail")


def test_consumers_show_a_failed_node_as_failed(tmp_path):
    from click.testing import CliRunner

    from cbench import mcp_tools
    from cbench.cli.main import cli

    _real_run(tmp_path, "run1", "n1", "healthy")
    _real_run(tmp_path, "run1", "n2", "killed")
    _parse_real(tmp_path, "run1", "--store")

    def query(status):
        out = CliRunner().invoke(
            cli, ["query", "--status", status, "--output", "json", "--cbenchtest", str(tmp_path)])
        return [r["jobname"] for r in json.loads(out.output)]

    assert query("PASSED") == ["n1"]
    assert query("ERROR") == query("ERROR(INCOMPLETE)") == ["n2"]
    found = mcp_tools.query_results(status="ERROR", cbenchtest=str(tmp_path))
    assert [r["jobname"] for r in found["results"]] == ["n2"]
    by_status = mcp_tools.status(cbenchtest=str(tmp_path))["results_db"]["runs_by_status"]
    assert by_status == {"PASSED": 1, "ERROR(INCOMPLETE)": 1}


def test_dashboard_counts_and_filters_a_failed_node(tmp_path):
    pytest.importorskip("flask")
    from cbench.cli.serve import _make_flask_app

    _real_run(tmp_path, "run1", "n1", "healthy")
    _real_run(tmp_path, "run1", "n2", "killed")
    _parse_real(tmp_path, "run1", "--store")
    client = _make_flask_app(tmp_path / "cbench_results.db").test_client()
    summary = client.get("/api/summary").get_json()
    assert (summary["passed"], summary["failed"]) == (1, 1)
    assert [r["jobname"] for r in client.get("/api/results?status=ERROR").get_json()] == ["n2"]
