"""The call that writes the change line's sentence from the code (`service/change_sentence.write`): the diary's measured summary
method, run on a review's pull request.

No model and no network: the model is `diary_fakes._Model`, which answers E3's replies (their summaries made up, everything else
as recorded) with usage rows of the real client's shape and a cost from `llm.client.call_cost`, and GitHub is a three-line fake of
`pull_request_files`. The pull request is c16 of E3 (`diary_summary_c16*.json`), made up in the recorded one's shape, whose
`user_text_en` is what E3 sent with each part of it swapped for its made-up one: the request here is held to that and to
`diary_summary.user_text` rather than to a copy of its output.

Every test that expects no call, or no prose in a record, carries a positive control: the same fixture, made to qualify, calls,
and the text is in the request.
"""
from __future__ import annotations

import json
import pathlib
import re
from dataclasses import replace

import pytest

anthropic = pytest.importorskip("anthropic")
pytest.importorskip("httpx")
pytest.importorskip("psycopg", reason="the `service` extra is not installed")

from diffox.comment import change_line  # noqa: E402
from diffox.service import change_sentence, diary, github  # noqa: E402
from diffox.service import diary_summary as ds  # noqa: E402
from diffox.service import diary_summary_job as job  # noqa: E402
from diffox.service.identity import ReviewTarget  # noqa: E402
from tests.service.diary_e3 import e3, e3_cost  # noqa: E402
from tests.service.diary_fakes import Died, Said, _Model  # noqa: E402
from tests.service.test_the_diary_summary_job import _REQUEST, _refusals, _transient, _vendor  # noqa: E402

_HERE = pathlib.Path(__file__).parent
_C16 = json.loads((_HERE / "diary_summary_c16.json").read_bytes().decode("utf-8"))
_FILES = tuple(github._changed_file(item)
               for item in json.loads((_HERE / "diary_summary_c16_files.json").read_bytes().decode("utf-8")))
_TARGET = ReviewTarget(installation_id=7, repo="acme/widgets", pr=12, head_sha="abc123", changed_files=_C16["n_files"],
                       additions=_C16["additions"], deletions=_C16["deletions"], title=_C16["title"], body=_C16["body"])


class _Gh:
    """`github`'s `pull_request_files` and nothing else, recording how it was asked."""

    def __init__(self, files=_FILES, raises=None):
        self.files, self.raises, self.asked = files, raises, []

    def pull_request_files(self, token, repo, number, **kw):
        self.asked.append(dict(token=token, repo=repo, number=number, **kw))
        if self.raises is not None:
            raise self.raises
        return tuple(self.files)


def _write(model, *, lang="en", target=_TARGET, gh=None, title=_C16["title"]):
    gh = gh or _Gh()
    return change_sentence.write(model, token="tok", target=target, lang=lang, title=title, gh=gh), gh


#: What the stage sends: the diary's own user message for an EMPTY description, whatever the pull request's description says.
def _sent(**over) -> str:
    want = dict(lang="en", title=_C16["title"], files=_FILES, n_files=_C16["n_files"], additions=_C16["additions"],
                deletions=_C16["deletions"])
    return ds.user_text(**{**want, **over}, body="")


def _too_many_words(**over):
    return Said(json.dumps({"summary": " ".join(["word"] * (ds.MAX_WORDS + 1)), "kind": "fix"}), 2444, 80, **over)


# --- the request is the diary's -------------------------------------------------------------------------------------------

def test_a_valid_summary_is_the_sentence_with_the_mapped_type_word_and_the_request_is_the_diarys():
    model = _Model(e3("c16", "en"))
    stage, gh = _write(model)
    said = json.loads(e3("c16", "en").text)
    assert stage.written.text == said["summary"] and stage.written.why_not is None
    assert (said["kind"], stage.written.kind) == ("fix", "bugfix")
    # THE REQUEST: E3's user message (the golden, its parts made up) with its description taken out, the diary's system prompt, its model, no
    # thinking, its token ceiling. The golden is E3's, sent WITH the description, so what is held to it is everything but that.
    assert _C16["body"] in _C16["user_text_en"] and _C16["body"] not in model.calls[0]["user"]
    assert [(c["system"], c["user"], c["model"], c["think"], c["max_tokens"]) for c in model.calls] == [
        (ds.system_text("en"), _C16["user_text_en"].replace(_C16["body"], ""), diary.SUMMARY_MODEL, False, ds.MAX_TOKENS)]
    # AND THE WHOLE PULL REQUEST'S FILES, bounded by the diary's own read limit.
    assert gh.asked == [dict(token="tok", repo="acme/widgets", number=12, limit=ds.FILES_READ)]


