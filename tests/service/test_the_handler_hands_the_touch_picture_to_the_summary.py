"""The handler starts `diffox touch` beside the engine, reads what it wrote after the engine, hands a drawn picture
to the publisher and records what came of the step on the review's own row.

The index's half is `test_touch.py`, the command's is `tests/harness/test_cli_touch.py` and
`test_engine.py`, the renderer's is `tests/comment/`. This is the wire between them, and the change
line's file (`test_the_handler_hands_the_change_line_to_the_summary.py`) is its twin: one switch, one resolved round.
"""
from __future__ import annotations

import dataclasses
import json
import pathlib
import shutil
import subprocess
import threading
import time

import pytest

from diffox import fanout
from diffox.context import touch as touch_index
from diffox.harness import cli
from diffox.service import engine, handler, records
from diffox.service.comment import Living
from diffox.service.handler import HeadMovedDuringReview
from diffox.service.records import _ReviewKey, review_id_for_delivery
from diffox.service.worker import WorkerError
from tests.service.test_handler import (_PAYLOAD, _PLACEABLE, _USAGE, _body, _completed, _review, _runner,  # noqa: F401
                                        _Settings, seeded)

pytestmark = pytest.mark.usefixtures("_database_gate")

_INTENT = {"summary": "Adds a configurable limit on the number of anonymous devices.", "change_type": "feature"}
_WITH_INTENT = {**_USAGE, "intent": _INTENT}

#: 🔴 A DOCUMENT THE COMMAND CAN WRITE, BECAUSE THE INDEX'S OWN FUNCTION WRITES IT (`context.touch.edges`, which
#: `diffox touch` calls over the files it read). It was a literal first, copied row by row from two real runs
#: and put together by hand — and the result (`more: 1` beside five boxes) was a document `edges` never returns.
#: A fixture the author assembled proves the author's idea of the shape (`CLAUDE.md`). The tree is small enough
#: to read: two changed files and three callers, each caller importing BY NAME from the file it calls into and
#: then calling bare, which is an arrow under every version of the rule about what a call is.
#:
#: `seconds` is the one key `edges` does not write: `touch()` adds it around the walk. Checked against the built
#: command over this repository on 2026-10-12 —
#:   diffox prepare … | diffox touch --root $PWD --out touch.json      (it read `file_context` then; the diff now)
#: — whose top level was these eight keys and whose rows were exactly `file, line, symbol, kind`; the test below
#: holds the top level to the command's own writer.
_TARGET, _SHAPE = "pkg/target.py", "pkg/shape.py"
_FIRST, _SECOND, _THIRD = "app/first.py", "app/second.py", "app/third.py"
_TREE = {
    _TARGET: "def widen(x):\n    return x + 1\n\n\ndef narrow(x):\n    return x - 1\n\n\n"
             "def clamp(x):\n    return max(x, 0)\n",
    _SHAPE: "def outline(x):\n    return [x]\n\n\ndef fill(x):\n    return [x, x]\n",
    _FIRST: "from pkg.target import widen, narrow, clamp\n\n\ndef run():\n"
            "    return widen(1) + narrow(2) + clamp(3)\n",
    _SECOND: "from pkg.target import widen\nfrom pkg.shape import outline\n\n\ndef go():\n"
             "    return outline(widen(1))\n",
    _THIRD: "from pkg.shape import fill\n\n\ndef paint():\n    return fill(2)\n",
    "app/bystander.py": "def alone():\n    return 0\n",
    "tests/test_target.py": "from pkg.target import widen\n\n\ndef test_widen():\n    assert widen(1) == 2\n",
}
_PICTURE = {**touch_index.edges(_TREE, [_TARGET, _SHAPE]), "seconds": 0.98}
_BOXES = 5
#: The command's answers that draw nothing, from the same function over the same tree. A change of test files
#: only: nothing asked. A changed file nobody reaches from outside. A changed file that could not be read, so the
#: picture is not whole (`context.touch._not_whole`).
_NOTHING_ASKED = {**touch_index.edges(_TREE, ["tests/test_target.py"]), "seconds": 0.0}
_NOBODY_CALLS = {**touch_index.edges(_TREE, ["app/bystander.py"]), "seconds": 0.3}
_NOT_WHOLE = {**touch_index.edges(_TREE, ["pkg/gone.py"]), "seconds": 0.4}

#: The record of a step that was never started or never read: every measurement absent.
_UNMEASURED = {"seconds": None, "indexed": None, "boxes": None, "reached": None}


def test_the_fixtures_are_the_documents_the_tests_take_them_for():
    """The top-level keys are held to the command's own writer, so a key it gains or loses fails here and not in
    production. And each document is the case its name says — which is the index's answer and not this file's,
    so a rule that changes what `edges` returns for this tree fails HERE, once, and not as sixty wrong numbers."""
    written = set(cli._touch_error("X"))
    assert "error" in written, "positive control: the writer's error document names its reason"
    for document in (_PICTURE, _NOTHING_ASKED, _NOBODY_CALLS):
        assert set(document) == written - {"error"}
    # ONLY A PICTURE THAT IS NOT WHOLE SAYS WHAT CUT IT, and the command's own error document does not.
    assert set(_NOT_WHOLE) == (written - {"error"}) | {"cut"} and "cut" not in written
    rows = [row for hits in _PICTURE["callers"].values() for row in hits]
    assert {tuple(sorted(row)) for row in rows} == {("file", "kind", "line", "symbol")}
    files = set(_PICTURE["callers"]) | {row["file"] for row in rows}
    assert {row["file"] for row in rows} == {_FIRST, _SECOND, _THIRD}
    # THE NUMBERS A TEST COULD CONFUSE ARE ALL DIFFERENT: changed files, caller files, boxes, rows, files indexed.
    assert (len(_PICTURE["changed"]), 3, len(files), len(rows), _PICTURE["indexed"]) == (2, 3, _BOXES, 6, 7)
    assert _PICTURE["truncated"] is False and _PICTURE["asked"] == [_TARGET, _SHAPE]
    assert (_NOTHING_ASKED["asked"], _NOTHING_ASKED["callers"], _NOTHING_ASKED["truncated"]) == ([], {}, False)
    assert (_NOBODY_CALLS["asked"], _NOBODY_CALLS["callers"], _NOBODY_CALLS["truncated"]) == (
        ["app/bystander.py"], {}, False)
    assert _NOT_WHOLE["truncated"] is True and _NOT_WHOLE["unread"] == ["pkg/gone.py"]
    assert _NOT_WHOLE["cut"] == "unread"


def _is_touch(argv) -> bool:
    return list(argv[:2]) == ["diffox", "touch"]


def _out_of(argv) -> pathlib.Path:
    return pathlib.Path(argv[argv.index("--out") + 1])


def _is_tree(argv) -> bool:
    return list(argv[:2]) == ["git", "read-tree"]


def _is_base(argv, env) -> bool:
    """The step's one question of the clone (`engine.touch_base_command`): told from the handler's own
    `rev-parse` by the environment it is run with, which carries no credential."""
    return list(argv[:2]) == ["git", "rev-parse"] and env.get("GIT_OPTIONAL_LOCKS") == "0"


def _is_changed(argv) -> bool:
    return list(argv[:3]) == ["git", "diff", "--name-status"]


def _base_calls(seen: list) -> list:
    return [call for call in seen if _is_base(call["argv"], call["env"])]


def _changed_calls(seen: list) -> list:
    return [call for call in seen if _is_changed(call["argv"])]


def _world(work, *, answer=_PICTURE, exit_code=0, raises=None, hold=None, raw=None, seen=None, began=None,
           lands_after_the_removal=False, tree_exit=0, tree_raises=None, tree_takes=None,
           base_exit=0, base_says=None, changed_exit=0, changed_says=None, changed_raises=None,
           changed_takes=None, **engine_kw):
    """The injected `run`: `test_handler._runner` for everything, and this file's own answer to
    `diffox touch`.

    `answer` is the document the step writes where its `--out` says (`None` writes no file); `raw` writes those
    bytes instead; `exit_code` is what it exits with; `raises` is raised in its place; `hold` is an event it
    waits on first. `seen` collects every call as `(name, argv, cwd, env, stdin, timeout)`, the step's included —
    appended from the step's own thread, which is where the handler runs it. `began` is set once the step's call
    is in `seen`: an ending that does not wait for the step can return before that thread has run at all, so a test
    of such an ending waits on this event and never reads `seen` on the strength of having returned. AND THE
    ENGINE'S OWN CALL WAITS ON IT TOO, before it answers: an engine takes minutes and the step's first
    milliseconds are the tree's layout, so a review never ends inside them — but a fake engine that exits at
    once does, `review` removes its workspace under `prepare_touch_tree`, and the step dies of a
    `FileNotFoundError` before it has a call to record. That was two of forty-one runs of this file on
    2026-10-13, in the removal test below ("an engine that published nothing"), its positive control failing for
    a reason that was the fake's.

    `tree_exit` and `tree_raises` are the same two for the git command that writes the step's tree;
    `tree_takes` is a callable it runs before it returns (a test's clock is moved by it).

    BEFORE THE TREE, the step asks git what the pull request changes. `base_exit` and `base_says` are the exit
    code and the stdout of the question that turns the base's name into a commit; `changed_exit`,
    `changed_says`, `changed_raises` and `changed_takes` are the list's. Left alone, both are the shared
    runner's: a commit id, and the files this world's payload names.

    `work=None` is a review that makes its own workspace (`workspace=None`): the engine's artifacts go where the
    engine's own call says its working directory is. `lands_after_the_removal` puts the directory back before
    the step writes — see `test_a_workspace_review_removed_is_removed_again_once_the_step_has_gone` for what
    that stands for.
    """
    def inner(argv, *, cwd, **kw):
        return _runner(work if work is not None else pathlib.Path(cwd), **engine_kw)(argv, cwd=cwd, **kw)

    def run(argv, *, cwd, env, stdin=None, timeout=None):
        if seen is not None:
            seen.append({"name": argv[1], "argv": list(argv), "cwd": cwd, "env": dict(env), "stdin": stdin,
                         "timeout": timeout})
        if _is_base(argv, env) and (base_exit or base_says is not None):
            return subprocess.CompletedProcess(argv, base_exit, base_says or "", "")
        if _is_changed(argv) and (changed_exit or changed_says is not None or changed_raises is not None
                                  or changed_takes is not None):
            if changed_takes is not None:
                changed_takes()
            if changed_raises is not None:
                raise changed_raises
            if changed_says is not None or changed_exit:
                return subprocess.CompletedProcess(argv, changed_exit, changed_says or "", "")
        if _is_tree(argv):
            if tree_takes is not None:
                tree_takes()
            if tree_raises is not None:
                raise tree_raises
            return subprocess.CompletedProcess(argv, tree_exit, "", "")
        if not _is_touch(argv):
            if began is not None and list(argv[:2]) == ["diffox", "review"]:
                began.wait(5.0)
            return inner(argv, cwd=cwd, env=env, stdin=stdin, timeout=timeout)
        if began is not None:
            began.set()
        if hold is not None:
            hold.wait(30.0)
        if raises is not None:
            raise raises
        if lands_after_the_removal:
            _out_of(argv).parent.mkdir(parents=True, exist_ok=True)
        if raw is not None:
            _out_of(argv).write_bytes(raw)
        elif answer is not None:
            _out_of(argv).write_text(json.dumps(answer), encoding="utf-8")
        return subprocess.CompletedProcess(argv, exit_code, "", "")
    return run


def _posting(seen: list):
    def post(*a, **k):
        seen.append(k)
        return 4242
    return post


def _rid() -> str:
    return review_id_for_delivery(_ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha="abc123"))


def _stored(conn) -> dict:
    """The `usage` the review's row holds after the review: what a console reader sees."""
    return conn.execute("SELECT usage FROM reviews WHERE review_id = %s", (_rid(),)).fetchone()[0]


def _steps(seen: list) -> list:
    return [call for call in seen if call["name"] == "touch"]


@pytest.fixture()
def _released():
    gate = threading.Event()
    yield gate
    gate.set()


# --- a first review draws the picture -------------------------------------------------------------------------------

