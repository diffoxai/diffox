"""What the worker DECIDES before it spawns anything: token placement, cwd, env, exit codes.

Nothing here runs `git` or the engine. Every hazard design §6.2/§6.3 names is a decision
made before a process starts, and a decision that needs a network or a paid model call to
test is a decision nobody tests.
"""
from __future__ import annotations

import pathlib

import pytest

from diffox import naming
from diffox.service import engine
from diffox.service.engine import (
    clone_command,
    clone_env,
    engine_env,
    prepare_command,
    review_command,
)
from diffox.service.identity import ReviewTarget


def _target():
    return ReviewTarget(installation_id=7, repo="acme/widgets", pr=12, head_sha="abc123")


# --- the token: in a header, never in a URL ------------------------------------


def test_the_clone_URL_carries_NO_credentials():
    """🔴 A URL with a token in it lands in `.git/config`, in the reflog, in
    `git remote -v`, and in the text of any error git prints — none of which the worker
    controls or can scrub afterwards."""
    argv = clone_command(_target(), "/tmp/work/repo")
    joined = " ".join(argv)
    assert "https://github.com/acme/widgets.git" in joined
    assert "@" not in joined, "credentials in the clone URL"
    assert "Bearer" not in joined and "token" not in joined


def test_the_token_travels_as_a_BASIC_git_config_header_and_never_a_Bearer():
    """🔴 MEASURED AGAINST REAL GIT, not reasoned about. The API accepts `Bearer` and git
    over HTTPS does not — the first version sent `Bearer` and every clone died with
    `could not read Username`, which reads like a MISSING credential rather than a
    rejected one. Both forms were run against the real endpoint on the deployment box:
    `Bearer` failed, `Basic base64(x-access-token:<token>)` cloned.

    And no unit test could have caught it: the assertion was about the header this
    function BUILDS, which is a statement about the function and not about git.
    """
    import base64

    env = clone_env("ghs_secret")
    # 🔴 THE COUNT IS DERIVED FROM THE KEYS, because git reads exactly `GIT_CONFIG_COUNT`
    # of them and ignores the rest WITHOUT SAYING ANYTHING. A second key added here with
    # the count left at "1" is a setting that is present in the environment, absent from
    # the clone, and invisible in every output.
    keys = [k for k in env if k.startswith("GIT_CONFIG_KEY_")]
    assert env["GIT_CONFIG_COUNT"] == str(len(keys))
    for index in range(len(keys)):
        assert f"GIT_CONFIG_KEY_{index}" in env, "the indices must be contiguous from 0"
        assert f"GIT_CONFIG_VALUE_{index}" in env
    assert env["GIT_CONFIG_KEY_0"] == "http.https://github.com/.extraHeader"
    assert env["GIT_CONFIG_VALUE_0"].startswith("Authorization: Basic ")
    assert "Bearer" not in env["GIT_CONFIG_VALUE_0"]
    # The username is the literal `x-access-token` and the token is the password.
    decoded = base64.b64decode(env["GIT_CONFIG_VALUE_0"].split()[-1]).decode()
    assert decoded == "x-access-token:ghs_secret"


def test_the_raw_token_is_not_readable_in_the_header_value():
    """Not a security property — base64 is not encryption — but it does stop a token
    being lifted out of a `ps` line or a log by pattern alone."""
    env = clone_env("ghs_secret")
    assert "ghs_secret" not in env["GIT_CONFIG_VALUE_0"]


def test_a_clone_that_cannot_authenticate_FAILS_rather_than_prompting():
    """A worker blocked on a credential prompt nobody will answer is a claim held open
    for as long as the process lives."""
    assert clone_env("t")["GIT_TERMINAL_PROMPT"] == "0"


# --- the working directory and the environment ---------------------------------


