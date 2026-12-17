"""A WORKER OF THE RELEASE BEFORE STARTS THIS ENGINE for as long as a deploy takes: the wheel is installed before the workers
restart (in the box's deploy script), so a worker draining its review in between runs THIS command-line with ITS
OWN argv and environment. A flag it passes that this parser no longer has ends that review with argparse's exit 2 and no
comment; an arm it exports that this registry no longer has ends it the same way (`cli._arm_from_env`).

THE WORKER REPLAYED IS `v0.148`'s, written down below as its source had it (`service/engine.review_command`, and
`engine_env` as `handler` called it at that tag): the release live on 2026-11-24, when the lens arms and the hidden
`--board` were deleted. `--board` was kept, accepted and unread, for one release because `v0.147`'s worker passed it; the
`v0.148` worker passes none, which is why it could go, and the first test below is what said so before it went. Replace
the literals with the next release's when a change here has to wait for one, and keep the tag beside them.

THIS RELEASE'S WORKER IS REPLAYED BESIDE IT, from this tree's own `engine.review_command` and `engine.engine_env`, so the
two halves of one deploy are held in one place. Each replay runs `cli.main` the way the worker runs `diffox review`: the
prepared payload on stdin, the working directory a clone with no `.env` of ours in it, and an environment built from
scratch. The review itself is a fake; what is under test is that the command parses, the arm the worker exported is the one
that runs, and the records land where the worker reads them.
"""
from __future__ import annotations

import io
import json
import os
import sys

import pytest

from diffox import arms
from diffox.config import Config
from diffox.harness import cli
from diffox.models import ReviewOutput
from diffox.service import engine

#: `v0.148:src/diffox/service/engine.py`, `review_command(*, capture, manifest, usage, calls)`, less the program's name —
#: the four record paths filled in by the replay, the payload on stdin and no path argument.
V0148_ARGV = ("review", "--format", "rdjson", "--capture", "{capture}", "--manifest", "{manifest}", "--usage", "{usage}",
              "--calls", "{calls}")

#: The arms a `v0.148` worker exports as `DIFFOX_ARM`: the box's `DIFFOX_DEFAULT_ARM` and `DIFFOX_ULTRA_ARM`, read on
#: 2026-11-24 (`look`, `look-ultra`; `DIFFOX_ARM_REPOS` empty since 2026-11-23, so no mapped
#: repository exports another).
V0148_ARMS = ("look", "look-ultra")


def _v0148_env(arm: str) -> dict:
    """`v0.148:src/diffox/service/engine.py` `engine_env(...)` as `v0.148:src/diffox/service/handler.py` called it for a
    review on the look: FROM SCRATCH (no `base_env`), `PATH` the engine's own, `GOOGLE_API_KEY` exported empty (the look
    spends none), no `OPENROUTER_API_KEY` (it spends none either), both Anthropic keys, the arm, the tier, the language."""
    return {"PATH": os.pathsep.join([os.path.dirname(sys.executable), os.defpath]),
            "GOOGLE_API_KEY": "",
            "ANTHROPIC_API_KEY": "sk-ant-test-primary",
            "ANTHROPIC_API_KEY2": "sk-ant-test-backup",
            "DIFFOX_ARM": arm,
            "DIFFOX_SERVICE_TIER": "standard",
            "DIFFOX_LANG": "tr"}


def _v0148(paths: dict, arm: str) -> tuple[list[str], dict]:
    return [part.format(**paths) for part in V0148_ARGV], _v0148_env(arm)


def _this_release(paths: dict, arm: str) -> tuple[list[str], dict]:
    """This tree's worker, through its own builders: what the next deploy's drained worker will be replayed as."""
    argv = engine.review_command(capture=paths["capture"], manifest=paths["manifest"], usage=paths["usage"],
                                 calls=paths["calls"])
    assert argv[:2] == ["diffox", "review"], argv
    env = engine.engine_env(google_api_key="", anthropic_api_key="sk-ant-test-primary",
                            anthropic_backup_key="sk-ant-test-backup", service_tier="standard", arm=arm, lang="tr")
    return argv[1:], env


WORKERS = {"v0.148": _v0148, "this release": _this_release}