def test_a_first_review_whose_step_finds_callers_hands_the_picture_over_and_stores_drawn(
        seeded, tmp_path, monkeypatch):  # noqa: F811
    seen: list = []
    posted: list = []

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, posted=_posting(posted),
                  run_override=_world(tmp_path, seen=seen, usage=_WITH_INTENT))

    assert got == 4242
    assert len(_steps(seen)) == 1, "positive control: the step was run, once"
    assert posted[0]["touch"] == _PICTURE, "the document as the command wrote it, unchanged"
    record = posted[0]["report"]["touch"]
    stored = _stored(seeded)
    assert stored["touch"] == record, "the row, not only the report the comment was drawn from"
    # THE HANDLER'S OWN CLOCK AROUND THE STEP, not the file's `seconds` (0.98, the walk alone): a number, and not
    # that one. The fake answers at once, so the upper bound is the step's own budget and not a guess at the machine.
    seconds = record.pop("seconds")
    assert isinstance(seconds, float) and 0.0 <= seconds < engine.TOUCH_BUDGET_S and seconds != _PICTURE["seconds"]
    # `boxes` IS THE FILES IN THE PICTURE AND `reached` THE CHANGED FILES A CALLER WAS FOUND FOR — the document's
    # own count, two here, where the picture has five boxes.
    assert record == {"drawn": True, "why_not": None, "indexed": _PICTURE["indexed"], "boxes": _BOXES,
                      "reached": _PICTURE["reached"], "first_round": True}
    assert _PICTURE["reached"] == 2 != _BOXES, "positive control: the two numbers are different numbers"
    assert "stages" in stored and "change_line" in stored, "merged into the usage, not written over it"
    assert "touch" not in stored["stages"], "the step calls no model and is on no bill"


def test_the_real_publisher_draws_the_picture_the_handler_hands_it(seeded, tmp_path, monkeypatch):  # noqa: F811
    """AND THE VALUE IS USED, NOT SWALLOWED (`test_the_publisher_accepts_what_the_handler_sends.py`): every test
    here injects a `post` that takes any keyword. This one is the real `post_review`, called with the handler's own
    keywords, down to the body GitHub is sent — and the control is the same review whose step found no caller."""
    from diffox.service.comment import post_review  # noqa: PLC0415

    bodies: list = []

    def request(method, path, *, token=None, body=None):
        bodies.append(body["body"])
        return 201, {"id": 4242}

    def publish(target, **k):
        return post_review(target, request=request, **k)

    for answer in (_PICTURE, _NOBODY_CALLS):
        _review(seeded, tmp_path, monkeypatch=monkeypatch, posted=publish,
                run_override=_world(tmp_path, answer=answer, usage=_WITH_INTENT))
        seeded.rollback()

    drawn, bare = bodies
    assert "```mermaid" in drawn and "first.py" in drawn and "third.py" in drawn
    assert "```mermaid" not in bare and "first.py" not in bare


def test_the_step_runs_beside_the_engine_and_not_before_or_after_it(seeded, tmp_path, monkeypatch):  # noqa: F811
    """THE ORDER IS ASSERTED, NOT THE CLOCK (`test_the_translation_overlaps_the_suggestions`). The engine's fake
    waits to hear that the step began, and the step's waits to hear that the engine was called: started after the
    engine the first wait runs out, called in the handler's own thread ahead of it the second does."""
    met = _meeting()
    posted: list = []

    _review(seeded, tmp_path, monkeypatch=monkeypatch, posted=_posting(posted), run_override=met.run(tmp_path))

    assert met.saw == {"the engine saw the step begin": True, "the step saw the engine called": True}
    assert posted[0]["touch"] == _PICTURE


class _meeting:
    """Two events and what each side saw of the other, for the test above and its control below."""

    def __init__(self, patience: float = 5.0):
        self.patience = patience
        self.step_began = threading.Event()
        self.engine_called = threading.Event()
        self.saw: dict = {}

    def run(self, work):
        inner = _world(work, usage=_WITH_INTENT)

        def run(argv, *, cwd, env, stdin=None, timeout=None):
            if _is_touch(argv):
                self.step_began.set()
                self.saw["the step saw the engine called"] = self.engine_called.wait(self.patience)
            elif list(argv[:2]) == ["diffox", "review"]:
                self.engine_called.set()
                self.saw["the engine saw the step begin"] = self.step_began.wait(self.patience)
            return inner(argv, cwd=cwd, env=env, stdin=stdin, timeout=timeout)
        return run


@pytest.mark.parametrize("first,second,missed", [
    ("review", "touch", "the engine saw the step begin"),       # the step started after the engine returned
    ("touch", "review", "the step saw the engine called"),      # the step called directly, ahead of the engine
])
def test_the_ordering_fake_says_no_to_a_step_that_is_not_beside_the_engine(tmp_path, first, second, missed):
    """THE CONTROL of the test above: the same fake, driven one call after the other in one thread, which is what a
    step started after the engine — or called directly before it — is. Without this the assertion above could be
    one that nothing fails."""
    met = _meeting(patience=0.2)
    run = met.run(tmp_path)
    argv = {"review": ["diffox", "review"],
            "touch": engine.touch_command(str(tmp_path), str(tmp_path / "touch.json"))}

    for name in (first, second):
        run(argv[name], cwd=str(tmp_path), env={})

    assert met.saw[missed] is False
    assert sorted(met.saw.values()) == [False, True], "and only that half"


def test_the_step_is_handed_no_credential_and_works_in_the_workspace(seeded, tmp_path, monkeypatch):  # noqa: F811
    """The step parses a customer's repository and calls nobody, so it is given `engine.touch_env` and never the
    engine's environment. THE CONTROL IS THE ENGINE'S OWN CALL in the same review: it does carry a key, so a step
    handed that environment fails here — and the worker's own environment is given four more, under names nothing
    else reads, so a step handed THAT fails here too."""
    for name in ("DIFFOX_TEST_ONLY_API_KEY", "DIFFOX_TEST_ONLY_TOKEN", "DIFFOX_TEST_ONLY_SECRET",
                 "DIFFOX_TEST_ONLY_DATABASE_DSN"):
        monkeypatch.setenv(name, "a-secret-the-step-must-not-see")
    seen: list = []

    _review(seeded, tmp_path, monkeypatch=monkeypatch,
            run_override=_world(tmp_path, seen=seen, usage=_WITH_INTENT, payload=_PAYLOAD))

    def secrets(env):
        return sorted(name for name in env if any(word in name for word in ("KEY", "TOKEN", "SECRET", "DATABASE")))

    (step,) = _steps(seen)
    (tree,) = [call for call in seen if call["name"] == "read-tree"]
    (named,) = _base_calls(seen)
    (listed,) = _changed_calls(seen)
    (review,) = [call for call in seen if call["name"] == "review"]
    assert "GOOGLE_API_KEY" in secrets(review["env"]), "positive control: the engine's environment holds a key"
    for call in (named, listed, tree, step):
        assert secrets(call["env"]) == [], call["name"]
        assert "a-secret-the-step-must-not-see" not in call["env"].values()
        assert "GIT_CONFIG_COUNT" not in call["env"], "the installation's token rides in git's counted config"
        # THE WORKSPACE, NEVER THE CLONE, for `cwd`'s own reason in `_review_in`: a `.env` in a customer's tree.
        assert call["cwd"] == str(tmp_path) == review["cwd"] and call["cwd"] != str(tmp_path / "repo")
    assert step["env"] == engine.touch_env()
    # THE STEP'S OWN TREE, written by the git before it — and not the clone, whose worktree is the default branch.
    own = str((tmp_path / "touch-tree").resolve())
    assert tree["env"] == engine.touch_tree_env(own) and tree["stdin"] is None
    # WHAT THE PULL REQUEST CHANGES, ASKED BEFORE ANYTHING IS WRITTEN: the base's name of the clone, without a
    # credential, then the list in the private directory — the tree command's own environment.
    assert named["env"] == engine.touch_base_env(str((tmp_path / "repo").resolve())) and named["stdin"] is None
    assert listed["env"] == engine.touch_tree_env(own) and listed["stdin"] is None
    order = [call["name"] for call in seen if call in (named, listed, tree, step)]
    assert order == ["rev-parse", "diff", "read-tree", "touch"]
    assert named["timeout"] == engine.TOUCH_BUDGET_S
    for call in (listed, tree, step):
        assert engine.TOUCH_BUDGET_S - 5 < call["timeout"] <= engine.TOUCH_BUDGET_S, call["name"]
    changed_file = str((tmp_path / "touch-changed.json").resolve())
    assert step["argv"] == ["diffox", "touch", "--root", own, "--out", str((tmp_path / "touch.json").resolve()),
                            "--budget", str(step["timeout"]), "--changed", changed_file]
    assert step["argv"][3] != str((tmp_path / "repo").resolve()), "the walk was pointed at the clone"
    assert step["stdin"] == _PAYLOAD == review["stdin"], "the same bytes the review command reads"


def test_the_tree_is_written_from_the_head_prepare_was_given(seeded, tmp_path, monkeypatch):  # noqa: F811
    """ONE RESOLVED VALUE (`CLAUDE.md`: two halves of one operation). The diff the picture is asked about is
    `prepare`'s, between a base and a head; the tree the picture is drawn from has to be that head, not a second
    reading of "the pull request's head" that a push could have moved."""
    seen: list = []

    _review(seeded, tmp_path, monkeypatch=monkeypatch, run_override=_world(tmp_path, seen=seen, usage=_WITH_INTENT))

    (prepared,) = [call["argv"] for call in seen if call["name"] == "prepare"]
    (tree,) = [call["argv"] for call in seen if call["name"] == "read-tree"]
    head = prepared[prepared.index("--head") + 1]
    assert head == "abc123", "positive control: the head the delivery named"
    assert tree == engine.touch_tree_command(head) and tree[-1] == head
    names = [call["name"] for call in seen]
    assert names.index("prepare") < names.index("read-tree") < names.index("touch"), "the tree, then the walk of it"


def test_the_tree_and_its_private_git_directory_are_laid_out_in_the_workspace_before_git_runs(
        seeded, tmp_path, monkeypatch):  # noqa: F811
    """What the git command is pointed at exists when it starts, all of it under the workspace, and its one link
    to the clone is the path of the clone's object store."""
    there: dict = {}
    inner = _world(tmp_path, usage=_WITH_INTENT)

    def run(argv, *, cwd, env, stdin=None, timeout=None):
        if _is_tree(argv):
            git_dir = pathlib.Path(env["GIT_DIR"])
            there.update(tree=pathlib.Path(env["GIT_WORK_TREE"]).is_dir(), head=(git_dir / "HEAD").is_file(),
                         alternates=(git_dir / "objects" / "info" / "alternates").read_text(),
                         patterns=(git_dir / "info" / "sparse-checkout").read_text().split(),
                         where=[env["GIT_DIR"], env["GIT_WORK_TREE"], env["GIT_INDEX_FILE"]])
        return inner(argv, cwd=cwd, env=env, stdin=stdin, timeout=timeout)

    _review(seeded, tmp_path, monkeypatch=monkeypatch, run_override=run)

    assert there["tree"] and there["head"]
    assert there["alternates"] == str((tmp_path / "repo").resolve() / ".git" / "objects") + "\n"
    assert all(pathlib.Path(path).is_relative_to(tmp_path.resolve()) for path in there["where"])
    assert not any(pathlib.Path(path).is_relative_to((tmp_path / "repo").resolve()) for path in there["where"]), (
        "the git that writes the tree was given a place inside the clone")
    assert len(there["patterns"]) == len(touch_index.CODE_SUFFIXES) and "*.[pP][yY]" in there["patterns"]


# --- the reviews that start no step ---------------------------------------------------------------------------------

def _counting_rounds(monkeypatch, answers=None) -> list:
    """Counts `_first_round`'s calls and lets the real one answer — or answers from `answers`, in order."""
    asked: list = []
    real = handler._first_round

    def first_round(conn, target):
        asked.append(target.head_sha)
        return real(conn, target) if answers is None else answers[len(asked) - 1]

    monkeypatch.setattr(handler, "_first_round", first_round)
    return asked


def _big_change(monkeypatch):
    monkeypatch.setattr(handler, "_changed_lines", lambda payload: 200)