def test_repo_root_must_be_ABSOLUTE():
    """`prepare` writes it into the payload verbatim and its default is `"."`. If
    `prepare` and `review` run from different directories every git read returns `None`
    and is SKIPPED — `git_context` raises nothing — so the Historical Regression lens
    quietly does not run and the review comes out well-formed with no error at all."""
    with pytest.raises(ValueError):
        prepare_command("relative/path", "main", "HEAD")
    argv = prepare_command("/work/clone", "main", "abc123")
    assert argv[argv.index("--repo-root") + 1] == "/work/clone"


def test_the_description_travels_as_a_FILE_and_never_as_an_argument():
    """🔴 A body can outgrow one argv string (Linux refuses one over 131,072 bytes with
    E2BIG, and GitHub allows 65,536 characters of up to four bytes), and cutting it to fit
    made the shipped arm read less than the measured one. So the words are a path: the
    command carries `--description-file` and no `--description` at all."""
    argv = prepare_command("/work/clone", "main", "abc123",
                           description_file="/work/pr-description.txt")
    assert argv[argv.index("--description-file") + 1] == "/work/pr-description.txt"
    assert "--description" not in argv


def test_no_file_passes_no_description_flag_at_all():
    """Only the command is asserted here. What `prepare` does with no description — the
    commit subjects — is `build_payload`'s, and `tests/harness/test_prepare.py` runs it."""
    argv = prepare_command("/work/clone", "main", "abc123")
    assert argv[:2] == ["diffox", "prepare"], "control: this is the prepare command"
    assert "--description-file" not in argv and "--description" not in argv


def test_the_description_file_must_be_ABSOLUTE():
    """`prepare` runs with the workspace as its working directory, so a relative path would
    resolve against whatever that is — `--repo-root`'s rule, for `--repo-root`'s reason."""
    with pytest.raises(ValueError, match="must be absolute"):
        prepare_command("/work/clone", "main", "abc123", description_file="pr-description.txt")


def test_where_the_rules_are_read_travels_beside_the_base_and_does_not_replace_it():
    """🔴 A LATER ROUND'S `--base` IS THE LAST REVIEWED HEAD, ON THE PULL REQUEST'S OWN BRANCH, so
    the rules need a base of their own: `--spec-base` carries the base branch, and `--base` still
    says where the diff starts. What `prepare` does with the two is `build_payload`'s, and
    `tests/harness/test_prepare.py` runs it on a real repository."""
    argv = prepare_command("/work/clone", "older-sha", "abc123", spec_base="origin/main")
    assert argv[argv.index("--spec-base") + 1] == "origin/main"
    assert argv[argv.index("--base") + 1] == "older-sha", "the diff still starts at the last review"


def test_no_rules_base_passes_no_rules_flag_at_all():
    """`None` is `prepare`'s own default — the merge base of `--base` and `--head` — so the command
    says nothing rather than a flag with an empty value."""
    argv = prepare_command("/work/clone", "main", "abc123")
    assert argv[:2] == ["diffox", "prepare"], "control: this is the prepare command"
    assert "--spec-base" not in argv


def test_GOOGLE_API_KEY_is_EXPORTED_and_that_is_the_safety_property():
    """🔴 `load_env()` reads a `.env` from the process's CWD with `setdefault`, so a real
    exported variable wins over the file. That is the ONLY reason a customer's `.env`
    cannot substitute their key for ours."""
    env = engine_env(google_api_key="AIza-ours", service_tier="standard")
    assert env["GOOGLE_API_KEY"] == "AIza-ours"
    # 🔴 THE ASSERTION ABOVE IS NOT THE PROPERTY THE DOCSTRING NAMES. With no `base_env`,
    # `env[k] = v` and `env.setdefault(k, v)` build the same dict — so `setdefault` in
    # `engine_env` shipped green while a customer's inherited key would have won. Measured
    # by an adversarial audit. This is the precedence, stated:
    assert engine_env(google_api_key="AIza-ours", service_tier="standard",
                      base_env={"GOOGLE_API_KEY": "AIza-theirs"})["GOOGLE_API_KEY"] \
        == "AIza-ours"


