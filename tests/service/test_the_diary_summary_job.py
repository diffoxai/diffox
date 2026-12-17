"""The summary job (P2 plan, Task 6): one plain Haiku call, retried once, over a change the diary already recorded.

No model and no network: the model is `diary_fakes._Model`, which answers E3's 50 replies (`e3(...)`, their summaries made
up) and appends usage rows with the key set of the real `LLMClient._row` (a test below compares the two) and a cost from
`llm.client.call_cost`; GitHub is the one fake the diary's job tests share. Every row a test reads is read by
`(repository_id, sha)`, because the database is shared and a whole-table count says nothing about this test's rows.

A skipped change sends nothing and mints no token, and each of those tests carries a positive control: the same fixture, made to
qualify, does call. A test that expects no call can pass because the fixture never reached the gate.
"""
from __future__ import annotations

import json
import pathlib
import re
import time
import types
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

psycopg = pytest.importorskip("psycopg", reason="the `service` extra is not installed")
anthropic = pytest.importorskip("anthropic")
httpx = pytest.importorskip("httpx")

from diffox.llm import client as llm_client  # noqa: E402 - after the importorskip, on purpose
from diffox.llm.envfile import ANTHROPIC_KEYS  # noqa: E402
from diffox.service import (  # noqa: E402
    diary,
    diary_analysis,
    diary_jobs,
    diary_store,
    diary_summary as ds,
    diary_summary_job,
    github,
    handler,
    language,
    preferences,
    queue,
    records,
    states,
)
from diffox.service.diary_access import Repo, Visible  # noqa: E402
from diffox.service.diary_store import Change  # noqa: E402
from diffox.service.diary_views import read_rows, scope_of  # noqa: E402
from diffox.service.identity import diary_summary_id  # noqa: E402
from diffox.service.settings import Settings  # noqa: E402
from diffox.service.worker import WorkerError  # noqa: E402
from tests.service.diary_fakes import (  # noqa: E402
    BUDGET,
    Died,
    Said,
    _delivery,
    _Model,
    _REPO,
    _seed,
    _status,
    _summariser,
    usage_row,
)
from tests.service.diary_e3 import e3, e3_cost  # noqa: E402
from tests.service.proto_seed import Uncommitted  # noqa: E402

_HERE = pathlib.Path(__file__).parent
I, R = 7, 501
_T = datetime(2026, 10, 1, 12, 0, tzinfo=timezone.utc)
_C16 = json.loads((_HERE / "diary_summary_c16.json").read_bytes().decode("utf-8"))
_C16_FILES = tuple(github._changed_file(item)
                   for item in json.loads((_HERE / "diary_summary_c16_files.json").read_bytes().decode("utf-8")))
_REQUEST = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
#: An SDK object for its error builders alone: no request is ever sent through it.
_BUILDER = anthropic.Anthropic(api_key="not-a-real-key")


def _summary_job(sha="s1", kind="pr", *, installation=I, repository=R, repo=_REPO, attempts=1):
    return _delivery(states.KIND_DIARY_SUMMARY, delivery_id=diary_summary_id(installation, repository, sha, kind),
                     event="diary_summary", attempts=attempts,
                     body=diary_summary_job.summary_body(installation_id=installation, repository_id=repository,
                                                         repo=repo, sha=sha, row_kind=kind))


def _change(sha="s1", kind="pr", **over) -> Change:
    """A final pull request change of c16's own counts (a pull request's title that `diary.fallback_kind` reads as `other`),
    or, with `kind="commit"`, a commit change of the same."""
    base = Change(
        installation_id=I, repository_id=R, repo=_REPO, sha=sha, branch="dev", kind=kind, state="final", source="live",
        pr_number=12 if kind == "pr" else None, pending_pr=None, title=_C16["title"], author_login="ana",
        author_name="Ana", author_is_bot=False, merged_by_login="mert", occurred_at=_T, utc_offset=60,
        files_changed=_C16["n_files"], additions=_C16["additions"], deletions=_C16["deletions"],
        paths=tuple(f.filename for f in _C16_FILES), change_kind="other", review_id=None)
    return replace(base, **over)


def _write(db, sha="s1", kind="pr", **over) -> Change:
    _seed(db, over.get("installation_id", I), over.get("repository_id", R))
    change = _change(sha, kind, **over)
    assert diary_store.write_change(db, change)
    return change


def _read_it(gh, *, files=_C16_FILES, body=_C16["body"]):
    gh.pr_files, gh.pr_body = files, body


def _run(db, gh, model, *, sha="s1", kind="pr", attempts=1, summariser=None, tokens=None, **job):
    """Run one summary job through `diary_jobs.run`, as the worker does; `tokens` collects the installations a token was minted
    for. Answers the summariser, so a test can ask how often the client was built."""
    summariser = summariser or _summariser(model)
    minted = [] if tokens is None else tokens
    diary_jobs.run(db, _summary_job(sha, kind, attempts=attempts, **job),
                   token_for=lambda installation: minted.append(installation) or "t", gh=gh, summariser=summariser)
    return summariser


def _ledger(db, sha="s1", repository_id=R):
    cols = ("attempt", "outcome", "reason", "lang", "model", "input_tokens", "output_tokens", "cost_usd", "stop_reason")
    return [dict(zip(cols, row)) for row in db.execute(
        f"SELECT {', '.join(cols)} FROM summary_calls WHERE repository_id = %s AND sha = %s ORDER BY call_id",
        (repository_id, sha)).fetchall()]


def _outcomes(db, sha="s1"):
    return [(r["attempt"], r["outcome"], r["reason"]) for r in _ledger(db, sha)]


_STORED = ("summary", "change_kind", "summary_lang", "summary_model", "summary_cost_usd")


def _stored(db, sha="s1", repository_id=R) -> dict:
    return dict(zip(_STORED, db.execute(f"SELECT {', '.join(_STORED)} FROM changes WHERE repository_id = %s AND sha = %s",
                                        (repository_id, sha)).fetchone()))


def _says(text: str) -> str:
    return json.loads(text)["summary"]


def _vendor(status: int, error_type: str, message: str):
    """The exception the SDK raises for a request the vendor answered with `status` (built the way `tests/llm` builds it)."""
    body = {"type": "error", "error": {"type": error_type, "message": message}, "request_id": "req_018EeWyXxfu5pfWkrYcMdjWG"}
    return _BUILDER._make_status_error_from_response(httpx.Response(status, json=body, request=_REQUEST))


# --- the good path -----------------------------------------------------------------------------------------------------


def test_a_good_reply_writes_summary_kind_lang_model_cost_and_one_ledger_row(db, gh, capsys):
    _write(db)
    _read_it(gh)
    reply = e3("c16", "en")
    assert diary.fallback_kind(_C16["title"], ()) == "other" and json.loads(reply.text)["kind"] == "fix"  # tells them apart
    model = _Model(reply)
    _run(db, gh, model)
    stored = _stored(db)
    assert stored["summary"] == _says(reply.text)
    assert stored["change_kind"] == "fix", "the model's kind, not the recorder's fallback"
    assert (stored["summary_lang"], stored["summary_model"]) == ("en", diary.SUMMARY_MODEL)
    assert stored["summary_cost_usd"] == pytest.approx(Decimal(str(e3_cost("c16", "en"))))
    assert stored["summary_cost_usd"] == pytest.approx(Decimal("0.0002774")), "E3's own recorded cost of that call"
    [row] = _ledger(db)
    assert (row["attempt"], row["outcome"], row["reason"], row["lang"], row["model"]) == (1, "ok", None, "en",
                                                                                         diary.SUMMARY_MODEL)
    assert (row["input_tokens"], row["output_tokens"], row["stop_reason"]) == (reply.input_tokens, reply.output_tokens,
                                                                               "end_turn")
    assert row["cost_usd"] == pytest.approx(Decimal(str(e3_cost("c16", "en"))))
    [call] = model.calls
    assert (call["think"], call["model"], call["max_tokens"]) == (False, diary.SUMMARY_MODEL, 200)
    assert call["system"] == ds.system_text("en")
    assert call["user"] == ds.user_text(lang="en", title=_C16["title"], body=_C16["body"], files=_C16_FILES,
                                        n_files=_C16["n_files"], additions=_C16["additions"], deletions=_C16["deletions"])
    assert call["user"] == _C16["user_text_en"], "and E3's prompt (its parts made up), byte for byte"
    out = capsys.readouterr().out
    assert re.search(r"diffox: diary summary acme/widgets#12: ok, 1 call, \$0\.00028\b", out), out
    assert _says(reply.text) not in out, "the journal carries counts and a dollar figure, never text"