PAYLOAD = {"diff": "--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-a\n+b\n"}


def _replay(argv: list[str], env: dict, tmp_path, monkeypatch, capsys):
    """Run `cli.main` as the worker runs `diffox review`, and return its exit code, its output, the configuration the
    review was handed (`None` unless exactly one review ran) and the manifest paths written."""
    for name in list(os.environ):
        monkeypatch.delenv(name)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    clone = tmp_path / "clone"
    clone.mkdir(exist_ok=True)
    monkeypatch.chdir(clone)  # the worker's `cwd`: the reviewed clone, where `load_env()` finds no `.env` of ours
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(PAYLOAD)))
    ran: list = []

    def fake_review(review_input, llm, config, *args, **kwargs):
        ran.append(config)
        return ReviewOutput(findings=[], summary="s", risk_score=0.0)

    monkeypatch.setattr("diffox.review.review", fake_review)
    monkeypatch.setattr(cli, "build_client", lambda *a, **k: object())
    # THE FAKE REVIEW CARRIES NO MANIFEST (only `review()`'s governance builds one), so its writer is a recorder here: the
    # path is the command's, and what is under test is that the command parses and the review runs.
    manifests: list[str] = []
    monkeypatch.setattr(cli, "_write_manifest", lambda out, path: manifests.append(path))
    code = cli.main(argv)
    return code, capsys.readouterr(), (ran[0] if len(ran) == 1 else None), manifests


def _paths(tmp_path) -> dict:
    return {name: str(tmp_path / file) for name, file in (("capture", "capture.jsonl"), ("manifest", "manifest.json"),
                                                          ("usage", "usage.json"), ("calls", "calls.jsonl"))}


@pytest.mark.parametrize("arm", V0148_ARMS)
@pytest.mark.parametrize("worker", sorted(WORKERS))
def test_the_worker_s_command_and_environment_start_this_engine_on_the_arm_it_exported(worker, arm, tmp_path, monkeypatch,
                                                                                      capsys):
    paths = _paths(tmp_path)
    argv, env = WORKERS[worker](paths, arm)
    code, out, config, manifests = _replay(argv, env, tmp_path, monkeypatch, capsys)
    assert code == 0, out.err
    assert config == arms.apply_arm(Config(), arm), "the review ran once, on the arm the worker exported"
    assert manifests == [paths["manifest"]], "the flags were read as the worker meant them"
    assert os.path.getsize(paths["usage"]) > 0, "the bill the worker prices the review by is where it reads it"
    json.loads(out.out)  # the rdjson document the worker reads, on stdout


def test_a_flag_the_worker_passes_and_this_engine_does_not_have_ends_the_review(tmp_path, monkeypatch, capsys):
    """POSITIVE CONTROL for the replay above: the same replay, with the one flag `v0.147`'s worker passed beside the others
    (`--board PATH`, deleted on 2026-11-24), is refused before any review runs — so a parser that dropped a flag the
    `v0.148` worker still sends would fail the test above, not pass it."""
    paths = _paths(tmp_path)
    argv, env = _v0148(paths, V0148_ARMS[0])
    with pytest.raises(SystemExit) as refused:
        _replay([*argv, "--board", str(tmp_path / "board.json")], env, tmp_path, monkeypatch, capsys)
    assert refused.value.code == 2
    assert "unrecognized arguments: --board" in capsys.readouterr().err


def test_an_arm_the_worker_exports_and_this_registry_does_not_have_ends_the_review(tmp_path, monkeypatch, capsys):
    """THE OTHER HALF OF THE WINDOW: an arm name travels in the environment, not on the line, so `V0148_ARMS` is a fact
    about the box as much as about the code. An arm deleted on 2026-11-24 (`sonnet-5.5-board`) is refused by name before
    any review runs, as a misspelt one is, and the box's own settings refuse it at startup
    (`test_an_arm_is_a_per_repository_setting.py`)."""
    paths = _paths(tmp_path)
    argv, env = _v0148(paths, "sonnet-5.5-board")
    with pytest.raises(SystemExit, match=r"DIFFOX_ARM='sonnet-5\.5-board' is not an arm"):
        _replay(argv, env, tmp_path, monkeypatch, capsys)
