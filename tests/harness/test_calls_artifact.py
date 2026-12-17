"""The `--calls` file: the ONE place the number of retries can be computed from.

`usage.json` carries only totals: `calls` counts attempts but does not tell a retry
from a successful call, and `by_provider[*].failed` leaves `"retried"` out together
with `"ok"`. This file is the raw rows.
"""
from __future__ import annotations

import json
import types

from diffox.harness.cli import run_review
from diffox.models import ReviewOutput


def _out() -> ReviewOutput:
    """A minimal, real `ReviewOutput` for `run_review`'s return path, rather than a hand-written stand-in whose
    completeness against that path is unverified."""
    return ReviewOutput(findings=[], summary="ok", risk_score=0.0)


class _Llm:
    def __init__(self) -> None:
        self.usage = [
            {"model": "m", "stage": "lens", "attempt": 0, "outcome": "retried",
             "reason": "429", "cost": 0, "slept": 2.0, "input": 0, "output": 0},
            {"model": "m", "stage": "lens", "attempt": 1, "outcome": "ok",
             "cost": 0.004, "input": 90, "output": 120},
        ]


def _review_fn(review_input, llm, config, **kwargs):
    return _out()


def test_the_calls_file_carries_one_line_per_attempt(tmp_path):
    """Two rows, each on its own: one a retry, one the work. In the totals the two are `calls: 2`."""
    path = tmp_path / "calls.jsonl"
    run_review({"diff": "d", "pr_description": "p"},
               review_fn=_review_fn, llm=_Llm(), config=None,
               calls_path=str(path))

    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert [r["outcome"] for r in rows] == ["retried", "ok"]
    assert rows[0]["reason"] == "429"
    assert rows[0]["slept"] == 2.0
    assert rows[1]["cost"] == 0.004


def test_an_unwritable_path_does_not_throw_the_review_away(tmp_path, capsys):
    """THE SAME RANKING IS WRITTEN FOR `--usage` AND `--manifest`. When this line
    runs the review is finished and PAID FOR; a path that cannot be written must not
    throw away the findings the operator has already bought. The path is a folder:
    opening it raises `IsADirectoryError`, which is an `OSError`."""
    run_review({"diff": "d", "pr_description": "p"},
               review_fn=_review_fn, llm=_Llm(), config=None,
               calls_path=str(tmp_path))

    assert "could not write calls" in capsys.readouterr().err


def test_without_the_flag_nothing_is_written(tmp_path, monkeypatch):
    """NEGATIVE CONTROL: the file is optional, and the engine runs as a CLI too.

    🔴 THIS TEST USED TO BE UNABLE TO FAIL. It pinned that `tmp_path` stayed empty
    without ever handing it to `run_review`: the folder starts empty and stays empty
    whatever the code does, so it was green even with the flag's logic deleted. Now
    the WRITER ITSELF is watched, and the same test carries the positive control: given
    the flag, the writer is called.
    """
    from diffox.harness import cli

    wrote: list = []
    monkeypatch.setattr(cli, "_write_calls", lambda rows, path: wrote.append(path))

    run_review({"diff": "d", "pr_description": "p"},
               review_fn=_review_fn, llm=_Llm(), config=None)
    assert wrote == [], "the ledger was written with no --calls"

    run_review({"diff": "d", "pr_description": "p"},
               review_fn=_review_fn, llm=_Llm(), config=None,
               calls_path=str(tmp_path / "calls.jsonl"))
    assert wrote == [str(tmp_path / "calls.jsonl")], "and the positive control did not write"


def test_a_client_that_MEASURED_zero_calls_is_not_read_as_an_absent_accessor():
    """🔴 PRESENCE, NOT TRUTHINESS. `usage_rows() or usage` read a measured empty
    ledger ("no call was made") as a missing accessor and fell through to the next
    one, and then `usage_report` and `--calls` would count a retry that never happened.
    """
    from diffox.harness import cli

    class _Both:
        usage = [{"model": "m", "attempt": 0, "outcome": "retried"}]

        def usage_rows(self):
            return []

    class _OnlyUsage:
        usage = [{"model": "m", "attempt": 0, "outcome": "ok"}]

    assert cli._usage_rows(_Both()) == []
    # AND A CLIENT THAT KEEPS NO LEDGER AT ALL IS `None`, not the same value as a measured zero.
    assert cli._usage_rows(object()) is None
    # THE TWO ACCESSORS GIVE ONE ANSWER: when `usage_rows()` says `None`, that too is "nobody counted".
    assert cli._usage_rows(types.SimpleNamespace(usage_rows=lambda: None)) is None
    # POSITIVE CONTROL: the rows of a client without `usage_rows` are still read.
    assert cli._usage_rows(_OnlyUsage()) == _OnlyUsage.usage


def test_a_client_that_keeps_NO_ledger_is_UNCOUNTED_and_writes_no_calls_file(tmp_path, capsys):
    """🔴 UNCOUNTED, NOT ZERO. `ExecClient` (`--agent-command`) keeps no `usage` at all,
    and `[]` read for it as "no call was made": `calls: 0` and an empty `calls.jsonl`,
    while the delegated agent had made dozens of calls. An empty file is loaded as "no
    retries"; a missing file is one the hosted service already tells apart, as "no call
    ledger".
    """
    config = types.SimpleNamespace(finder_model="f", mechanical_model="m", verify_model="v")

    class _Delegated:
        def dollars(self):
            return 0.0

    run_review({"diff": "d", "pr_description": "p"}, review_fn=_review_fn,
               llm=_Delegated(), config=config,
               usage_path=str(tmp_path / "u.json"), calls_path=str(tmp_path / "c.jsonl"))
    assert json.loads((tmp_path / "u.json").read_text(encoding="utf-8"))["calls"] is None
    assert not (tmp_path / "c.jsonl").exists()
    assert "keeps no per-call ledger" in capsys.readouterr().err

    # POSITIVE CONTROL: a client that keeps a ledger is counted on the same path and writes its file.
    run_review({"diff": "d", "pr_description": "p"}, review_fn=_review_fn,
               llm=_Llm(), config=config,
               usage_path=str(tmp_path / "u2.json"), calls_path=str(tmp_path / "c2.jsonl"))
    counted = json.loads((tmp_path / "u2.json").read_text(encoding="utf-8"))["calls"]
    written = (tmp_path / "c2.jsonl").read_text(encoding="utf-8").strip().splitlines()
    # CONTENT, NOT PRESENCE: an empty `c2.jsonl` "exists" too, and reads as "no retries".
    assert counted == len(written) == 2
    # AND THE WARNING'S NEGATIVE CONTROL: a client that keeps a ledger is not named as one without.
    assert "keeps no per-call ledger" not in capsys.readouterr().err


def test_a_ledger_that_RAISES_OSError_does_not_throw_the_paid_review_away(tmp_path, capsys):
    """`_usage_rows` is resolved INSIDE the `OSError` guard. An earlier edit had moved it in
    front of the `try`, and an `OSError` reading the ledger travelled up and destroyed the
    paid review."""
    class _Broken:
        @property
        def usage(self):
            raise OSError("disk")

    result = run_review({"diff": "d", "pr_description": "p"}, review_fn=_review_fn,
                        llm=_Broken(), config=None, calls_path=str(tmp_path / "c.jsonl"))
    assert set(result) == {"comments", "summary", "risk_score"}
    assert "could not write calls" in capsys.readouterr().err
