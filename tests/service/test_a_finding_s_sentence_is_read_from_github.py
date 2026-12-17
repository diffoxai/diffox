"""A finding's sentence is read from its comment on GitHub, live, and kept nowhere (the panels' design of 2026-11-14,
decision 1; slices 4 and 5, rest A).

ONE `POST /graphql` FOR A PAGE OF FINDINGS, AS THE PERSON READING: `github.finding_sentences` lists the review threads of
every pull request the page's findings were posted on — each repository's owner and name a GraphQL variable, as
`github.pull_titles` asks — and reads each finding's sentence off the first comment of the thread its `comment_id` heads,
through `addressed.finding_text`. THREE WAYS A FINDING HAS NO SENTENCE, each keeping its file and line as its first line:
it has no `comment_id` (from before inline comments: it is not even asked about), GitHub did not answer for it (not listed,
or the read failed — then `None`, which the card says once), or its body does not read as a finding's comment. And what is
read is written NOWHERE: no row, no file, no log line.

THE BODIES ARE IN THE PRODUCT'S OWN FORM: `earlier_finding_comments.json` holds made-up comments written exactly as diffox
posts them and GitHub answers for them, and the cast's comments are written by `inline.finding_comment`.
"""
from __future__ import annotations

import json
import pathlib

import pytest

from diffox.service import addressed, github
from tests.service import proto_seed

pytestmark = pytest.mark.usefixtures("_database_gate")

#: Made-up comments in the form diffox posts them, each field as GitHub answers `GET /pulls/<n>/comments`.
_COMMENTS = json.loads((pathlib.Path(__file__).parent / "earlier_finding_comments.json").read_text(encoding="utf-8"))


def _posted(n: int) -> dict:
    return _COMMENTS["third_round"][n]


def _answering(threads: dict, calls: list):
    """GitHub answering a sentence query from `threads`: `{(repo, pr): {comment id: body}}`, counting every call."""
    def stub(method, path, *, token, body=None, accept=None, timeout=None):
        calls.append((method, path, body, timeout))
        assert (method, path) == ("POST", "/graphql"), (method, path)
        return 200, proto_seed.threads_answer(body, threads)
    return stub


def test_one_call_reads_every_finding_of_a_page_across_its_pull_requests():
    """THREE FINDINGS ON TWO PULL REQUESTS, ONE REQUEST, and the sentence each comment opens with — read by the product's
    own reader of a comment (`addressed.finding_text`) off bodies GitHub returned for diffox's comments."""
    a, b, c = _posted(0), _posted(1), _posted(2)
    threads = {("acme/api", 7): {a["id"]: a["body"], b["id"]: b["body"]}, ("acme/web", 9): {c["id"]: c["body"]}}
    calls: list = []
    got = github.finding_sentences("ghu_tok", [("acme/api", 7, a["id"]), ("acme/web", 9, c["id"]), ("acme/api", 7, b["id"])],
                                   read=addressed.finding_text, request=_answering(threads, calls))
    assert len(calls) == 1
    want = {x["id"]: addressed.finding_text(x["body"]) for x in (a, b, c)}
    assert all(want.values()), "fixture: each posted body reads as a finding's comment"
    assert got == want
    query, variables = calls[0][2]["query"], calls[0][2]["variables"]
    assert "acme" not in query and sorted(variables.values()) == ["acme", "acme", "api", "web"], \
        "the repository's owner and name travel as variables, never as query text"
    assert calls[0][3] == github.PULL_TITLE_TIMEOUT_S, "the page's read waits the titles' wait"


def test_a_comment_is_matched_on_its_own_pull_request_only():
    """A COMMENT ID LISTED ON ANOTHER PULL REQUEST is not this finding's comment, even when that other pull request is asked
    in the same read: the answer is read per pull request. Here #8 lists both comments; the finding on #7 has none."""
    a, b = _posted(0), _posted(1)
    calls: list = []
    got = github.finding_sentences("ghu_tok", [("acme/api", 7, a["id"]), ("acme/api", 8, b["id"])],
                                   read=addressed.finding_text,
                                   request=_answering({("acme/api", 8): {a["id"]: a["body"], b["id"]: b["body"]}}, calls))
    assert len(calls) == 1 and sorted(pr for _r, _p, _repo, pr in proto_seed.graphql_threads(calls[0][2])) == [7, 8]
    assert got == {b["id"]: addressed.finding_text(b["body"])}, "positive control: on its own pull request it is read"