def test_an_over_long_reply_is_asked_again_once_and_the_second_wins(db, gh):
    _write(db)
    _read_it(gh)
    first, second = e3("c03", "en"), e3("c16", "en")
    model = _Model(first, second)
    _run(db, gh, model)
    assert _outcomes(db) == [(1, "invalid", "words"), (2, "ok", None)]
    assert len(model.calls) == 2
    stored = _stored(db)
    assert stored["summary"] == _says(second.text)
    assert stored["summary_cost_usd"] == pytest.approx(Decimal(str(e3_cost("c03", "en") + e3_cost("c16", "en"))))


def test_two_bad_replies_leave_the_title_and_the_fallback_kind(db, gh):
    _write(db)
    _read_it(gh)
    before = _stored(db)
    _run(db, gh, _Model(e3("c03", "en"), e3("c03", "en")))
    assert _outcomes(db) == [(1, "invalid", "words"), (2, "invalid", "words")]
    after = _stored(db)
    assert after["summary"] is None and after["summary_cost_usd"] is None
    assert after["change_kind"] == before["change_kind"] == "other", "the recorder's fallback, untouched"
    assert db.execute("SELECT title FROM changes WHERE repository_id = %s AND sha = 's1'", (R,)).fetchone()[0] == _C16["title"]


@pytest.mark.parametrize("case, why", [("c25", "language"), ("c22", "not_json")])
def test_an_Indonesian_reply_and_a_cut_json_reply_are_asked_again(db, gh, case, why):
    """E3's Turkish answers: c25 came back in Indonesian, and c22 is a JSON object followed by the model talking to itself."""
    _write(db)
    _read_it(gh)
    db.execute("UPDATE installations SET lang = 'tr' WHERE installation_id = %s", (I,))
    bad, good = e3(case, "tr"), e3("c16", "tr")
    assert ds.parse(good.text, "tr").violation is None, "positive control: the second reply is one the validator accepts"
    _run(db, gh, _Model(bad, good))
    assert _outcomes(db) == [(1, "invalid", why), (2, "ok", None)]
    assert _stored(db)["summary"] == _says(good.text)
    assert {r["lang"] for r in _ledger(db)} == {"tr"}


# --- a second run pays nothing -----------------------------------------------------------------------------------------


def test_a_second_run_pays_nothing(db, gh):
    _write(db)
    _read_it(gh)
    model = _Model(e3("c16", "en"))
    _run(db, gh, model)
    _run(db, gh, model)  # the model has no second answer: a second call would be an IndexError
    assert len(model.calls) == 1 and len(_ledger(db)) == 1


def test_a_second_run_over_a_change_that_two_replies_could_not_use_calls_nothing(db, gh):
    _write(db)
    _read_it(gh)
    model = _Model(e3("c03", "en"), e3("c03", "en"))
    _run(db, gh, model)
    _run(db, gh, model)
    assert len(model.calls) == 2 and len(_ledger(db)) == 2


def test_a_rewrite_of_a_summarised_row_keeps_its_summary_unless_the_row_changed_kind(db, gh):
    """The store's half of "a second run pays nothing": what a later recorder write does to a sentence already stored."""
    _write(db, "p1", "pr")
    _write(db, "k1", "commit", title="Fix the parser", pr_number=None)
    _read_it(gh)
    gh.commit = github.CommitText("Fix the parser\n\nIt read past the end.", _C16_FILES)
    _run(db, gh, _Model(e3("c16", "en")), sha="p1", kind="pr")
    _run(db, gh, _Model(e3("c05", "en")), sha="k1", kind="commit")
    for sha, kind in (("p1", "pr"), ("k1", "commit")):
        kept = _stored(db, sha)
        assert kept["summary"] and kept["summary_model"] == diary.SUMMARY_MODEL, "positive control: it was summarised"
        diary_store.write_change(db, _change(sha, kind, title="Another title", change_kind="docs"))
        assert _stored(db, sha) == kept, kind
    # The control that the check can fail: a commit row that a pull request took over is another change, and loses them.
    diary_store.write_change(db, _change("k1", "pr", pr_number=14))
    taken = _stored(db, "k1")
    assert (taken["summary"], taken["summary_lang"], taken["summary_model"], taken["summary_cost_usd"]) == (None,) * 4


# --- the gate ----------------------------------------------------------------------------------------------------------


def _sets_reviews_off(db, how):
    if how == "account ceiling 0":
        db.execute("UPDATE installations SET pr_review_cap = 0 WHERE installation_id = %s", (I,))
    elif how == "repository manual":
        assert preferences.set_repository(db, I, _REPO, {"mode": "manual", "product": "inherit"}, repository_id=R)
    elif how == "account ceiling 0, repository automatic":  # the control: the repository's own mode wins
        db.execute("UPDATE installations SET pr_review_cap = 0 WHERE installation_id = %s", (I,))
        assert preferences.set_repository(db, I, _REPO, {"mode": "automatic", "product": "inherit"}, repository_id=R)
    elif how == "reviews on":
        pass
    else:
        raise AssertionError(how)


@pytest.mark.parametrize("how, sends", [("account ceiling 0", False), ("repository manual", False),
                                        ("account ceiling 0, repository automatic", True), ("reviews on", True)])
def test_a_switched_off_repository_sends_nothing(db, gh, how, sends):
    _write(db)
    _read_it(gh)
    _sets_reviews_off(db, how)
    model = _Model(e3("c16", "en")) if sends else None
    tokens = []
    summariser = _run(db, gh, model, tokens=tokens)
    if sends:
        assert len(model.calls) == 1 and _outcomes(db) == [(1, "ok", None)]
    else:
        assert summariser.built == [] and tokens == []
        assert gh.count("pull_request_files") == 0 and gh.count("pull_request_body") == 0
        assert _outcomes(db) == [(0, "skipped", "reviews_off")]
        [row] = _ledger(db)
        assert row["lang"] is None and row["model"] is None and row["input_tokens"] is None


@pytest.mark.parametrize("state", ["pending", "blocked", "uninstalled", "no row", "a status nobody wrote yet"])
def test_an_installation_that_is_not_allowed_is_skipped_with_no_token_and_no_read(db, gh, state, monkeypatch):
    installation = I if state != "no row" else I + 1
    _write(db, installation_id=installation)
    _read_it(gh)
    if state in ("pending", "blocked"):
        _status(db, installation, state)
    elif state == "uninstalled":
        db.execute("UPDATE installations SET uninstalled_at = now() WHERE installation_id = %s", (installation,))
    elif state == "no row":
        db.execute("DELETE FROM installations WHERE installation_id = %s", (installation,))
    else:
        monkeypatch.setattr(diary_store, "installation_state", lambda conn, i: "suspended")
    expected = {"pending": "pending", "blocked": "blocked", "uninstalled": "not_installed", "no row": "not_installed",
                "a status nobody wrote yet": "blocked"}[state]
    tokens = []
    summariser = _run(db, gh, None, tokens=tokens, installation=installation)
    assert tokens == [] and summariser.built == [] and gh.calls == []
    assert _outcomes(db) == [(0, "skipped", expected)]