def test_the_inputs_that_travel_are_the_title_the_files_and_the_excerpt_and_never_the_description():
    """THE AUTHOR'S FRAMING IS NOT DIFFOX'S FINDING: measured blind on 147 sentences, the description brought 9 author claims
    against 4 without it (the module's header). The sentinel sits in the target's own `body`, where the webhook put it."""
    sentinel = "DESC-SENTINEL-7f3"
    model = _Model(e3("c16", "en"))
    _write(model, target=replace(_TARGET, body=f"{sentinel}\n{_C16['body']}\n{sentinel}"))
    sent = model.calls[0]["user"]
    # POSITIVE CONTROL: the title, the files and the excerpt are in it, so the sentinel's absence is not an empty request.
    assert _C16["title"] in sent
    assert all(f.filename in sent for f in _FILES), "the file list"
    assert ds.excerpt_of(_FILES, _C16["n_files"]) and ds.excerpt_of(_FILES, _C16["n_files"]) in sent, "the excerpt"
    assert sentinel not in sent and _C16["body"][:200] not in sent
    assert sent == _sent()


@pytest.mark.parametrize("lang", sorted(ds.LANGUAGE_IN_ENGLISH))
def test_the_language_is_the_installations_in_the_prompt_and_the_reply_is_judged_by_it(lang):
    """E3's replies exist for English and Turkish; for the others the stage's language rule is what refuses an English
    reply, so the line never stands under a heading it was not written for."""
    model = _Model(e3("c16", "tr")) if lang == "tr" else _Model(*[e3("c16", "en")] * diary.SUMMARY_CALLS)
    stage, _ = _write(model, lang=lang)
    assert model.calls[0]["system"] == ds.system_text(lang)
    assert f"Language: {ds.LANGUAGE_IN_ENGLISH[lang]}" in model.calls[0]["user"]
    if lang == "en":
        assert stage.written.text is not None
    elif lang == "tr":
        assert stage.written.text == json.loads(e3("c16", "tr").text)["summary"]
    else:
        assert stage.written.text is None and stage.written.why_not == "invalid", "an English reply to another language"
        assert stage.written.reasons == ("language", "language")


def test_the_counts_are_the_payloads_and_the_reads_where_the_payload_has_none():
    """A follow-up's or a mention's target has no counts, and a missing count is never read as zero: the read's own are
    used, as the diary job resolves them."""
    bare = replace(_TARGET, changed_files=None, additions=None, deletions=None)
    model = _Model(e3("c16", "en"))
    _write(model, target=bare)
    want = _sent(n_files=len(_FILES), additions=sum(f.additions for f in _FILES), deletions=sum(f.deletions for f in _FILES))
    assert model.calls[0]["user"] == want
    zero = _Model(e3("c16", "en"))
    _write(zero, target=replace(_TARGET, changed_files=0, additions=0, deletions=0))
    assert "Files changed (0 files, +0 -0)" in zero.calls[0]["user"], "the control: a real zero is read as one"
    assert "Files changed (0 files" not in model.calls[0]["user"]


def test_a_pull_request_with_no_description_gets_the_same_sentence_request():
    """The measured case: a pull request whose author wrote nothing, and every other one, are asked the same way."""
    model = _Model(e3("c16", "en"))
    stage, _ = _write(model, target=replace(_TARGET, body=None))
    assert stage.written.text is not None
    assert f"Description (may be empty, may be cut at {ds.BODY_CHARS:,} characters):\n\n\nFiles changed" in model.calls[0]["user"]


# --- the retry ------------------------------------------------------------------------------------------------------------

