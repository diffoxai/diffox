"""`diffox touch`: the third command, which reads a customer's files and calls nobody.

The property worth testing is not the picture (`tests/context/` owns that) but what the
command REFUSES to be: a stage that can fail a review, or that reaches for a credential.
So these run it with a stdin that is not a payload, with a relative root, and in a child
whose whole environment is a single `PATH`.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import signal
import subprocess
import sys

import pytest

from diffox.harness import cli

#: The changed file and its one caller, side by side at the top of the clone: the caller's
#: `from pricing import …` is the script-style import of the file beside it, which is the
#: one place a one-segment import resolves (`context.touch._CallerText`). (They were
#: `lib.py` and `app.py` until the first fix round, when an import was matched by the
#: file's stem and the index refused a stem as common as `lib`; that test is gone, and
#: the names stayed.)
_PRICING = "def compute_total(x):\n    return x\n"
_CHECKOUT = "from pricing import compute_total\n\n\ndef run():\n    return compute_total(1)\n"


def _repo(tmp_path):
    root = tmp_path / "clone"
    root.mkdir()
    (root / "pricing.py").write_text(_PRICING, encoding="utf-8")
    (root / "checkout.py").write_text(_CHECKOUT, encoding="utf-8")
    return root


def _diff(*changed: str) -> str:
    """A unified diff that changes one line of each file named: the smallest thing `git diff` writes for a
    file, section header and hunk both."""
    return "".join(f"diff --git a/{name} b/{name}\n--- a/{name}\n+++ b/{name}\n@@ -1 +1 @@\n-old\n+new\n"
                   for name in changed)


def _payload(*changed: str) -> str:
    """The prepared payload as far as this command reads it: the `diff`. It was `{"file_context": {name:
    "x"}}`, which is what the command read until 2026-10-13 and which a real payload does not always carry —
    `prepare` leaves a changed file out of `file_context` when it does not admit its body. The tests at the
    foot of this file build theirs with the real `prepare`."""
    return json.dumps({"diff": _diff(*changed)})


def _run(monkeypatch, stdin: str, *argv: str) -> int:
    monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
    return cli.main(["touch", *argv])


def _read(out) -> dict:
    return json.loads(out.read_text(encoding="utf-8"))


def _error(name: str) -> dict:
    """The whole of what the command writes when there is no picture: the picture's own
    keys with nothing in them, and the reason."""
    return {"changed": [], "asked": [], "unread": [], "callers": {}, "indexed": 0, "reached": None,
            "more": None, "truncated": False, "seconds": None, "error": name}


@pytest.fixture(autouse=True)
def limits(monkeypatch):
    """EVERY TEST HERE RUNS THE COMMAND INSIDE THE TEST PROCESS, and the command lowers its
    own address-space limit. It also puts the limit back, but a test suite is the wrong
    place to find out whether that works on the machine it happens to run on: `setrlimit`
    is replaced for the whole file by a recorder, and the list is what the tests of the
    limit read. The subprocess tests below set the real one, in a child."""
    asked: list = []
    try:
        import resource
    except ImportError:          # a platform with no limits to set
        return asked
    monkeypatch.setattr(resource, "setrlimit", lambda which, pair: asked.append((which, pair)))
    return asked


def test_it_writes_the_picture_for_the_files_the_payload_names(tmp_path, monkeypatch):
    root = _repo(tmp_path)
    out = tmp_path / "touch.json"
    code = _run(monkeypatch, _payload("pricing.py"), "--root", str(root), "--out", str(out))
    assert code == 0
    picture = _read(out)
    assert picture["changed"] == ["pricing.py"]
    assert [c["file"] for c in picture["callers"]["pricing.py"]] == ["checkout.py"], (
        "control: the caller outside the change is found, so the empty results below mean something"
    )
    assert "error" not in picture


@pytest.mark.parametrize("stdin, error", [
    ("not json at all", "UnreadablePayload"),
    ("[1, 2]", "UnreadablePayload"),
    # NO `diff`, OR ONE THAT IS NOT TEXT: a payload that cannot say what changed. The third is the shape this
    # command read before it read the diff — the changed files as keys of `file_context` — and it is not enough.
    ("{}", "UnreadablePayload"),
    ('{"diff": 7}', "UnreadablePayload"),
    ('{"diff": null}', "UnreadablePayload"),
    ('{"diff": ["diff --git a/pricing.py b/pricing.py"]}', "UnreadablePayload"),
    ('{"file_context": {"pricing.py": "x"}}', "UnreadablePayload"),
    # A DIFF THAT NAMES NO FILE.
    ('{"diff": ""}', "NoChangedFiles"),
    ('{"diff": "x"}', "NoChangedFiles"),
    ('{"diff": "@@ -1 +1 @@\\n-old\\n+new\\n"}', "NoChangedFiles"),
    # 200,000 opening brackets: `json` raises `RecursionError`, which is not a `ValueError`,
    # and the command left with a traceback and exit 1
    pytest.param("[" * 200_000, "UnreadablePayload", id="nested past the recursion limit"),
])
def test_an_unreadable_payload_is_a_recorded_error_and_exit_zero(
        tmp_path, monkeypatch, capsys, stdin, error):
    out = tmp_path / "touch.json"
    code = _run(monkeypatch, stdin, "--root", str(_repo(tmp_path)), "--out", str(out))
    assert code == 0, "a missing picture must never fail a review"
    written = _read(out)
    assert written == _error(error)
    # NOT COUNTED IS NOT ZERO. The key is there and it is `None`: nothing looked for callers,
    # so "0 more" would be a measurement nobody made (`CLAUDE.md`), and it is the same value
    # the picture itself writes when it is not whole.
    assert "more" in written and written["more"] is None
    # AND NOT TIMED IS NOT ZERO SECONDS: no walk ran, and `0.0` in the column a slow checkout is read from
    # says one ran and took no time.
    assert "seconds" in written and written["seconds"] is None
    err = capsys.readouterr().err
    assert "not json at all" not in err and "Traceback" not in err, (
        "the payload carries customer code and must not be echoed")


def test_a_relative_root_is_refused_with_exit_two_and_writes_nothing(tmp_path, monkeypatch):
    out = tmp_path / "touch.json"
    code = _run(monkeypatch, _payload("pricing.py"), "--root", "clone", "--out", str(out))
    assert code == 2
    assert not out.exists()


def test_a_failure_inside_the_walk_is_recorded_not_raised(tmp_path, monkeypatch):
    import diffox.context.touch as touch_module

    def _boom(*a, **k):
        raise RuntimeError("customer code: def secret(): ...")

    monkeypatch.setattr(touch_module, "touch", _boom)
    out = tmp_path / "touch.json"
    code = _run(monkeypatch, _payload("pricing.py"), "--root", str(_repo(tmp_path)), "--out", str(out))
    assert code == 0
    picture = _read(out)
    assert picture["error"] == "RuntimeError"
    assert "secret" not in json.dumps(picture)


def test_an_unwritable_out_is_exit_zero_with_one_line_on_stderr(tmp_path, monkeypatch, capsys):
    out = tmp_path / "no-such-directory" / "touch.json"
    code = _run(monkeypatch, _payload("pricing.py"), "--root", str(_repo(tmp_path)), "--out", str(out))
    assert code == 0, "nothing reads a result that could not be written, so the review must not fail for it"
    err = capsys.readouterr().err.strip().splitlines()
    assert len(err) == 1 and err[0].startswith("diffox touch:")
    assert not out.parent.exists(), "control: the failure was the missing directory, not something else"


@pytest.mark.parametrize("given", ["0", "-5", "soon", "nan", "inf", ""])
def test_a_budget_that_is_not_a_positive_number_falls_back_to_the_default(
        tmp_path, monkeypatch, given):
    import diffox.context.touch as touch_module

    seen = []
    real = touch_module.touch

    def _spy(root, changed, *, budget_s, **kw):
        seen.append(budget_s)
        return real(root, changed, budget_s=budget_s, **kw)

    monkeypatch.setattr(touch_module, "touch", _spy)
    out = tmp_path / "touch.json"
    code = _run(monkeypatch, _payload("pricing.py"), "--root", str(_repo(tmp_path)),
                "--out", str(out), "--budget", given)
    assert code == 0 and seen == [touch_module.DEFAULT_BUDGET_S]


def test_a_float_budget_is_taken_as_given(tmp_path, monkeypatch):
    import diffox.context.touch as touch_module

    seen = []
    real = touch_module.touch
    monkeypatch.setattr(touch_module, "touch",
                        lambda r, c, *, budget_s, **kw: (seen.append(budget_s),
                                                         real(r, c, budget_s=budget_s, **kw))[1])
    _run(monkeypatch, _payload("pricing.py"), "--root", str(_repo(tmp_path)),
         "--out", str(tmp_path / "t.json"), "--budget", "2.5")
    assert seen == [2.5]


# --- every failure path exits 0 -----------------------------------------------------------


@pytest.mark.parametrize("raised", [
    UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte"),
    OSError("stdin went away"),
    MemoryError(),
    RecursionError("maximum recursion depth exceeded"),
])
def test_a_stdin_that_cannot_be_read_is_an_unreadable_payload_too(tmp_path, monkeypatch, raised):
    """Reading is where a payload too large for memory fails, and decoding is where one
    nested past the interpreter's limit does: neither is an `OSError` or a `ValueError`, and
    each used to leave the command with a traceback and exit 1."""
    class _Broken:
        def read(self):
            raise raised

    out = tmp_path / "touch.json"
    monkeypatch.setattr(sys, "stdin", _Broken())
    assert cli.main(["touch", "--root", str(_repo(tmp_path)), "--out", str(out)]) == 0
    assert _read(out)["error"] == "UnreadablePayload"


def test_a_stdin_that_is_not_there_is_recorded_under_its_own_name(tmp_path, monkeypatch, capsys):
    """Whatever nobody foresaw is still a recorded error and exit 0: the class name, and
    nothing of the message."""
    out = tmp_path / "touch.json"
    monkeypatch.setattr(sys, "stdin", None)
    assert cli.main(["touch", "--root", str(_repo(tmp_path)), "--out", str(out)]) == 0
    assert _read(out) == _error("AttributeError")
    assert capsys.readouterr().err == ""


def test_a_module_that_cannot_be_imported_is_a_recorded_error_and_exit_zero(
        tmp_path, monkeypatch, capsys):
    """The import of the picture's module sat OUTSIDE the `try`, so the one failure a broken
    install produces — the module is not there, or one of its imports is not — was exit 1.
    `None` in `sys.modules` is how Python is told that a module cannot be imported; the
    control is the first test of this file, where the same call finds its caller."""
    monkeypatch.setitem(sys.modules, "diffox.context.touch", None)
    out = tmp_path / "touch.json"
    code = _run(monkeypatch, _payload("pricing.py"), "--root", str(_repo(tmp_path)), "--out", str(out))
    assert code == 0
    assert _read(out) == _error("ModuleNotFoundError")
    assert capsys.readouterr().err == "", "the class name is in the file; nothing is printed"


# --- the result file is written whole or not at all ---------------------------------------


def _fail_replace(monkeypatch):
    def refuse(src, dst):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(cli.os, "replace", refuse)


def _fail_midway(monkeypatch):
    real = cli.os.fdopen

    class _HalfWritten:
        def __init__(self, handle):
            self.handle = handle

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.handle.close()

        def write(self, text):
            self.handle.write(text[: len(text) // 2])
            self.handle.flush()
            raise OSError(28, "No space left on device")

    monkeypatch.setattr(cli.os, "fdopen", lambda fd, *a, **k: _HalfWritten(real(fd, *a, **k)))


@pytest.mark.parametrize("fail", [_fail_replace, _fail_midway])
def test_a_write_that_fails_leaves_no_half_a_result_and_no_scratch_file(
        tmp_path, monkeypatch, capsys, fail):
    """The service parses `--out` as JSON. Written in place, a write cut short — a full
    disk, a kill — left the first half of a document there. The result is written beside
    `--out` and moved onto it, so `--out` holds a whole result or what it held before; here
    it held an earlier one, and still does. The scratch file is not left behind either."""
    out = tmp_path / "out" / "touch.json"
    out.parent.mkdir()
    out.write_text('{"earlier": true}', encoding="utf-8")
    root = _repo(tmp_path)
    fail(monkeypatch)
    code = _run(monkeypatch, _payload("pricing.py"), "--root", str(root), "--out", str(out))
    assert code == 0
    assert _read(out) == {"earlier": True}
    assert [p.name for p in out.parent.iterdir()] == ["touch.json"]
    err = capsys.readouterr().err.strip().splitlines()
    assert len(err) == 1 and err[0].startswith("diffox touch: could not write")


class _EpipeStderr:
    def write(self, text):
        raise BrokenPipeError(32, "Broken pipe")


def _closed_stderr():
    stream = io.StringIO()
    stream.close()
    return stream


@pytest.mark.parametrize("stderr", [_closed_stderr, _EpipeStderr, lambda: None],
                         ids=["closed", "broken pipe", "not there"])
def test_a_write_that_fails_with_nowhere_to_say_so_is_still_exit_zero(
        tmp_path, monkeypatch, capsys, stderr):
    """`_write_whole` says "never raises", and its one line on stderr was written from inside
    the handler with nothing around it: a closed stderr (`ValueError`) or a reader that went
    away (`OSError`) turned a result that could not be written into a traceback and exit 1.
    With NO stderr the line did something quieter and also wrong — `print(file=None)` means
    stdout, which this command never writes to. The line is lost in all three; the exit
    code and the scratch file are not, and stdout stays empty."""
    out = tmp_path / "out" / "touch.json"
    out.parent.mkdir()
    root = _repo(tmp_path)
    _fail_replace(monkeypatch)
    monkeypatch.setattr(sys, "stderr", stderr())
    code = _run(monkeypatch, _payload("pricing.py"), "--root", str(root), "--out", str(out))
    assert code == 0
    assert list(out.parent.iterdir()) == [], "the scratch file is still removed"
    assert capsys.readouterr().out == ""


def test_a_write_that_succeeds_replaces_the_earlier_result_and_leaves_one_file(
        tmp_path, monkeypatch):
    """The control for the test above: with nothing failing, the same call replaces the
    earlier result, and the directory holds the result and nothing else."""
    out = tmp_path / "out" / "touch.json"
    out.parent.mkdir()
    out.write_text('{"earlier": true}', encoding="utf-8")
    code = _run(monkeypatch, _payload("pricing.py"), "--root", str(_repo(tmp_path)), "--out", str(out))
    assert code == 0 and _read(out)["changed"] == ["pricing.py"]
    assert [p.name for p in out.parent.iterdir()] == ["touch.json"]


def test_a_result_that_cannot_be_serialised_is_exit_zero_and_no_file(tmp_path, monkeypatch, capsys):
    import diffox.context.touch as touch_module

    monkeypatch.setattr(touch_module, "touch", lambda *a, **k: {"callers": object()})
    out = tmp_path / "touch.json"
    code = _run(monkeypatch, _payload("pricing.py"), "--root", str(_repo(tmp_path)), "--out", str(out))
    assert code == 0 and not out.exists()
    assert [p.name for p in tmp_path.iterdir()] == ["clone"]
    assert "TypeError" in capsys.readouterr().err


# --- the command bounds itself -------------------------------------------------------------


@pytest.mark.skipif(not hasattr(signal, "setitimer"), reason="this platform has no interval timer")
def test_the_command_is_killed_by_its_own_alarm_when_the_index_runs_past_the_budget(tmp_path):
    """`--budget` bounds the walk from inside; nothing inside can stop the index. So the
    command arms an alarm a grace past its budget (`cli._TOUCH_GRACE_S`) and leaves the
    signal's default action in place: the process dies, by signal, having written nothing.
    Here the picture is replaced by one that sleeps for ten minutes, under a budget of a
    fifth of a second — and the grace is a fifth of a second too, in the child: what is
    tested is that the alarm kills, not how long the real grace is, and the test used to
    sit out all of it.

    A CLOCK IS ACCEPTABLE HERE because nothing is asserted about how fast the command is.
    What is asserted is the SIGNAL it died of and the file it did not write; the only
    time bound is the test's own patience (two minutes), there so that a command with no
    alarm fails the test instead of hanging the suite for the ten minutes it would sleep.
    """
    root = _repo(tmp_path)
    out = tmp_path / "touch.json"
    script = (
        "import sys, time\n"
        "import diffox.context.touch as picture\n"
        "picture.touch = lambda *a, **k: time.sleep(600)\n"
        "from diffox.harness import cli\n"
        "cli._TOUCH_GRACE_S = 0.2\n"
        "sys.exit(cli.main(sys.argv[1:]))\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", script, "touch", "--root", str(root), "--out", str(out),
         "--budget", "0.2"],
        input=_payload("pricing.py"), capture_output=True, text=True, timeout=120,
        env={"PATH": os.pathsep.join([os.path.dirname(sys.executable), os.defpath])}, cwd=root,
    )
    assert done.returncode == -signal.SIGALRM, (done.returncode, done.stderr)
    assert not out.exists()
    assert [p.name for p in tmp_path.iterdir()] == ["clone"], "no scratch file either"


@pytest.mark.skipif(not hasattr(signal, "setitimer"), reason="this platform has no interval timer")
def test_the_alarm_is_set_a_grace_past_the_budget_and_taken_back_on_return(
        tmp_path, monkeypatch):
    """Armed while the picture is drawn, at the budget plus the grace; and disarmed when the
    command returns, because `main` is also called in-process (by this file) and an alarm
    left running would kill its caller half a minute later."""
    import diffox.context.touch as touch_module

    seen = []
    real = touch_module.touch

    def _spy(root, changed, *, budget_s, **kw):
        seen.append(signal.getitimer(signal.ITIMER_REAL)[0])
        return real(root, changed, budget_s=budget_s, **kw)

    monkeypatch.setattr(touch_module, "touch", _spy)
    assert signal.getitimer(signal.ITIMER_REAL) == (0.0, 0.0), "control: nothing armed before"
    code = _run(monkeypatch, _payload("pricing.py"), "--root", str(_repo(tmp_path)),
                "--out", str(tmp_path / "t.json"), "--budget", "300")
    assert code == 0
    assert cli._TOUCH_GRACE_S > 0, "positive control: there is a grace, so the alarm is PAST the budget"
    assert len(seen) == 1 and 300 < seen[0] <= 300 + cli._TOUCH_GRACE_S
    assert signal.getitimer(signal.ITIMER_REAL) == (0.0, 0.0)


def test_the_command_lowers_its_own_address_space_and_gives_it_back(tmp_path, monkeypatch, limits):
    """Two gibibytes, on the soft limit only, so that a repository cannot make this child
    take the worker's memory; and the limit the process had is put back when the command
    returns, for the same reason the alarm is. `limits` records what `setrlimit` was asked."""
    resource = pytest.importorskip("resource")
    hard = resource.RLIM_INFINITY
    monkeypatch.setattr(resource, "getrlimit", lambda which: (resource.RLIM_INFINITY, hard))
    out = tmp_path / "touch.json"
    code = _run(monkeypatch, _payload("pricing.py"), "--root", str(_repo(tmp_path)), "--out", str(out))
    assert code == 0 and _read(out)["changed"] == ["pricing.py"]
    assert limits == [
        (resource.RLIMIT_AS, (2 * 1024 ** 3, hard)),
        (resource.RLIMIT_AS, (resource.RLIM_INFINITY, hard)),
    ]


def test_a_limit_already_below_two_gibibytes_is_left_alone(tmp_path, monkeypatch, limits):
    resource = pytest.importorskip("resource")
    monkeypatch.setattr(resource, "getrlimit", lambda which: (1024 ** 3, 1024 ** 3))
    out = tmp_path / "touch.json"
    assert _run(monkeypatch, _payload("pricing.py"), "--root", str(_repo(tmp_path)),
                "--out", str(out)) == 0
    assert limits == [], "the command only ever lowers"


@pytest.mark.parametrize("refusal", [ValueError("current limit exceeds maximum limit"),
                                     OSError(1, "Operation not permitted")])
def test_a_platform_that_refuses_the_limit_still_gets_its_picture(tmp_path, monkeypatch, refusal):
    """macOS often refuses `RLIMIT_AS`. The limit is a second belt; the picture is the job."""
    resource = pytest.importorskip("resource")

    def refuse(which, pair):
        raise refusal

    monkeypatch.setattr(resource, "getrlimit",
                        lambda which: (resource.RLIM_INFINITY, resource.RLIM_INFINITY))
    monkeypatch.setattr(resource, "setrlimit", refuse)
    out = tmp_path / "touch.json"
    code = _run(monkeypatch, _payload("pricing.py"), "--root", str(_repo(tmp_path)), "--out", str(out))
    assert code == 0
    assert [c["file"] for c in _read(out)["callers"]["pricing.py"]] == ["checkout.py"]


# --- one default budget, and the new fields ------------------------------------------------


def test_the_default_budget_is_the_modules_own(tmp_path, monkeypatch):
    """With no `--budget` the command uses `context.touch.DEFAULT_BUDGET_S` — READ from the
    module when the command runs, which is what the second half shows by changing it. The
    service passes the same object."""
    import diffox.context.touch as touch_module

    seen = []
    real = touch_module.touch
    monkeypatch.setattr(touch_module, "touch",
                        lambda r, c, *, budget_s, **kw: (seen.append(budget_s),
                                                         real(r, c, budget_s=budget_s, **kw))[1])
    args = ("--root", str(_repo(tmp_path)), "--out", str(tmp_path / "t.json"))
    assert _run(monkeypatch, _payload("pricing.py"), *args) == 0
    assert seen == [touch_module.DEFAULT_BUDGET_S] == [20]
    monkeypatch.setattr(touch_module, "DEFAULT_BUDGET_S", 7)
    assert _run(monkeypatch, _payload("pricing.py"), *args) == 0
    assert seen[1:] == [7]


def test_what_was_asked_and_what_was_unread_pass_through_untouched(tmp_path, monkeypatch):
    """The command adds nothing to and takes nothing from the picture's own record: a
    changed file that is not in the checkout is named `unread`, and the picture says it is
    not whole. The control is the first test of this file, where both files are there."""
    root = _repo(tmp_path)
    out = tmp_path / "touch.json"
    assert _run(monkeypatch, _payload("pricing.py"), "--root", str(root), "--out", str(out)) == 0
    whole = _read(out)
    assert whole["asked"] == ["pricing.py"] and whole["unread"] == [] and whole["truncated"] is False
    assert _run(monkeypatch, _payload("pricing.py", "gone.py"), "--root", str(root), "--out", str(out)) == 0
    partial = _read(out)
    assert partial["unread"] == ["gone.py"] and partial["truncated"] is True
    assert partial["asked"] == [] and partial["callers"] == {} and partial["more"] is None
    assert "error" not in partial


def test_it_never_reaches_load_env(tmp_path, monkeypatch):
    """`load_env` reads a `.env` from the working directory, which in the service is the
    customer's clone. The command that reads that clone must not be able to reach it."""
    def _forbidden(*a, **k):
        raise AssertionError("load_env was reached")

    monkeypatch.setattr(cli, "load_env", _forbidden)
    out = tmp_path / "touch.json"
    assert _run(monkeypatch, _payload("pricing.py"), "--root", str(_repo(tmp_path)), "--out", str(out)) == 0
    assert _read(out)["changed"] == ["pricing.py"]
    # control: the patch is on the name `main` really calls for the other subcommands
    with pytest.raises(AssertionError, match="load_env was reached"):
        monkeypatch.setattr(sys, "stdin", io.StringIO("{}"))
        cli.main(["review"])