def test_an_allowed_installation_is_the_positive_control_of_the_status_gate(db, gh):
    _write(db)
    _read_it(gh)
    model = _Model(e3("c16", "en"))
    tokens = []
    _run(db, gh, model, tokens=tokens)
    assert tokens == [I] and len(model.calls) == 1


def test_a_bot_and_a_zero_file_change_are_never_summarised(db, gh):
    """A zero-file change is `auto` by the recorder when its count was measured (`diary.is_automatic`)."""
    assert diary.is_automatic(author_login="ana", author_name=None, files_changed=0), "the recorder's own rule"
    zero = diary.change_kind("A title", (), automatic=True)
    _write(db, "bot", author_login="dependabot[bot]", author_is_bot=True)
    _write(db, "zero", files_changed=0, additions=0, deletions=0, change_kind=zero)
    _write(db, "human")  # the control: a person's change of files
    _read_it(gh)
    model = _Model(e3("c16", "en"))
    tokens = []
    summariser = _run(db, gh, model, sha="bot", tokens=tokens)
    _run(db, gh, model, sha="zero", summariser=summariser, tokens=tokens)
    assert zero == "auto" and tokens == [] and model.calls == []
    assert _outcomes(db, "bot") == [(0, "skipped", "automatic")] and _outcomes(db, "zero") == [(0, "skipped", "automatic")]
    _run(db, gh, model, sha="human", summariser=summariser, tokens=tokens)
    assert tokens == [I] and len(model.calls) == 1 and _outcomes(db, "human") == [(1, "ok", None)]


@pytest.mark.parametrize("files, why", [((), "no_files"),
                                        (tuple(replace(f, patch=None) for f in _C16_FILES), "no_patch"),
                                        (tuple(replace(f, patch="") for f in _C16_FILES), "no_patch")])
def test_a_change_with_no_files_or_no_patch_is_skipped_and_sends_nothing(db, gh, files, why):
    _write(db)
    _read_it(gh, files=files)
    tokens = []
    summariser = _run(db, gh, None, tokens=tokens)
    assert summariser.built == [] and tokens == [I], "the files were read, with a token, and no call was made"
    assert _outcomes(db) == [(0, "skipped", why)]
    assert _stored(db)["summary"] is None
    # The control: one patched file among them makes the call.
    _write(db, "s2")
    _read_it(gh, files=files + (_C16_FILES[0],))
    model = _Model(e3("c16", "en"))
    _run(db, gh, model, sha="s2")
    assert len(model.calls) == 1 and _outcomes(db, "s2") == [(1, "ok", None)]


def test_a_commit_change_is_prompted_with_its_subject_and_the_rest_of_its_message(db, gh):
    _write(db, "k1", "commit", title="Fix the parser", pr_number=None)
    gh.commit = github.CommitText("Fix the parser\n\nIt read past the end.\nSecond line.\n", _C16_FILES)
    model = _Model(e3("c16", "en"))
    _run(db, gh, model, sha="k1", kind="commit")
    [call] = model.calls
    assert call["user"] == ds.user_text(lang="en", title="Fix the parser", body="It read past the end.\nSecond line.",
                                        files=_C16_FILES, n_files=_C16["n_files"], additions=_C16["additions"],
                                        deletions=_C16["deletions"])
    assert gh.count("commit_text") == 1 and gh.count("pull_request_files") == 0 and gh.count("pull_request_body") == 0
    assert gh.last("commit_text")["sha"] == "k1"


def test_a_row_with_counts_is_prompted_with_its_own_counts_and_not_the_reads(db, gh):
    """A change of more files than GitHub's listing returns: the row's count is the whole change's, the read is the part of it."""
    _write(db, files_changed=len(_C16_FILES) + 148, additions=9000, deletions=800)
    _read_it(gh)
    model = _Model(e3("c16", "en"))
    _run(db, gh, model)
    [call] = model.calls
    assert call["user"] == ds.user_text(lang="en", title=_C16["title"], body=_C16["body"], files=_C16_FILES,
                                        n_files=len(_C16_FILES) + 148, additions=9000, deletions=800)
    assert "and 148 more files" in call["user"] and "+9000 -800" in call["user"], "positive control: they are in the text"


def test_a_row_that_never_measured_its_counts_is_prompted_with_the_reads(db, gh):
    _write(db, files_changed=None, additions=None, deletions=None)
    _read_it(gh)
    model = _Model(e3("c16", "en"))
    _run(db, gh, model)
    [call] = model.calls
    assert call["user"] == ds.user_text(lang="en", title=_C16["title"], body=_C16["body"], files=_C16_FILES,
                                        n_files=len(_C16_FILES), additions=sum(f.additions for f in _C16_FILES),
                                        deletions=sum(f.deletions for f in _C16_FILES))


# --- the ceilings and the reserve --------------------------------------------------------------------------------------


def _seed_backfill_calls(db, repository_id: int, n: int) -> None:
    db.execute("INSERT INTO summary_calls (installation_id, repository_id, sha, row_kind, source, attempt, outcome, "
               "input_tokens) SELECT %s, %s, 'seed-' || g, 'pr', 'backfill', 1, 'ok', 100 FROM generate_series(1, %s) g",
               (I, repository_id, n))


@pytest.mark.parametrize("source, seeded, sends", [
    ("backfill", diary.SUMMARY_CEILING_PER_REPOSITORY - 1, True),   # the control: one under the ceiling
    ("backfill", diary.SUMMARY_CEILING_PER_REPOSITORY, False),
    ("live", diary.SUMMARY_CEILING_PER_REPOSITORY, True),           # a live change is never refused for what a backfill spent
])
def test_a_backfill_over_the_repository_ceiling_is_skipped_and_a_live_row_is_not(db, gh, source, seeded, sends):
    _write(db, source=source)
    _read_it(gh)
    _seed_backfill_calls(db, R, seeded)
    model = _Model(e3("c16", "en")) if sends else None
    summariser = _run(db, gh, model)
    if sends:
        assert len(model.calls) == 1 and _outcomes(db) == [(1, "ok", None)]
    else:
        assert summariser.built == [] and _outcomes(db) == [(0, "skipped", "ceiling_repository")]


@pytest.mark.parametrize("seeded, sends", [(diary.SUMMARY_CEILING_PER_INSTALLATION - 1, True),
                                           (diary.SUMMARY_CEILING_PER_INSTALLATION, False)])
def test_a_job_past_the_installation_ceiling_writes_a_skip_and_makes_no_call(db, gh, seeded, sends):
    _write(db, source="backfill")
    _read_it(gh)
    _seed_backfill_calls(db, R + 1, seeded)  # other repositories, so only the installation's ceiling is reached
    model = _Model(e3("c16", "en")) if sends else None
    tokens = []
    summariser = _run(db, gh, model, tokens=tokens)
    if sends:
        assert len(model.calls) == 1
    else:
        assert summariser.built == [] and tokens == [] and _outcomes(db) == [(0, "skipped", "ceiling_installation")]


def _budget(remaining: int):
    return replace(BUDGET, remaining=remaining, reset=int(time.time()) + 600)


def test_the_reserve_holds_a_backfill_summary_and_not_a_live_one(db, gh):
    under = _budget(int(BUDGET.limit * diary.DIARY_BUDGET_RESERVE) - 1)
    _write(db, "bf", source="backfill")
    _write(db, "lv", source="live")
    _read_it(gh)
    gh.budget = under
    model = _Model(e3("c16", "en"))
    with pytest.raises(queue.Later) as e:
        _run(db, gh, model, sha="bf")
    assert 590 <= e.value.outcome.wait_s <= 600 and "kept for reviews" in e.value.outcome.error
    assert gh.count("pull_request_body") == gh.count("pull_request_files") == gh.count("commit_text") == 0
    assert model.calls == [] and _ledger(db, "bf") == []
    # The live job proceeds under the same budget, without asking it.
    _run(db, gh, model, sha="lv")
    assert len(model.calls) == 1 and _outcomes(db, "lv") == [(1, "ok", None)] and gh.count("core_budget") == 1
    # The control: a backfill with the budget over the reserve proceeds.
    gh.budget = _budget(BUDGET.limit)
    model2 = _Model(e3("c16", "en"))
    _write(db, "bf2", source="backfill")
    _run(db, gh, model2, sha="bf2")
    assert len(model2.calls) == 1