def test_the_service_tier_is_PINNED_and_never_left_to_the_default():
    """Every dollar figure this project published was wrong at least once because the
    tier that produced it was not stamped — and the CLI's default has already moved once
    (flex → standard)."""
    assert engine_env(google_api_key="k", service_tier="standard")[naming.name("SERVICE_TIER")] == "standard"
    assert engine_env(google_api_key="k", service_tier="flex")[naming.name("SERVICE_TIER")] == "flex"
    # "PINNED" is a claim that nothing else can supply it — see the sibling above for why
    # a call with no `base_env` cannot make that claim.
    assert engine_env(google_api_key="k", service_tier="standard",
                      base_env={naming.name("SERVICE_TIER"): "flex"})[naming.name("SERVICE_TIER")] \
        == "standard"


def test_per_installation_language_is_passed_only_when_it_was_CHOSEN():
    """An absent setting must not become a default silently: the design's own note says
    an unset `PROOFREAD_LANG` sends every customer a Turkish review with no error."""
    # 🔴 THE NAME THIS ASSERTED THE ABSENCE OF IS ONE NOTHING WRITES ANY MORE, so it
    # could not fail: `engine_env` produces `DIFFOX_LANG` since the rename, and a check
    # for `PROOFREAD_LANG` passes whatever the function does. `assert not found` needs a
    # name the code can actually emit — this repository's own rule about a search
    # standing in for a claim.
    assert naming.name("LANG") not in engine_env(google_api_key="k",
                                                 service_tier="standard")
    chosen = engine_env(google_api_key="k", service_tier="standard", lang="en")
    assert chosen[naming.name("LANG")] == "en"


def test_review_asks_for_no_boards_comment():
    """`--board` asked the engine for the benchmark board's comment until the board was deleted on 2026-11-23: the
    command line no longer carries it, and the engine no longer takes it."""
    argv = review_command(capture="/w/capture.jsonl", manifest="/w/manifest.json",
                          usage="/w/usage.json", calls="/w/calls.jsonl")
    assert "--board" not in argv and "--calls" in argv


def test_review_reads_stdin_and_names_all_four_artifacts():
    argv = review_command(capture="/w/capture.jsonl", manifest="/w/manifest.json",
                          usage="/w/usage.json", calls="/w/calls.jsonl")
    assert "--format" in argv and argv[argv.index("--format") + 1] == "rdjson"
    for flag, path in (("--capture", "/w/capture.jsonl"),
                       ("--manifest", "/w/manifest.json"),
                       ("--usage", "/w/usage.json"),
                       ("--calls", "/w/calls.jsonl")):
        assert argv[argv.index(flag) + 1] == path
    # No positional path: the payload arrives on stdin.
    #
    # 🔴 THE PREVIOUS GUARD ONLY SAW A NAME ENDING IN EXACTLY `.json`, and this project's
    # own convention is `capture.jsonl` — so a `/w/payload.jsonl` positional passed while
    # `cli.py` registers `path` as `nargs="?"` and the handler still pipes stdin. It also
    # used `argv.index(a)`, which finds the FIRST occurrence of a repeated token.
    # Asserted as a SHAPE instead: every token after `diffox review` is either a flag or
    # the value of the flag before it, so there is no room for a positional at all.
    assert all(a.startswith("-") or argv[i - 1].startswith("--")
               for i, a in enumerate(argv[2:], start=2))


# ------------------------------------------------------- the child's whole environment
#
# 🔴 THREE REAL DELIVERIES DIED HERE. `subprocess.run(argv, env=env)` REPLACES the child's
# environment rather than adding to it, and both builders start from `base_env or {}` — so
# a child was handed a two-key environment with no PATH, and `subprocess` fell back to
# `os.defpath` (`:/bin:/usr/bin`). That is exactly why `git` worked and `diffox` did
# not: one lives in `/usr/bin`, the other in a virtualenv.
#
# The first attempt at this fix put `Environment=PATH=` in the systemd unit. It was
# deployed, and the next delivery failed the same way — the unit sets the WORKER's
# environment, which `env=` then throws away. That line has been removed; this is the fix.