def test_it_runs_in_a_child_whose_environment_is_only_PATH(tmp_path):
    """The whole point of `touch_env`: no HOME, no key, no `.env` path. The child must work
    from that alone.

    WHAT THIS DOES NOT SHOW. A `.env` is planted in the child's working directory and its
    value is looked for in what the child PRINTED — which shows that nothing echoed it, not
    that nothing read it. The proof that the file is never reached is the test above, where
    `load_env` is replaced by something that raises."""
    root = _repo(tmp_path)
    (root / ".env").write_text("GOOGLE_API_KEY=planted\n", encoding="utf-8")
    out = tmp_path / "touch.json"
    env = {"PATH": os.pathsep.join([os.path.dirname(sys.executable), os.defpath])}
    done = subprocess.run(
        [sys.executable, "-m", "diffox.harness.cli", "touch", "--root", str(root), "--out", str(out)],
        input=_payload("pricing.py"), env=env, cwd=root, capture_output=True, text=True, timeout=120,
    )
    assert done.returncode == 0, done.stderr
    assert "HOME" not in env and "GOOGLE_API_KEY" not in env, "control: the child really had no more than PATH"
    assert [c["file"] for c in _read(out)["callers"]["pricing.py"]] == ["checkout.py"]
    assert "planted" not in done.stdout + done.stderr


