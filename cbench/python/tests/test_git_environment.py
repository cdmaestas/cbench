"""The suite must not touch the repository whose git hook runs it (see conftest.py)."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
def test_git_tests_leave_the_hooks_repository_alone(tmp_path):
    repo = tmp_path / "real"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    config = (repo / ".git/config").read_text()
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--basetemp={tmp_path / 'inner'}",
         "-k", "git_pull", str(Path(__file__).with_name("test_build.py"))],
        env={**{k: v for k, v in os.environ.items() if not k.startswith("PYTEST_")},
             "GIT_DIR": str(repo / ".git"), "GIT_INDEX_FILE": str(repo / ".git/index")},
        cwd=Path(__file__).parents[1], capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stdout
    assert (repo / ".git/config").read_text() == config
    assert not (repo / ".git/index").exists()