def test_a_finding_with_no_comment_is_not_asked_about():
    """NO `comment_id` — a finding from before inline comments — is no key: nothing is asked of GitHub for it, and a page
    whose findings are all such asks nothing at all."""
    calls: list = []
    stub = _answering({}, calls)
    assert github.finding_sentences("ghu_tok", [("acme/api", 7, None)], read=addressed.finding_text, request=stub) == {}
    assert calls == [], "no call for a finding with no comment"
    a = _posted(0)
    github.finding_sentences("ghu_tok", [("acme/api", 7, None), ("acme/api", 7, a["id"])], read=addressed.finding_text,
                             request=stub)
    assert len(calls) == 1, "positive control: a finding with a comment is asked about"


def test_a_comment_github_did_not_list_or_name_in_an_error_is_absent():
    """A comment the listing does not carry (deleted, past the threads one read lists) is absent, and so is every finding
    of a pull request an `errors` entry names; the others are read."""
    a, b = _posted(0), _posted(1)
    calls: list = []

    def stub(method, path, *, token, body=None, accept=None, timeout=None):
        status, answer = _answering({("acme/api", 7): {a["id"]: a["body"]}, ("acme/web", 9): {b["id"]: b["body"]}},
                                    calls)(method, path, token=token, body=body, accept=accept, timeout=timeout)
        web = next((r, p) for r, p, repo, pr in proto_seed.graphql_threads(body) if (repo, pr) == ("acme/web", 9))
        answer["errors"] = [{"type": "NOT_FOUND", "path": list(web), "message": "Could not resolve"}]
        return status, answer
    got = github.finding_sentences("ghu_tok", [("acme/api", 7, a["id"]), ("acme/api", 7, 4242), ("acme/web", 9, b["id"])],
                                   read=addressed.finding_text, request=stub)
    assert got == {a["id"]: addressed.finding_text(a["body"])}


def test_a_body_that_does_not_read_as_a_finding_is_absent():
    """A COMMENT THAT DOES NOT PARSE — the folded form `finding_text` refuses, a stranger's words — gives no sentence, so
    its finding keeps its file and line; the one beside it that does parse is read."""
    folded = _COMMENTS["folded"]
    assert addressed.finding_text(folded["body"]) is None, "fixture: the folded body does not read as a finding"
    a = _posted(0)
    calls: list = []
    got = github.finding_sentences("ghu_tok", [("acme/api", 7, a["id"]), ("acme/api", 7, folded["id"])],
                                   read=addressed.finding_text,
                                   request=_answering({("acme/api", 7): {a["id"]: a["body"], folded["id"]: folded["body"]}},
                                                      calls))
    assert got == {a["id"]: addressed.finding_text(a["body"])}


def test_github_not_answering_is_none_and_a_bug_still_raises():
    """THE WHOLE READ FAILING IS `None` — a 502, the wire, an answer with no `data` — the page's cue to say so once; a
    programming error (a test's tripwire) is raised, as the title read raises it."""
    def failing(error):
        def stub(method, path, **_kw):
            raise error
        return stub
    wanted = [("acme/api", 7, _posted(0)["id"])]
    assert github.finding_sentences("t", wanted, read=addressed.finding_text,
                                    request=failing(github.GitHubError("POST /graphql failed (502)", status=502))) is None
    assert github.finding_sentences("t", wanted, read=addressed.finding_text, request=failing(OSError("reset"))) is None
    assert github.finding_sentences("t", wanted, read=addressed.finding_text,
                                    request=lambda *a, **k: (200, {"errors": [{"message": "rate"}]})) is None
    with pytest.raises(AssertionError):
        github.finding_sentences("t", wanted, read=addressed.finding_text, request=failing(AssertionError("tripwire")))


def test_a_pull_request_past_the_budget_is_not_asked(monkeypatch):
    monkeypatch.setattr(github, "SENTENCE_PULLS_PER_CALL", 1)
    a, b = _posted(0), _posted(1)
    calls: list = []
    got = github.finding_sentences("t", [("acme/api", 7, a["id"]), ("acme/web", 9, b["id"])], read=addressed.finding_text,
                                   request=_answering({("acme/api", 7): {a["id"]: a["body"]},
                                                       ("acme/web", 9): {b["id"]: b["body"]}}, calls))
    assert got == {a["id"]: addressed.finding_text(a["body"])} and len(calls) == 1
    assert [repo for _r, _p, repo, _pr in proto_seed.graphql_threads(calls[0][2])] == ["acme/api"]


# ---- on the page: İncelemeler's detail ------------------------------------------------------------------------------