def test_a_later_round_draws_its_own_picture_and_asks_about_the_round_once(seeded, tmp_path, monkeypatch):  # noqa: F811
    """THE DECISION: the picture stays on every round, and every round draws its OWN — a
    kept one can carry an arrow that is no longer true. The round is asked about once, and the answer reaches the
    publisher (so the picture is drawn after the findings and not under the verdict) and both records."""
    _big_change(monkeypatch)
    _completed(seeded, head="an-earlier-head")
    asked = _counting_rounds(monkeypatch)
    seen: list = []
    posted: list = []

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, posted=_posting(posted),
                  run_override=_world(tmp_path, seen=seen, usage=_WITH_INTENT))

    assert got == 4242 and [call["name"] for call in seen].count("review") == 1, "positive control: the engine ran"
    assert len(_steps(seen)) == 1, "a later round walks the head it reviews"
    assert posted[0]["touch"] == _PICTURE and posted[0]["first_round"] is False
    stored = _stored(seeded)
    assert posted[0]["report"]["touch"] == stored["touch"]
    assert (stored["touch"]["drawn"], stored["touch"]["why_not"], stored["touch"]["first_round"]) == (True, None, False)
    assert len(asked) == 1, "one question about the round for the line and the picture together"
    # THE LINE WAS TOLD THE SAME ANSWER, and it has its own rule about it: the earlier round here drew no line,
    # so this later round has none to carry and draws none. The picture does not depend on that.
    assert (stored["change_line"]["why_not"], stored["change_line"]["first_round"]) == ("no_earlier_line", False)


def test_a_first_review_asks_about_the_round_once_and_both_halves_get_that_answer(
        seeded, tmp_path, monkeypatch):  # noqa: F811
    """ONE RESOLVED VALUE. A second question would be answered `False` here — the answer the real one gives once
    another head of the pull request has published in the minutes the engine takes — and the line's record would
    then say a later round under a picture recorded for a first one, and the publisher be told either."""
    _big_change(monkeypatch)
    asked = _counting_rounds(monkeypatch, answers=[True, False, False])
    seen: list = []
    posted: list = []

    _review(seeded, tmp_path, monkeypatch=monkeypatch, posted=_posting(posted),
            run_override=_world(tmp_path, seen=seen, usage=_WITH_INTENT))

    assert len(asked) == 1
    assert posted[0]["report"]["touch"]["drawn"] is True
    assert posted[0]["report"]["change_line"]["shown"] is True
    rounds = (posted[0]["first_round"], posted[0]["report"]["touch"]["first_round"],
              posted[0]["report"]["change_line"]["first_round"])
    assert rounds == (True, True, True), "the publisher and both records carry the one answer"
    names = [call["name"] for call in seen]
    assert names.index("touch") > names.index("prepare"), "the step is handed the prepared payload"


def test_a_round_that_could_not_be_counted_draws_and_is_told_it_is_not_a_first_one(
        seeded, tmp_path, monkeypatch):  # noqa: F811
    """An unknown round is not a first one. That used to cost it the picture (`round_unknown`); it now costs it
    only the form under the verdict: the step runs, the publisher is handed the picture and `first_round=None`,
    which draws it open after the findings and folds the line."""
    _big_change(monkeypatch)
    asked = _counting_rounds(monkeypatch, answers=[None])
    seen: list = []
    posted: list = []

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, posted=_posting(posted),
                  run_override=_world(tmp_path, seen=seen, usage=_WITH_INTENT))

    assert got == 4242 and len(_steps(seen)) == 1 and len(asked) == 1
    assert posted[0]["touch"] == _PICTURE and posted[0]["first_round"] is None
    stored = _stored(seeded)
    assert (stored["touch"]["drawn"], stored["touch"]["first_round"]) == (True, None)
    assert (stored["change_line"]["shown"], stored["change_line"]["first_round"]) == (True, None)


def test_a_review_a_command_asked_for_draws_the_picture_on_a_later_round(seeded, tmp_path, monkeypatch):  # noqa: F811
    """A command was the one way a later round drew the picture. Every round draws it now, and a command changes
    nothing about the round: it is a later one, and the publisher is told so."""
    _big_change(monkeypatch)
    _completed(seeded, head="an-earlier-head")
    seen: list = []
    posted: list = []

    _review(seeded, tmp_path, monkeypatch=monkeypatch, posted=_posting(posted), event="issue_comment",
            run_override=_world(tmp_path, seen=seen, usage=_WITH_INTENT))

    assert len(_steps(seen)) == 1
    assert posted[0]["touch"] == _PICTURE and posted[0]["report"]["touch"]["drawn"] is True
    assert posted[0]["report"]["change_line"]["why_not"] == "no_earlier_line", (
        "the line's own rule, on the same review: nothing to carry, and the picture is drawn all the same")
    assert posted[0]["first_round"] is False


def test_the_gate_asks_the_change_lines_function_and_keeps_no_copy_of_the_rule(
        seeded, tmp_path, monkeypatch):  # noqa: F811
    """`change_line.this_round` is the one answer about the round. A copy in the handler would agree with it on
    every round there is, so the function is made to give an answer only it could have given — a reason of its
    own, and a round the database would not have answered: the picture's record and the line's both carry both,
    no step is started, and the publisher is told that round."""
    from diffox.comment import change_line  # noqa: PLC0415

    _big_change(monkeypatch)
    _counting_rounds(monkeypatch, answers=[True])
    monkeypatch.setattr(change_line, "this_round",
                        lambda undrawn, first_round: change_line.Round("a_reason_of_its_own", False))
    seen: list = []
    posted: list = []

    _review(seeded, tmp_path, monkeypatch=monkeypatch, posted=_posting(posted),
            run_override=_world(tmp_path, seen=seen, usage=_WITH_INTENT))

    assert _steps(seen) == []
    assert posted[0]["report"]["touch"] == {"drawn": False, "why_not": "a_reason_of_its_own", **_UNMEASURED,
                                            "first_round": False}
    assert posted[0]["report"]["change_line"]["why_not"] == "a_reason_of_its_own"
    assert posted[0]["report"]["change_line"]["first_round"] is False and posted[0]["first_round"] is False


def test_the_deployment_switch_turns_the_picture_off_without_a_step_or_a_query(
        seeded, tmp_path, monkeypatch):  # noqa: F811
    """ONE SWITCH FOR THE LINE AND THE PICTURE (`Settings.change_line`, `DIFFOX_CHANGE_LINE`)."""
    _big_change(monkeypatch)
    asked = _counting_rounds(monkeypatch)
    seen: list = []
    posted: list = []

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, posted=_posting(posted),
                  settings=_Settings(change_line=False),
                  run_override=_world(tmp_path, seen=seen, usage=_WITH_INTENT))

    assert got == 4242 and [call["name"] for call in seen].count("review") == 1
    assert _steps(seen) == [] and asked == [], "a switched-off picture walks no clone and counts no earlier round"
    off = {"drawn": False, "why_not": "off", **_UNMEASURED, "first_round": None}
    assert posted[0]["touch"] is None
    assert posted[0]["report"]["touch"] == off and _stored(seeded)["touch"] == off


def test_the_switch_left_on_is_the_review_that_draws(seeded, tmp_path, monkeypatch):  # noqa: F811
    """The control of the test above, through the same `_Settings(...)` door."""
    asked = _counting_rounds(monkeypatch)
    seen: list = []
    posted: list = []

    _review(seeded, tmp_path, monkeypatch=monkeypatch, posted=_posting(posted),
            settings=_Settings(change_line=True),
            run_override=_world(tmp_path, seen=seen, usage=_WITH_INTENT))

    assert len(_steps(seen)) == 1 and len(asked) == 1
    assert posted[0]["touch"] == _PICTURE


# --- a step that drew nothing says which nothing --------------------------------------------------------------------

#: The command's own error document, less its reason: built by its writer, so a key it changes changes here.
_DIED = {key: value for key, value in cli._touch_error("X").items() if key != "error"}


@pytest.mark.parametrize("world,why,indexed,error", [
    # THE COMMAND LOOKED AND THERE IS NO PICTURE: three different nothings.
    (dict(answer=_NOBODY_CALLS), "no_callers", 7, None),
    (dict(answer=_NOTHING_ASKED), "no_code", 7, None),
    (dict(answer={**_DIED, "error": "NoChangedFiles"}), "no_code", 0, None),
    (dict(answer=_NOT_WHOLE), "truncated", 0, None),
    # IT DID NOT GET TO LOOK, and said which class stopped it.
    (dict(answer={**_DIED, "error": "UnreadablePayload"}), "died", 0, "UnreadablePayload"),
    # IT EXITED 0 AND LEFT NOTHING THE HANDLER CAN READ.
    (dict(answer=None), "died", None, "NoResult"),
    (dict(raw=b'{"changed": ["src/a.py"], "call'), "died", None, "MalformedResult"),    # cut off mid-document
    (dict(raw=b"\xff\xfe{}"), "died", None, "MalformedResult"),                         # not UTF-8 at all
    (dict(answer=[_PICTURE]), "died", None, "MalformedResult"),
    # NOT A DOCUMENT, AND `"error" in` IS STILL TRUE OF IT: a list that holds the word, a string that contains it.
    (dict(answer=["error"]), "died", None, "MalformedResult"),
    (dict(answer="the step met an error"), "died", None, "MalformedResult"),
    (dict(answer={**_PICTURE, "truncated": "no"}), "died", None, "MalformedResult"),
    (dict(answer={k: v for k, v in _PICTURE.items() if k != "truncated"}), "died", None, "MalformedResult"),
    (dict(answer={**_PICTURE, "callers": [["src/a.py"]]}), "died", None, "MalformedResult"),
    (dict(answer={**_PICTURE, "asked": None}), "died", None, "MalformedResult"),
    # IT DID NOT EXIT 0: the usage error, the service's kill, the command's own alarm. The file is not read —
    # the first of these leaves a perfectly good picture on disk — and the row says which of the three it was.
    (dict(exit_code=2), "died", None, "Exit2"),
    (dict(exit_code=1, answer=None), "died", None, "Exit1"),
    (dict(exit_code=-9, answer=None), "died", None, "Signal9"),
    (dict(exit_code=-14, answer=None), "died", None, "Signal14"),
])
def test_a_step_that_drew_nothing_posts_the_review_and_stores_its_own_reason(
        seeded, tmp_path, monkeypatch, world, why, indexed, error):  # noqa: F811
    seen: list = []
    posted: list = []

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, posted=_posting(posted),
                  run_override=_world(tmp_path, seen=seen, usage=_WITH_INTENT, **world))

    assert got == 4242, "the review is posted; only the picture is missing"
    assert len(_steps(seen)) == 1, "positive control: the step was started"
    assert posted[0]["touch"] is None, "nothing is handed to the publisher"
    record = posted[0]["report"]["touch"]
    assert _stored(seeded)["touch"] == record
    # THE STEP CAME BACK, so the handler timed it — on every one of these endings, whatever it came back with.
    assert isinstance(record.pop("seconds"), float)
    expected = {"drawn": False, "why_not": why, "indexed": indexed, "boxes": None, "reached": None,
                "first_round": True}
    if why == "truncated":
        expected["cut"] = "unread"      # which bound: the fixture's changed file could not be read
    assert record == ({**expected, "error": error} if error is not None else expected)


def test_a_step_that_outlives_its_budget_is_recorded_late(seeded, tmp_path, monkeypatch, capsys):  # noqa: F811
    """`_run`'s own timeout has killed the process tree by the time this is raised
    (`test_a_timeout_stops_the_process_tree.py`); what reaches the handle is the exception's class."""
    spent = subprocess.TimeoutExpired(["diffox", "touch"], engine.TOUCH_BUDGET_S)
    posted: list = []

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, posted=_posting(posted),
                  run_override=_world(tmp_path, raises=spent, usage=_WITH_INTENT))

    assert got == 4242 and posted[0]["touch"] is None
    record = posted[0]["report"]["touch"]
    assert _stored(seeded)["touch"] == record
    # THE STEP CAME BACK — by raising — so it was timed: this is what tells the `late` the service's kill ended
    # from the `late` of a handle still running, which nobody has measured (the test two below).
    assert isinstance(record.pop("seconds"), float)
    assert record == {"drawn": False, "why_not": "late", "indexed": None, "boxes": None, "reached": None,
                      "first_round": True}
    lines = [line for line in capsys.readouterr().err.splitlines() if "touch picture" in line]
    assert any("TimeoutExpired" in line for line in lines), "the death reached the journal on the step's own thread"
    # THE STEP IS STARTED BEFORE THE ENGINE AND OUTLIVES ENDINGS THAT POST NOTHING, so its line may not promise
    # a comment: the reader stages' sentence is true of them and not of this.
    assert not any("the comment goes without it" in line for line in lines), lines


# --- what the pull request changes is asked of git, on every round ------------------------------------------------

