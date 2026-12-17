"""A review that crashed says why, in the journal: `engine.stopped_because` reads the engine's stderr.

Until 2026-11-16 the handler read the engine's stderr for the INCOMPLETE sentinel alone, so a crash left
"review published nothing … (exit 1)" and nothing else; a push given up on after two such exits on 2026-11-13 had no
cause anyone could read. THE STDERR HERE IS WRITTEN BY A REAL INTERPRETER, the same one that ends a crashed engine,
not a traceback typed into the test: what is read is what Python prints.
"""
from __future__ import annotations

import hashlib
import subprocess
import sys

from diffox.security.credentials import PASSWORD_MASK, masked_line
from diffox.service import engine
from diffox.service.engine import WHY_CHARS, stopped_because

_PASSWORD = "hunter2"  # invented, kept apart from its URL so no line of the file holds a credential's shape

#: The look's own sentence when its answer cannot be read (`look/pipeline.py`), the failure this was written to see.
_LOOK = ("the look answered no review (stop 'end_turn' after 3 tool calls): comments is a str that is not JSON; "
         "refusing to report a review that read nothing")


def _ended(code: str) -> "subprocess.CompletedProcess[str]":
    """A Python process that runs `code`, ended however it ends."""
    return subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)


def _stderr_of(code: str) -> str:
    """What a Python process that runs `code` writes to stderr, and the proof that it ended as a crash does."""
    done = _ended(code)
    assert done.returncode == 1, f"control: the process did not end as a crash does ({done.returncode})"
    return done.stderr


def test_a_traceback_is_read_by_the_exception_it_ends_with():
    stderr = _stderr_of(f"try:\n    raise KeyError('the cause')\nexcept KeyError as exc:\n"
                        f"    raise RuntimeError({_LOOK!r}) from exc\n")
    assert stderr.count("Traceback (most recent call last):") == 2, "control: two tracebacks, the cause and the crash"
    assert stopped_because(stderr) == f"RuntimeError: {_LOOK}"


def test_a_message_over_several_lines_is_kept_whole_on_one_line():
    stderr = _stderr_of("raise ValueError('1 validation error for Comment\\n  line\\n    Field required')")
    assert stopped_because(stderr) == "ValueError: 1 validation error for Comment | line | Field required"


def test_without_a_traceback_the_last_line_is_the_reason():
    """`cli.main` prints its own line and returns 1 for the errors it names (a delegation, a missing key)."""
    stderr = _stderr_of("import sys\nprint('diffox: 2 lenses read the change', file=sys.stderr)\n"
                        "print('diffox: delegation failed: no agent', file=sys.stderr)\nsys.exit(1)")
    assert stopped_because(stderr) == "diffox: delegation failed: no agent"


#: A traceback the engine printed and lived on from: a finder's review dying while the other went on, journalled as the
#: union's own writer journalled it (`review._said_by`, deleted with the union on 2026-11-23) — a line of its own, then
#: the stack. `stopped_because` reads any such traceback the same way, whoever prints one.
_A_FINDER_DIED = ("import sys, traceback\ntry:\n    raise KeyError('a finder')\n"
                  "except KeyError as exc:\n    print('diffox: the haiku review raised:', file=sys.stderr)\n"
                  "    traceback.print_exception(exc, file=sys.stderr)\n")


def test_a_traceback_the_engine_lived_on_from_is_not_the_reason():
    stderr = _stderr_of(_A_FINDER_DIED + "print('diffox: delegation failed: no agent', file=sys.stderr)\nsys.exit(1)")
    assert "KeyError: 'a finder'" in stderr, "control: the finder's traceback is in the stderr"
    assert stopped_because(stderr) == "diffox: delegation failed: no agent"


def test_a_crash_after_a_traceback_the_engine_lived_on_from_is_the_reason():
    stderr = _stderr_of(_A_FINDER_DIED + "print('diffox: the other finder goes on', file=sys.stderr)\n"
                        f"raise RuntimeError({_LOOK!r})\n")
    assert stderr.count("Traceback (most recent call last):") == 2, "control: the finder's, then the crash"
    assert stopped_because(stderr) == f"RuntimeError: {_LOOK}"

def test_an_engine_a_signal_ended_is_said_as_the_signal_and_not_as_a_finders_traceback():
    """A finder's traceback journalled, then a kill without a word (OOM's -9): the traceback is last, and it is not why
    the engine stopped. What `subprocess` reports for the kill is what the handler hands over."""
    killed = _ended(_A_FINDER_DIED + "import os, signal\nos.kill(os.getpid(), signal.SIGKILL)\n")
    assert killed.returncode == -9 and "KeyError: 'a finder'" in killed.stderr, "control: a finder died, then a kill"
    said = stopped_because(killed.stderr, exit_code=killed.returncode)
    assert said == "killed by SIGKILL; it last said: KeyError: 'a finder'", said
    assert stopped_because(killed.stderr, exit_code=1) == "KeyError: 'a finder'", "control: the same words, no signal"
    assert stopped_because("", exit_code=-15) == "killed by SIGTERM", "a kill with no words is still a reason"