# --- the changed files are the ones the diff names: the REAL `prepare`, piped into the real command ----------

def _git(root, *args):
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


def _write(root, files: dict):
    for name, body in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")


def _two_commits(tmp_path, base: dict, change):
    """A repository with a base commit and a head commit; `change(root)` makes the second."""
    root = tmp_path / "clone"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "T")
    _write(root, base)
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "base")
    change(root)
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "head")
    return root


def _prepared(root, *limits: str) -> dict:
    """What `diffox prepare` prints for the head commit of `root`: the command itself, through `cli.main`."""
    printed = io.StringIO()
    with contextlib.redirect_stdout(printed):
        assert cli.main(["prepare", "--repo-root", str(root), "--base", "HEAD~1", "--head", "HEAD", *limits]) == 0
    return json.loads(printed.getvalue())


def _touched(tmp_path, monkeypatch, payload: dict, root) -> dict:
    out = tmp_path / "touch.json"
    assert _run(monkeypatch, json.dumps(payload), "--root", str(root), "--out", str(out)) == 0
    return _read(out)


_WIDEN = "def widen(x):\n    return x + 1\n"
_USES_WIDEN = "from pkg.target import widen\n\n\ndef {name}():\n    return widen(1)\n"
#: A changed file `prepare` will not admit under `--max-file-chars 600`: it is the caller of the other changed
#: file, and long.
_BIG = _USES_WIDEN.format(name="run") + "".join(f"\n\ndef filler_{n}():\n    return {n}\n" for n in range(60))
_TREE = {"pkg/target.py": _WIDEN, "app/big.py": _BIG, "app/outside.py": _USES_WIDEN.format(name="outside")}