def test_the_list_git_gives_is_what_the_walk_is_handed(seeded, tmp_path, monkeypatch):  # noqa: F811
    """`--name-status -z --no-renames`, as git prints it: an added file, a modified one, a deleted one and a
    file whose type changed. What is in the tree at the head is `changed`, what is not is `gone`, and that is
    the file `diffox touch` is pointed at with `--changed` — whatever the payload on its stdin names."""
    seen: list = []
    listed = "A\0lib/new.py\0M\0lib/edited.py\0D\0lib/removed.py\0T\0lib/link.py\0"

    _review(seeded, tmp_path, monkeypatch=monkeypatch,
            run_override=_world(tmp_path, seen=seen, usage=_WITH_INTENT, payload=_PAYLOAD, changed_says=listed))

    (step,) = _steps(seen)
    handed = json.loads(pathlib.Path(step["argv"][step["argv"].index("--changed") + 1]).read_text(encoding="utf-8"))
    assert handed == {"changed": ["lib/edited.py", "lib/link.py", "lib/new.py"], "gone": ["lib/removed.py"]}
    assert "app/pay.py" in _PAYLOAD and "app/pay.py" not in json.dumps(handed), (
        "positive control: the payload names another file, and it is git's list that was handed over")


@pytest.mark.parametrize("earlier_round", [False, True], ids=["a first round", "a later round"])
def test_the_base_asked_about_is_the_pull_requests_own_on_every_round(
        seeded, tmp_path, monkeypatch, earlier_round):  # noqa: F811
    """🔴 ONE DERIVATION. On a later round `prepare` is based at the last reviewed head, and the payload it writes
    names the files of the last push. The step does not take its base from there: it asks about
    `origin/<the pull request's base branch>` on a first round and on a later one alike, and diffs from the
    commit git answers with to the head under review."""
    if earlier_round:
        _completed(seeded, head="an-earlier-head", published=True)
    seen: list = []
    posted: list = []

    _review(seeded, tmp_path, monkeypatch=monkeypatch, posted=_posting(posted),
            run_override=_world(tmp_path, seen=seen, usage=_WITH_INTENT, base_says="a" * 40 + "\n"))

    (prepared,) = [call["argv"] for call in seen if call["name"] == "prepare"]
    based_at = prepared[prepared.index("--base") + 1]
    assert (based_at == "an-earlier-head") is earlier_round, "positive control: a later round is incremental"
    assert posted[0]["first_round"] is not earlier_round
    (named,) = _base_calls(seen)
    (listed,) = _changed_calls(seen)
    # `main` IS THE BASE BRANCH THE DELIVERY'S BODY NAMES (`test_handler._body`).
    assert named["argv"] == engine.touch_base_command("origin/main")
    assert named["argv"][-1] == "origin/main^{commit}"
    assert listed["argv"] == engine.touch_changed_command("a" * 40, "abc123")
    assert listed["argv"][-1] == "a" * 40 + "...abc123", "from the merge base of the pull request's base to its head"


@pytest.mark.parametrize("world, named", [
    (dict(base_exit=1), "BaseExit1"),
    (dict(base_exit=128), "BaseExit128"),
    (dict(base_exit=-9), "BaseSignal9"),
    (dict(base_says="not a commit id\n"), "MalformedResult"),
    (dict(base_says="\n"), "MalformedResult"),
    (dict(changed_exit=128), "ChangedExit128"),
    (dict(changed_exit=1), "ChangedExit1"),
    (dict(changed_exit=-9), "ChangedSignal9"),
    (dict(changed_says="M\0a.py"), None),                      # the control: a list that IS one draws
    (dict(changed_says="M\0a.py\0D"), "MalformedResult"),      # a status with no path
    (dict(changed_says="U\0a.py\0"), "MalformedResult"),       # a status nobody reads as a list
    (dict(changed_says="MM\0a.py\0"), "MalformedResult"),
    (dict(changed_says="M\0\0"), "MalformedResult"),            # a path that is no path
], ids=["the base is gone", "git could not ask", "the base question was killed", "an answer that is no commit",
        "no answer", "the base commit is not in the clone", "the list failed", "the list was killed",
        "a list", "a list cut short", "an unmerged path", "two letters", "an empty path"])
def test_a_git_that_cannot_say_what_changed_draws_nothing_and_names_the_command(
        seeded, tmp_path, monkeypatch, capsys, world, named):  # noqa: F811
    """NEVER A PICTURE OF THE PUSH ALONE. When git cannot say what the pull request changes, the payload could
    still name files — and on a later round they would be the last push's. So nothing is drawn, no tree is
    written and no walk is started, and the row says which command it was."""
    seen: list = []
    posted: list = []

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, posted=_posting(posted),
                  run_override=_world(tmp_path, seen=seen, usage=_WITH_INTENT, payload=_PAYLOAD, **world))

    assert got == 4242, "the review is posted whatever became of its picture"
    record = posted[0]["report"]["touch"]
    if named is None:
        assert record["drawn"] is True and len(_steps(seen)) == 1
        return
    assert posted[0]["touch"] is None and _steps(seen) == [], "a walk was started without git's list"
    assert [call["name"] for call in seen].count("read-tree") == 0, "and a tree was written for it"
    assert _stored(seeded)["touch"] == record
    assert isinstance(record.pop("seconds"), float)
    assert record == {"drawn": False, "why_not": "died", "indexed": None, "boxes": None, "reached": None,
                      "error": named, "first_round": True}
    assert "the touch picture's step did not come back with a result" in capsys.readouterr().err


def test_a_changed_files_command_that_outlives_the_budget_is_recorded_late(seeded, tmp_path, monkeypatch):  # noqa: F811
    spent = subprocess.TimeoutExpired(["git", "diff"], engine.TOUCH_BUDGET_S)
    seen: list = []
    posted: list = []

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, posted=_posting(posted),
                  run_override=_world(tmp_path, seen=seen, changed_raises=spent, usage=_WITH_INTENT))

    record = posted[0]["report"]["touch"]
    assert got == 4242 and posted[0]["touch"] is None and _steps(seen) == []
    assert (record["why_not"], "error" in record) == ("late", False)


def test_a_list_that_cannot_be_decoded_costs_the_picture_and_the_review_is_posted(
        seeded, tmp_path, monkeypatch, capsys):  # noqa: F811
    """A CHANGED FILE WHOSE NAME IS NOT UTF-8. The handler's `_run` reads a child's output as text, so git's
    list of such a pull request raises `UnicodeDecodeError` out of `run` — on the step's thread (the real-git
    test of it is `test_a_changed_file_whose_name_is_not_utf8_costs_the_picture_and_nothing_else`). Through the
    whole review: it is posted, with no picture, the row says `died` and the class, and nothing reached the
    handler's own thread as an exception."""
    undecodable = UnicodeDecodeError("utf-8", b"A\x00lib/caf\xe9.py\x00", 9, 10, "invalid continuation byte")
    seen: list = []
    posted: list = []

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, posted=_posting(posted),
                  run_override=_world(tmp_path, seen=seen, changed_raises=undecodable, usage=_WITH_INTENT))

    assert got == 4242 and posted[0]["touch"] is None, "the review is posted, without a picture"
    assert _steps(seen) == [] and [call["name"] for call in seen].count("read-tree") == 0
    record = posted[0]["report"]["touch"]
    assert _stored(seeded)["touch"] == record
    assert isinstance(record.pop("seconds"), float)
    assert record == {"drawn": False, "why_not": "died", "indexed": None, "boxes": None, "reached": None,
                      "error": "UnicodeDecodeError", "first_round": True}
    assert "did not come back with a result — UnicodeDecodeError" in capsys.readouterr().err


def test_a_list_that_spends_the_whole_budget_writes_no_tree_and_the_step_is_late(seeded, tmp_path, monkeypatch):  # noqa: F811
    """ONE BUDGET FOR ALL OF THE STEP'S COMMANDS: a list that took every second of it leaves none for the tree,
    which is then not started. The control is the same list taking a little less."""
    for took, written in ((engine.TOUCH_BUDGET_S, 0), (engine.TOUCH_BUDGET_S - 5.0, 1)):
        clock = _a_clock(monkeypatch)
        seen: list = []
        posted: list = []
        work = tmp_path / str(written)
        work.mkdir()

        _review(seeded, work, monkeypatch=monkeypatch, posted=_posting(posted),
                run_override=_world(work, seen=seen, usage=_WITH_INTENT,
                                    changed_takes=lambda took=took: clock.update(now=clock["now"] + took)))

        assert [call["name"] for call in seen].count("read-tree") == written
        assert posted[0]["report"]["touch"]["why_not"] == (None if written else "late")
        seeded.execute("DELETE FROM reviews WHERE review_id = %s", (_rid(),))


# --- the git command that writes the step's tree ------------------------------------------------------------------

@pytest.mark.parametrize("code, named", [(128, "TreeExit128"), (1, "TreeExit1"), (-9, "TreeSignal9")])
def test_a_tree_command_that_fails_is_recorded_as_the_tree_command_and_no_walk_is_started(
        seeded, tmp_path, monkeypatch, capsys, code, named):  # noqa: F811
    """The row says WHICH of the step's four commands died: `TreeExit128` is git refusing the revision,
    `Exit2` is `diffox touch` refusing its arguments (`BaseExit…` and `ChangedExit…` are the two before them),
    and they are different repairs. With no tree there
    is nothing to walk, so no walk is started — its perfectly good answer on disk would be about no tree."""
    seen: list = []
    posted: list = []

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, posted=_posting(posted),
                  run_override=_world(tmp_path, seen=seen, tree_exit=code, usage=_WITH_INTENT))

    assert got == 4242 and posted[0]["touch"] is None
    assert [call["name"] for call in seen].count("read-tree") == 1, "positive control: the tree command ran"
    assert _steps(seen) == [], "a walk was started over a tree that was not written"
    record = posted[0]["report"]["touch"]
    assert _stored(seeded)["touch"] == record
    assert isinstance(record.pop("seconds"), float)
    assert record == {"drawn": False, "why_not": "died", "indexed": None, "boxes": None, "reached": None,
                      "error": named, "first_round": True}
    assert f"its tree command exited {code}" in capsys.readouterr().err


def test_a_tree_command_that_outlives_the_budget_is_recorded_late(seeded, tmp_path, monkeypatch):  # noqa: F811
    spent = subprocess.TimeoutExpired(["git", "read-tree"], engine.TOUCH_BUDGET_S)
    seen: list = []
    posted: list = []

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, posted=_posting(posted),
                  run_override=_world(tmp_path, seen=seen, tree_raises=spent, usage=_WITH_INTENT))

    record = posted[0]["report"]["touch"]
    assert got == 4242 and posted[0]["touch"] is None and _steps(seen) == []
    assert (record["why_not"], "error" in record) == ("late", False)


def _a_clock(monkeypatch) -> dict:
    """Stands a clock a test moves by hand in for the one the step measures its budget against."""
    clock = {"now": 100.0}
    monkeypatch.setattr(handler, "_touch_clock", lambda: clock["now"])
    return clock


def test_the_walk_is_given_what_the_tree_left_of_the_one_budget(seeded, tmp_path, monkeypatch):  # noqa: F811
    """ONE BUDGET FOR ALL OF THE STEP'S COMMANDS — four: the base, the list, the tree, the walk. The tree command
    takes six seconds of the step's clock here; the walk is
    started with the rest, as the timeout it is killed at AND as the `--budget` it stops its own walk at — the
    two are one number for `engine.TOUCH_BUDGET_S`'s reason."""
    clock = _a_clock(monkeypatch)
    seen: list = []
    posted: list = []

    _review(seeded, tmp_path, monkeypatch=monkeypatch, posted=_posting(posted),
            run_override=_world(tmp_path, seen=seen, usage=_WITH_INTENT,
                                tree_takes=lambda: clock.update(now=clock["now"] + 6.0)))

    (step,) = _steps(seen)
    left = engine.TOUCH_BUDGET_S - 6.0
    at = step["argv"].index("--budget")
    assert step["timeout"] == left and step["argv"][at:at + 2] == ["--budget", str(left)]
    assert posted[0]["touch"] == _PICTURE, "and with time left, the picture is drawn"


@pytest.mark.parametrize("short_of_the_budget, started", [(handler.TOUCH_FLOOR_S, True),
                                                          (handler.TOUCH_FLOOR_S - 0.001, False), (0.0, False),
                                                          (-3.0, False)])