def test_an_unreadable_budget_does_not_hold_a_backfill_and_says_so(db, gh, capsys):
    _write(db, source="backfill")
    _read_it(gh)
    gh.raise_on("core_budget", github.GitHubError("boom", status=500))
    model = _Model(e3("c16", "en"))
    _run(db, gh, model)
    assert len(model.calls) == 1
    assert "budget unreadable (GitHubError)" in capsys.readouterr().out


# --- GitHub and the API failing ----------------------------------------------------------------------------------------


def test_a_rate_limit_becomes_later_and_spends_no_call(db, gh):
    _write(db)
    _read_it(gh)
    gh.raise_on("pull_request_files", github.RateLimited("slow down", status=403, retry_after_s=41))
    model = _Model(e3("c16", "en"))
    with pytest.raises(queue.Later) as e:
        _run(db, gh, model)
    assert e.value.outcome.wait_s == 41 and model.calls == [] and _ledger(db) == []


def test_an_API_failure_is_retried_and_the_last_attempt_records_it(db, gh):
    _write(db)
    _read_it(gh)
    boom = RuntimeError("sk-ant-SECRET-IN-A-MESSAGE")
    with pytest.raises(RuntimeError):
        _run(db, gh, _Model(boom), attempts=queue.MAX_ATTEMPTS - 3)
    assert _ledger(db) == [], "an early attempt records nothing: the queue retries it"
    with pytest.raises(RuntimeError):
        _run(db, gh, _Model(boom), attempts=queue.MAX_ATTEMPTS)
    [row] = _ledger(db)
    assert (row["attempt"], row["outcome"], row["reason"]) == (-1, "error", "RuntimeError")
    assert "SECRET" not in json.dumps({k: str(v) for k, v in row.items()}), "the class name only"
    # `error` does not settle: a later run of the same change calls the model.
    model = _Model(e3("c16", "en"))
    _run(db, gh, model)
    assert len(model.calls) == 1 and _outcomes(db) == [(-1, "error", "RuntimeError"), (1, "ok", None)]


def test_a_missing_summariser_is_a_loud_failure(db, gh):
    _write(db)
    with pytest.raises(WorkerError, match="summariser"):
        diary_jobs.run(db, _summary_job(), token_for=lambda i: "t", gh=gh)
    assert gh.calls == [] and _ledger(db) == []


def test_the_last_attempt_mark_survives_an_aborted_transaction_and_a_missing_row(db, capsys):
    _write(db)
    exc = RuntimeError("boom")
    db.execute("SAVEPOINT before_the_abort")
    with pytest.raises(psycopg.errors.UndefinedTable):
        db.execute("SELECT * FROM a_table_that_is_not_there")
    diary_jobs._mark_summary_failed(db, _summary_job(attempts=queue.MAX_ATTEMPTS), exc)  # no raise over the original
    out = capsys.readouterr().out
    assert "the transaction is aborted" in out and "could not be written" not in out
    db.execute("ROLLBACK TO SAVEPOINT before_the_abort")
    assert _ledger(db) == [], "nothing was written over the failure"
    # A change row that is gone: no write, and a journal line that names it.
    diary_jobs._mark_summary_failed(db, _summary_job("gone"), exc)
    out = capsys.readouterr().out
    assert "acme/widgets@gone" in out and "could not be marked failed" in out
    assert _ledger(db, "gone") == []
    # The control: a healthy transaction and a row writes the `error` row, by class name.
    diary_jobs._mark_summary_failed(db, _summary_job(), exc)
    assert _outcomes(db) == [(-1, "error", "RuntimeError")]
    assert "marked failed" in capsys.readouterr().out


def _refusals():
    """Every refusal of the KEY'S ORGANIZATION, by the vendor's own words where it has them: (a) of the job."""
    return {
        "credit balance 400": _vendor(400, "invalid_request_error", "Your credit balance is too low to access the Anthropic API."),
        "usage limit 400": _vendor(400, "invalid_request_error", "You have reached your specified API usage limits."),
        "401": _vendor(401, "authentication_error", "invalid x-api-key"),
        "402": _vendor(402, "billing_error", "There is an issue with your billing."),
        "403": _vendor(403, "permission_error", "not allowed"),
        "429": _vendor(429, "rate_limit_error", "Number of request tokens has exceeded your rate limit."),
    }


def _transient():
    return {
        "408": _vendor(408, "timeout_error", "request timeout"),
        "409": _vendor(409, "conflict_error", "conflict"),
        "500": _vendor(500, "api_error", "An unexpected error has occurred."),
        "503": _vendor(503, "api_error", "unavailable"),
        "529": _vendor(529, "overloaded_error", "Overloaded"),
        "a connection that never answered": anthropic.APIConnectionError(request=_REQUEST),
        "a timeout": anthropic.APITimeoutError(request=_REQUEST),
    }


@pytest.mark.parametrize("name", list(_refusals()))
def test_an_organisation_refusal_waits_an_hour_and_records_nothing(db, gh, name):
    _write(db)
    _read_it(gh)
    with pytest.raises(queue.Later) as e:
        _run(db, gh, _Model(_refusals()[name]))
    assert e.value.outcome.wait_s == 3600
    assert e.value.outcome.error.startswith("Anthropic refused the organisation: status ")
    assert _ledger(db) == [] and _stored(db)["summary"] is None
    assert "Anthropic" in e.value.outcome.error and "balance" not in e.value.outcome.error, "no vendor text in the reason"


def test_while_the_organisation_refuses_a_job_reads_nothing_from_github_and_asks_nobody(db, gh):
    """A spent balance refuses every queued job, and each one used to mint a token and read the change before it learned it. After
    the first refusal the process's `Summariser` remembers it: the next job waits the time that is left, with no token, no
    GitHub read, no model call and no ledger row, and once the hour has passed the job goes on as any other."""
    now = [1000.0]
    _write(db, "s1")
    _write(db, "s2")
    _read_it(gh)
    model = _Model(_refusals()["credit balance 400"], e3("c16", "en"))   # the script's second step is the answer after the hour
    summariser = _summariser(model, clock=lambda: now[0])
    tokens: list = []
    with pytest.raises(queue.Later) as first:
        _run(db, gh, model, sha="s1", summariser=summariser, tokens=tokens)
    assert first.value.outcome.wait_s == diary_summary_job.ORGANISATION_REFUSAL_WAIT_S
    assert len(tokens) == 1 and len(model.calls) == 1, "positive control: the first job minted a token and asked"
    reads = list(gh.calls)
    assert reads, "positive control: the first job read GitHub"

    now[0] += 600
    with pytest.raises(queue.Later) as second:
        _run(db, gh, model, sha="s2", summariser=summariser, tokens=tokens)
    assert second.value.outcome.wait_s == diary_summary_job.ORGANISATION_REFUSAL_WAIT_S - 600
    assert len(tokens) == 1, "no token was minted"
    assert gh.calls == reads, "nothing was read from GitHub"
    assert len(model.calls) == 1, "no model call"
    assert _ledger(db, "s2") == [] and _ledger(db, "s1") == [] and _stored(db, "s2")["summary"] is None
    assert "balance" not in second.value.outcome.error, "no vendor text in the reason"

    now[0] += diary_summary_job.ORGANISATION_REFUSAL_WAIT_S   # the hour is over
    _run(db, gh, model, sha="s2", summariser=summariser, tokens=tokens)
    assert len(tokens) == 2 and len(model.calls) == 2 and _outcomes(db, "s2") == [(1, "ok", None)]
    assert summariser.refused_until is None, "the memory is cleared once the time has passed"