def test_BOTH_builders_give_the_child_a_PATH():
    """Neither can be left out: the clone is one spawn and the engine is the next."""
    from diffox.service.engine import clone_env, engine_env

    assert "PATH" in clone_env("ghs_x")
    assert "PATH" in engine_env(google_api_key="k", service_tier="standard")


def test_the_PATH_names_the_interpreter_that_is_RUNNING_this():
    """🔴 DERIVED FROM `sys.executable`, NOT FROM `os.environ` AND NOT CONFIGURED. The
    engine that reviews for this worker must be the one installed BESIDE it — not
    whichever `diffox` some ambient PATH happens to name first. The same derivation
    works under systemd, under a hand-run worker and in this test, with nothing to keep in
    step."""
    import os
    import pathlib as _pathlib
    import sys

    from diffox.service.engine import engine_env

    path = engine_env(google_api_key="k", service_tier="standard")["PATH"]
    assert path.split(os.pathsep)[0] == str(_pathlib.Path(sys.executable).parent)


def test_the_ordinary_binaries_are_STILL_reachable():
    """`prepare` shells out to `git`, which lives where the platform puts it. Prepending
    the venv must not cut off `os.defpath`, or the fix trades one missing binary for
    another."""
    import os

    from diffox.service.engine import engine_env

    path = engine_env(google_api_key="k", service_tier="standard")["PATH"]
    for part in os.defpath.split(os.pathsep):
        if part:
            assert part in path.split(os.pathsep), part


def test_an_EXPLICIT_PATH_in_base_env_wins():
    """`setdefault` and not an assignment: a caller that knows better — a test, a
    container with its own layout — must be able to say so, and the derivation is a
    default rather than a policy."""
    from diffox.service.engine import clone_env, engine_env

    assert clone_env("t", {"PATH": "/only/here"})["PATH"] == "/only/here"
    assert engine_env(google_api_key="k", service_tier="s",
                      base_env={"PATH": "/only/here"})["PATH"] == "/only/here"


def test_the_PULL_REQUESTS_OWN_HEAD_REF_is_what_is_fetched():
    """🔴 A PLAIN CLONE DOES NOT CONTAIN THE COMMIT WE WERE ASKED TO REVIEW.
    `clone_command` clones the BASE repository, so a pull request from a FORK — most
    outside contributions on a public repo — has its head in a repository the clone never
    touches. GitHub keeps every pull request's head on the base repo at
    `refs/pull/{n}/head`, fork or not.

    Measured on 2026-08-26 against this repository: the `refs/pull/{n}/head` of two pull
    requests both still resolved to their exact head SHAs after those pull requests were
    merged AND their branches deleted, while `refs/heads/<branch>` resolved to nothing.
    """
    from diffox.service.engine import fetch_head_command
    from diffox.service.identity import ReviewTarget

    target = ReviewTarget(installation_id=7, repo="acme/widgets", pr=12, head_sha="abc")
    argv = fetch_head_command(target)

    assert argv[:2] == ["git", "fetch"]
    refspec = argv[-1]
    assert refspec.startswith("+"), (
        "a force-push moves the ref, and a fetch that will not move with it leaves a "
        "stale head in place silently"
    )
    # Derived from the target, not retyped: the input and the expectation are one
    # definition, so changing the number cannot leave this asserting a coincidence.
    assert f"refs/pull/{target.pr}/head" in refspec
    assert "--no-tags" in argv
    # AND IT LANDS IN NO NAMESPACE THE CLONE WRITES: `refs/remotes/` holds the base
    # repository's branches, `refs/heads/` its default branch, and `refs/tags/` is where
    # tags would go. `test_the_pull_requests_head_is_fetched_where_no_branch_can_be.py` runs
    # what a branch called `pr` or `pr/<n>`, and a default branch called `diffox`, did to a
    # refspec that wrote beside them.
    destination = refspec.partition(":")[2]
    assert destination == engine.pull_head_ref(target.pr)
    assert not destination.startswith(("refs/heads/", "refs/remotes/", "refs/tags/")), destination