def test_a_walk_with_less_than_the_floor_left_is_not_started_and_the_step_is_late(
        seeded, tmp_path, monkeypatch, short_of_the_budget, started):  # noqa: F811
    """With less than `TOUCH_FLOOR_S` left a walk would spend it starting up and answer `truncated` at its first
    directory. It is not started, and the step is `late`: the budget was spent, on the tree. AT the floor it is."""
    clock = _a_clock(monkeypatch)
    seen: list = []
    posted: list = []
    takes = engine.TOUCH_BUDGET_S - short_of_the_budget

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, posted=_posting(posted),
                  run_override=_world(tmp_path, seen=seen, usage=_WITH_INTENT,
                                      tree_takes=lambda: clock.update(now=clock["now"] + takes)))

    assert got == 4242
    assert (len(_steps(seen)) == 1) is started
    record = posted[0]["report"]["touch"]
    assert (record["drawn"], record["why_not"]) == ((True, None) if started else (False, "late"))
    assert "error" not in record


def test_a_tree_that_cannot_be_laid_out_is_a_step_that_died_and_no_git_is_run(
        seeded, tmp_path, monkeypatch):  # noqa: F811
    """The layout is files and directories written on the step's own thread; a workspace it cannot write to
    raises there, where it is a step that died with its class, and not in front of the engine."""
    def cannot(clone, into):
        raise PermissionError(13, "Permission denied", into)

    monkeypatch.setattr(engine, "prepare_touch_tree", cannot)
    seen: list = []
    posted: list = []

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, posted=_posting(posted),
                  run_override=_world(tmp_path, seen=seen, usage=_WITH_INTENT))

    assert got == 4242 and [call["name"] for call in seen].count("review") == 1
    assert not [call for call in seen if call["name"] in ("read-tree", "touch")]
    record = posted[0]["report"]["touch"]
    assert (record["why_not"], record["error"]) == ("died", "PermissionError")


def test_a_step_that_cannot_be_run_is_recorded_died_with_its_class(seeded, tmp_path, monkeypatch):  # noqa: F811
    """What `_run` raises for a `diffox` that is not on the worker's PATH."""
    missing = WorkerError("could not run `diffox touch`: no such executable on this worker's PATH")
    posted: list = []

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, posted=_posting(posted),
                  run_override=_world(tmp_path, raises=missing, usage=_WITH_INTENT))

    assert got == 4242 and posted[0]["touch"] is None
    record = posted[0]["report"]["touch"]
    assert _stored(seeded)["touch"] == record
    assert isinstance(record.pop("seconds"), float), "a step that came back by raising was timed"
    assert record == {"drawn": False, "why_not": "died", "indexed": None, "boxes": None, "reached": None,
                      "error": "WorkerError", "first_round": True}


def test_a_step_still_running_at_its_deadline_is_recorded_late_and_the_review_posts(
        seeded, tmp_path, monkeypatch, _released):  # noqa: F811
    monkeypatch.setattr(handler, "TOUCH_DEADLINE_S", 0.3)
    posted: list = []

    began = time.monotonic()
    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, posted=_posting(posted),
                  run_override=_world(tmp_path, hold=_released, usage=_WITH_INTENT))

    assert got == 4242 and time.monotonic() - began < 15.0, "the post waited for a step nobody will read"
    late = {"drawn": False, "why_not": "late", **_UNMEASURED, "first_round": True}
    assert posted[0]["touch"] is None
    assert posted[0]["report"]["touch"] == late and _stored(seeded)["touch"] == late


def test_the_deadline_is_the_budget_and_a_little_more():
    """A status in configuration, asserted (`CLAUDE.md`): the handle is read after the service's own kill has had
    its turn, so an overrun is the timeout's `late` and not a handle abandoned a moment too early — and the wait
    in front of the post is bounded by the step's budget, not by the reader stages' two minutes."""
    assert engine.TOUCH_BUDGET_S < handler.TOUCH_DEADLINE_S <= engine.TOUCH_BUDGET_S + 5
    assert handler.TOUCH_DEADLINE_S < handler.READER_STAGE_DEADLINE_S


# --- what the handler reads of the file, without a review around it -------------------------------------------------

def _settle(tmp_path, document, *, exit_code=0, raw=None):
    out = tmp_path / "touch.json"
    if raw is not None:
        out.write_bytes(raw)
    elif document is not None:
        out.write_text(json.dumps(document), encoding="utf-8")
    stage = fanout.detach(lambda: handler._TouchStep(tree=0, touch=exit_code))
    return handler._settled_touch(stage, out)


@pytest.mark.parametrize("named,kept", [
    ("RecursionError", True),
    ("UnreadablePayload", True),
    ("E" * 60, True),
    ("E" * 61, False),                                           # longer than a class name is allowed to be
    ("FileNotFoundError: src/secret/customer_file.py", False),  # a message, and a customer's path inside it
    ("no such file", False),
    ("", False),
    (None, False),
    (7, False),
    (["RecursionError"], False),
    ({"class": "RecursionError"}, False),
])
def test_the_class_a_dead_step_names_is_kept_only_when_it_is_a_class_name(tmp_path, named, kept):
    """The command promises a class name and never a message; the handler does not take its word, because the row
    is read on the console and a message about a customer's tree can quote it."""
    picture, record = _settle(tmp_path, {**_DIED, "error": named})

    assert picture is None and (record["drawn"], record["why_not"]) == (False, "died")
    assert ("error" in record) is kept
    if kept:
        assert record["error"] == named


@pytest.mark.parametrize("callers", [
    {_TARGET: "src/diffox/review.py"},                                   # not a list of rows
    {_TARGET: [["src/diffox/review.py", 41]]},                           # a row that is not a dict
    {_TARGET: [{"file": 7, "line": 41, "symbol": "detach", "kind": "call"}]},
    {_TARGET: [{"line": 41, "symbol": "detach", "kind": "call"}]},
    {_TARGET: [{"file": "src/diffox/review.py", "symbol": ["detach"], "kind": "call"}]},
    {_TARGET: [{"file": "src/diffox/review.py", "symbol": "detach", "kind": ["call"]}]},  # raises in the renderer
    {_TARGET: [{"file": "", "line": 41, "symbol": "detach", "kind": "call"}]},              # drew a box labelled `?`
    {_TARGET: []},                                                       # a changed file with no caller under it
])
def test_a_document_whose_rows_the_renderer_was_not_promised_is_not_handed_over(tmp_path, callers):
    """The publisher draws from the document unchanged, in front of the post, so a row the command never writes is
    refused here: an unhashable `kind` raises inside the renderer, and a review would be lost to its picture."""
    picture, record = _settle(tmp_path, {**_PICTURE, "callers": callers})

    assert picture is None
    assert (record["drawn"], record["why_not"], record["boxes"]) == (False, "died", None)
    assert record["error"] == "MalformedResult"


@pytest.mark.parametrize("changed", [[], None, "pkg/target.py", [7], [None]])
def test_callers_of_no_changed_file_are_not_a_picture(tmp_path, changed):
    """The renderer draws nothing without a changed file to draw the callers of, so `drawn: True` over this
    document would be a record of a picture no summary carries."""
    picture, record = _settle(tmp_path, {**_PICTURE, "changed": changed})

    assert picture is None and (record["why_not"], record["error"]) == ("died", "MalformedResult")


def test_a_row_without_a_symbol_or_a_kind_is_still_a_row(tmp_path):
    """The control of the test above: absent and `None` are how a row says "not recorded", and both are drawn."""
    callers = {_TARGET: [{"file": "src/diffox/review.py", "line": 41},
                         {"file": "src/diffox/comment/titles.py", "line": 199, "symbol": None, "kind": None}]}
    document = {**_PICTURE, "callers": callers}

    picture, record = _settle(tmp_path, document)

    assert picture == document and (record["drawn"], record["boxes"]) == (True, 3)


@pytest.mark.parametrize("word", list(touch_index.CUTS))
def test_a_picture_that_is_not_whole_is_recorded_with_the_bound_that_cut_it(tmp_path, word):
    picture, record = _settle(tmp_path, {**_NOT_WHOLE, "cut": word})

    assert picture is None and (record["why_not"], record["cut"]) == ("truncated", word)


@pytest.mark.parametrize("word", ["budget", "FILES", "files ", "", None, 7, ["files"], {"cut": "files"}, True,
                                  "src/customer/secret_module.py"])
def test_a_word_the_index_does_not_define_is_not_copied_onto_the_row(tmp_path, word):
    """The word is read from a file. What goes on a review's row is one of the index's own nine or nothing —
    never a string a document happened to carry."""
    picture, record = _settle(tmp_path, {**_NOT_WHOLE, "cut": word})

    assert picture is None and record["why_not"] == "truncated" and "cut" not in record


def test_a_document_that_names_no_bound_is_still_truncated_and_only_a_truncated_one_carries_the_word(tmp_path):
    older = {key: value for key, value in _NOT_WHOLE.items() if key != "cut"}
    assert "cut" not in _settle(tmp_path, older)[1], "a document from before the key: truncated, and no word"
    for document in ({**_PICTURE, "cut": "files"}, {**_NOBODY_CALLS, "cut": "files"},
                     {**_NOTHING_ASKED, "cut": "files"}):
        assert "cut" not in _settle(tmp_path, document)[1], "a word on a picture that was not cut is not kept"


def _many() -> dict:
    """A picture the index cannot draw whole: ten changed files with a caller each, four of them in the eight
    boxes. `context.touch.edges` builds it, so `reached`, the drawn files and `more` are its numbers."""
    texts = {}
    for n in range(10):
        texts[f"pkg/part{n}.py"] = f"def part{n}(x):\n    return x + {n}\n"
        texts[f"app/uses{n}.py"] = f"from pkg.part{n} import part{n}\n\n\ndef go{n}():\n    return part{n}(1)\n"
    document = {**touch_index.edges(texts, [f"pkg/part{n}.py" for n in range(10)]), "seconds": 0.5}
    assert (document["reached"], len(document["callers"]), document["more"]) == (10, 4, 6)
    return document


def test_the_record_says_how_many_changed_files_are_reached_beside_how_many_are_drawn(tmp_path):
    """The comment says both numbers; the row keeps both, so "the picture showed 4 of 10 reached" can be read
    back from a review without its comment."""
    document = _many()

    picture, record = _settle(tmp_path, document)

    assert picture == document
    assert (record["drawn"], record["boxes"], record["reached"]) == (True, 8, 10)


@pytest.mark.parametrize("reached", [3, 11, 0, -1, "10", 10.0, True, [10]],
                         ids=["fewer than the files drawn", "more than were asked about", "none", "negative",
                              "a string", "a float", "a flag", "a list"])
def test_a_count_of_reached_files_that_cannot_be_one_makes_the_document_malformed(tmp_path, reached):
    """`reached` is printed to the reader beside the number of changed files in the picture. A count smaller
    than that would print "reaches 3 … the picture shows 4", and one that is not a count cannot be printed at
    all: the document is not the command's, and nobody is handed it. ELEVEN OVER TEN ASKED FILES was accepted
    until the handler took the renderer's own test: the row said 11 and the comment, which will not print a
    count above the files asked about, said 4 — one review, two answers."""
    picture, record = _settle(tmp_path, {**_many(), "reached": reached})

    assert picture is None
    assert (record["why_not"], record["error"], record["reached"]) == ("died", "MalformedResult", None)


def test_a_flag_is_not_a_count_of_one(tmp_path):
    """`True` is an int in Python and equals 1. Over a picture of ONE changed file it sits inside every bound a
    count has to meet, so only its type tells it from the count it is not — and the four-file picture above cannot
    show that, because there a flag is also simply too small."""
    one = {**touch_index.edges(_TREE, [_TARGET]), "seconds": 0.5}
    assert (len(one["callers"]), one["reached"]) == (1, 1), "the fixture: one changed file, drawn and reached"

    picture, record = _settle(tmp_path, {**one, "reached": True})
    assert picture is None and (record["why_not"], record["error"]) == ("died", "MalformedResult")

    picture, record = _settle(tmp_path, one)
    assert picture == one and record["reached"] == 1, "the control: the count itself is a picture"


@pytest.mark.parametrize("reached", ["absent", None, 4, 10], ids=["absent", "None", "exactly the drawn", "all"])
def test_a_document_that_did_not_count_them_is_still_a_picture_and_records_none(tmp_path, reached):
    """THE CONTROL: a document from before the key, and the two ends of the range a real count can take."""
    document = {key: value for key, value in _many().items() if key != "reached"}
    if reached != "absent":
        document["reached"] = reached

    picture, record = _settle(tmp_path, document)

    assert picture == document and record["drawn"] is True
    assert record["reached"] == (reached if isinstance(reached, int) else None)


