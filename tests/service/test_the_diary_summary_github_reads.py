"""The three GitHub reads the diary's one-sentence summary needs (P2 plan, Task 2): a pull request's live body, its
files with patches, and a commit's message and patches.

WHERE THE FIXTURES CAME FROM. Every `diary_rest_pull*.json` and `diary_rest_commit_patch.json` beside this file is MADE
UP IN THE SHAPE OF A REAL ANSWER: each was read once, whole, read-only on 2026-11-03 with `gh api …` against public
repositories, and then every login, name, title, body, sha, id, url and project word in it was replaced by a made-up one,
the same recorded value by the same made-up value in every file. Every patch is made-up code in the recorded patch's
shape: its hunk headers, its line markers and each line's length are kept, so a cut lands where it landed. Counts,
statuses and times were kept. (`diary_rest_commit.json`, in the other diary test, has no patches and cannot stand in for
these.)

  diary_rest_pull.json          `GET /repos/centrekit/kbus/pulls/2357`: a merged pull request with a body.
  diary_rest_pull_files.json    `GET /repos/centrekit/kbus/pulls/2357/files?per_page=100&page=1`: a short page, every
                                file with a patch. A JSON LIST, as GitHub sends it.
  diary_rest_pull_files_93.json `GET /repos/TaskHeron/bramle/pulls/141/files?per_page=100&page=1`: a short page too,
                                the biggest one captured; `test_the_biggest_page_is_read_whole_in_one_call` reads it.
  diary_rest_commit_patch.json  `GET /repos/centrekit/kbus/commits/<2357's merge_commit_sha>`: the commit with its
                                `files[].patch` and `commit.message`. The commit author is a placeholder, in
                                `commit.author` and in the author line of `commit.verification.payload`, and the
                                signature is made-up base64 in the shape of one: it signs nothing.
  diary_rest_pull_files_patchless.json
                                `GET /repos/pell/notebark/pulls/1295/files?per_page=100&page=1`: a page with a binary
                                file (`ile.jpg`), which GitHub lists WITHOUT a `patch` key. None of the others has one.

The helpers ask GitHub with the INSTALLATION token. `/pulls/{n}` is already read that way by `pulls._pull` and
`github.pull_title`, and `/commits/{sha}` by `github.commit_stats`; `/pulls/{n}/files` is new and needs the same
"Pull requests: read" the first one does.

No expected value below is typed from a fixture. Two things are made here and named where they are made: `_full_page`
repeats a file entry to a hundred (GitHub's page size is the thing under test and no captured page is full), and the
null body is the pull request's answer with its `body` set to `None`.
"""
from __future__ import annotations

import json
import pathlib
import urllib.request

import pytest

from diffox.service import diary, github

_HERE = pathlib.Path(__file__).parent


def _load(name):
    return json.loads((_HERE / name).read_text())


PULL = _load("diary_rest_pull.json")
FILES = _load("diary_rest_pull_files.json")
FILES_93 = _load("diary_rest_pull_files_93.json")
COMMIT = _load("diary_rest_commit_patch.json")
PATCHLESS = _load("diary_rest_pull_files_patchless.json")

_PAGE = github.REPO_PER_PAGE


class _Fake:
    """A `request` stand-in answering `(200, body)` in order, repeating the last; a body given as `(status, body)`
    answers that status. List endpoints are answered in the shape the real `request` returns: `{"items": [...]}`."""

    def __init__(self):
        self.calls = 0
        self.paths = []

    def answering(self, *bodies):
        def request(method, path, *, token, body=None, **kw):
            answer = bodies[min(self.calls, len(bodies) - 1)]
            self.calls += 1
            self.paths.append((method, path))
            return answer if isinstance(answer, tuple) else (200, answer)
        return request

    def raising(self, exc):
        def request(method, path, *, token, body=None, **kw):
            self.calls += 1
            raise exc
        return request


@pytest.fixture()
def fake():
    return _Fake()


def _wrapped(page):
    return {"items": page}


def _full_page(n=_PAGE):
    """`n` entries made by repeating the page's files: no captured page is a hundred long."""
    return [FILES_93[i % len(FILES_93)] for i in range(n)]


# --- the fixtures can tell the cases apart ------------------------------------------------------------------------


def test_the_fixtures_can_tell_the_cases_apart():
    assert isinstance(PULL["body"], str) and PULL["body"].strip()          # a body to read, not an empty one
    assert isinstance(FILES, list) and 0 < len(FILES) < _PAGE              # a short page
    assert any("patch" in f for f in PATCHLESS) and any("patch" not in f for f in PATCHLESS)
    assert COMMIT["commit"]["message"] and all("patch" in f for f in COMMIT["files"])