def test_an_over_long_reply_then_a_valid_one_is_one_retry_and_the_retry_wins():
    script = (_too_many_words(), e3("c16", "en"))
    assert diary.SUMMARY_CALLS >= len(script), "the premise: a change is asked at least twice"
    model = _Model(*script)
    stage, _ = _write(model)
    assert len(model.calls) == len(script)
    assert stage.written.text == json.loads(e3("c16", "en").text)["summary"] and stage.written.why_not is None
    assert (stage.written.attempted, stage.written.calls) == (True, len(script))
    assert stage.written.reasons == ("words",), "the first reply's violation is on the record, the second's text is not"
    assert stage.written.dollars == pytest.approx(model.rows[0]["cost"] + model.rows[1]["cost"])
    assert len(stage.rows) == len(script)


def test_two_unusable_replies_are_no_sentence_and_the_reasons_say_why():
    model = _Model(_too_many_words(), *[Said("not json at all", 2444, 10)] * (diary.SUMMARY_CALLS - 1))
    stage, _ = _write(model)
    assert len(model.calls) == diary.SUMMARY_CALLS
    assert (stage.written.text, stage.written.kind, stage.written.why_not) == (None, None, "invalid")
    assert stage.written.reasons == ("words", "not_json"), "the first two the stage gave"
    assert (stage.written.attempted, stage.written.calls) == (True, diary.SUMMARY_CALLS)
    assert stage.written.dollars == pytest.approx(sum(row["cost"] for row in model.rows)), "every call was paid for"
    assert change_line.decide({"summary": "Engine's.", "change_type": "bugfix"}, this=change_line.Round(None, True),
                              changed=200, code=stage.written).basis is None, "and the line is the engine's"


def test_a_sentence_the_line_could_not_print_is_unusable_and_is_not_retried():
    """`parse` accepts up to thirty words, which can still be over the line's own limit (`CHANGE_SENTENCE_MAX`)."""
    long_words = " ".join(["x" * 20] * 21)
    assert len(long_words.split()) <= ds.MAX_WORDS and len(long_words) > change_line.CHANGE_SENTENCE_MAX
    model = _Model(Said(json.dumps({"summary": long_words, "kind": "fix"}), 2444, 80), e3("c16", "en"))
    stage, _ = _write(model)
    assert (stage.written.text, stage.written.why_not, stage.written.reasons) == (None, "unusable", ("unusable",))
    assert len(model.calls) == 1, "a reply the parser accepted is not asked again"


# --- failures: nothing raised, the reason recorded, the cost where it was paid ---------------------------------------------

@pytest.mark.parametrize("name", list(_refusals()))
def test_an_organisation_refusal_is_a_fallback_and_nothing_is_raised_or_billed(name):
    model = _Model(_refusals()[name], e3("c16", "en"))
    stage, _ = _write(model)
    assert (stage.written.text, stage.written.why_not) == (None, "organisation")
    assert len(model.calls) == 1, "not retried: the reader is waiting and the refusal lasts"
    assert (stage.written.attempted, stage.written.calls, stage.written.dollars) == (False, None, None)


@pytest.mark.parametrize("name", list(_transient()))
def test_a_failure_before_the_stream_opened_is_a_fallback_without_a_retry(name):
    model = _Model(_transient()[name], e3("c16", "en"))
    stage, _ = _write(model)
    assert (stage.written.text, stage.written.why_not) == (None, "transient")
    assert len(model.calls) == 1
    assert (stage.written.attempted, stage.written.calls, stage.written.dollars) == (False, None, None)


def test_a_malformed_request_is_refused_and_not_retried():
    model = _Model(_vendor(400, "invalid_request_error", "messages: text content blocks must be non-empty"),
                   e3("c16", "en"))
    stage, _ = _write(model)
    assert (stage.written.why_not, len(model.calls)) == ("refused", 1)


def test_a_stream_that_died_after_it_opened_is_a_call_that_was_made_and_cannot_be_priced():
    """It may have been billed, so it counts, it is retried like an unusable reply, and the price is `None` — an unmeasured
    call is not a free one."""
    script = (Died(anthropic.APIConnectionError(request=_REQUEST), opened=True), e3("c16", "en"))
    assert diary.SUMMARY_CALLS >= len(script), "the premise: a change is asked at least twice"
    model = _Model(*script)
    stage, _ = _write(model)
    assert stage.written.text is not None and len(model.calls) == len(script)
    assert (stage.written.attempted, stage.written.calls, stage.written.dollars) == (True, len(script), None)
    assert stage.written.reasons == ("APIConnectionError",)
    both = _Model(Died(anthropic.APIConnectionError(request=_REQUEST), opened=True),
                  *[Died(anthropic.APITimeoutError(request=_REQUEST), opened=True)] * (diary.SUMMARY_CALLS - 1))
    ended, _ = _write(both)
    assert (ended.written.why_not, ended.written.calls, ended.written.dollars) == ("invalid", diary.SUMMARY_CALLS, None)
    assert ended.written.reasons == ("APIConnectionError", "APITimeoutError")