def test_the_fetch_names_the_PULL_REQUEST_and_never_the_branch():
    """The branch name is not in the payload path this uses, and it is the thing that
    disappears. The number is what GitHub keeps."""
    from diffox.service.engine import fetch_head_command
    from diffox.service.identity import ReviewTarget

    target = ReviewTarget(installation_id=7, repo="acme/widgets", pr=4242,
                          head_sha="abc", base_ref="dev")
    argv = fetch_head_command(target)

    assert str(target.pr) in argv[-1]
    assert target.base_ref not in " ".join(argv)


# --- the third command: `diffox touch`, which carries no credential ---------------


def test_touch_command_is_the_third_command_with_absolute_paths():
    argv = engine.touch_command("/work/clone", "/work/touch.json")
    assert argv[:2] == ["diffox", "touch"]
    assert argv[argv.index("--root") + 1] == "/work/clone"
    assert argv[argv.index("--out") + 1] == "/work/touch.json"
    assert argv[argv.index("--budget") + 1] == str(engine.TOUCH_BUDGET_S)
    assert argv[argv.index("--budget") + 1] != "7", "control: a figure passed in is a different argv"
    assert engine.touch_command("/w", "/o", budget_s=7)[-1] == "7"


def test_touch_command_refuses_a_relative_path_for_either_argument():
    with pytest.raises(ValueError, match="must be absolute"):
        engine.touch_command("clone", "/work/touch.json")
    with pytest.raises(ValueError, match="must be absolute"):
        engine.touch_command("/work/clone", "touch.json")
    assert engine.touch_command("/work/clone", "/work/touch.json"), "control: absolute is accepted"


def test_the_services_budget_is_the_modules_own_default(monkeypatch):
    """ONE STATEMENT OF THE FIGURE. It used to stand in two places — here and in the command's
    fallback — with a test holding the two equal. It is `context.touch.DEFAULT_BUDGET_S`
    now (`tests/harness/test_cli_touch.py` holds the command's half).

    DERIVED, NOT EQUAL. Two constants that agree pass an equality test whether or not one is
    read from the other, so the module's source is run a second time, under another name,
    with the figure changed: a copy written out here would still say 20."""
    import importlib.util
    import sys

    from diffox.context import touch

    assert engine.TOUCH_BUDGET_S == touch.DEFAULT_BUDGET_S
    assert engine.touch_command("/w", "/o")[-1] == str(touch.DEFAULT_BUDGET_S)

    monkeypatch.setattr(touch, "DEFAULT_BUDGET_S", 7)
    spec = importlib.util.spec_from_file_location("engine_read_again", engine.__file__)
    again = importlib.util.module_from_spec(spec)
    # `@dataclass` looks its class's module up by name while the class is being built
    monkeypatch.setitem(sys.modules, "engine_read_again", again)
    spec.loader.exec_module(again)
    assert again.TOUCH_BUDGET_S == 7
    assert again.touch_command("/w", "/o")[-1] == "7"


_PARENT = {
    "PATH": "/x", "HOME": "/srv/w", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8", "TMPDIR": "/tmp/w",
    "ANTHROPIC_API_KEY": "k", "GITHUB_TOKEN": "t", "OPENROUTER_API_KEY": "k",
    "GOOGLE_API_KEY": "g", "DATABASE_URL": "d", "WEBHOOK_SECRET": "s", "DIFFOX_ARM": "a",
    "GIT_CONFIG_VALUE_0": "Authorization: Basic abc",
}


def test_touch_env_carries_no_key_token_secret_or_database():
    env = engine.touch_env(_PARENT)
    assert env["HOME"] == "/srv/w", "control: the allow-list keeps what it names"
    for name in env:
        assert not any(w in name.upper() for w in ("KEY", "TOKEN", "SECRET", "DATABASE")), name
    assert "ANTHROPIC_API_KEY" in _PARENT, "control: the parent really held them"