def _edit_both(root):
    _write(root, {"pkg/target.py": _WIDEN.replace("x + 1", "x + 2"),
                  "app/big.py": _BIG + "\n\ndef added():\n    return widen(2)\n"})


@pytest.fixture(scope="module")
def edited_both(tmp_path_factory):
    """`_TREE`, and a head commit that edits both `pkg/target.py` and its caller `app/big.py`. Read-only — `prepare`
    and the command only read it — so it is built once for the tests that bound what `prepare` admits."""
    return _two_commits(tmp_path_factory.mktemp("edited-both"), _TREE, _edit_both)


def test_a_changed_file_prepare_did_not_admit_is_still_a_changed_file(tmp_path, monkeypatch, edited_both):
    """🔴 THE DEFECT, WITH THE PRODUCT'S OWN TWO COMMANDS. `prepare` leaves a changed file out of `file_context`
    when its body is not admitted, and this command read the changed files from those keys: `app/big.py`,
    changed in the same commit, was drawn as a caller "outside this pull request" of the file changed beside it."""
    root = edited_both
    payload = _prepared(root, "--max-file-chars", "600")
    assert sorted(payload["file_context"]) == ["pkg/target.py"], "positive control: `app/big.py` was not admitted"
    assert "diff --git a/app/big.py b/app/big.py" in payload["diff"], "positive control: and the diff names it"

    picture = _touched(tmp_path, monkeypatch, payload, root)

    assert "error" not in picture and picture["truncated"] is False
    assert picture["changed"] == ["app/big.py", "pkg/target.py"]
    assert [row["file"] for row in picture["callers"]["pkg/target.py"]] == ["app/outside.py"], (
        "a file of the pull request was drawn as a caller outside it")