# --- the body -----------------------------------------------------------------------------------------------------


def test_the_body_is_the_real_responses_body(fake):
    got = github.pull_request_body("t", "centrekit/kbus", PULL["number"], request=fake.answering(PULL))
    assert got == PULL["body"]
    assert fake.paths == [("GET", f"/repos/centrekit/kbus/pulls/{PULL['number']}")]
    # a null body is the empty string, and an empty one is not mistaken for a missing pull request
    assert github.pull_request_body("t", "centrekit/kbus", PULL["number"],
                                    request=_Fake().answering({**PULL, "body": None})) == ""
    assert github.pull_request_body("t", "centrekit/kbus", PULL["number"],
                                    request=_Fake().answering({**PULL, "body": ""})) == ""


def test_an_answer_that_is_not_a_pull_request_is_not_an_empty_body(fake):
    with pytest.raises(github.GitHubError):
        github.pull_request_body("t", "centrekit/kbus", 1, request=fake.answering({}))


# --- the files ----------------------------------------------------------------------------------------------------


def test_files_carry_the_real_fields_and_a_file_without_a_patch_has_none(fake):
    got = github.pull_request_files("t", "pell/notebark", 1, request=fake.answering(_wrapped(PATCHLESS)))
    assert len(got) == len(PATCHLESS)
    assert all(isinstance(f, diary.ChangedFile) for f in got)
    for real, read in zip(PATCHLESS, got):
        assert (read.filename, read.status, read.additions, read.deletions) == (
            real["filename"], real["status"], real["additions"], real["deletions"])
        assert read.patch == (real["patch"] if "patch" in real else None)
    assert [f.patch is None for f in got] == ["patch" not in f for f in PATCHLESS]
    assert any(f.patch is None for f in got) and any(f.patch for f in got)    # both kinds were read
    assert fake.paths == [("GET", f"/repos/pell/notebark/pulls/1/files?per_page={_PAGE}&page=1")]


def test_the_biggest_page_is_read_whole_in_one_call(fake):
    got = github.pull_request_files("t", "TaskHeron/bramle", 141, request=fake.answering(_wrapped(FILES_93)))
    assert [f.filename for f in got] == [f["filename"] for f in FILES_93]
    assert fake.calls == 1 and len(FILES_93) < _PAGE                        # a short page ends the read


def test_files_are_read_a_hundred_to_a_page_and_stop_at_the_limit():
    three = _Fake()
    got = github.pull_request_files("t", "o/r", 7, limit=3 * _PAGE,
                                    request=three.answering(*[_wrapped(_full_page())] * 4))
    assert three.calls == 3 and len(got) == 3 * _PAGE
    assert [p for _, p in three.paths] == [f"/repos/o/r/pulls/7/files?per_page={_PAGE}&page={n}" for n in (1, 2, 3)]
    cut = _Fake()
    got = github.pull_request_files("t", "o/r", 7, limit=250, request=cut.answering(*[_wrapped(_full_page())] * 4))
    assert len(got) == 250 and cut.calls == 3
    short = _Fake()
    got = github.pull_request_files("t", "o/r", 7, request=short.answering(_wrapped(FILES)))
    assert len(got) == len(FILES) and short.calls == 1                      # a short page is the last page


def test_a_limit_that_is_not_a_positive_whole_number_is_refused_before_any_request():
    for limit in (0, -1, -300, True, 1.5):
        fake = _Fake()
        with pytest.raises(ValueError):
            github.pull_request_files("t", "o/r", 7, limit=limit, request=fake.answering(_wrapped(FILES)))
        assert fake.calls == 0, limit
    assert len(github.pull_request_files("t", "o/r", 7, limit=1, request=_Fake().answering(_wrapped(FILES)))) == 1   # the control


def test_an_entry_past_the_limit_is_cut_before_it_is_read_and_cannot_raise():
    whole = FILES[0]
    page = [whole, whole, whole, "not an object", {**whole, "additions": None}]
    got = github.pull_request_files("t", "o/r", 7, limit=3, request=_Fake().answering(_wrapped(page)))
    assert len(got) == 3
    with pytest.raises(github.GitHubError):   # the control: the same page, with room for the broken entry, is refused
        github.pull_request_files("t", "o/r", 7, limit=4, request=_Fake().answering(_wrapped(page)))


def test_a_full_last_page_is_followed_by_an_empty_one_and_that_ends_it():
    fake = _Fake()
    got = github.pull_request_files("t", "o/r", 7, request=fake.answering(_wrapped(_full_page()), _wrapped([])))
    assert len(got) == _PAGE and fake.calls == 2