def test_touch_env_is_an_allow_list_not_a_filtered_copy():
    """Anything the parent holds that nobody named stays out: a deny-list passes the next
    credential someone invents, an allow-list cannot."""
    env = engine.touch_env({**_PARENT, "SOME_NEW_CREDENTIAL": "c", "GIT_CONFIG_COUNT": "1"})
    assert set(env) == {"PATH", "HOME", "LANG", "LC_ALL", "TMPDIR"}


# --- the git that writes the touch step's own tree ----------------------------------------------------------

def test_the_tree_env_carries_no_credential_and_not_the_clones_token():
    """`touch_env`'s test, for the git that writes the step's tree: no name that says key, token, secret or
    database, whatever the parent holds — and in particular NOT the installation's token, which `clone_env`
    hands git as an `http.extraHeader` under `GIT_CONFIG_COUNT`. The control is `clone_env` itself."""
    env = engine.touch_tree_env("/w/touch-tree", _PARENT)
    for name in env:
        assert not any(w in name.upper() for w in ("KEY", "TOKEN", "SECRET", "DATABASE")), name
    assert not any(name.startswith("GIT_CONFIG_") and name not in ("GIT_CONFIG_NOSYSTEM", "GIT_CONFIG_GLOBAL")
                   for name in env), sorted(env)
    assert "ghs_the_installations" not in " ".join(env.values())
    cloning = engine.clone_env("ghs_the_installations")
    assert cloning["GIT_CONFIG_COUNT"] == "1" and "GIT_CONFIG_VALUE_0" in cloning, (
        "positive control: the environment git clones with does carry the token, under these names")
    assert "ANTHROPIC_API_KEY" in _PARENT, "control: the parent really held them"


def test_the_tree_env_is_touch_env_and_eight_names_all_inside_the_workspace():
    env = engine.touch_tree_env("/w/touch-tree", {**_PARENT, "SOME_NEW_CREDENTIAL": "c", "GIT_CONFIG_COUNT": "1"})
    added = {name: value for name, value in env.items() if name not in engine.touch_env(_PARENT)}
    assert added == {
        "GIT_DIR": "/w/touch-tree.git", "GIT_WORK_TREE": "/w/touch-tree",
        "GIT_INDEX_FILE": "/w/touch-tree.git/index",
        # NO SYSTEM OR USER CONFIGURATION, so no filter driver a customer's `.gitattributes` could name:
        "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_LFS_SKIP_SMUDGE": "1",
        "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0"}
    assert {name: env[name] for name in engine.touch_env(_PARENT)} == engine.touch_env(_PARENT)


def test_the_changed_files_command_is_one_git_command_from_the_merge_base_to_the_head():
    """THREE DOTS: `prepare` diffs a first round from `merge-base(base, head)`, and `git diff A...B` is that
    diff. `--no-renames`, so a rename is a deletion and an addition and no header has to be read; `-z`, so a
    name is never quoted. Both revisions are commit ids — the private git directory has no refs — and a value
    git would read as an option, or as a range of its own, is refused before a process exists."""
    base, head = "a" * 40, "b" * 40
    assert engine.touch_changed_command(base, head) == [
        "git", "diff", "--name-status", "-z", "--no-renames", f"{base}...{head}"]
    for bad in ("", "--output=/etc/passwd", "-z", "main..other", "a...b", "origin/main.lock", "main", "HEAD~1",
                "@{u}", "abc", "ABCDEF12", "abc123 --output=x", None, 7):
        for args in ((bad, head), (base, bad)):
            with pytest.raises(ValueError):
                engine.touch_changed_command(*args)
    # THE BASE IS `rev-parse`'S OWN ANSWER, SO IT IS HELD TO A WHOLE COMMIT ID; the head is what the delivery
    # named, held to hexadecimal — an abbreviation is still a commit id to git, and nothing else is.
    assert engine.touch_changed_command(base, "abc123")[-1] == f"{base}...abc123"
    with pytest.raises(ValueError):
        engine.touch_changed_command("abc123", head)
    assert engine.COMMIT_ID.fullmatch("a" * 64) and not engine.COMMIT_ID.fullmatch("a" * 41)