def test_a_changed_file_past_the_file_cap_is_still_a_changed_file(tmp_path, monkeypatch, edited_both):
    """The other bound that keeps a body out: `--max-files`. With room for one file, the most-changed one is
    admitted and the other is not — and both are changed."""
    root = edited_both
    payload = _prepared(root, "--max-files", "1")
    assert len(payload["file_context"]) == 1, "positive control: one of the two changed files has no body"

    picture = _touched(tmp_path, monkeypatch, payload, root)

    assert picture["changed"] == ["app/big.py", "pkg/target.py"]
    assert [row["file"] for row in picture["callers"]["pkg/target.py"]] == ["app/outside.py"]


def _base_checkout(tmp_path, root):
    """A second checkout of the same repository AT ITS BASE COMMIT: a tree that still holds what the head
    removed. (The hosted service's clone is one — it clones the default branch and fetches the head as a ref.)"""
    there = tmp_path / "at-base"
    _git(root, "worktree", "add", "-q", "--detach", str(there), "HEAD~1")
    return there


def _every_hunkless_section(root):
    """One commit that edits `pkg/target.py`, deletes a caller of it, renames-and-edits a second caller, moves a
    third WITHOUT editing it, makes `app/outside.py` executable and removes an empty file: every section git writes
    with no hunk, beside one it writes with one. `app/big.py` is left alone, the caller nobody changed."""
    _write(root, {"pkg/target.py": _WIDEN.replace("x + 1", "x + 2")})
    _git(root, "rm", "-q", "app/deleted.py")
    _git(root, "mv", "app/old_name.py", "app/new_name.py")
    _write(root, {"app/new_name.py": _USES_WIDEN.format(name="moved") + "\n\ndef edited():\n    return 1\n"})
    _git(root, "mv", "app/pure_old.py", "app/pure_new.py")
    (root / "app" / "outside.py").chmod(0o755)
    _git(root, "rm", "-q", "app/__init__.py")