def test_a_change_the_gate_refuses_is_still_recorded_while_the_process_waits_out_a_refusal(db, gh):
    """The wait is for a job that would have read and asked: a change `decide` says no to is recorded as before, and the same
    fixture, made to qualify, is the one the test above holds back."""
    now = [1000.0]
    _write(db, "s1", author_is_bot=True)   # automatic: no call
    _write(db, "s2")
    summariser = _summariser(None, clock=lambda: now[0])
    summariser.refused()
    assert summariser.wait_s() == diary_summary_job.ORGANISATION_REFUSAL_WAIT_S, "positive control: the process is waiting"
    _run(db, gh, None, sha="s1", summariser=summariser)
    assert _outcomes(db, "s1") == [(0, "skipped", "automatic")]
    with pytest.raises(queue.Later):
        _run(db, gh, None, sha="s2", summariser=summariser)
    assert gh.calls == []


def test_a_change_forgotten_and_recorded_again_is_summarised_again_and_pays_once_more(db, gh):
    """The ledger went with the row (`diary_store._delete_changes`): the job finds a change with no story, and calls. Positive
    control in the same test: the first run summarised it, and a second run with the row left alone calls nothing."""
    _write(db)
    _read_it(gh)
    first = _Model(e3("c16", "en"))
    _run(db, gh, first)
    assert len(first.calls) == 1 and _stored(db)["summary"] is not None
    again = _Model()
    _run(db, gh, again)
    assert again.calls == [], "positive control: left alone, the summarised change is not asked about again"
    assert diary_store.forget_pull_change(db, R, pr_number=12, sha="s1") == 1
    _write(db)
    assert _stored(db)["summary"] is None and _ledger(db) == []
    second = _Model(e3("c16", "en"))
    _run(db, gh, second)
    assert len(second.calls) == 1 and _outcomes(db) == [(1, "ok", None)] and _stored(db)["summary"] is not None


@pytest.mark.parametrize("name", list(_transient()))
def test_a_transient_failure_waits_a_few_retry_spacings_and_records_nothing(db, gh, name):
    _write(db)
    _read_it(gh)
    with pytest.raises(queue.Later) as e:
        _run(db, gh, _Model(_transient()[name]))
    assert e.value.outcome.wait_s == queue.RETRY_SPACING_S * 5
    assert _ledger(db) == [] and _stored(db)["summary"] is None


def test_a_paid_first_call_keeps_its_row_when_the_retry_meets_a_transient_failure(db, gh):
    """The sequence a `Later` could lose it in: the first reply was paid for and recorded `invalid`, and the second call
    waits. `worker.run_once` rolls back only an ABORTED transaction before it releases the row (its `Later` branch), so the
    row is there when the job comes back, and the retry makes ONE more call and not two."""
    _write(db)
    _read_it(gh)
    with pytest.raises(queue.Later):
        _run(db, gh, _Model(e3("c03", "en"), anthropic.APIConnectionError(request=_REQUEST)))
    assert _outcomes(db) == [(1, "invalid", "words")]
    model = _Model(e3("c16", "en"))
    _run(db, gh, model)
    assert len(model.calls) == 1 and _outcomes(db) == [(1, "invalid", "words"), (2, "ok", None)]


def test_a_refused_request_is_recorded_and_not_retried(db, gh):
    _write(db)
    _read_it(gh)
    model = _Model(_vendor(400, "invalid_request_error", "messages: text content blocks must be non-empty"))
    _run(db, gh, model)
    assert _outcomes(db) == [(1, "refused", "status_400")]
    row = _ledger(db)[0]
    assert row["input_tokens"] is None, "a refused request made no call: the ceilings do not count it"
    _run(db, gh, _Model())  # settled: no model is asked, an IndexError would say so
    assert len(_ledger(db)) == 1


@pytest.mark.parametrize("status", [404, 410, 451])
def test_a_vanished_pull_request_is_recorded_and_not_retried(db, gh, status):
    _write(db)
    _read_it(gh)
    gh.raise_on("pull_request_files", github.GitHubError("gone", status=status))
    summariser = _run(db, gh, None)  # no raise: it would answer the same on every attempt
    assert summariser.built == [] and _outcomes(db) == [(-1, "error", f"github_{status}")]
    # `error` does not settle: a requeue tries again.
    gh._raise.clear()
    model = _Model(e3("c16", "en"))
    _run(db, gh, model)
    assert len(model.calls) == 1 and _outcomes(db) == [(-1, "error", f"github_{status}"), (1, "ok", None)]


def test_any_other_GitHub_failure_propagates_and_writes_nothing(db, gh):
    _write(db)
    _read_it(gh)
    gh.raise_on("pull_request_files", github.GitHubError("boom", status=502))
    with pytest.raises(github.GitHubError):
        _run(db, gh, None)
    assert _ledger(db) == []


# --- the paid call, and what it costs ----------------------------------------------------------------------------------


def test_a_failed_store_after_a_paid_call_says_so(db, gh, capsys):
    _write(db)
    _read_it(gh)
    model = _Model(e3("c16", "en"))
    inner = model.complete_text

    def raced(**kw):
        text = inner(**kw)
        db.execute("UPDATE changes SET change_kind = 'auto' WHERE repository_id = %s AND sha = 's1'", (R,))
        return text

    model.complete_text = raced
    _run(db, gh, model)
    stored = _stored(db)
    assert stored["summary"] is None and stored["summary_cost_usd"] is None
    [row] = _ledger(db)
    assert (row["outcome"], row["reason"]) == ("ok", "row_changed")
    assert row["cost_usd"] == pytest.approx(Decimal(str(e3_cost("c16", "en")))), "the cost is in the ledger only"
    assert "ok, 1 call, not stored: row changed" in capsys.readouterr().out


def test_the_cost_of_a_call_is_the_answering_row_and_not_the_failed_over_one(db, gh):
    _write(db)
    _read_it(gh)
    reply = e3("c16", "en", failed_over=True)
    model = _Model(reply)
    _run(db, gh, model)
    assert [r["cost"] for r in model.rows][0] == 0.0 and len(model.rows) == 2, "positive control: a zero row came first"
    assert _ledger(db)[0]["cost_usd"] == pytest.approx(Decimal(str(e3_cost("c16", "en"))))
    assert _ledger(db)[0]["cost_usd"] > 0


def test_an_unpriced_call_stores_no_cost_and_does_not_pretend_it_was_free(db, gh, capsys):
    _write(db)
    _read_it(gh)
    model = _Model(e3("c16", "en"))
    inner = model.complete_text

    def unpriced(**kw):
        text = inner(**kw)
        model.rows[-1]["cost"] = None
        return text

    model.complete_text = unpriced
    _run(db, gh, model)
    assert _stored(db)["summary"] and _stored(db)["summary_cost_usd"] is None
    assert _ledger(db)[0]["cost_usd"] is None
    assert "cost unmeasured" in capsys.readouterr().out


def test_the_client_is_built_once_for_a_process_and_only_when_a_call_is_made(db, gh):
    _write(db, "a")
    _write(db, "b")
    _read_it(gh)
    model = _Model(e3("c03", "en"), e3("c16", "en"), e3("c16", "en"))
    summariser = _summariser(model)
    assert summariser.built == []
    _run(db, gh, model, sha="a", summariser=summariser)  # two calls
    _run(db, gh, model, sha="b", summariser=summariser)  # a third
    assert len(model.calls) == 3 and summariser.built == [1]


def test_a_client_that_is_kept_does_not_keep_a_row_per_call_it_ever_made(db, gh):
    _write(db, "a")
    _write(db, "b")
    _read_it(gh)
    model = _Model(e3("c03", "en"), e3("c16", "en"), e3("c16", "en", failed_over=True))
    summariser = _summariser(model)
    _run(db, gh, model, sha="a", summariser=summariser)
    _run(db, gh, model, sha="b", summariser=summariser)
    assert len(model.rows) == 4, "positive control: rows were appended, a failed-over call's two among them"
    assert model.usage == []
    assert _stored(db, "a")["summary"] and _stored(db, "b")["summary"]


