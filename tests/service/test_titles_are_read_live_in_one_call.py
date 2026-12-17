"""A page's pull-request titles are read live from GitHub in one call, and kept nowhere (premium panels S2, Task 5;
spec D1, Review Focus 1).

ONE `POST /graphql` PER PAGE, AS THE PERSON READING: `github.pull_titles` asks for every row of a page at once — each
pull request under its repository's alias, its owner and name as GraphQL variables and never as query text — and
answers with the titles GitHub gave. A pull request GitHub cannot or will not name (deleted, no access, a renamed
repository: a `null` in `data`, or an `errors` entry beside it) is absent and its row stands on its number alone; the
whole read failing is `None`, which is what lets a page say "could not be read" once. A test's tripwire is never
swallowed.
"""
from __future__ import annotations

import json

import pytest

from diffox.service import github
from tests.service import proto_seed

pytestmark = pytest.mark.usefixtures("_database_gate")


def _counting(answer):
    calls = []

    def stub(method, path, *, token, body=None, accept=None, timeout=None):
        calls.append((method, path))
        return answer(method, path, token=token, body=body, accept=accept, timeout=timeout)
    return stub, calls


def _titles_asked(body) -> bool:
    """Whether a `POST /graphql` is the title read — and not the page's other read, the findings' sentences
    (`github.finding_sentences`), which these stubs answer as the cast's GitHub does."""
    return not proto_seed.is_sentence_query(body)


def _aliases(body) -> dict:
    """{(repo, pr): (repository alias, pull request alias)} of one title query, read the way the stub reads it."""
    return {(repo, pr): (r, p) for r, p, repo, pr in proto_seed.graphql_pulls(body)}


def _answering_null_for(gone):
    """The cast's GitHub, except that `gone` comes back `null` — a pull request deleted, or out of this reader's reach."""
    def stub(method, path, *, token, body=None, accept=None, timeout=None):
        status, answer = proto_seed.github(method, path, token=token, body=body, accept=accept, timeout=timeout)
        if (method, path) == ("POST", "/graphql") and _titles_asked(body) and gone in _aliases(body):
            r, p = _aliases(body)[gone]
            answer["data"][r][p] = None
        return status, answer
    return stub


def _answering_an_error_for(gone):
    """`_answering_null_for(gone)`, and one GraphQL `errors` entry naming its path beside the rest of `data`."""
    nulled = _answering_null_for(gone)

    def stub(method, path, *, token, body=None, accept=None, timeout=None):
        status, answer = nulled(method, path, token=token, body=body, accept=accept, timeout=timeout)
        if (method, path) == ("POST", "/graphql") and _titles_asked(body) and gone in _aliases(body):
            r, p = _aliases(body)[gone]
            answer["errors"] = [{"type": "NOT_FOUND", "path": [r, p],
                                 "message": f"Could not resolve to a PullRequest with the number of {gone[1]}."}]
        return status, answer
    return stub


def _raising(error):
    def stub(method, path, *, token, body=None, accept=None, timeout=None):
        raise error
    return stub


def test_one_call_answers_every_row_of_a_page():
    stub, calls = _counting(proto_seed.github)
    keys = list(proto_seed.PULL_TITLES)[:7] * 2                                  # duplicates asked once
    got = github.pull_titles("t", keys, request=stub)
    assert calls == [("POST", "/graphql")] and got == {k: proto_seed.PULL_TITLES[k] for k in keys}
    assert github.pull_titles("t", [], request=stub) == {} and len(calls) == 1


def test_a_key_past_the_budget_is_not_asked(monkeypatch):
    """THE BUDGET IS ONE CALL: past `TITLES_PER_CALL` a key is not asked, and its row stands on its number. The budget
    is lowered here so the test reads the rule and not the cast's size."""
    monkeypatch.setattr(github, "TITLES_PER_CALL", 3)
    keys = list(proto_seed.PULL_TITLES)[:5]
    stub, calls = _counting(proto_seed.github)
    got = github.pull_titles("t", keys, request=stub)
    assert len(calls) == 1 and set(got) == set(keys[:3])


def test_a_partial_answer_falls_back_row_by_row():                                # Review Focus 1
    gone = list(proto_seed.PULL_TITLES)[0]
    for answer in (_answering_null_for(gone), _answering_an_error_for(gone)):   # a null, or an `errors` entry beside data
        got = github.pull_titles("t", list(proto_seed.PULL_TITLES)[:3], request=answer)
        assert got is not None and gone not in got and len(got) == 2


def test_an_errors_entry_takes_its_title_out_even_beside_one():
    """AN `errors` ENTRY NAMES WHAT GITHUB COULD NOT ANSWER, and its path is absent whatever `data` holds there."""
    keys = list(proto_seed.PULL_TITLES)[:3]
    gone = keys[1]

    def stub(method, path, *, token, body=None, accept=None, timeout=None):
        status, answer = proto_seed.github(method, path, token=token, body=body, accept=accept, timeout=timeout)
        answer["errors"] = [{"type": "FORBIDDEN", "path": list(_aliases(body)[gone]), "message": "no"}]
        return status, answer
    got = github.pull_titles("t", keys, request=stub)
    assert gone not in got and set(got) == {keys[0], keys[2]}


def test_a_failed_read_is_none_and_a_bug_still_raises():
    assert github.pull_titles("t", [("a/b", 1)], request=_raising(github.GitHubError("x", status=502))) is None
    assert github.pull_titles("t", [("a/b", 1)], request=_raising(TimeoutError("read timed out"))) is None
    assert github.pull_titles("t", [("a/b", 1)], request=lambda *a, **k: (200, {"errors": [{"message": "x"}]})) is None
    with pytest.raises(AssertionError):
        github.pull_titles("t", [("a/b", 999999)], request=proto_seed.github)      # the tripwire is not swallowed
    with pytest.raises(TypeError):
        github.pull_titles("t", [("a/b", 1)], request=_raising(TypeError("our own bug")))


def test_the_query_carries_no_owner_or_name_in_its_text():
    bodies = []

    def capture(method, path, *, token, body=None, accept=None, timeout=None):
        bodies.append(json.loads(body) if isinstance(body, (str, bytes)) else body)
        return 200, {"data": {}}
    github.pull_titles("t", [('x"){evil}/n', 1)], request=capture)
    # THE VALUES, NOT THEIR JSON: `json.dumps` writes the quote as `\"`, so a search of the dump finds nothing.
    assert 'x"){evil}' not in bodies[0]["query"] and 'x"){evil}' in bodies[0]["variables"].values()
    assert "pullRequest(number: 1)" in bodies[0]["query"], "positive control: the query was the title read"


def test_the_read_waits_the_titles_wait():
    waits = []

    def stub(method, path, *, token, body=None, accept=None, timeout=None):
        waits.append(timeout)
        return proto_seed.github(method, path, token=token, body=body, accept=accept, timeout=timeout)
    github.pull_titles("t", list(proto_seed.PULL_TITLES)[:2], request=stub)
    assert waits == [github.PULL_TITLE_TIMEOUT_S]