@pytest.fixture(scope="module")
def hunkless(tmp_path_factory):
    """`(root, payload)` for `_every_hunkless_section`, prepared once; both tests below only read it."""
    base = {**_TREE, "app/deleted.py": _USES_WIDEN.format(name="gone"),
            "app/old_name.py": _USES_WIDEN.format(name="moved"),
            "app/pure_old.py": _USES_WIDEN.format(name="pure"),
            "app/__init__.py": ""}
    root = _two_commits(tmp_path_factory.mktemp("hunkless"), base, _every_hunkless_section)
    return root, _prepared(root)


def test_a_deleted_file_and_a_renamed_one_are_inside_the_change_and_nothing_is_asked_of_them(
        tmp_path, monkeypatch, hunkless):
    """None of the deleted file, the renamed-and-edited one or the moved-unedited one is an outside caller. The
    deleted file and the two old names are not asked about either: they are not at the head, and a file that is not
    there would be `unread` and cost the pull request its picture.

    THE MOVED-UNEDITED FILE IS THE ONE `parse_diff` CANNOT NAME — a section with no hunk — and it is read from
    the `rename to` line git writes (`context.diff._hunkless`)."""
    root, payload = hunkless
    assert "rename to app/pure_new.py" in payload["diff"] and "similarity index 100%" in payload["diff"], (
        "positive control: git wrote the unedited move as a section with no hunk")

    picture = _touched(tmp_path, monkeypatch, payload, root)

    assert picture["changed"] == ["app/new_name.py", "app/outside.py", "app/pure_new.py", "pkg/target.py"]
    assert picture["unread"] == [] and picture["truncated"] is False, "nothing was asked of a file that is gone"
    callers = sorted({row["file"] for row in picture["callers"]["pkg/target.py"]})
    assert callers == ["app/big.py"], "the one file nobody changed, and no file of the change"

    # WHAT THE DIFF SAYS OF EACH, which is all the command knows of them: the four that are there, and the
    # four names that are gone — the deleted files and the old name of each rename, edited or not.
    from diffox.context.diff import changed_and_gone

    assert changed_and_gone(payload["diff"]) == (
        ["app/new_name.py", "app/outside.py", "app/pure_new.py", "pkg/target.py"],
        ["app/__init__.py", "app/deleted.py", "app/old_name.py", "app/pure_old.py"])


def test_a_file_the_head_deleted_is_not_an_outside_caller_on_a_tree_that_still_holds_it(
        tmp_path, monkeypatch):
    """A CHECKOUT THAT IS NOT AT THE HEAD still holds what the head removed — the hosted service's clone is
    one: it clones the default branch and fetches the head as a ref. There the deleted file can be read, it
    does call the changed code, and the only thing that keeps it out of the picture is that the diff names it.

    THE CONTROL IS IN THE SAME PICTURE: it is whole, and it draws the two callers nobody touched — so the
    deleted file's absence is not a tree that could not be read."""
    root = _two_commits(
        tmp_path, {**_TREE, "app/deleted.py": _USES_WIDEN.format(name="gone")},
        lambda root: (_write(root, {"pkg/target.py": _WIDEN.replace("x + 1", "x + 2")}),
                      _git(root, "rm", "-q", "app/deleted.py")))
    payload = _prepared(root)
    stale = _base_checkout(tmp_path, root)
    assert (stale / "app" / "deleted.py").is_file(), "positive control: the stale tree holds the deleted file"

    picture = _touched(tmp_path, monkeypatch, payload, stale)

    assert picture["truncated"] is False and picture["asked"] == ["pkg/target.py"]
    assert sorted({row["file"] for row in picture["callers"]["pkg/target.py"]}) == ["app/big.py", "app/outside.py"]