def test_the_base_question_is_the_clones_own_and_refuses_an_option():
    assert engine.touch_base_command("origin/main") == engine.has_commit_command("origin/main") == [
        "git", "rev-parse", "--verify", "--quiet", "origin/main^{commit}"]
    for bad in ("", "--git-dir=/somewhere/else", "-q"):
        with pytest.raises(ValueError):
            engine.touch_base_command(bad)


def test_only_the_touch_steps_git_carries_the_optional_locks_switch():
    """`GIT_OPTIONAL_LOCKS=0` IS WHAT TELLS THE STEP'S GIT FROM THE HANDLER'S in every fake `run` of the service
    tests (`tests/service/test_handler._is_touch_step`): two of the step's commands share a verb with a question
    the handler asks. So it is pinned on both sides — the step's two environments carry it, and the two the
    handler runs its own git and the engine with do not, whatever the parent's holds besides."""
    for name, env in (("the base question", engine.touch_base_env("/w/repo", _PARENT)),
                      ("the private directory's git", engine.touch_tree_env("/w/touch-tree", _PARENT))):
        assert env["GIT_OPTIONAL_LOCKS"] == "0", name
    assert "GIT_OPTIONAL_LOCKS" not in _PARENT, "the control: the parent did not hold it either way"
    cloning = engine.clone_env("ghs_the_installations", _PARENT)
    assert "GIT_OPTIONAL_LOCKS" not in cloning, sorted(cloning)
    running = engine.engine_env(google_api_key="AIza-ours", service_tier="standard", base_env=_PARENT)
    assert "GIT_OPTIONAL_LOCKS" not in running, sorted(running)
    assert "GIT_OPTIONAL_LOCKS" not in engine.touch_env(_PARENT), "nor the walk's, which is told apart by name"


def test_the_base_question_carries_no_credential_and_names_the_clone_and_nothing_to_write_with():
    """`touch_env` and five names. `GIT_DIR` is the clone's — the one place the base's name can be resolved —
    and there is no work tree, no index and no configuration but the clone's own; never `clone_env`'s token."""
    env = engine.touch_base_env("/w/repo", {**_PARENT, "SOME_NEW_CREDENTIAL": "c", "GIT_CONFIG_COUNT": "1"})
    added = {name: value for name, value in env.items() if name not in engine.touch_env(_PARENT)}
    assert added == {"GIT_DIR": "/w/repo/.git", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
                     "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0"}
    assert {name: env[name] for name in engine.touch_env(_PARENT)} == engine.touch_env(_PARENT)
    for name in env:
        assert not any(w in name.upper() for w in ("KEY", "TOKEN", "SECRET", "DATABASE")), name
    assert "ANTHROPIC_API_KEY" in _PARENT, "control: the parent really held them"
    with pytest.raises(ValueError):
        engine.touch_base_env("repo")


def test_the_walk_is_pointed_at_the_list_when_the_service_has_one():
    without = engine.touch_command("/w/touch-tree", "/w/touch.json", budget_s=7)
    assert "--changed" not in without, "by hand, the command reads the payload's diff"
    assert engine.touch_command("/w/touch-tree", "/w/touch.json", budget_s=7, changed="/w/touch-changed.json") == [
        *without, "--changed", "/w/touch-changed.json"]
    with pytest.raises(ValueError):
        engine.touch_command("/w/touch-tree", "/w/touch.json", changed="touch-changed.json")


def test_the_tree_command_is_one_git_command_and_refuses_what_is_not_a_revision():
    assert engine.touch_tree_command("a" * 40) == ["git", "read-tree", "-m", "-u", "a" * 40]
    for bad in ("", "--index-output=/etc/passwd", "-u", "main", "HEAD~1", "a..b", "refs/heads/x", "abc", None):
        with pytest.raises(ValueError):
            engine.touch_tree_command(bad)