def test_an_error_that_is_nobodys_to_classify_is_died_with_its_class_and_never_raised():
    stage, _ = _write(_Model(RuntimeError("the vendor's words, which are never kept")))
    assert (stage.written.text, stage.written.why_not, stage.written.reasons) == (None, "died", ("RuntimeError",))
    assert "vendor" not in repr(stage)


def test_a_priced_call_is_priced_by_the_rows_it_made():
    model = _Model(e3("c16", "en"))
    stage, _ = _write(model)
    assert stage.written.dollars == pytest.approx(e3_cost("c16", "en"), rel=0.05), "E3 recorded what this call cost"
    assert stage.written.calls == 1 and stage.written.seconds is not None and stage.written.seconds >= 0
    assert [dict(r) for r in stage.rows] == [dict(r) for r in model.rows], "the rows that reach `llm_calls`"


def test_the_rows_are_one_for_each_attempt_the_client_wrote_a_row_for_which_is_not_the_calls_counted():
    """WHAT `Stage.rows` SAYS IT HOLDS. An attempt refused before its stream opened is a row at cost 0.0 and is no call; one whose
    stream opened and was lost is a row with no figures and IS a call; a client that wrote no row leaves none; and a stage that asked
    nothing has no row. The rows are what reaches `llm_calls`, the calls are what the bill counts, and they are not one number."""
    refused, _ = _write(_Model(_refusals()["credit balance 400"], e3("c16", "en")))
    assert (len(refused.rows), refused.rows[0]["outcome"], refused.rows[0]["cost"]) == (1, "error", 0.0)
    assert (refused.written.calls, refused.written.attempted) == (None, False), "a row, and no call"

    script = (Died(anthropic.APIConnectionError(request=_REQUEST), opened=True), e3("c16", "en"))
    lost, _ = _write(_Model(*script))
    assert [row["cost"] is None for row in lost.rows] == [True, False], "the lost stream's row has no figures, the answer's has"
    assert lost.written.calls == len(lost.rows) == len(script), "both attempts are calls"

    class _NoLedger:
        """A client that answers and writes no row at all."""

        def __init__(self):
            self.usage: list = []

        def complete_text(self, **kw):
            return e3("c16", "en").text

    silent, _ = _write(_NoLedger())
    assert (silent.rows, silent.written.calls, silent.written.dollars) == ((), 1, None), "a call with no row, and unpriced"

    nothing, gh = _write(_Model(e3("c16", "en")), gh=_Gh(()))
    assert gh.asked and (nothing.rows, nothing.written.calls) == ((), None), "nothing to read: nothing asked, no row"


# --- no call when there is nothing to read ----------------------------------------------------------------------------------

@pytest.mark.parametrize("files,why", [((), "no_files"),
                                       (tuple(replace(f, patch=None) for f in _FILES), "no_patch")])
def test_nothing_to_read_makes_no_call_and_every_figure_is_none(files, why):
    model = _Model(e3("c16", "en"))
    stage, gh = _write(model, gh=_Gh(files))
    assert model.calls == [] and gh.asked, "GitHub was asked and the model was not"
    assert (stage.written.why_not, stage.written.attempted, stage.written.calls, stage.written.dollars) == (why, False, None, None)
    assert stage.rows == ()
    assert _write(_Model(e3("c16", "en")))[0].written.text is not None, "the control: the fixture qualifies"


@pytest.mark.parametrize("raised,why", [
    (github.GitHubError("GET pull request files answered something other than a list", status=404), "github_404"),
    (github.RateLimited("slow down", status=403, retry_after_s=41), "github_403"),
    (github.GitHubError("no status"), "github_error"),
])
def test_a_github_refusal_is_a_fallback_by_its_status_and_the_model_is_not_asked(raised, why):
    model = _Model(e3("c16", "en"))
    stage, _ = _write(model, gh=_Gh(raises=raised))
    assert model.calls == [] and (stage.written.text, stage.written.why_not) == (None, why)


