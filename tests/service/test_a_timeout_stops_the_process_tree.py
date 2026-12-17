"""A job's deadline also cancels the children git and prepare leave behind."""
import os
import signal
import subprocess
import sys
import time

import pytest

from diffox.service.handler import _run


@pytest.mark.skipif(os.name != "posix", reason="the hosted worker uses POSIX process groups")
def test_timeout_kills_a_descendant_that_keeps_running_after_its_parent(tmp_path):
    ready = tmp_path / "ready"
    survived = tmp_path / "survived"
    descendant = (
        "import os,pathlib,time; "
        f"pathlib.Path({str(ready)!r}).write_text(str(os.getpid())); "
        "time.sleep(2); "
        f"pathlib.Path({str(survived)!r}).write_text('still running')"
    )
    parent = (
        "import subprocess,sys,time; "
        f"subprocess.Popen([sys.executable, '-c', {descendant!r}], "
        "stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); "
        "time.sleep(30)"
    )
    try:
        with pytest.raises(subprocess.TimeoutExpired):
            _run([sys.executable, "-c", parent], cwd=str(tmp_path), env={}, timeout=1)
        assert ready.exists(), "the descendant must actually start before testing cancellation"
        time.sleep(1.5)
        assert not survived.exists(), "a cancelled review left its descendant running"
    finally:
        if ready.exists():
            try:
                os.kill(int(ready.read_text()), signal.SIGKILL)
            except ProcessLookupError:
                pass


def test_normal_completion_preserves_stdin_output_and_nonzero_status(tmp_path):
    program = "import sys; print(sys.stdin.read()); print('diagnostic', file=sys.stderr); sys.exit(7)"
    result = _run([sys.executable, "-c", program], cwd=str(tmp_path), env={},
                  stdin="fixture input", timeout=5)
    assert (result.returncode, result.stdout, result.stderr) == (
        7, "fixture input\n", "diagnostic\n")
