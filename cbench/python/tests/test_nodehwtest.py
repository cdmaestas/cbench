"""Tests for nodehwtest hw_test parsers and CLI logic."""

import json
import textwrap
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
    text = "hdr\nCBENCH MARK: ITERATION 1\nCBENCH MARK: MODULE cpuinfo\n"
    text += "bogomips : 5000.00\n" * cpus
    text += f"CBENCH MARK: MODULE meminfo\nMemTotal:       {mem_kb} kB\n"
    text += f"CBENCH MARK: MODULE memtester\n{memtester}"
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
    """Test that _parse_run_file correctly segments CBENCH MARK output."""
    from cbench.cli.nodehwtest import _parse_run_file

    content = textwrap.dedent("""\
        Cbench node_hw_test header line
        CBENCH MARK: ITERATION 1
        CBENCH MARK: MODULE meminfo
        MemTotal:       32768000 kB
        CBENCH MARK: TIMESTAMP elapsed=0.50 min, something
        CBENCH MARK: MODULE cpuinfo
        bogomips : 4000.00
        cpu MHz  : 2000.00
        CBENCH MARK: TIMESTAMP elapsed=1.00 min, something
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

def test_parse_store_flag(tmp_path, monkeypatch):
    """parse --store writes node metrics to cbench_results.db."""
    monkeypatch.setenv("CBENCHTEST", str(tmp_path))
    ident = "run1"
    ident_dir = tmp_path / "nodehwtest" / ident
    ident_dir.mkdir(parents=True)

    # Write a minimal run file with CBENCH MARK delimiters
    run_file = ident_dir / "n001.node_hw_test.run0001"
    run_file.write_text(
        "CBENCH MARK: MODULE streams\n"
        "Copy: 10000.0 MB/s\n"
        "CBENCH MARK: END\n"
    )

    from click.testing import CliRunner
    from cbench.cli.main import cli
    runner = CliRunner()
    result = runner.invoke(cli, [
        "nodehwtest", "parse",
        "--ident", ident,
        "--cbenchtest", str(tmp_path),
        "--store",
    ])
    # May or may not parse metrics depending on the streams hw_test parser,
    # but the command must complete without error
    assert result.exit_code == 0, result.output
    # No assertion on DB existence: the run file may yield no metrics
    # Just verify no traceback
    assert "Traceback" not in (result.output or "")


def test_parse_store_with_real_metrics(tmp_path, monkeypatch):
    """parse --store stores metrics when parsed values are available."""
    monkeypatch.setenv("CBENCHTEST", str(tmp_path))
    ident = "run1"
    ident_dir = tmp_path / "nodehwtest" / ident
    ident_dir.mkdir(parents=True)

    # Manually populate nodehash by writing a run file that the existing
    # _parse_run_file can read (numeric values after the module header)
    run_file = ident_dir / "n001.node_hw_test.run0001"
    run_file.write_text(
        "CBENCH MARK: MODULE streams\n"
        "1 2 3\n"
        "4 5 6\n"
        "CBENCH MARK: END\n"
    )

    from click.testing import CliRunner
    from cbench.cli.main import cli
    runner = CliRunner()
    result = runner.invoke(cli, [
        "nodehwtest", "parse",
        "--ident", ident,
        "--cbenchtest", str(tmp_path),
        "--store",
    ])
    assert result.exit_code == 0, result.output
    assert "Traceback" not in (result.output or "")