@pytest.mark.parametrize("indexed", [None, "136", 13.6, True, [136]])
def test_a_count_the_file_does_not_hold_as_a_number_is_absent_and_never_zero(tmp_path, indexed):
    picture, record = _settle(tmp_path, {**_PICTURE, "indexed": indexed})

    assert picture is not None and record["drawn"] is True, "the picture does not hang on a count"
    assert record["indexed"] is None


def _calling(file=_FIRST, symbol="widen", target=_TARGET, changed=None) -> dict:
    """`_PICTURE` with one caller of one changed file, each name the handler keeps open to a test."""
    return {**_PICTURE, "changed": [target] if changed is None else changed,
            "callers": {target: [{"file": file, "line": 1, "symbol": symbol, "kind": "call"}]}}


#: A file name that is not UTF-8, as Python spells it: `os.walk` hands back the byte 0xE9 as a lone surrogate
#: (`surrogateescape`), `json.dumps` writes it as an escape, and `json.loads` gives the surrogate back.
_NOT_UTF8 = "caf\udce9.py"


@pytest.mark.parametrize("document", [
    _calling(file=_NOT_UTF8),
    _calling(symbol="wid\udce9n"),
    _calling(target=_NOT_UTF8, changed=[_TARGET]),      # the key alone: `changed` is clean, so only the key can fail
    _calling(changed=[_TARGET, _NOT_UTF8]),
], ids=["a caller's file", "a symbol", "a key of callers", "a changed file"])
def test_a_name_that_is_not_utf8_makes_the_document_malformed(tmp_path, document):
    """Every one of these is a `str` and none can be encoded, so none can be put in a comment's body — and what
    GitHub answers to a body that carries one is unmeasured. The pull request loses its picture, not its review."""
    written = json.dumps(document)
    assert "\\udce9" in written and json.loads(written) == document, (
        "positive control: the surrogate is written as an escape and read back as itself")
    with pytest.raises(UnicodeEncodeError):
        json.dumps(document, ensure_ascii=False).encode("utf-8")   # positive control: what a post would meet

    picture, record = _settle(tmp_path, document)

    assert picture is None
    assert (record["drawn"], record["why_not"], record["error"]) == (False, "died", "MalformedResult")


def test_a_name_that_is_not_ascii_is_still_a_name(tmp_path):
    """The control of the test above: the same document with the name a UTF-8 file system gives the same file."""
    document = _calling(file="café.py", symbol="élargir", target="pkg/crème.py")

    picture, record = _settle(tmp_path, document)

    assert picture == document and (record["drawn"], record["boxes"]) == (True, 2)


def test_a_result_over_the_bound_is_not_parsed_and_one_at_the_bound_is(tmp_path, monkeypatch):
    """The bound is the handler's own promise about what it reads, whatever the command's caps promise about
    what it writes. JSON may end in whitespace, so the same picture is padded to the bound exactly, and then by
    one byte more: the first is drawn, the second is a step that died of `TooLarge` — and was never opened."""
    body = json.dumps(_PICTURE).encode("utf-8")
    at_the_bound = body + b" " * (handler._TOUCH_RESULT_MAX_BYTES - len(body))
    assert len(at_the_bound) == handler._TOUCH_RESULT_MAX_BYTES > len(body), "positive control: padded, not cut"

    picture, record = _settle(tmp_path, None, raw=at_the_bound)
    assert picture == _PICTURE and record["drawn"] is True

    read: list = []
    real = pathlib.Path.read_bytes
    monkeypatch.setattr(pathlib.Path, "read_bytes", lambda self: read.append(self.name) or real(self))
    picture, record = _settle(tmp_path, None, raw=at_the_bound + b" ")
    assert picture is None
    assert (record["drawn"], record["why_not"], record["error"]) == (False, "died", "TooLarge")
    assert read == [], "the file was read before it was refused"
    _settle(tmp_path, None, raw=at_the_bound)
    assert read == ["touch.json"], "positive control: a file inside the bound is read through that door"


def test_nothing_the_reading_meets_can_raise(tmp_path):
    """`_settled_touch` sits in front of the post. A path that is a directory, and a handle whose value is not a
    process at all."""
    (tmp_path / "touch.json").mkdir()
    stage = fanout.detach(lambda: handler._TouchStep(tree=0, touch=0))
    assert handler._settled_touch(stage, tmp_path / "touch.json")[1]["error"] == "NoResult"

    for odd, named in (("not a step", "str"), (subprocess.CompletedProcess([], 0, "", ""), "CompletedProcess"),
                       (handler._TouchStep(tree="0", touch=0), "_TouchStep"),
                       (handler._TouchStep(tree=0, touch="0"), "_TouchStep")):
        stage = fanout.detach(lambda odd=odd: odd)
        picture, record = handler._settled_touch(stage, tmp_path / "absent.json")
        assert picture is None and (record["why_not"], record["error"]) == ("died", named)


# --- where the read and the store stand ---------------------------------------------------------------------------

def test_the_record_is_on_the_row_when_the_price_settles(seeded, tmp_path, monkeypatch):  # noqa: F811
    """BEFORE `settle_price`, where the change line's record is: the row is read at the moment the settlement is
    asked for, and it already says what became of the picture. Stored after it, the record would be the one
    write of a posting review that follows the charge — and the row a settlement that failed leaves behind
    would not say whether a picture had been tried."""
    at_the_settlement: list = []
    real = records.settle_price

    def settle(conn, review_id, bill, **kw):
        at_the_settlement.append(_stored(conn))
        return real(conn, review_id, bill, **kw)

    monkeypatch.setattr(records, "settle_price", settle)

    _review(seeded, tmp_path, monkeypatch=monkeypatch, run_override=_world(tmp_path, usage=_WITH_INTENT))

    (row,) = at_the_settlement
    assert "stages" not in row and "stages" in _stored(seeded), "positive control: read before the price was written"
    assert row["touch"]["drawn"] is True and row["touch"]["boxes"] == _BOXES
    assert "change_line" in row, "and beside the change line's, which this one is stored after"


def test_the_step_is_read_after_the_reader_stages_have_settled(seeded, tmp_path, monkeypatch):  # noqa: F811
    """The read can wait — for what is left of the step's deadline after a quick engine. Standing after placement
    (where the translator, the titler and the suggestions are waited for) and after the change line's settle,
    that wait runs out while the review is waiting for them anyway; ahead of them it would be added to theirs."""
    order: list = []

    def after(name, real):
        def wrapped(*a, **k):
            out = real(*a, **k)
            order.append(name)
            return out
        return wrapped

    def on_entry(name, real):
        def wrapped(*a, **k):
            order.append(name)
            return real(*a, **k)
        return wrapped

    monkeypatch.setattr(handler, "_inline_comments", after("placement returned", handler._inline_comments))
    monkeypatch.setattr(handler, "_settled_sentence", after("the change line settled", handler._settled_sentence))
    monkeypatch.setattr(handler, "_settled_touch", on_entry("the step is read", handler._settled_touch))

    _review(seeded, tmp_path, monkeypatch=monkeypatch, run_override=_world(tmp_path, usage=_WITH_INTENT))

    assert order == ["placement returned", "the change line settled", "the step is read"]


# --- the endings that do not read the step --------------------------------------------------------------------------

def test_a_comment_an_earlier_attempt_posted_leaves_a_record_that_says_so_and_does_not_wait(
        seeded, tmp_path, monkeypatch, _released):  # noqa: F811
    """THE `already` ENDING. `complete` has rewritten `usage` from this attempt's artifact, so whatever the attempt
    that posted stored is gone; `drawn` is `None` because this attempt cannot know what the earlier one drew. The
    step is still running when the ending is reached, and the ending does not wait for it."""
    step_began = threading.Event()
    posted: list = []

    began = time.monotonic()
    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, posted=_posting(posted),
                  existing=lambda *a, **k: 5150,
                  run_override=_world(tmp_path, began=step_began, hold=_released, usage=_WITH_INTENT))
    took = time.monotonic() - began

    assert got == 5150 and posted == [], "positive control: this is the ending that posts nothing of its own"
    assert step_began.wait(5.0), "positive control: the step was started, and is still held"
    assert took < handler.TOUCH_DEADLINE_S / 2, "the ending waited for the step"
    stored = _stored(seeded)
    assert "stages" in stored, "positive control: the row holds this attempt's settled usage"
    assert stored["touch"] == {"drawn": None, "why_not": "posted_by_an_earlier_attempt", **_UNMEASURED,
                               "first_round": True}


def test_a_head_that_moved_does_not_wait_for_the_step_and_stores_no_record(
        seeded, tmp_path, monkeypatch, _released):  # noqa: F811
    """No comment is owed, so no picture is: the row says `abandoned` and carries no `touch` key at all."""
    step_began = threading.Event()

    began = time.monotonic()
    with pytest.raises(HeadMovedDuringReview):
        _review(seeded, tmp_path, monkeypatch=monkeypatch, moved_to="newer-sha",
                run_override=_world(tmp_path, began=step_began, hold=_released, usage=_WITH_INTENT))
    took = time.monotonic() - began

    assert step_began.wait(5.0), "positive control: the step was started, and is still held"
    assert took < handler.TOUCH_DEADLINE_S / 2
    stored = _stored(seeded)
    assert "stages" in stored and "touch" not in stored
    assert seeded.execute("SELECT funnel->>'settled' FROM reviews WHERE review_id = %s",
                          (_rid(),)).fetchone()[0] == "abandoned"


def test_an_engine_that_fails_does_not_wait_for_the_step(seeded, tmp_path, monkeypatch, _released):  # noqa: F811
    step_began = threading.Event()

    began = time.monotonic()
    with pytest.raises(WorkerError, match="published nothing"):
        _review(seeded, tmp_path, monkeypatch=monkeypatch,
                run_override=_world(tmp_path, began=step_began, hold=_released, usage=_WITH_INTENT,
                                    review_exit=1))
    took = time.monotonic() - began

    assert step_began.wait(5.0), "positive control: the step was started, and is still held"
    assert took < handler.TOUCH_DEADLINE_S / 2


# --- one summary on the pull request: the review that stands down, and the round written into the first's comment ---

#: The comment the pull request's summary is in, in the two tests below.
_SUMMARY = 5150


def _a_command_review_of_this_commit_is_published(conn) -> None:
    """The review a command bought of the SAME commit, published in comment `_SUMMARY` — written by the writers
    the handler uses for it, so `records.living_comment` names that comment to the commit's own review."""
    rid = records.remember_review(conn, dataclasses.replace(
        _ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha="abc123"), upgrade="ultra"))
    records.complete(conn, rid, records.unmeasured())
    records.record_published(conn, rid, _SUMMARY)


def _row_at_the_settlement(monkeypatch) -> list:
    """The review's `usage` as it stood when `settle_price` was asked for: what was settled BEFORE the ending."""
    rows: list = []
    real = records.settle_price

    def settle(conn, review_id, bill, **kw):
        rows.append(_stored(conn))
        return real(conn, review_id, bill, **kw)

    monkeypatch.setattr(records, "settle_price", settle)
    return rows


@pytest.mark.parametrize("world,settings,settled,kept,was_error,was_cut", [
    (dict(answer=_PICTURE), {}, (True, None), (7, _BOXES), None, None),
    (dict(answer=_NOBODY_CALLS), {}, (False, "no_callers"), (7, None), None, None),
    (dict(answer=_PICTURE), dict(change_line=False), (False, "off"), (None, None), None, None),
    (dict(answer={**_DIED, "error": "RecursionError"}), {}, (False, "died"), (0, None), "RecursionError", None),
    (dict(exit_code=-9, answer=None), {}, (False, "died"), (None, None), "Signal9", None),
    (dict(tree_exit=128), {}, (False, "died"), (None, None), "TreeExit128", None),
    (dict(answer=_NOT_WHOLE), {}, (False, "truncated"), (0, None), None, "unread"),
], ids=["a picture was drawn", "nobody calls the change", "the switch is off", "the step died of a class",
        "the step was killed", "the tree could not be written", "the picture was not whole"])