def test_the_rows_of_a_call_that_failed_are_dropped_too(db, gh):
    _write(db)
    _read_it(gh)
    model = _Model(anthropic.APIConnectionError(request=_REQUEST))
    with pytest.raises(queue.Later):
        _run(db, gh, model)
    assert len(model.rows) == 1 and model.usage == []


def test_a_reply_with_no_text_is_a_billed_call_that_is_recorded_and_retried(db, gh):
    """`complete_text` raises `TruncatedResponse` AFTER the call was paid for: the ledger and the bound on calls must hold it."""
    _write(db)
    _read_it(gh)
    cut = e3("c03", "en", truncated=True)
    good = e3("c16", "en")
    model = _Model(cut, good)
    _run(db, gh, model)
    assert _outcomes(db) == [(1, "invalid", "not_json"), (2, "ok", None)]
    first = _ledger(db)[0]
    assert (first["input_tokens"], first["output_tokens"]) == (cut.input_tokens, cut.output_tokens)
    assert first["cost_usd"] == pytest.approx(Decimal(str(e3_cost("c03", "en"))))
    assert _stored(db)["summary_cost_usd"] == pytest.approx(Decimal(str(e3_cost("c03", "en") + e3_cost("c16", "en"))))


def test_two_replies_with_no_text_end_the_change_at_two_calls(db, gh):
    _write(db)
    _read_it(gh)
    model = _Model(e3("c03", "en", truncated=True), e3("c03", "en", truncated=True))
    _run(db, gh, model)
    _run(db, gh, model)  # settled by the bound: a third call would be an IndexError
    assert _outcomes(db) == [(1, "invalid", "not_json"), (2, "invalid", "not_json")] and len(model.calls) == 2


def test_an_error_after_the_stream_opened_is_a_call_and_not_a_wait(db, gh, capsys):
    """It may have been billed. The first is recorded `invalid` under the exception's class name with what the client measured
    (nothing: NULL, not 0), counts against the two calls, and the second call is made."""
    _write(db)
    _read_it(gh)
    model = _Model(Died(anthropic.APIConnectionError(request=_REQUEST), opened=True), e3("c16", "en"))
    _run(db, gh, model)
    assert _outcomes(db) == [(1, "invalid", "APIConnectionError"), (2, "ok", None)]
    first = _ledger(db)[0]
    assert (first["input_tokens"], first["output_tokens"], first["cost_usd"]) == (None, None, None)
    assert _stored(db)["summary_cost_usd"] is None, "a total over a call nobody measured is not a smaller total"
    assert len(model.calls) == 2
    assert "ok, 2 calls, cost unmeasured" in capsys.readouterr().out, "the journal counts the opened call too"


def test_an_error_after_the_stream_opened_twice_costs_two_calls_and_no_more(db, gh):
    _write(db)
    _read_it(gh)
    model = _Model(Died(anthropic.APIConnectionError(request=_REQUEST), opened=True),
                   Died(anthropic.APITimeoutError(request=_REQUEST), opened=True))
    _run(db, gh, model)
    _run(db, gh, model)  # settled by the bound: a third call would be an IndexError
    assert _outcomes(db) == [(1, "invalid", "APIConnectionError"), (2, "invalid", "APITimeoutError")]
    assert len(model.calls) == 2 and _stored(db)["summary"] is None


def test_an_opened_error_that_measured_its_bill_records_it(db, gh):
    """A stream lost after the vendor reported usage: the row carries the figures and the ledger has them."""
    _write(db)
    _read_it(gh)
    model = _Model(Died(anthropic.APIConnectionError(request=_REQUEST), opened=True), e3("c16", "en"))
    inner = model.complete_text

    def measured(**kw):
        try:
            return inner(**kw)
        finally:
            if len(model.rows) == 1:
                model.rows[0].update(input=900, output=0, cost=0.0009)

    model.complete_text = measured
    _run(db, gh, model)
    first = _ledger(db)[0]
    assert (first["input_tokens"], first["cost_usd"]) == (900, pytest.approx(Decimal("0.0009")))


def test_a_duplicate_job_that_lost_the_race_stops_without_another_call(db, gh, capsys):
    """Another job recorded this attempt first: this one's row is refused (`record_call` is False), and a second call would be
    paid for a change that job is already telling."""
    _write(db)
    _read_it(gh)
    model = _Model(e3("c03", "en"), e3("c16", "en"))
    inner = model.complete_text

    def raced(**kw):
        text = inner(**kw)
        diary_store.record_call(db, diary_store.summary_target(db, R, "s1", "pr"), attempt=1, outcome="invalid",
                                reason="words", model=diary.SUMMARY_MODEL, lang="en", input_tokens=1, output_tokens=1,
                                cost_usd=Decimal("0.001"), stop_reason="end_turn", seconds=1.0)
        return text

    model.complete_text = raced
    _run(db, gh, model)
    assert len(model.calls) == 1, "no further call"
    assert _outcomes(db) == [(1, "invalid", "words")] and _ledger(db)[0]["input_tokens"] == 1, "the racer's row, not ours"
    assert "ledger row already present" in capsys.readouterr().out
    assert _stored(db)["summary"] is None


def test_a_job_that_wrote_the_sentence_and_lost_the_race_for_its_row_says_so_and_stops(db, gh, capsys):
    _write(db)
    _read_it(gh)
    model = _Model(e3("c16", "en"))
    inner = model.complete_text

    def raced(**kw):
        text = inner(**kw)
        diary_store.record_call(db, diary_store.summary_target(db, R, "s1", "pr"), attempt=1, outcome="ok")
        return text

    model.complete_text = raced
    _run(db, gh, model)
    assert len(_ledger(db)) == 1 and "ledger row already present" in capsys.readouterr().out
    assert _stored(db)["summary"], "the sentence itself was stored before the row was refused"


def test_a_wait_on_the_last_attempt_is_still_a_wait_and_writes_no_error_row(db, gh):
    _write(db)
    _read_it(gh)
    with pytest.raises(queue.Later):
        _run(db, gh, _Model(anthropic.APIConnectionError(request=_REQUEST)), attempts=queue.MAX_ATTEMPTS)
    with pytest.raises(queue.Later):
        _run(db, gh, _Model(_vendor(402, "billing_error", "billing")), attempts=queue.MAX_ATTEMPTS)
    gh.raise_on("pull_request_files", github.RateLimited("slow", status=403, retry_after_s=41))
    with pytest.raises(queue.Later):
        _run(db, gh, None, attempts=queue.MAX_ATTEMPTS)
    assert _ledger(db) == []


