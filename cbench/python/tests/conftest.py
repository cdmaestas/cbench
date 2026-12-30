"""Settings for the whole test suite."""

import os

# While a hook runs, git exports GIT_DIR and friends (always in a linked worktree). With
# them set, the `git init`, `config`, `add` and `commit` that some tests run in tmp_path
# act on the real repository instead: the pre-push hook set core.bare and user.name there.
for _name in [n for n in os.environ if n.startswith("GIT_")]:
    del os.environ[_name]