# --- no prose is kept ---------------------------------------------------------------------------------------------------------

def test_nothing_of_the_title_or_the_diff_is_in_what_the_stage_returns():
    body_sentinel, diff_sentinel = "TITLE-SENTINEL-7f3a", "DIFF-SENTINEL-91c2"
    patched = (replace(_FILES[0], patch=_FILES[0].patch + f"\n+# {diff_sentinel}"), *_FILES[1:])
    script = (_too_many_words(), e3("c16", "en"))
    model = _Model(*script)
    stage, _ = _write(model, title=_C16["title"] + " " + body_sentinel, gh=_Gh(patched))
    # POSITIVE CONTROL: both were in the request, on both attempts.
    assert all(body_sentinel in c["user"] and diff_sentinel in c["user"] for c in model.calls) and len(model.calls) == len(script)
    kept = repr(stage.written) + repr(stage.rows)
    assert body_sentinel not in kept and diff_sentinel not in kept
    assert not any(isinstance(v, str) and (body_sentinel in v or diff_sentinel in v) for r in stage.rows for v in r.values())


# --- what the review's pull request supplies --------------------------------------------------------------------------------

def test_the_title_is_the_payloads_a_missing_one_says_so_and_the_description_is_not_asked_for():
    assert change_sentence.inputs_of(_TARGET) == (_C16["title"], None)
    for title in (None, "", "   ", 3):
        assert change_sentence.inputs_of(replace(_TARGET, title=title)) == (None, "no_title"), title
    # THE DESCRIPTION IS NOT READ, so none of its shapes changes the answer: absent, empty, and no text at all.
    for body in (None, "", 7):
        assert change_sentence.inputs_of(replace(_TARGET, body=body)) == (_C16["title"], None), body


#: The two words only the HANDLER writes into `FromCode.why_not` (`handler._start_change_sentence`, `_settle_change_sentence`): no
#: function of the stage can end with them, so the handler's own tests hold them to the vocabulary where they are written.
_THE_HANDLERS = {"no_client", "late"}


def _endings_of_write() -> "dict[str, str | None]":
    """`write`'s `why_not` for every way it can end, one real run each: the name is only for a failure to say which."""
    unprintable = " ".join(["x" * 20] * 21)
    runs = {
        "a usable reply": _write(_Model(e3("c16", "en"))),
        "no files": _write(_Model(), gh=_Gh(())),
        "no patch": _write(_Model(), gh=_Gh(tuple(replace(f, patch=None) for f in _FILES))),
        "github 404": _write(_Model(), gh=_Gh(raises=github.GitHubError("not found", status=404))),
        "github rate limit": _write(_Model(), gh=_Gh(raises=github.RateLimited("slow down", status=403, retry_after_s=41))),
        "github with no status": _write(_Model(), gh=_Gh(raises=github.GitHubError("no status"))),
        "a malformed request": _write(_Model(_vendor(400, "invalid_request_error", "messages: text content blocks must be non-empty"))),
        "unusable replies": _write(_Model(_too_many_words(), *[Said("not json", 2444, 10)] * (diary.SUMMARY_CALLS - 1))),
        "a sentence the line cannot print": _write(_Model(Said(json.dumps({"summary": unprintable, "kind": "fix"}), 2444, 80))),
        "an error nobody classifies": _write(_Model(RuntimeError("the vendor's words, which are never kept"))),
        "streams lost after they opened": _write(_Model(*[Died(anthropic.APIConnectionError(request=_REQUEST), opened=True)
                                                          for _ in range(diary.SUMMARY_CALLS)])),
    }
    runs.update({f"refused: {name}": _write(_Model(step)) for name, step in _refusals().items()})
    runs.update({f"before the stream opened: {name}": _write(_Model(step)) for name, step in _transient().items()})
    return {name: stage.written.why_not for name, (stage, _gh) in runs.items()}


