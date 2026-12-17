"""Shared isolation for context tests that shell out to `git`.

`git_context` spawns git children that inherit `os.environ`, so the developer's
own `~/.gitconfig` (or `/etc/gitconfig`) can silently change what the code under
test observes — `log.follow`, `log.showSignature`, `blame.ignoreRevsFile` and
`commit.gpgsign` all did exactly that. Isolating this per-test was opt-in and
therefore forgettable, which is why the suite could not see those defects; make
it autouse so no future test can omit it.
"""

import pytest


@pytest.fixture(autouse=True)
def isolate_git_config(monkeypatch):
    """Neuter global/system git config for this test *and* for git children."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", "/dev/null")
    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "0")