def test_an_engine_that_said_nothing_has_no_reason_rather_than_an_empty_one():
    assert stopped_because("") is None
    assert stopped_because(None) is None
    assert stopped_because("\n   \n") is None
    assert stopped_because("diffox: delegation failed: no agent") == "diffox: delegation failed: no agent", (
        "control: a line is a reason")


def test_a_long_message_is_cut_to_one_line_of_the_journal():
    stderr = _stderr_of(f"raise RuntimeError('x' * {WHY_CHARS * 3})")
    said = stopped_because(stderr)
    assert said.startswith("RuntimeError: xxx")
    assert len(said) == WHY_CHARS and said.endswith("…")


def test_a_key_in_the_message_is_masked_before_it_reaches_the_journal():
    """The engine's environment carries the model keys and an exception's message is unvetted."""
    body = (hashlib.sha256(b"a").hexdigest() + hashlib.sha256(b"b").hexdigest())[:93]
    key = f"sk-ant-api03-{body}AA"
    assert masked_line(key) != key, "control: the masker knows this shape"
    said = stopped_because(_stderr_of(f"raise RuntimeError('the client was built with {key} and refused')"))
    assert key not in said and body[:12] not in said, said
    assert said.startswith("RuntimeError: the client was built with sk-ant-api03-…#"), said


def test_a_password_in_a_url_is_masked_and_the_rest_of_the_url_is_kept():
    raised = f"raise OSError('could not connect to postgresql://diffox:{_PASSWORD}@db:5432/x')"
    said = stopped_because(_stderr_of(raised))
    assert said == f"OSError: could not connect to postgresql://diffox:{PASSWORD_MASK}@db:5432/x", said


def test_a_password_holding_a_slash_or_an_at_sign_leaves_no_tail():
    """The code scan's excerpts learnt this in a fourth review round, and the journal reads the same mask."""
    for url, secret in (("postgresql://diffox:pa/ss@db/x", "pa/ss"), ("postgresql://u:p@ss@h/x", "ss@h")):
        said = stopped_because(_stderr_of(f"raise OSError('could not connect to {url}')"))
        assert secret not in said and said.startswith("OSError: could not connect to postgresql://"), said
        assert PASSWORD_MASK in said, said


def test_a_key_the_cut_would_split_is_masked_before_the_cut():
    body = (hashlib.sha256(b"a").hexdigest() + hashlib.sha256(b"b").hexdigest())[:93]
    key = f"sk-ant-api03-{body}AA"
    pad = "x" * (WHY_CHARS - len("RuntimeError: ") - 40)
    stderr = _stderr_of(f"raise RuntimeError('{pad} {key}')")
    raw = stderr[stderr.index("RuntimeError: "):].strip()
    assert raw.index(key) < WHY_CHARS < raw.index(key) + len(key), "control: cut first, the key would be split"
    said = stopped_because(stderr)
    assert body[:12] not in said, said
    assert said.endswith(" sk-ant-api03-…#" + said.rsplit("#", 1)[1]), said


def test_every_key_the_engine_is_handed_is_masked_by_its_value_and_nothing_else_is():
    """Google's and OpenRouter's keys have no shape `security.credentials` knows, so the journal masks the keys
    the engine's environment carries by VALUE. The environment is the product's own (`engine_env`), so a key it gains is
    in this test's reach without anybody listing it here."""
    handed = {"google_api_key": "AIza" + "SyFakeGoogleKey0123456789abcdefghij",
              "openrouter_api_key": "sk-or-v1-0123456789abc",
              "anthropic_api_key": "anthropic-key-not-a-shape-0123",
              "anthropic_backup_key": "anthropic-backup-key-0123"}
    env = engine.engine_env(**handed, service_tier="standard", arm="look")
    for value in handed.values():
        assert masked_line(value) == value, f"control: {value!r} has no shape the masker knows"
    message = " ".join(handed.values()) + " under look at standard"
    said = stopped_because(_stderr_of(f"raise RuntimeError({message!r})"), keys=engine.keys_in(env))
    for value in handed.values():
        assert value not in said, (value, said)
    assert said == "RuntimeError: " + " ".join([PASSWORD_MASK] * len(handed)) + " under look at standard", said


def test_a_key_that_holds_another_is_masked_whole():
    env = {"A_API_KEY": "short-key-01", "B_API_KEY": "short-key-01-and-more"}
    assert engine.keys_in(env) == ["short-key-01-and-more", "short-key-01"]
    said = stopped_because("diffox: refused short-key-01-and-more", keys=engine.keys_in(env))
    assert said == f"diffox: refused {PASSWORD_MASK}", said