def test_the_index_draws_no_caller_from_a_path_the_change_says_is_gone():
    """The index's half, without a tree: handed the text of a file under a name the change gave up — the old
    name of a rename — it draws it when nobody says so and does not when `gone` names it."""
    from diffox.context.touch import edges

    texts = {"pkg/target.py": _WIDEN, "app/old_name.py": _USES_WIDEN.format(name="moved"),
             "app/outside.py": _USES_WIDEN.format(name="outside")}

    def callers(**kw):
        return sorted(row["file"] for row in edges(texts, ["pkg/target.py"], **kw)["callers"]["pkg/target.py"])

    assert callers() == ["app/old_name.py", "app/outside.py"], "positive control: it is a caller by every other rule"
    assert callers(gone=["app/old_name.py"]) == ["app/outside.py"]


def test_a_pull_request_that_only_deletes_has_nothing_to_ask_and_says_so_without_an_error(
        tmp_path, monkeypatch):
    """The diff names a file, so this is not `NoChangedFiles`; the file is gone, so nothing is asked; and the
    answer is a whole picture of nothing — which the service records as `no_code`, not as a stage that died."""
    root = _two_commits(tmp_path, {**_TREE, "app/deleted.py": _USES_WIDEN.format(name="gone")},
                        lambda root: _git(root, "rm", "-q", "app/deleted.py"))
    payload = _prepared(root)

    picture = _touched(tmp_path, monkeypatch, payload, root)

    assert "error" not in picture
    assert (picture["changed"], picture["asked"], picture["unread"], picture["callers"],
            picture["truncated"]) == ([], [], [], {}, False)


def test_a_file_whose_mode_alone_changed_and_an_empty_file_removed_are_inside_the_change(
        tmp_path, monkeypatch, hunkless):
    """Two more sections git writes with no hunk: `old mode`/`new mode` for a file made executable, and a
    `deleted file mode` line alone for a file that had nothing in it. The first is at the head and is not an
    outside caller; the second is gone and is not asked about."""
    root, payload = hunkless
    section = payload["diff"].split("diff --git a/app/__init__.py b/app/__init__.py\n", 1)[1].split("diff --git", 1)[0]
    assert "new mode 100755" in payload["diff"] and section.startswith("deleted file mode") and "@@" not in section, (
        "positive control: git wrote both sections, neither with a hunk")

    picture = _touched(tmp_path, monkeypatch, payload, root)

    assert "app/outside.py" in picture["changed"] and "app/__init__.py" not in picture["changed"]
    assert picture["unread"] == [] and picture["truncated"] is False
    assert [row["file"] for row in picture["callers"]["pkg/target.py"]] == ["app/big.py"]


@pytest.mark.parametrize("diff, expected", [
    # a path git quoted: the same file on both sides, spelled once
    ('diff --git "a/f\\303\\266.py" "b/f\\303\\266.py"\nold mode 100644\nnew mode 100755\n', (["fö.py"], [])),
    # a path with a space in it
    ("diff --git a/a b.py b/a b.py\nold mode 100644\nnew mode 100755\n", (["a b.py"], [])),
    # two halves that do not agree and no line that says where the file went: nothing is guessed
    ("diff --git a/x.py b/y.py\nold mode 100644\nnew mode 100755\n", ([], [])),
    # a copy: the new file is there, and its source was neither changed nor removed
    ("diff --git a/x.py b/y.py\nsimilarity index 100%\ncopy from x.py\ncopy to y.py\n", (["y.py"], [])),
    ("", ([], [])),
])
def test_what_a_diff_says_is_there_and_what_it_says_is_gone(diff, expected):
    from diffox.context.diff import changed_and_gone

    assert changed_and_gone(diff) == expected


# --- `--changed`: the service says what the pull request changes ---------------------------------------------

def _changed_file(tmp_path, content) -> str:
    path = tmp_path / "changed.json"
    path.write_text(content if isinstance(content, str) else json.dumps(content), encoding="utf-8")
    return str(path)


def test_the_list_it_is_given_replaces_what_the_payloads_diff_names(tmp_path, monkeypatch):
    """A LATER ROUND'S PAYLOAD NAMES THE LAST PUSH, AND THE PICTURE IS THE PULL REQUEST'S. The service passes
    git's own list of what the pull request changes (`--changed`), and the command asks about that — here the
    payload names `checkout.py`, the file that calls the changed code, and the list names `pricing.py`: the
    picture is of `pricing.py`, reached from `checkout.py`.

    THE CONTROL IS THE SAME COMMAND WITHOUT THE FLAG, on the same payload and tree: it asks about `checkout.py`,
    as a run by hand always did."""
    root = _repo(tmp_path)
    out = tmp_path / "touch.json"
    given = _changed_file(tmp_path, {"changed": ["pricing.py"], "gone": []})

    assert _run(monkeypatch, _payload("checkout.py"), "--root", str(root), "--out", str(out),
                "--changed", given) == 0
    picture = _read(out)
    assert picture["changed"] == ["pricing.py"] and "error" not in picture
    assert [c["file"] for c in picture["callers"]["pricing.py"]] == ["checkout.py"]

    assert _run(monkeypatch, _payload("checkout.py"), "--root", str(root), "--out", str(out)) == 0
    assert _read(out)["changed"] == ["checkout.py"], "the control: by hand, the payload's diff is asked"