def test_nothing_but_the_sentence_is_stored(db, gh, capsys):
    body, diff, extra = "SENTINEL-BODY-91", "SENTINEL-DIFF-92", "SENTINEL-REPLY-93"
    files = (replace(_C16_FILES[0], patch=_C16_FILES[0].patch + f"\n+{diff}"),) + _C16_FILES[1:]
    _write(db)
    _read_it(gh, files=files, body=_C16["body"] + f"\n{body}")
    good = e3("c16", "en")
    leaky = Said(good.text + f"\n\n{extra}", good.input_tokens, good.output_tokens)  # not JSON by itself: asked again
    model = _Model(leaky, good)
    _run(db, gh, model)
    assert _outcomes(db) == [(1, "invalid", "not_json"), (2, "ok", None)]
    # The positive control: the sentinels were in the prompt and the reply.
    assert all(body in c["user"] and diff in c["user"] for c in model.calls) and extra in leaky.text
    rows = []
    for table in ("changes", "releases", "diary_backfills", "diary_branches", "summary_calls"):
        rows += [r[0] for r in db.execute(f"SELECT row_to_json(t)::text FROM {table} t WHERE t.repository_id = %s", (R,))]
    assert len(rows) >= 3 and any('"s1"' in r for r in rows), "floor: the tables were read, and the change is among them"
    # An exception path that carries a sentinel, on the last attempt: the `error` row and the delivery's `last_error` (what the
    # worker writes, `worker._describe`) hold the class name and not the message.
    from diffox.service import worker  # noqa: PLC0415

    _write(db, "s2")
    boom = RuntimeError(f"{extra} sk-ant-{body}")
    with pytest.raises(RuntimeError):
        _run(db, gh, _Model(boom), sha="s2", attempts=queue.MAX_ATTEMPTS)
    assert _outcomes(db, "s2") == [(-1, "error", "RuntimeError")], "positive control: the error row was written"
    delivery_id = diary_summary_id(I, R, "s2", "pr")
    assert records.queue_diary_job(db, delivery_id, event="diary_summary", action=None, kind=states.KIND_DIARY_SUMMARY,
                                   state="pending", body=diary_summary_job.summary_body(
                                       installation_id=I, repository_id=R, repo=_REPO, sha="s2", row_kind="pr"),
                                   installation_id=I)
    # The worker's own path to `last_error`: the queue's release of a failed outcome, over a connection whose commit is withheld.
    assert queue.release(Uncommitted(db), delivery_id, queue.Outcome.failed(worker._describe(boom))) == states.STATE_PENDING
    assert db.execute("SELECT last_error FROM webhook_deliveries WHERE delivery_id = %s", (delivery_id,)).fetchone()[0] \
        == "RuntimeError"
    rows += [r[0] for r in db.execute("SELECT row_to_json(t)::text FROM summary_calls t WHERE t.repository_id = %s", (R,))]
    rows += [r[0] for r in db.execute("SELECT row_to_json(t)::text FROM webhook_deliveries t WHERE t.delivery_id LIKE %s",
                                      ("diary-summary:%",))]
    for sentinel in (body, diff, extra):
        assert not any(sentinel in r for r in rows), sentinel
    assert not any(sentinel in capsys.readouterr().out for sentinel in (body, diff, extra))


# --- the language ------------------------------------------------------------------------------------------------------

_GERMAN = Said(json.dumps({"summary": "Die Suche wendet vorhandene Filter nur noch einmal auf die äußere Abfrage an, und "
                                      "die Ergebnismengen bleiben unverändert.", "kind": "fix"}, ensure_ascii=False), 400, 40)


@pytest.mark.parametrize("stored, default, expected", [("tr", "de", "tr"), (None, "de", "de"), ("xx", "de", "de"),
                                                       (None, "zz", "en"), ("de", "en", "de")])
def test_language_follows_the_installation_then_the_box_default_then_english(db, gh, stored, default, expected):
    _write(db)
    _read_it(gh)
    db.execute("UPDATE installations SET lang = %s WHERE installation_id = %s", (stored, I))
    assert expected in records.LANGS and ds.parse(_GERMAN.text, "de").violation is None, "positive control"
    reply = {"tr": e3("c16", "tr"), "de": _GERMAN, "en": e3("c16", "en")}[expected]
    model = _Model(reply)
    _run(db, gh, model, summariser=_summariser(model, default_lang=default))
    [call] = model.calls
    assert call["system"] == ds.system_text(expected) and call["user"].startswith(
        f"Language: {ds.LANGUAGE_IN_ENGLISH[expected]}\n")
    assert _stored(db)["summary_lang"] == expected and _ledger(db)[0]["lang"] == expected


# --- early returns -----------------------------------------------------------------------------------------------------


def test_a_row_that_is_gone_or_changed_kind_or_is_pending_or_already_summarised_is_a_journal_line_only(db, gh, capsys):
    _seed(db)
    _write(db, "took", "pr")                       # a pull request took the commit's row: no 'commit' row
    _write(db, "pend", "commit", state="pending", pr_number=None)
    _write(db, "done", "pr")
    diary_store.write_summary(db, diary_store.summary_target(db, R, "done", "pr"), summary="Has one.", kind="fix",
                              lang="en", model="m", cost_usd=None)
    _read_it(gh)
    tokens = []
    summariser = _summariser(None)
    for sha, kind in (("took", "commit"), ("nobody", "pr"), ("pend", "commit"), ("done", "pr")):
        _run(db, gh, None, sha=sha, kind=kind, summariser=summariser, tokens=tokens)
        assert _ledger(db, sha) == [], sha
    assert tokens == [] and gh.calls == [] and summariser.built == []
    out = capsys.readouterr().out
    assert out.count("diffox: diary summary acme/widgets") == 4, out
    # The control: the same job over a change that qualifies does go on.
    _write(db, "fresh")
    model = _Model(e3("c16", "en"))
    _run(db, gh, model, sha="fresh")
    assert len(model.calls) == 1


# --- the pieces --------------------------------------------------------------------------------------------------------


def test_the_fake_models_usage_row_has_exactly_the_keys_of_the_real_one():
    response = types.SimpleNamespace(
        usage=types.SimpleNamespace(input_tokens=10, output_tokens=5, cache_creation_input_tokens=0,
                                    cache_read_input_tokens=0),
        model=diary.SUMMARY_MODEL, stop_reason="end_turn", content=[types.SimpleNamespace(type="text")])
    real = llm_client.LLMClient._row({"model": diary.SUMMARY_MODEL, "max_tokens": 200}, 0.0, 0.0, response=response,
                                     opened=True)
    fake = usage_row(diary.SUMMARY_MODEL, 200, input_tokens=10, output_tokens=5, stop_reason="end_turn")
    assert set(fake) == set(real)
    dead_real = llm_client.LLMClient._row({"model": diary.SUMMARY_MODEL, "max_tokens": 200}, 0.0, 0.0, opened=False,
                                          outcome="error", reason="X")
    assert set(usage_row(diary.SUMMARY_MODEL, 200, outcome="error", reason="X")) == set(dead_real)
    assert (fake["input"], fake["cost"]) == (real["input"], real["cost"]), "the arithmetic is the real one"


def test_the_fake_models_usage_row_is_stamped_with_the_stage_and_label_the_caller_opened_as_the_real_one_is():
    """THE STAMPS, which the key set cannot see: the real row reads `stage` and `label` off the calling thread's context
    (`call_stage.current_stage`, `current_label`), `unknown` and `None` outside any. The fake wrote `None` for both, which
    `llm_calls.stage` (NOT NULL) refuses, and a handler test that wanted to see a call's stage patched the fake itself."""
    from diffox.llm import call_stage  # noqa: PLC0415

    response = types.SimpleNamespace(
        usage=types.SimpleNamespace(input_tokens=10, output_tokens=5, cache_creation_input_tokens=0,
                                    cache_read_input_tokens=0),
        model=diary.SUMMARY_MODEL, stop_reason="end_turn", content=[types.SimpleNamespace(type="text")])

    def rows():
        real = llm_client.LLMClient._row({"model": diary.SUMMARY_MODEL, "max_tokens": 200}, 0.0, 0.0, response=response,
                                         opened=True)
        answered = usage_row(diary.SUMMARY_MODEL, 200, input_tokens=10, output_tokens=5, stop_reason="end_turn")
        lost = usage_row(diary.SUMMARY_MODEL, 200, outcome="error", reason="X", unmeasured=True)
        return [(row["stage"], row["label"]) for row in (real, answered, lost)]

    assert rows() == [("unknown", None)] * 3, "outside any stage the real row says `unknown` and no label, and so does the fake"
    with call_stage.stage("summary"), call_stage.label("a label"):
        stamped = rows()
    # POSITIVE CONTROL: the real row read the context, so a fake that agrees with it agrees about something.
    assert stamped == [("summary", "a label")] * 3
    # AND THE MODEL'S OWN ROWS, which are what a test reads back: made by the call, so stamped where the call is made.
    model = _Model(e3("c16", "en"), e3("c16", "en"))
    with call_stage.stage("summary"), call_stage.label("a label"):
        model.complete_text(system="s", user="u", model=diary.SUMMARY_MODEL, think=False, max_tokens=200)
    model.complete_text(system="s", user="u", model=diary.SUMMARY_MODEL, think=False, max_tokens=200)
    assert [(row["stage"], row["label"]) for row in model.rows] == [("summary", "a label"), ("unknown", None)]