def test_an_entry_that_is_not_a_whole_file_is_refused_not_dropped(fake):
    whole = FILES[0]
    for broken in ({**whole, "additions": None}, {**whole, "filename": ""}, {k: v for k, v in whole.items() if k != "status"},
                   {**whole, "patch": 5}, "not an object"):
        with pytest.raises(github.GitHubError):
            github.pull_request_files("t", "o/r", 7, request=_Fake().answering(_wrapped([whole, broken])))
    assert len(github.pull_request_files("t", "o/r", 7, request=fake.answering(_wrapped([whole])))) == 1   # the control


# --- the commit ---------------------------------------------------------------------------------------------------


def test_the_commit_text_is_its_message_and_files(fake):
    got = github.commit_text("t", "centrekit/kbus", COMMIT["sha"], request=fake.answering(COMMIT))
    assert isinstance(got, github.CommitText)
    assert got.message == COMMIT["commit"]["message"]
    assert [(f.filename, f.status, f.additions, f.deletions, f.patch) for f in got.files] == [
        (f["filename"], f["status"], f["additions"], f["deletions"], f["patch"]) for f in COMMIT["files"]]
    assert fake.paths == [("GET", f"/repos/centrekit/kbus/commits/{COMMIT['sha']}")]


def test_a_commit_without_a_message_or_files_is_an_error(fake):
    for broken in ({k: v for k, v in COMMIT.items() if k != "files"}, {**COMMIT, "commit": {}}):
        with pytest.raises(github.GitHubError):
            github.commit_text("t", "centrekit/kbus", COMMIT["sha"], request=_Fake().answering(broken))


# --- the shape of the real `request` ------------------------------------------------------------------------------


class _Response:
    """What `urllib.request.urlopen` hands `github.request`: a context manager with `read`, `status`, `headers`."""

    def __init__(self, raw):
        self._raw = raw
        self.status = 200
        self.headers = {}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return self._raw


def test_a_list_response_arrives_wrapped_in_items(monkeypatch):
    raw = (_HERE / "diary_rest_pull_files.json").read_bytes()
    assert json.loads(raw) == FILES and isinstance(FILES, list)             # GitHub's own bytes ARE a bare list
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=None: _Response(raw))
    status, body = github.request("GET", "/repos/centrekit/kbus/pulls/2357/files?per_page=100&page=1", token="t")
    assert status == 200 and set(body) == {"items"} and body["items"] == FILES
    # and the reader fed by the REAL parsing path reads the same files as the stub's shape does
    through = github.pull_request_files("t", "centrekit/kbus", 2357)
    assert [f.filename for f in through] == [f["filename"] for f in FILES]


def test_an_object_response_arrives_as_itself(monkeypatch):
    raw = (_HERE / "diary_rest_pull.json").read_bytes()
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=None: _Response(raw))
    assert github.pull_request_body("t", "centrekit/kbus", PULL["number"]) == PULL["body"]


# --- what the readers raise ---------------------------------------------------------------------------------------


def _readers():
    return {
        "body": lambda request: github.pull_request_body("t", "o/r", 7, request=request),
        "files": lambda request: github.pull_request_files("t", "o/r", 7, request=request),
        "commit": lambda request: github.commit_text("t", "o/r", "abc123", request=request),
    }


@pytest.mark.parametrize("which", ["body", "files", "commit"])
def test_a_missing_pull_request_is_a_GitHubError_with_its_status(which):
    refused = github.GitHubError("GET failed (404)", status=404)
    with pytest.raises(github.GitHubError) as raised:
        _readers()[which](_Fake().raising(refused))
    assert raised.value.status == 404 and not isinstance(raised.value, github.RateLimited)
    with pytest.raises(github.GitHubError) as odd:                           # a non-200 that did not raise
        _readers()[which](_Fake().answering((410, {})))
    assert odd.value.status == 410


@pytest.mark.parametrize("which", ["body", "files", "commit"])
def test_a_rate_limit_propagates(which, monkeypatch):
    slept = []
    monkeypatch.setattr(github.time, "sleep", lambda s: slept.append(s))
    limited = github.RateLimited("GET refused for rate reasons (403)", status=403, retry_after_s=42)
    with pytest.raises(github.RateLimited) as raised:
        _readers()[which](_Fake().raising(limited))
    assert raised.value.retry_after_s == 42 and slept == []                  # raised, never waited out


def test_a_repository_that_is_not_owner_slash_name_is_refused_before_anything_is_asked():
    for call in (lambda r: github.pull_request_body("t", "../x", 7, request=r),
                 lambda r: github.pull_request_files("t", "o/r?x=1", 7, request=r),
                 lambda r: github.commit_text("t", "nope", "abc", request=r)):
        fake = _Fake()
        with pytest.raises(ValueError):
            call(fake.answering({}))
        assert fake.calls == 0
