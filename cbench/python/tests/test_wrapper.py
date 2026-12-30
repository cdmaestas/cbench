"""The packaged /usr/bin/cbench wrapper must actually run the CLI.

The wrapper did ``python3 -m cbench.cli.main``; that module defines the click group
but has no ``__main__`` guard, so every installed cbench (RPM and DEB, bundled and
native) exited 0 having printed nothing. Nothing noticed, because exit 0 looks like
success. These tests run the wrapper's target the way the wrapper does and require
the CLI's output.
"""

import re
import subprocess
import sys
from pathlib import Path

WRAPPER = Path(__file__).resolve().parents[1] / "packaging" / "cbench.wrapper"


def _target_module() -> str:
    exec_line = [ln for ln in WRAPPER.read_text().splitlines() if ln.startswith("exec ")]
    assert len(exec_line) == 1, "wrapper must end in a single exec line"
    m = re.fullmatch(r'exec python3 -m (\S+) "\$@"', exec_line[0])
    assert m, f"unexpected wrapper exec line: {exec_line[0]!r}"
    return m.group(1)


def _run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", _target_module(), *args],
        capture_output=True, text=True, timeout=60, check=False,
        cwd=Path(__file__).parents[1],  # from the repository root, "cbench" is another directory
    )


def test_wrapper_target_prints_the_cli_help():
    r = _run("--help")
    assert r.returncode == 0, r.stderr
    assert r.stdout.startswith("Usage: cbench "), repr(r.stdout[:200])
    assert "gen-jobs" in r.stdout and "parse" in r.stdout


def test_wrapper_target_runs_subcommands_and_reports_their_exit_status():
    # a command that must fail: a silent no-op target would exit 0 with no output
    r = _run("query", "--cbenchtest", "/nonexistent-cbench-test-dir")
    assert r.returncode != 0
    assert "No results database" in r.stdout + r.stderr


def test_wrapper_target_reports_the_installed_version():
    r = _run("--version")
    assert r.returncode == 0 and r.stdout.startswith("cbench, version "), r.stdout