def test_the_body_names_ids_only_and_the_job_reads_it_back():
    body = diary_summary_job.summary_body(installation_id=I, repository_id=R, repo=_REPO, sha="abc", row_kind="pr")
    decoded = json.loads(body)
    assert json.dumps(decoded).count("abc") == 1 and "title" not in json.dumps(decoded)
    assert diary_summary_job.summary_ids(_summary_job("abc", "pr")) == (I, R, _REPO, "abc", "pr")
    with pytest.raises(WorkerError):
        diary_summary_job.summary_ids(_delivery(states.KIND_DIARY_SUMMARY, body=b"{}"))


def test_the_kind_is_a_diary_kind_that_a_rolled_back_worker_refuses_and_a_requeue_may_retry():
    assert states.KIND_DIARY_SUMMARY == "diary_summary" and states.KIND_DIARY_SUMMARY in states.DIARY_KINDS
    assert states.KIND_DIARY_SUMMARY not in states.REVIEWED_KINDS
    assert states.KIND_DIARY_SUMMARY not in states.NOT_REQUEUED_KINDS
    assert states.KIND_DIARY_BACKFILL in states.NOT_REQUEUED_KINDS, "positive control: the tuple does hold a kind"
    assert states.KIND_DIARY_SUMMARY in diary_jobs._HANDLED


def test_the_queue_page_words_the_kind_in_every_language():
    from diffox.service import delivery_words

    assert delivery_words.event_text("diary_summary", None, states.KIND_DIARY_SUMMARY) == "Diary: summary"
    with language.speaking("tr"):
        assert delivery_words.event_text("diary_summary", None, states.KIND_DIARY_SUMMARY) == "Günlük: özet"


# --- the handler -------------------------------------------------------------------------------------------------------


class _CacheOf:
    def __init__(self, token):
        self._token = token

    def get(self, installation_id):
        return type("Minted", (), {"token": self._token})()


def _handler_world(monkeypatch, *, default_lang="de"):
    for name in ("GOOGLE_API_KEY", "OPENROUTER_API_KEY", "TYPESAFE_API_KEY", *ANTHROPIC_KEYS):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(handler, "_STATE", {})
    settings = Settings(database_url="postgresql:///x", webhook_secret="w", app_id="1", reader_model="claude-sonnet-5-5",
                        default_lang=default_lang)
    monkeypatch.setattr("diffox.service.settings.load", lambda: settings)
    monkeypatch.setattr("diffox.service.appjwt.TokenCache",
                        lambda settings, *, request=None, margin_s=None: _CacheOf("minted"))


def test_only_the_summary_kind_is_handed_a_summariser_and_it_carries_the_box_language(db, monkeypatch):
    _handler_world(monkeypatch, default_lang="de")
    seen = {}
    monkeypatch.setattr(handler.diary_jobs, "run", lambda conn, d, *, token_for, **kw: seen.update({d.kind: kw}))
    for kind in states.DIARY_KINDS:
        handler.review_delivery(db, _delivery(kind))
    assert set(seen) == set(states.DIARY_KINDS)
    for kind, kw in seen.items():
        if kind == states.KIND_DIARY_SUMMARY:
            assert isinstance(kw["summariser"], diary_summary_job.Summariser) and kw["summariser"].default_lang == "de"
        else:
            assert kw["summariser"] is None, kind


def test_every_summary_delivery_of_a_process_gets_the_same_summariser(db, monkeypatch):
    _handler_world(monkeypatch)
    got = []
    monkeypatch.setattr(handler.diary_jobs, "run", lambda conn, d, *, token_for, summariser=None, **kw: got.append(summariser))
    handler.review_delivery(db, _delivery(states.KIND_DIARY_SUMMARY))
    handler.review_delivery(db, _delivery(states.KIND_DIARY_SUMMARY))
    assert len(got) == 2 and isinstance(got[0], diary_summary_job.Summariser), "positive control: both were handed one"
    assert got[0] is got[1]
    handler._STATE.clear()   # a process that starts over starts over
    handler.review_delivery(db, _delivery(states.KIND_DIARY_SUMMARY))
    assert got[2] is not got[0]


def test_the_summariser_builds_the_summary_seat_from_the_environment_and_not_before_a_call(db, monkeypatch):
    _handler_world(monkeypatch)
    monkeypatch.setenv(ANTHROPIC_KEYS[0], "first-key")
    monkeypatch.setenv(ANTHROPIC_KEYS[1], "backup-key")
    built = []
    sentinel = object()
    monkeypatch.setattr(handler, "_mechanical_client", lambda **kw: built.append(kw) or (sentinel, kw["model"]))
    got = {}
    monkeypatch.setattr(handler.diary_jobs, "run", lambda conn, d, *, token_for, summariser=None, **kw: got.update(s=summariser))
    handler.review_delivery(db, _delivery(states.KIND_DIARY_SUMMARY))
    assert built == [], "building the client waits for a call"
    assert got["s"].client_for() is sentinel
    assert built == [{"anthropic_api_key": "first-key", "anthropic_backup_key": "backup-key", "model": diary.SUMMARY_MODEL}]


def test_a_key_this_worker_cannot_open_fails_this_job_and_not_the_others(db, gh, monkeypatch):
    """The account stores a key (`_seed`) and this worker has no half of the vault's pair: the job fails on it and is never
    answered on the operator's key."""
    _handler_world(monkeypatch)
    _write(db)
    _read_it(gh)
    real_run = diary_jobs.run
    monkeypatch.setattr(handler.diary_jobs, "run", lambda conn, d, **kw: real_run(conn, d, gh=gh, **kw))  # no network
    with pytest.raises(WorkerError, match="cannot open it"):
        handler.review_delivery(db, _summary_job(attempts=2))
    assert _ledger(db) == [], "an early attempt records nothing"
    with pytest.raises(WorkerError, match="cannot open it"):
        handler.review_delivery(db, _summary_job(attempts=queue.MAX_ATTEMPTS))
    assert _outcomes(db) == [(-1, "error", "WorkerError")]
    # The other diary kinds never ask for the key: the same environment runs them.
    ran = []
    monkeypatch.setattr(handler.diary_jobs, "run", lambda conn, d, *, token_for, summariser=None, **kw: ran.append(d.kind))
    for kind in states.DIARY_KINDS:
        handler.review_delivery(db, _delivery(kind))
    assert ran == list(states.DIARY_KINDS)


# --- the consumer ------------------------------------------------------------------------------------------------------


def test_a_summarised_row_is_headlined_by_its_summary_and_an_unsummarised_one_by_its_title(db, gh):
    _write(db, "sum")
    _write(db, "plain", occurred_at=_T - timedelta(days=1), title="A title nobody summarised")
    _read_it(gh)
    reply = e3("c16", "en")
    _run(db, gh, _Model(reply), sha="sum")
    assert _stored(db, "plain")["summary"] is None
    visible = Visible(frozenset({R}), False, (Repo(R, _REPO, "main"),))
    rows, _cut = read_rows(db, I, scope_of(visible, ""), since=_T - timedelta(days=30), until=_T + timedelta(days=1))
    by_sha = {r.sha: r for r in rows}
    assert set(by_sha) == {"sum", "plain"}
    assert diary_analysis.headline(by_sha["sum"]) == _says(reply.text) != _C16["title"]
    assert diary_analysis.headline(by_sha["plain"]) == "A title nobody summarised"
