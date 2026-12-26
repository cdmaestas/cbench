"""The parsers on the real benchmark output that ships with cbench, whole and cut off."""
from __future__ import annotations

import re
import tarfile
from pathlib import Path

import pytest

from cbench.parsers import get_parser

TARBALL = Path(__file__).parents[2] / "tools" / "testset_output_examples.tar.bz2"
PARSED = re.compile(r"/(com|osu\w+|imb\w*|hpcc|xhpl2?)-\d+ppn-\d+/slurm\.o\d+$")

# (testset, job) → what the run really measured
EXPECTED = {
    ("linpack", "xhpl-1ppn-2"): ("gflops", 88.69),       # HPL 1.x: three checks per result
    ("linpack2", "xhpl2-1ppn-2"): ("gflops", 104.6),     # HPL 2.0: one
    ("linpack2", "xhpl2-1ppn-4"): ("gflops", 164.9),
    ("bandwidth", "com-1ppn-4"): ("unidirectional_max_bw", 3081.143),
    ("latency", "com-1ppn-2"): ("latency", 1.83),
    ("bandwidth", "osubw-1ppn-2"): ("unidir_bw", 1557.328378),
    ("bandwidth", "osubibw-1ppn-2"): ("bidir_bw", 3001.363281),
    ("bandwidth", "osumsgrate-1ppn-2"): ("message_rate", 1729721.35),
    ("bandwidth", "imb-1ppn-2"): ("Exchange_bw_mbs", 2824.46),
    ("collective", "imb-1ppn-4"): ("Barrier_lat_us", 3.79),
    ("mpisanity", "imb-1ppn-4"): ("PingPong_lat_us", 1.83),
    ("hpcc", "hpcc-1ppn-4"): ("hpl", 157.566),
}


@pytest.fixture(scope="module")
def samples():
    found = {}
    with tarfile.open(TARBALL) as tar:
        for member in tar:
            if PARSED.search(member.name):
                testset, _, job = member.name.split("/")[1:4]
                found[testset, job] = tar.extractfile(member).read().decode(errors="replace")
    return found


def _parse(job, text):
    return get_parser(re.sub(r"-\d+ppn-\d+$", "", job)).parse(text)


def test_every_real_run_passes(samples):
    assert len(samples) > 60
    bad = {
        key: r.status for key, text in samples.items()
        if (r := _parse(key[1], text)).status != "PASSED" and "CBENCH NOTICE" not in text
    }
    assert bad == {}


@pytest.mark.parametrize(("key", "expected"), EXPECTED.items(), ids=lambda v: "-".join(map(str, v)))
def test_real_value(samples, key, expected):
    metric, value = expected
    assert _parse(key[1], samples[key]).metrics[metric] == pytest.approx(value)


@pytest.mark.parametrize("key", EXPECTED, ids="-".join)
def test_a_run_cut_off_anywhere_does_not_pass(samples, key):
    lines = samples[key].splitlines()
    # the benchmark's own last lines, without the job script's footer
    while not lines[-1].strip() or lines[-1].startswith("Cbench"):
        lines.pop()
    if "hpcc" in key[1]:
        lines = lines[: lines.index("End of Summary section.") + 1]
    elif "xhpl" in key[1]:
        # HPL counts the passed tests first; what follows adds nothing to that
        lines = lines[: next(i for i, ln in enumerate(lines) if "completed and passed" in ln) + 1]
    assert _parse(key[1], "\n".join(lines)).status == "PASSED"
    passed = [n for n in range(len(lines)) if _parse(key[1], "\n".join(lines[:n])).status == "PASSED"]
    assert passed == []


def test_incomplete_status_says_where_it_stopped(samples):
    osu = samples["bandwidth", "osubw-1ppn-2"]
    r = _parse("osubw-1ppn-2", osu[: osu.index("\n16\t")])
    assert (r.status, r.status_detail) == ("ERROR(INCOMPLETE)", "stopped at 8 of 4194304 bytes")

    imb = samples["bandwidth", "imb-1ppn-2"]
    r = _parse("imb-1ppn-2", imb[: imb.index("# Benchmarking PingPong")])
    assert (r.status, r.status_detail) == ("ERROR(INCOMPLETE)", "no results for PingPong, Exchange")
    r = _parse("imb-1ppn-2", imb[: imb.rindex("      4194304")])
    assert r.status_detail == "Exchange stopped at 2097152 of 4194304 bytes"


def test_imb_size_skipped_for_lack_of_memory_is_not_a_cut(samples):
    imb = samples["bandwidth", "imb-1ppn-2"]
    last = imb[imb.rindex("      4194304"):].splitlines()[0]
    r = _parse("imb-1ppn-2", imb.replace(last, '      4194304 out-of-mem.; needed X=   8.000 GB; use flag "-mem X"'))
    assert r.status == "PASSED"


def test_hpl_result_with_a_failed_check_is_not_the_best(samples):
    """One of a result's three checks failed: its Gflops must not be reported."""
    text = samples["linpack", "xhpl-1ppn-2"]
    last_check = text.rindex("PASSED")
    r = _parse("xhpl-1ppn-2", text[:last_check] + "FAILED" + text[last_check + 6:]
               .replace("1 tests completed and passed", "0 tests completed and passed"))
    assert r.status == "ERROR(FAILED RESIDUALS)"
    assert r.metrics == {}


def test_hpl_without_a_result_does_not_pass(samples):
    text = samples["linpack2", "xhpl2-1ppn-2"]
    unreadable = re.sub(r"^WR00C2L4.*$", "WR00C2L4 ?", text, flags=re.M)
    assert _parse("xhpl2-1ppn-2", unreadable).status == "ERROR(NO RESULT)"
    none = re.sub(r"Finished +1 tests", "Finished      0 tests", unreadable).replace(
        "1 tests completed and passed", "0 tests completed and passed")
    assert _parse("xhpl2-1ppn-2", none).status == "ERROR(NO RESULT)"


def test_rm_failed_keeps_a_good_com_run(samples, tmp_path):
    from click.testing import CliRunner

    from cbench.cli.main import cli

    jobdir = tmp_path / "bandwidth" / "r" / "com-1ppn-4"
    jobdir.mkdir(parents=True)
    (jobdir / "slurm.o1").write_text(samples["bandwidth", "com-1ppn-4"])
    r = CliRunner().invoke(cli, ["rm-failed", "--testset", "bandwidth", "--ident", "r",
                                 "--cbenchtest", str(tmp_path), "--force"])
    assert r.exit_code == 0, r.output
    assert (jobdir / "slurm.o1").exists()