def test_a_file_the_list_says_is_gone_is_not_an_outside_caller(tmp_path, monkeypatch):
    """`gone` travels with `changed`: a file the pull request removed is part of the change, so a tree that
    still holds it must not draw it as a caller from outside. The control is the same list without it."""
    root = _repo(tmp_path)
    out = tmp_path / "touch.json"

    with_gone = _changed_file(tmp_path, {"changed": ["pricing.py"], "gone": ["checkout.py"]})
    assert _run(monkeypatch, "{}", "--root", str(root), "--out", str(out), "--changed", with_gone) == 0
    assert _read(out)["callers"] == {}, "a file the change removed was drawn as outside it"

    without = _changed_file(tmp_path, {"changed": ["pricing.py"], "gone": []})
    assert _run(monkeypatch, "{}", "--root", str(root), "--out", str(out), "--changed", without) == 0
    assert [c["file"] for c in _read(out)["callers"]["pricing.py"]] == ["checkout.py"], "the control"


def test_with_the_list_the_payload_is_not_read_for_the_picture(tmp_path, monkeypatch):
    """An unreadable payload is `UnreadablePayload` without the flag (above) and nothing at all with it."""
    root = _repo(tmp_path)
    out = tmp_path / "touch.json"
    given = _changed_file(tmp_path, {"changed": ["pricing.py"], "gone": []})

    assert _run(monkeypatch, "not json at all", "--root", str(root), "--out", str(out), "--changed", given) == 0

    assert _read(out)["changed"] == ["pricing.py"] and "error" not in _read(out)


@pytest.mark.parametrize("content, error", [
    ("not json at all", "UnreadablePayload"),
    ("[]", "UnreadablePayload"),
    ({}, "UnreadablePayload"),
    ({"changed": ["pricing.py"]}, "UnreadablePayload"),                     # no `gone`
    ({"gone": []}, "UnreadablePayload"),
    ({"changed": "pricing.py", "gone": []}, "UnreadablePayload"),           # a string is not a list of them
    ({"changed": ["pricing.py", 7], "gone": []}, "UnreadablePayload"),
    ({"changed": ["pricing.py"], "gone": [None]}, "UnreadablePayload"),
    ({"changed": [""], "gone": []}, "UnreadablePayload"),
    ({"changed": ["pricing.py"], "gone": [], "more": 1}, "UnreadablePayload"),
    ({"changed": [], "gone": []}, "NoChangedFiles"),
    pytest.param("[" * 200_000, "UnreadablePayload", id="nested past the recursion limit"),
])
def test_a_list_that_is_not_one_is_a_recorded_error_and_exit_zero(tmp_path, monkeypatch, content, error):
    """The file is in a workspace, and it is held like every other input of the command. The payload beside it
    is a good one and names a real file — so nothing here falls back to it."""
    root = _repo(tmp_path)
    out = tmp_path / "touch.json"
    given = _changed_file(tmp_path, content)

    assert _run(monkeypatch, _payload("pricing.py"), "--root", str(root), "--out", str(out),
                "--changed", given) == 0

    assert _read(out) == _error(error)


def test_a_list_that_is_not_there_is_unreadable_and_not_the_payloads(tmp_path, monkeypatch):
    root = _repo(tmp_path)
    out = tmp_path / "touch.json"

    assert _run(monkeypatch, _payload("pricing.py"), "--root", str(root), "--out", str(out),
                "--changed", str(tmp_path / "no-such-file.json")) == 0

    assert _read(out) == _error("UnreadablePayload")


def test_a_pull_request_that_only_removes_files_is_nothing_asked_with_the_list_too(tmp_path, monkeypatch):
    root = _repo(tmp_path)
    out = tmp_path / "touch.json"
    given = _changed_file(tmp_path, {"changed": [], "gone": ["checkout.py"]})

    assert _run(monkeypatch, "{}", "--root", str(root), "--out", str(out), "--changed", given) == 0

    picture = _read(out)
    assert "error" not in picture and (picture["asked"], picture["callers"], picture["truncated"]) == ([], {}, False)


@pytest.mark.parametrize("output, expected", [
    ("", ([], [])),
    ("M\0a.py\0", (["a.py"], [])),
    ("A\0new.py\0M\0a.py\0D\0old.py\0T\0link.py\0", (["a.py", "link.py", "new.py"], ["old.py"])),
    # a rename, as `--no-renames` prints one: the old name removed and the new one added
    ("D\0lib/old_name.py\0A\0lib/new_name.py\0", (["lib/new_name.py"], ["lib/old_name.py"])),
    # a name with a space, a quote and a newline in it: `-z` never quotes
    ("M\0a b.py\0A\0we\"ird\n.py\0", (["a b.py", "we\"ird\n.py"], [])),
    ("M\0a.py", (["a.py"], [])),                 # the last NUL is the terminator, with or without it
    ("M\0a.py\0D", None),
    ("M\0\0", None),
    ("U\0a.py\0", None),
    ("R100\0a.py\0b.py\0", None),               # a rename line: the flag that prevents it was dropped
    ("MM\0a.py\0", None),
    ("\0a.py\0", None),
    ("M a.py\n", None),                          # the same command without `-z`
    (None, None),
    (b"M\0a.py\0", None),
])
def test_what_gits_name_status_says_is_there_and_what_it_says_is_gone(output, expected):
    from diffox.context.diff import name_status_changed_and_gone

    assert name_status_changed_and_gone(output) == expected