def test_the_tree_is_laid_out_beside_its_git_directory_and_links_to_the_clone_by_its_objects_alone(tmp_path):
    """Files and directories, no process: an empty tree, and a git directory BESIDE it (the walk reads every
    directory under the tree) whose one mention of the clone is the path of its object store."""
    from diffox.context.touch import CODE_SUFFIXES

    into = tmp_path / "touch-tree"
    engine.prepare_touch_tree("/clones/repo", str(into))

    git_dir = pathlib.Path(engine.touch_tree_git_dir(str(into)))
    assert into.is_dir() and list(into.iterdir()) == [] and git_dir == tmp_path / "touch-tree.git"
    assert (git_dir / "objects" / "info" / "alternates").read_text() == "/clones/repo/.git/objects\n"
    said = "".join(path.read_text() for path in git_dir.rglob("*") if path.is_file())
    assert said.count("/clones/repo") == 1, "the clone is named once, as an object store, and nowhere else"
    assert "sparseCheckout = true" in (git_dir / "config").read_text()
    # EVERY PATH, AND THE FOUR ATTRIBUTES THAT CHANGE A FILE'S BYTES ON THE WAY OUT, each unset: what the step's
    # tree holds is what `git show <head>:<path>` prints (the real-git test compares the bytes).
    assert (git_dir / "info" / "attributes").read_text().split() == [
        "*", "-text", "-ident", "-filter", "-working-tree-encoding"]
    patterns = (git_dir / "info" / "sparse-checkout").read_text().split()
    # DERIVED FROM THE INDEX'S OWN TABLES, one pattern a suffix, in either case — and nothing that is not code.
    assert len(patterns) == len(CODE_SUFFIXES) and {".py", ".ts", ".go", ".mjs"} <= CODE_SUFFIXES
    assert "*.[pP][yY]" in patterns and "*.[tT][sS][xX]" in patterns
    assert not CODE_SUFFIXES & {".png", ".json", ".lock", ".md", ".yml", ".svg", ".csv", ""}
    for relative in ("repo", "./repo"):
        with pytest.raises(ValueError):
            engine.prepare_touch_tree(relative, str(into))


def test_touch_env_copies_the_locale_keys_only_when_the_parent_has_them():
    env = engine.touch_env({"PATH": "/x"})
    assert set(env) == {"PATH"}, "absent stays absent: nothing is invented"


def test_the_touch_childs_PATH_is_the_engines_and_never_the_parents(monkeypatch):
    """THE FAILURE THAT KILLED THREE REAL DELIVERIES, one command later. The worker's
    inherited PATH finds `git` and not `diffox`, which is why `engine_env` and `clone_env`
    derive theirs from `sys.executable` (`_ENGINE_PATH`). `touch_env` took its PATH from
    the inherited environment instead, so the one child that is run by NAME as `diffox`
    was the one handed the PATH that does not find it. It is the engine's, always: not the
    base's, not the process's, whether or not either has one."""
    engines = engine.engine_env(google_api_key="g", service_tier="standard")["PATH"]
    assert engines == engine._ENGINE_PATH, "control: this is the PATH the review child gets"

    monkeypatch.setenv("PATH", "/bogus/from/the/process")
    assert engine.touch_env()["PATH"] == engines
    assert engine.touch_env({"PATH": "/bogus/from/the/base", "HOME": "/h"})["PATH"] == engines
    assert engine.touch_env({"HOME": "/h"})["PATH"] == engines
    assert engine.touch_env({"PATH": ""})["PATH"] == engines
    monkeypatch.delenv("PATH")
    assert engine.touch_env()["PATH"] == engines


def test_touch_env_reads_the_process_environment_by_default(monkeypatch):
    monkeypatch.setenv("HOME", "/srv/by-default")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "must-not-travel")
    env = engine.touch_env()
    assert env["HOME"] == "/srv/by-default"
    assert "ANTHROPIC_API_KEY" not in env