def test_a_review_that_stands_down_says_so_about_its_picture(
        seeded, tmp_path, monkeypatch, world, settings, settled, kept, was_error, was_cut):  # noqa: F811
    """THE STAND-DOWN ENDING: the commit's own review finds the one a command bought of the same commit standing
    in the pull request's summary, and writes no summary of its own. The picture's record was settled and stored
    above for a review that was going to post — `drawn: True` for the commit's first review — about a picture
    this review never printed. So the ending writes `stood_down`, WITH WHAT WAS MEASURED: the step did run, did
    index and did draw, and only the hand-off did not happen.

    OVER EVERY RECORD, AS THE CHANGE LINE'S IS (`_review_in` overwrites that one unconditionally, and this one is
    held to the same rule) — AND WHAT IT WROTE OVER IS KEPT BESIDE IT: `was` is the reason the record gave
    before, `None` when it said `drawn: True`, and `was_error` the class a `died` had named. The first version
    kept neither, and a step that died on a review that then stood down left no trace of the death."""
    _big_change(monkeypatch)
    _a_command_review_of_this_commit_is_published(seeded)
    at_the_settlement = _row_at_the_settlement(monkeypatch)
    seen: list = []
    posted: list = []

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, posted=_posting(posted),
                  living=lambda *a, **k: Living(_SUMMARY, stand_down=True),
                  settings=_Settings(**settings),
                  run_override=_world(tmp_path, seen=seen, usage=_WITH_INTENT, **world))

    assert got == _SUMMARY and posted == [], "positive control: no summary of its own — `post` is never called"
    (before,) = at_the_settlement
    assert (before["touch"]["drawn"], before["touch"]["why_not"]) == settled, (
        "positive control: this is what the review had settled before it stood down")
    stored = _stored(seeded)
    assert stored["change_line"]["why_not"] == "stood_down", "positive control: the line's record of the ending"
    record = stored["touch"]
    assert (record["drawn"], record["why_not"]) == (False, "stood_down")
    assert (record["indexed"], record["boxes"]) == kept, "what the step measured stays measured"
    assert record["reached"] == before["touch"]["reached"] == (2 if settled[0] else None)
    # AND WHICH ROUND IT WAS: a stand-down does not change the round, on either record. `True` here (the commit's
    # own review of a pull request with no other head), `None` where the switch asked nobody.
    asked_about_the_round = settled[1] != "off"
    assert before["touch"]["first_round"] is (True if asked_about_the_round else None), "positive control"
    assert "first_round" in record and record["first_round"] is before["touch"]["first_round"]
    assert stored["change_line"]["first_round"] is before["change_line"]["first_round"] is record["first_round"]
    assert record["seconds"] == before["touch"]["seconds"], "and the same clock reading, not a second one"
    assert (record["seconds"] is None) is (settled[1] == "off"), "a step that was never started was never timed"
    assert "was" in record and record["was"] == settled[1], "what the record said before it was written over"
    assert before["touch"].get("error") == was_error, "positive control: the class the settled record named"
    assert record.get("was_error") == was_error and ("was_error" in record) is (was_error is not None)
    assert before["touch"].get("cut") == was_cut, "positive control: the bound the settled record named"
    assert record.get("was_cut") == was_cut and ("was_cut" in record) is (was_cut is not None)
    assert "cut" not in record, "`cut` is a `truncated`'s, and this record's reason is `stood_down`"
    assert "error" not in record, "`error` is a `died`'s, and this record's reason is `stood_down`"


def test_a_review_that_writes_into_the_standing_summary_still_draws(seeded, tmp_path, monkeypatch):  # noqa: F811
    """THE CONTROL of the test above, one argument away: the same pull request, the same standing comment, and a
    review that MAY write into it (`stand_down=False`). It posts, into that comment, with the picture — and its
    record says `drawn: True`."""
    _big_change(monkeypatch)
    _a_command_review_of_this_commit_is_published(seeded)
    posted: list = []

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, posted=_posting(posted),
                  living=lambda *a, **k: Living(_SUMMARY, stand_down=False),
                  run_override=_world(tmp_path, usage=_WITH_INTENT))

    assert got == 4242 and posted[0]["edit_id"] == _SUMMARY, "positive control: written into the standing summary"
    assert posted[0]["touch"] == _PICTURE
    assert (_stored(seeded)["touch"]["drawn"], _stored(seeded)["touch"]["why_not"]) == (True, None)


def test_a_round_written_into_the_first_rounds_comment_is_a_later_round_and_draws_its_own(
        seeded, tmp_path, monkeypatch):  # noqa: F811
    """WHAT "FIRST PUBLISHED ROUND" MEANS NOW THAT A LATER ROUND REWRITES THE FIRST ROUND'S COMMENT. The answer
    is read from `reviews` rows — a head other than this one, `completed`, in an ending that publishes
    (`records.earlier_round_ran(published_only=True)`) — and never from a comment. A round written into the
    living summary leaves the first round's row as it was and adds its own, naming the SAME comment: so the two
    rows are two rounds and the second reads as later.

    🔴 AND IT DRAWS THE LINE AND THE PICTURE INTO THE COMMENT IT REWRITES. It used to
    record `later_round` and hand the publisher neither, so the pull request's one summary lost both the moment a
    second round wrote into it. Now the second round walks its own head, hands over its own picture and line, and
    tells the publisher it is a later round — which is what folds the line and puts the picture after the findings
    (`summary.render`)."""
    _big_change(monkeypatch)
    for round_ in ("one", "two"):
        (tmp_path / round_).mkdir()
    first: list = []
    _review(seeded, tmp_path / "one", monkeypatch=monkeypatch, posted=_posting(first),
            run_override=_world(tmp_path / "one", usage=_WITH_INTENT))
    assert first[0]["touch"] == _PICTURE and first[0]["edit_id"] is None, "positive control: a first round"
    # THE SUMMARY THE FIRST ROUND POSTED, and the second round is handed it the way `post_review` answers a write
    # into the living comment that GitHub acknowledged: with that comment's id.
    second: list = []
    seen: list = []

    def into_the_living_comment(*a, **k):
        second.append(k)
        return k["edit_id"]

    got = _review(seeded, tmp_path / "two", monkeypatch=monkeypatch, posted=into_the_living_comment,
                  body=_body("pull_request", sha="def456"),
                  living=lambda *a, **k: Living(4242, stand_down=False),
                  run_override=_world(tmp_path / "two", seen=seen, usage=_WITH_INTENT))

    assert got == 4242 and second[0]["edit_id"] == 4242, "positive control: written into the first round's comment"
    rows = seeded.execute(
        "SELECT head_sha, completed, funnel->>'settled', funnel->>'posted', comment_id, "
        "usage->'touch'->'drawn', usage->'touch'->'first_round', usage->'change_line'->'shown', "
        "usage->'change_line'->'first_round' "
        "FROM reviews WHERE installation_id = 7 AND repo = 'acme/widgets' AND pr = 12 ORDER BY created_at, head_sha"
    ).fetchall()
    assert rows == [("abc123", True, None, "true", 4242, True, True, True, True),
                    ("def456", True, None, "true", 4242, True, False, True, False)], \
        "two rows, two rounds, one comment; both drew, and each row says which round it was"
    assert first[0]["first_round"] is True and second[0]["first_round"] is False
    (step,) = _steps(seen)
    assert pathlib.Path(step["argv"][3]).is_relative_to((tmp_path / "two").resolve()), \
        "the second round walked a tree of its own, written for its own head"
    assert second[0]["touch"] == _PICTURE and second[0]["change"] == first[0]["change"] != None  # noqa: E711
    asks = {head: records.earlier_round_ran(seeded, 7, "acme/widgets", 12, head, published_only=True)
            for head in ("def456", "a-third-head")}
    assert asks == {"def456": True, "a-third-head": True}, "and a third round would read the same way"


# --- the workspace does not outlive the review that made it ---------------------------------------------------------

def _handles(monkeypatch) -> list:
    """Every `(handle, flag)` of a step `_start_touch` started: the handle so a test can wait for the step's
    THREAD to end (`ran()` joins it) rather than for a moment after its child returned, and the flag `review`
    raises before it removes its workspace (`None` when the workspace is not `review`'s)."""
    kept: list = []
    real = handler._start_touch

    def start(*a, **k):
        got = real(*a, **k)
        kept.append((got[0], k["removing"]))
        return got

    monkeypatch.setattr(handler, "_start_touch", start)
    return kept


def _removals(monkeypatch, handles) -> list:
    """Every `shutil.rmtree` made while the test runs, as `(path, was the flag up when it was asked for)`."""
    made: list = []
    real = shutil.rmtree

    def rmtree(path, *a, **k):
        flag = handles[0][1] if handles else None
        made.append((pathlib.Path(path), flag is not None and flag.is_set()))
        return real(path, *a, **k)

    monkeypatch.setattr(shutil, "rmtree", rmtree)
    return made


_NOT_WAITING = {
    "a comment an earlier attempt posted": (dict(existing=lambda *a, **k: 5150), {}, ()),
    "a head that moved": (dict(moved_to="newer-sha"), {}, (HeadMovedDuringReview,)),
    "an engine that published nothing": ({}, dict(review_exit=1), (WorkerError,)),
}


@pytest.mark.parametrize("ending", sorted(_NOT_WAITING))
def test_a_workspace_review_removed_is_removed_again_once_the_step_has_gone(
        seeded, tmp_path, monkeypatch, _released, ending):  # noqa: F811
    """THROUGH `review`'S OWN REMOVAL (`workspace=None`, which no other test here passes): the endings that do not
    wait for the step leave while its child may still be writing into the directory `review` then removes.

    WHAT THE FAKE CHILD STANDS FOR. The real one lands `touch.json` by rename while `rmtree` is inside the clone:
    the file is in no listing `rmtree` took, the last `rmdir` fails on a directory that is not empty, and nothing
    says so — a directory in `/tmp` holding a customer's paths. Timing a write inside a real `rmtree` is a test of
    the clock; the state it leaves is not: the root, and the file in it. So the child here is held until
    `review` has returned, then puts the directory back and writes into it.

    AND THE ORDER THE OTHER INTERLEAVING NEEDS IS READ, NOT RACED: the flag is up when `review`'s own removal is
    asked for. A step that came back just before would find it down and remove nothing — rightly, because its
    file is then already on disk for that removal to take — and that only holds if the flag goes up FIRST."""
    review_kw, engine_kw, raised = _NOT_WAITING[ending]
    handles = _handles(monkeypatch)
    removals = _removals(monkeypatch, handles)
    step_began = threading.Event()
    seen: list = []
    root = None
    try:
        try:
            _review(seeded, tmp_path, monkeypatch=monkeypatch, workspace=None, **review_kw,
                    run_override=_world(None, seen=seen, began=step_began, hold=_released,
                                        lands_after_the_removal=True, usage=_WITH_INTENT, **engine_kw))
        except raised:
            pass
        assert step_began.wait(5.0), "positive control: the step was started, and is still held"
        (step,) = _steps(seen)
        root = pathlib.Path(step["cwd"])
        assert root != tmp_path and root.name.startswith("diffox-"), "positive control: a directory review made"
        assert not root.exists(), "positive control: review has removed it, with the step's child still alive"
        # THE STEP'S OWN TREE AND ITS PRIVATE GIT DIRECTORY WERE IN THAT DIRECTORY — the walk was pointed at the
        # one, and the git before it at both — so the removal of the root is the removal of them.
        (tree,) = [call for call in seen if call["name"] == "read-tree"]
        own = [pathlib.Path(step["argv"][3]), pathlib.Path(tree["env"]["GIT_DIR"]),
               pathlib.Path(tree["env"]["GIT_INDEX_FILE"])]
        assert all(path.is_relative_to(root.resolve()) for path in own), own

        assert removals == [(root, True)], "review removes its workspace once, with the flag already up"

        _released.set()
        ((handle, _flag),) = handles
        assert handle.ran().state == fanout.DONE, "positive control: the child wrote its file and came back"

        assert not root.exists(), f"the step left {sorted(p.name for p in root.iterdir())} behind in {root}"
        assert not any(path.exists() for path in own), "the tree, its git directory or its index outlived the review"
        assert removals == [(root, True), (root, True)], "and the second removal is the step's own"
    finally:
        # THE STEP FIRST, THEN THE DIRECTORY. A run that fails above can get here with the child still held, and
        # the child puts the directory back when it is released: cleaned up before that, a FAILING run left a
        # `diffox-*` in the temp directory — the thing this test is about. So the gate is opened and the step's
        # thread joined before anything is removed.
        # THE ROOT FROM WHAT THE STEP WAS CALLED WITH, not from a name bound halfway down the `try`: a run that
        # fails before that line still made a directory. AND THE THREAD ITSELF IS JOINED: `handle.ran()` stops
        # waiting at the handle's deadline, and a thread still in its `finally` after it is the one that would
        # put the directory back under this cleanup.
        _released.set()
        for handle, _flag in handles:
            if handle is not None:
                handle._thread.join(timeout=60)
                assert not handle._thread.is_alive(), "the step's thread did not end"
        monkeypatch.undo()
        for call in _steps(seen):
            shutil.rmtree(call["cwd"], ignore_errors=True)


