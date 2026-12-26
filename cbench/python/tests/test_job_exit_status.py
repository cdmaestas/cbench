"""A job script ends with its benchmark's exit status. Runs the real generated bash."""
from __future__ import annotations

import os
import shutil
import subprocess

import pytest
from click.testing import CliRunner

from cbench import templates
from cbench.cli.main import cli

pytestmark = pytest.mark.skipif(shutil.which("bash") is None, reason="bash not installed")


def _exe(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!/bin/bash\n{body}\n")
    path.chmod(0o755)


@pytest.fixture
def tree(tmp_path, monkeypatch):
    """A cbenchtest tree whose mpirun is a stand-in that exits as $FAKE_RC says."""
    ct = tmp_path / "ct"
    _exe(ct / "bin" / "osu_bw", "")
    _exe(tmp_path / "fakempirun", 'echo BENCH-OUTPUT; exit "${FAKE_RC:-0}"')
    shutil.copy(templates._templates_dir() / "cbench_functions", ct)
    (ct / "cluster.yaml").write_text(
        "cluster_name: demo\nmax_nodes: 1\nprocs_per_node: 2\nmax_ppn_procs: {'2': 2}\n"
        f"job_heartbeat_s: 5\njoblaunch_method: openmpi\njoblaunch_cmd: {tmp_path / 'fakempirun'}\n"
        "batch_method: slurm\n")
    monkeypatch.setenv("CBENCHTEST", str(ct))
    monkeypatch.chdir(ct)
    return ct


def _cbench(*args):
    return CliRunner().invoke(cli, list(args), env={"COLUMNS": "200"})


def _gen(run_type):
    r = _cbench("gen-jobs", "--testset", "bandwidth", "--ident", "r1", "--match", "osubw-2ppn-2$",
                "--run-type", run_type)
    assert r.exit_code == 0, r.output


@pytest.mark.parametrize("echo", [[], ["--echo"]], ids=["quiet", "echo"])
@pytest.mark.parametrize(("rc", "state"), [(0, "finished"), (139, "failed")])
def test_interactive_job(tree, monkeypatch, rc, state, echo):
    monkeypatch.setenv("FAKE_RC", str(rc))
    _gen("interactive")
    if echo:
        monkeypatch.setenv("CBENCH_ECHO_OUTPUT", "YES")
    r = _cbench("start-jobs", "--testset", "bandwidth", "--ident", "r1", "--interactive")
    assert r.exit_code == (1 if rc else 0), r.output
    [jobdir] = (tree / "bandwidth" / "r1").iterdir()
    assert f"exited rc={rc}," in next(jobdir.glob("*.heartbeat")).read_text()
    out = next(jobdir.glob("*.o*")).read_text()
    assert "BENCH-OUTPUT" in out and "Cbench elapsed seconds" in out   # the footer still ran
    assert (f"Cbench joblaunch exit status: {rc}" in out) == bool(rc)
    assert state in _cbench("watch", "--testset", "bandwidth", "--ident", "r1").output


@pytest.mark.parametrize("rc", [0, 139])
def test_batch_job(tree, rc):
    _gen("batch")
    [script] = (tree / "bandwidth" / "r1").glob("*/*.slurm")
    r = subprocess.run(["bash", str(script)], capture_output=True, text=True, timeout=30,
                       env={**os.environ, "FAKE_RC": str(rc), "SLURM_JOB_ID": "7"})
    assert r.returncode == rc
    assert "BENCH-OUTPUT" in r.stdout


def _functions(body, cwd, **env):
    script = f'. "{templates._templates_dir() / "cbench_functions"}"\n{body}'
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True, cwd=cwd, timeout=30,
                          env={**os.environ, **env})


@pytest.mark.parametrize("stdin", ["", "in.txt"], ids=["no-stdin", "stdin"])
@pytest.mark.parametrize("tee", ["", "tee.txt"], ids=["no-tee", "tee"])
@pytest.mark.parametrize("mode", [
    {"CBENCH_RUN_TYPE": "BATCH"},
    {"CBENCH_RUN_TYPE": "INTERACTIVE"},
    {"CBENCH_RUN_TYPE": "INTERACTIVE", "CBENCH_ECHO_OUTPUT": "YES"},
], ids=["batch", "interactive", "echo"])
def test_every_way_to_run_keeps_the_status(tmp_path, stdin, tee, mode):
    (tmp_path / "in.txt").write_text("")
    _exe(tmp_path / "bench", "exit $1")
    r = _functions("cbench_run_cmd ./bench 0; echo first=$?; cbench_run_cmd ./bench 5; echo second=$?\n"
                   "cbench_run_cmd ./bench 6; cbench_run_cmd ./bench 0; echo job=$CBENCH_RUN_RC\n",
                   tmp_path, STDOUT_FILE="out.txt", STDIN_FILE=stdin, TEE_FILE=tee, **mode)
    kept = [ln for ln in r.stdout.splitlines() if ln.startswith(("first=", "second=", "job="))]
    assert kept == ["first=0", "second=5", "job=5"], r.stderr


def test_a_command_that_was_not_run_is_a_failure(tmp_path):
    r = _functions("cbench_run_cmd touch ran; exit $?", tmp_path,
                   CBENCH_RUN_TYPE="INTERACTIVE", CBENCH_ECHO_OUTPUT="NO", STDOUT_FILE="out.txt")
    assert r.returncode == 1 and "cannot run a job" in r.stderr
    assert not (tmp_path / "ran").exists()


def test_bonnie_instances_in_the_background_count(tmp_path):
    text = (templates._templates_dir() / "iometadata_bonnie.in").read_text()
    loop = text[text.index("for _ in"):text.rindex("sync")]
    _exe(tmp_path / "bonnie", 'mkdir lock 2>/dev/null && exit 4; exit 0')   # one instance fails
    r = _functions(f"instances=3\nCMD=./bonnie\n{loop}\necho job=$CBENCH_RUN_RC", tmp_path,
                   CBENCH_RUN_TYPE="BATCH")
    assert "job=4" in r.stdout


def test_every_benchmark_template_reports_its_status():
    """A template that launches without cbench_run_cmd would end the job with 0."""
    helpers = {"common_footer.in", "common_header.in", "preamble_header.in", "combobatch.in",
               "hpccinf_txt.in", "xhpl_dat.in", "cbench-test.spec.in"}
    silent = [
        p.name for p in templates._templates_dir().glob("*.in")
        if p.name not in helpers and not p.name.endswith("_header.in")
        and "cbench_run_cmd " not in p.read_text() and "CBENCH_RUN_RC=" not in p.read_text()
    ]
    assert silent == []