def _endings_of_inputs() -> "dict[str, str | None]":
    """`inputs_of`'s second value for every way it can end."""
    ends = {"a pull request with a title": change_sentence.inputs_of(_TARGET),
            "no title": change_sentence.inputs_of(replace(_TARGET, title="")),
            "no description": change_sentence.inputs_of(replace(_TARGET, body=None))}
    return {f"inputs: {name}": why for name, (_title, why) in ends.items()}


def test_the_why_not_vocabulary_is_closed_and_is_what_the_stage_and_its_inputs_emit():
    """THE RECORD AND THE JOURNAL CARRY THESE WORDS AND NOTHING A PULL REQUEST OR A REPLY WROTE, and `WHY_NOT` is where they are
    said — which nothing in `src` reads, so this is where it is held. Every ending of `write` and of `inputs_of` is run for real:
    every word one ends with is in the vocabulary (or is the status GitHub answered, and nothing it said), and every word of
    the vocabulary the handler does not write is one that some ending produces, so a word nothing says is a failure too."""
    endings = {**_endings_of_write(), **_endings_of_inputs()}
    words = {why for why in endings.values() if why is not None}
    statuses = {word for word in words if word.startswith("github_")}
    # POSITIVE CONTROL: the table really reached the endings that matter — a usable reply says nothing, and the three shapes of
    # a GitHub answer were each read — so an `in`-miss below is not an enumeration that stopped early.
    assert endings["a usable reply"] is None and endings["inputs: a pull request with a title"] is None
    assert statuses == {"github_404", "github_403", "github_error"}, statuses
    assert all(re.fullmatch(r"github_(\d{3}|error)", word) for word in statuses), "the status and no text of GitHub's"
    assert words - statuses <= set(change_sentence.WHY_NOT), sorted(words - statuses - set(change_sentence.WHY_NOT))
    assert set(change_sentence.WHY_NOT) - _THE_HANDLERS == words - statuses, (
        "a word of the vocabulary no ending produces", sorted(set(change_sentence.WHY_NOT) - _THE_HANDLERS - words))
    assert _THE_HANDLERS <= set(change_sentence.WHY_NOT), "and the handler's own two are in it"


# --- the shared ask: `diary_summary_job.attempts` ------------------------------------------------------------------------------

def test_the_ask_is_lazy_ends_itself_after_a_usable_reply_and_counts_what_a_change_already_had():
    model = _Model(_too_many_words(), e3("c16", "en"), e3("c16", "en"))
    user = ds.user_text(lang="en", title="t", body="", files=_FILES, n_files=2, additions=1, deletions=1)
    made = job.attempts(model, "en", user)
    assert model.calls == [], "no call until the caller asks for one"
    first = next(made)
    assert (first.number, first.usable, first.reply.violation, len(model.calls)) == (1, False, "words", 1)
    second = next(made)
    assert (second.number, second.usable, len(model.calls)) == (2, True, 2), "the ordinal: the second attempt, the second call"
    assert list(made) == [] and len(model.calls) == second.number, "a usable reply ends it: the third scripted answer is never asked for"
    # A USABLE FIRST REPLY ENDS IT BY ITSELF, WHOEVER ITERATES: drained to the end, the second scripted answer is never asked for.
    drained = _Model(e3("c16", "en"), e3("c16", "en"))
    assert [a.number for a in job.attempts(drained, "en", user)] == [1] and len(drained.calls) == 1
    # THE CHANGE ALREADY HAD ONE CALL: one is left, and a change that had them all has none.
    one = _Model(e3("c16", "en"), e3("c16", "en"))
    assert [a.number for a in job.attempts(one, "en", user, sent=diary.SUMMARY_CALLS - 1)] == [diary.SUMMARY_CALLS]
    assert len(one.calls) == 1
    none = _Model()
    assert list(job.attempts(none, "en", user, sent=diary.SUMMARY_CALLS)) == [] and none.calls == []


def test_a_failed_call_is_classified_and_carries_its_row_and_no_reply():
    model = _Model(_refusals()["credit balance 400"])
    (call,) = list(job.attempts(model, "en", "u"))[:1]
    assert (call.kind, call.reply, call.usable) == ("organisation", None, False)
    assert call.error is not None and call.row is not None and call.figures["cost_usd"] == 0.0
    assert model.usage == [], "the client's own ledger is trimmed, so the row travels on the attempt"