def test_a_review_that_ends_while_the_step_is_laying_its_tree_out_leaves_no_directory(
        seeded, tmp_path, monkeypatch, _released):  # noqa: F811
    """THE INTERLEAVING THE TEST ABOVE USED TO HIT BY ACCIDENT (two of forty-one runs of this file) and report
    as its own failure: an engine that dies at once ends the review while the step is still inside
    `engine.prepare_touch_tree`. `review` removes its workspace, and the layout's `mkdir(parents=True)` then PUTS THE DIRECTORY BACK — with a
    git directory, sparse patterns and, after the walk, a file of a customer's paths in it. Nothing is wrong
    until somebody forgets the step's own removal: it runs after the last child is gone and takes all of it.

    Read, not raced: the layout is held until `review` has returned and its removal is on record."""
    handles = _handles(monkeypatch)
    removals = _removals(monkeypatch, handles)
    laying = threading.Event()
    real = engine.prepare_touch_tree

    def held(clone, into):
        laying.set()
        _released.wait(30.0)
        return real(clone, into)

    monkeypatch.setattr(engine, "prepare_touch_tree", held)
    seen: list = []
    try:
        with pytest.raises(WorkerError):
            _review(seeded, tmp_path, monkeypatch=monkeypatch, workspace=None,
                    run_override=_world(None, seen=seen, lands_after_the_removal=True, usage=_WITH_INTENT,
                                        review_exit=1))
        assert laying.wait(5.0), "positive control: the step was started, and is held inside the layout"
        ((root, flag_up),) = removals
        assert flag_up and root.name.startswith("diffox-") and not root.exists(), \
            "positive control: review removed the workspace it made, with the flag already up"
        assert [call["name"] for call in seen if call["name"] in ("read-tree", "touch")] == [], \
            "positive control: neither of the step's commands has started"

        _released.set()
        ((handle, _flag),) = handles
        handle._thread.join(timeout=60)
        assert not handle._thread.is_alive(), "the step's thread did not end"

        step_calls = [call for call in seen if call["name"] in ("read-tree", "touch")]
        assert [call["name"] for call in step_calls] == ["read-tree", "touch"], \
            "positive control: the layout put the directory back, and the tree command and the walk ran in it"
        assert pathlib.Path(step_calls[0]["env"]["GIT_DIR"]).is_relative_to(root.resolve())
        assert not root.exists(), f"the step left {sorted(p.name for p in root.iterdir())} behind in {root}"
        assert removals == [(root, True), (root, True)], "and the second removal is the step's own"
    finally:
        _released.set()
        for handle, _flag in handles:
            if handle is not None:
                handle._thread.join(timeout=60)
        monkeypatch.undo()
        for path, _flag_up in removals:
            shutil.rmtree(path, ignore_errors=True)


def test_a_step_that_comes_back_while_the_review_is_running_removes_nothing(
        seeded, tmp_path, monkeypatch):  # noqa: F811
    """THE OTHER DIRECTION, AND THE ORDINARY ONE: on a review that posts, the step is back long before `review`
    leaves — and the workspace it would remove is the one the engine is reading. The flag is what stops it: down
    until `review` is about to remove the directory itself. So the engine's fake waits for the step's thread to
    END, then looks: the workspace stands, the review posts from it, and the one removal is `review`'s."""
    handles = _handles(monkeypatch)
    removals = _removals(monkeypatch, handles)
    stood: list = []
    posted: list = []
    inner = _world(None, usage=_WITH_INTENT)

    own: list = []

    def run(argv, *, cwd, env, stdin=None, timeout=None):
        if _is_tree(argv):
            own.extend(pathlib.Path(env[name]) for name in ("GIT_WORK_TREE", "GIT_DIR"))
        if list(argv[:2]) == ["diffox", "review"]:
            ((handle, flag),) = handles
            stood.append((handle.ran().state, flag.is_set(), pathlib.Path(cwd), pathlib.Path(cwd).is_dir(),
                          [path.is_dir() for path in own]))
        return inner(argv, cwd=cwd, env=env, stdin=stdin, timeout=timeout)

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, workspace=None, posted=_posting(posted),
                  run_override=run)

    ((state, flag_up, root, standing, own_standing),) = stood
    assert (state, flag_up) == (fanout.DONE, False), "positive control: the step had ended, and review had not left"
    assert standing, "the step removed the workspace the engine was about to read"
    assert own_standing == [True, True], "positive control: the step's tree and its git directory were there"
    assert got == 4242 and posted[0]["touch"] == _PICTURE
    assert removals == [(root, True)] and not root.exists(), "one removal, review's own, and it took everything"
    assert len(own) == 2 and not any(path.exists() for path in own), "the tree and its git directory with it"


def test_a_workspace_that_was_handed_in_is_not_the_steps_to_remove(seeded, tmp_path, monkeypatch, _released):  # noqa: F811
    """THE CONTROL, and the other half of the rule: with a `workspace=` the directory is the caller's, `review`
    does not remove it and neither does the step's thread — so the same held child, on the same ending, leaves
    its file where it wrote it. That is also what shows the fake above does write."""
    handles = _handles(monkeypatch)
    step_began = threading.Event()

    _review(seeded, tmp_path, monkeypatch=monkeypatch, existing=lambda *a, **k: 5150,
            run_override=_world(tmp_path, began=step_began, hold=_released, lands_after_the_removal=True,
                                usage=_WITH_INTENT))
    assert step_began.wait(5.0)
    _released.set()
    ((handle, flag),) = handles
    assert handle.ran().state == fanout.DONE

    assert flag is None, "a workspace that was handed in has no flag: nobody here is going to remove it"
    assert json.loads((tmp_path / "touch.json").read_text(encoding="utf-8")) == _PICTURE


# --- the record is stored with the rest of the usage ----------------------------------------------------------------

def test_a_record_that_cannot_be_stored_costs_the_record_and_not_the_review(
        seeded, tmp_path, monkeypatch, capsys):  # noqa: F811
    def boom(*a, **k):
        seeded.execute("SELECT * FROM a_table_that_does_not_exist")

    monkeypatch.setattr(records, "record_touch", boom)
    posted: list = []

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, posted=_posting(posted),
                  run_override=_world(tmp_path, usage=_WITH_INTENT))

    assert got == 4242
    assert posted[0]["touch"] == _PICTURE, "the picture is drawn; only its record is lost"
    assert "touch picture's record could not be stored" in capsys.readouterr().err
    assert seeded.execute("SELECT 1").fetchone() == (1,), "the savepoint held"
    stored = _stored(seeded)
    assert "stages" in stored, "the settlement that follows the failed statement still ran"
    assert "touch" not in stored


def test_the_record_is_merged_into_the_usage_and_refuses_a_row_that_is_not_there(seeded):  # noqa: F811
    record = {"drawn": False, "why_not": "no_callers", "seconds": 1.2, "indexed": 7, "boxes": None, "reached": None}
    seeded.execute("UPDATE reviews SET usage = %s::jsonb WHERE review_id = %s", (json.dumps({"dollars": 0.2}), _rid()))

    records.record_touch(seeded, _rid(), record)

    assert _stored(seeded) == {"dollars": 0.2, "touch": record}
    with pytest.raises(records.ReviewRowMissing):
        records.record_touch(seeded, "no-such-review", record)


def test_a_review_whose_usage_could_not_be_read_still_gets_its_record(seeded):  # noqa: F811
    """`NULL || x` is `NULL` in jsonb: without the `coalesce` the review whose artifact was unreadable is the one
    review that could never say what became of its picture."""
    assert _stored(seeded) is None, "positive control: the seeded row has no usage"

    records.record_touch(seeded, _rid(), {"drawn": False, "why_not": "off", **_UNMEASURED})

    assert _stored(seeded) == {"touch": {"drawn": False, "why_not": "off", **_UNMEASURED}}


# --- the reasons a row can carry ----------------------------------------------------------------------------------

#: Every `why_not` the picture's record is written with. `stood_down` was the eleventh (the stand-down ending),
#: `turned_off` the twelfth (the installation's own switch, part 3 of the change line). `later_round` and
#: `round_unknown` left on 2026-10-13, when the round stopped deciding whether a picture is drawn, and `board` on
#: 2026-11-23, with the benchmark board: a reason no code writes is a lie in the list.
_REASONS = ("off", "turned_off", "no_code", "no_callers", "truncated", "late", "died", "stood_down",
            "posted_by_an_earlier_attempt")


def test_the_reasons_the_handler_writes_are_the_ones_this_file_lists():
    """The handler's reasons are read from where it writes them: the literals it hands `_touch_record` and the
    two gates resolved before the engine (`off`, `turned_off`; `board` was the third until 2026-11-23). The round names none
    (`change_line.this_round`)."""
    import inspect  # noqa: PLC0415
    import re  # noqa: PLC0415

    from diffox.comment import change_line  # noqa: PLC0415

    source = inspect.getsource(handler)
    written = set(re.findall(r'_touch_record\(\s*(?:False|None), "([a-z_]+)"', source))
    # THE FLOOR AND THE CONTROL OF A SEARCH (`CLAUDE.md`): these seven are literals at their call sites, so a
    # pattern that stopped matching would find fewer and say so here, not pass over an empty set.
    assert written == {"no_code", "no_callers", "truncated", "late", "died", "stood_down",
                       "posted_by_an_earlier_attempt"}, written
    # THE DERIVATION'S OWN LITERALS, from its `return` to the `else None` that closes it — in `handler._undrawn`, the one place
    # the gates are resolved, which the round takes its `undrawn` from (and a release that is not reviewed again its list).
    assert "undrawn = _undrawn(conn, target, " in inspect.getsource(handler._review_in), "the round reads the one derivation"
    assignment = re.search(r'return ("off" if .*?) else None\b', inspect.getsource(handler._undrawn), re.S)
    assert assignment, "positive control: the one derivation is found"
    gates = set(re.findall(r'"([a-z_]+)" if', assignment.group(1)))
    assert gates == {"off", "turned_off"}, gates
    rounds = {change_line.this_round(None, lambda first=first: first).why_not for first in (True, False, None)}
    assert rounds == {None}, "the round is not a reason not to draw"

    assert written | gates == set(_REASONS) and len(_REASONS) == len(set(_REASONS))
    for gone in ("later_round", "round_unknown", "board"):
        assert f'"{gone}"' not in source, gone


# --- the harness every other file uses ------------------------------------------------------------------------------

def test_the_shared_runner_answers_the_step_as_the_command_does_for_a_payload_with_no_changed_file(
        seeded, tmp_path, monkeypatch):  # noqa: F811
    """`_runner`'s default prepared payload is `{"diff": "x"}`, a diff that names no file, and the real command
    answers that with `NoChangedFiles`: so the reviews in the other files of this package that do not pass a
    payload record `no_code`, hand nothing over, and their `order` list does not gain a name appended from
    another thread."""
    order: list = []
    posted: list = []

    _review(seeded, tmp_path, monkeypatch=monkeypatch, posted=_posting(posted), usage=_USAGE, order=order)

    assert posted[0]["touch"] is None
    assert posted[0]["report"]["touch"]["why_not"] == "no_code"
    assert "review" in order and "touch" not in order


def test_the_shared_runner_answers_a_payload_that_names_a_file_with_the_commands_own_walk(
        seeded, tmp_path, monkeypatch):  # noqa: F811
    """AND THE OTHER HALF OF THE SAME DEFAULT: `_PAYLOAD`'s diff names `app/pay.py`, in a clone the runner never
    writes. The answer is not a constant — it is `cli._touch_result` with the real walk — so it is what the
    command says of a changed file it cannot read: a picture that is not whole."""
    posted: list = []

    _review(seeded, tmp_path, monkeypatch=monkeypatch, posted=_posting(posted), usage=_USAGE, payload=_PAYLOAD)

    assert posted[0]["touch"] is None
    assert posted[0]["report"]["touch"]["why_not"] == "truncated"


def test_the_shared_runner_writes_the_picture_a_test_supplies(seeded, tmp_path, monkeypatch):  # noqa: F811
    posted: list = []

    _review(seeded, tmp_path, monkeypatch=monkeypatch, posted=_posting(posted), usage=_USAGE, touch=_PICTURE)

    assert posted[0]["touch"] == _PICTURE
