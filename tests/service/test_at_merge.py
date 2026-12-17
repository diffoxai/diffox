"""What became of a finding by the time its pull request merged (`service/merged.py`).

The check reads two versions of a file from GitHub and asks whether the finding's lines
survived; nothing here reaches the network — `request` is injected, and the package's
`_no_network` fixture refuses `urlopen` anyway. The database half runs against a real
Postgres, because `at_merge`'s CHECK and "judged once" are promises Postgres keeps.
"""
from __future__ import annotations

import base64
import urllib.parse

import pytest

from diffox.service import merged, records
from diffox.service.github import GitHubError, RateLimited

pytestmark = pytest.mark.usefixtures("_database_gate")


def _b64(text: str) -> dict:
    return {"encoding": "base64", "content": base64.b64encode(text.encode("utf-8")).decode("ascii")}


def _request_for(files: dict):
    """`{(path, ref): text}`; a path absent at a ref is GitHub's 404."""
    calls: list[str] = []

    def request(method, path, *, token, **kw):
        calls.append(path)
        assert method == "GET" and token == "tok"
        rest = path.split("/contents/", 1)[1]
        file, ref = rest.split("?ref=")
        text = files.get((urllib.parse.unquote(file), ref))
        if text is None:
            raise GitHubError("not found", status=404)
        return 200, _b64(text)

    request.calls = calls
    return request


BEFORE = ["a", "b", "c", "d", "e"]


@pytest.mark.parametrize("after, line, end, verdict", [
    (["a", "B", "c", "d", "e"], 2, 2, "changed"),          # the line itself rewritten
    (["a", "b", "c", "d", "e"], 2, 3, "unchanged"),        # identical file
    (["a", "d", "e"], 2, 3, "changed"),                    # the range deleted
    (["a", "b", "x", "c", "d", "e"], 2, 3, "changed"),     # a line inserted INSIDE the range
    (["x", "a", "b", "c", "d", "e"], 2, 3, "unchanged"),   # inserted above: the lines moved, untouched
    (["a", "x", "b", "c", "d", "e"], 2, 3, "unchanged"),   # inserted JUST above the first flagged line
    (["A", "b", "c", "d", "e"], 2, 3, "unchanged"),        # the line just above rewritten, the range not
    (["a", "b", "c", "d", "e", "x"], 2, 3, "unchanged"),   # appended below
    (["a", "b", "c", "d", "E"], 2, 3, "unchanged"),        # a change elsewhere
    (["a", "b", "c", "d", "E"], 5, None, "changed"),       # end absent: the one line
])
def test_classify_asks_only_about_the_flagged_lines(after, line, end, verdict):
    assert merged.classify(BEFORE, after, line, end) == verdict


def test_a_missing_side_is_named_and_never_read_as_unchanged():
    assert merged.classify(BEFORE, None, 2, 2) == "file_gone"
    assert merged.classify(None, BEFORE, 2, 2) == "unreadable"


def test_file_at_decodes_base64_and_a_404_is_None():
    request = _request_for({("src/a b.py", "head1"): "x\ny\n"})
    assert merged.file_at("o/r", "src/a b.py", "head1", token="tok", request=request) == ["x", "y"]
    assert merged.file_at("o/r", "src/a b.py", "gone", token="tok", request=request) is None
    assert request.calls[0] == "/repos/o/r/contents/src/a%20b.py?ref=head1", "the path is quoted, the slash kept"


def test_a_body_without_base64_is_refused_rather_than_read_as_empty():
    def request(method, path, *, token, **kw):
        return 200, {"encoding": "none", "content": ""}
    with pytest.raises(GitHubError):
        merged.file_at("o/r", "a.py", "h", token="tok", request=request)


# --- a file over a megabyte (2026-11-11) ---------------------------------------------------------------------------------
#: The contents API's own answer for a file between 1 and 100 MB, measured on nodejs/node's `ecp_sm2p256_table.c`.
_LARGE = {"type": "file", "size": 1373839, "encoding": "none", "content": "",
          "sha": "0eff5dae6bd78a89b2225985b4be9763d2d3e88a"}
_BLOB = {"sha": _LARGE["sha"], "size": 4, "encoding": "base64", "content": base64.b64encode(b"a\nb\n").decode()}


def _large_request(contents, blob=_BLOB):
    calls = []

    def request(method, path, *, token, **kw):
        calls.append(path)
        if "/git/blobs/" in path:
            if blob is None:
                raise GitHubError("GET failed (404)", status=404)
            return 200, blob
        return 200, contents
    request.calls = calls
    return request


def test_a_file_over_a_megabyte_is_read_through_its_blob():
    """A customer's JavaScript file crossed a megabyte on 2026-11-10 and every read of it raised from then on: the
    merge check named its findings unreadable and one such finding emptied the redrawn comment's earlier list."""
    request = _large_request(_LARGE)
    assert merged.file_at("o/r", "depo/public/js/app.js", "h", token="tok", request=request) == ["a", "b"]
    assert request.calls == ["/repos/o/r/contents/depo/public/js/app.js?ref=h", f"/repos/o/r/git/blobs/{_LARGE['sha']}"]


@pytest.mark.parametrize("body", [{**_LARGE, "size": merged.LARGE_FILE_MAX_BYTES + 1}, {**_LARGE, "type": "submodule"},
                                  {**_LARGE, "sha": None}, {**_LARGE, "size": None},
                                  {"items": [{"type": "file", "name": "a.js"}]}],
                         ids=["past-our-bound", "not-a-file", "no-sha", "no-size", "a-directory"])
def test_past_the_bound_or_not_a_file_is_still_refused_and_no_blob_is_asked(body):
    request = _large_request(body)
    with pytest.raises(GitHubError):
        merged.file_at("o/r", "depo/node_modules", "h", token="tok", request=request)
    assert [c for c in request.calls if "/git/blobs/" in c] == []
    # POSITIVE CONTROL: the same request, handed the large file's real answer, does read the blob.
    assert merged.file_at("o/r", "a.js", "h", token="tok", request=_large_request(_LARGE)) == ["a", "b"]


def test_a_blob_github_will_not_serve_is_refused_and_never_read_as_gone():
    with pytest.raises(GitHubError):
        merged.file_at("o/r", "a.js", "h", token="tok", request=_large_request(_LARGE, blob=None))


# --- a large file is compared over what changed, not the whole of it -------------------------------

#: The real matcher, taken before any test patches `difflib` — the patch replaces the module's own attribute.
_REAL_MATCHER = merged.difflib.SequenceMatcher


class _Matcher:
    """`difflib.SequenceMatcher` as `classify` calls it, with what each call was handed kept."""

    seen: list = []

    def __init__(self, isjunk, a, b, autojunk=True):
        type(self).seen.append((len(a), len(b), autojunk))
        self._real = _REAL_MATCHER(isjunk, a, b, autojunk=autojunk)

    def get_opcodes(self):
        return self._real.get_opcodes()


def _repeated(n):
    return ["}" if i % 3 else f"v{i} = {i}" for i in range(n)]


def test_a_file_the_exact_diff_can_afford_is_classified_exactly_as_it_always_was(monkeypatch):
    # THE BOUND, MOVED DOWN: what is held is the path a file AT the bound takes, and two exact diffs of the shipped
    # 10,000 repeated lines were most of this file's time.
    monkeypatch.setattr(merged, "EXACT_DIFF_MAX_LINES", 300)
    monkeypatch.setattr(merged.difflib, "SequenceMatcher", _Matcher)
    _Matcher.seen = []
    before = _repeated(merged.EXACT_DIFF_MAX_LINES)
    after = before[:50] + ["edited"] + before[51:]
    assert merged.classify(before, after, 51, 51) == "changed"
    assert merged.classify(before, after, 10, 12) == "unchanged"
    assert _Matcher.seen == [(len(before), len(after), False)] * 2, "the whole file, the heuristic off"


def test_a_large_file_is_diffed_over_its_middle_and_a_range_outside_it_over_nothing(monkeypatch):
    monkeypatch.setattr(merged.difflib, "SequenceMatcher", _Matcher)
    _Matcher.seen = []
    n = merged.EXACT_DIFF_MAX_LINES * 4
    before = _repeated(n)
    after = before[:n // 2] + ["edited", "and more"] + before[n // 2 + 1:]

    assert merged.classify(before, after, 10, 12) == "unchanged", "in the shared top"
    assert merged.classify(before, after, n - 5, n - 3) == "unchanged", "in the shared bottom"
    assert _Matcher.seen == [], "neither needed a diff"
    assert merged.classify(before, after, n // 2 + 1, n // 2 + 1) == "changed", "the edited line"
    assert merged.classify(before, after, n // 2, n // 2 + 2) == "changed", "a range across it"
    assert merged.classify(before, after, n // 2 - 1, n // 2) == "unchanged", "the line just above it"
    assert all(a <= 2 and b <= 3 and junk is False for a, b, junk in _Matcher.seen), _Matcher.seen


def test_a_large_middle_gets_the_heuristic_back_and_still_says_changed(monkeypatch):
    monkeypatch.setattr(merged.difflib, "SequenceMatcher", _Matcher)
    _Matcher.seen = []
    n = merged.EXACT_DIFF_MAX_LINES * 3
    before = _repeated(n)
    after = [line + "  " for line in before]                     # reformatted whole
    assert merged.classify(before, after, n // 2, n // 2) == "changed"
    assert _Matcher.seen == [(n, n, True)]


def _seed(db, *, published=(True, False), head="head1", files=("src/a.py", "src/a.py"),
          lines=((2, 3), (4, 4)), iid=42):
    db.execute("INSERT INTO installations (installation_id, account_login, status) "
               "VALUES (%s, 'acme', 'allowed') ON CONFLICT DO NOTHING", (iid,))
    db.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, completed) "
               "VALUES ('rv-1', %s, 'acme/api', 7, %s, '{}', true)", (iid, head))
    seqs = []
    for i, (pub, file, (line, end)) in enumerate(zip(published, files, lines)):
        seqs.append(db.execute(
            "INSERT INTO findings (review_id, fingerprint, file, line, anchor_end_line, published) "
            "VALUES ('rv-1', %s, %s, %s, %s, %s) RETURNING seq",
            (f"fp{i}", file, line, end, pub)).fetchone()[0])
    return seqs


def test_check_pull_request_judges_every_finding_once_and_reads_each_file_twice(db):
    """Shown and held back alike; one pair of reads per file, whatever the finding count;
    and a second run finds nothing left to judge — NULL was 'nobody looked', and now
    somebody has."""
    seqs = _seed(db)
    request = _request_for({
        ("src/a.py", "head1"): "l1\nl2\nl3\nl4\nl5\n",
        ("src/a.py", "merge1"): "l1\nl2 fixed\nl3\nl4\nl5\n",   # lines 2-3 changed, line 4 not
    })
    counts = merged.check_pull_request(db, installation_id=42, repo="acme/api", pr=7,
                                       merge_sha="merge1", token="tok", request=request)
    assert counts == {"changed": 1, "unchanged": 1, "file_gone": 0, "unreadable": 0}
    assert len(request.calls) == 2, "one file, two versions, however many findings"
    got = dict(db.execute("SELECT seq, at_merge FROM findings WHERE review_id = 'rv-1'").fetchall())
    assert got == {seqs[0]: "changed", seqs[1]: "unchanged"}
    assert db.execute("SELECT count(*) FROM findings WHERE review_id = 'rv-1' "
                      "AND at_merge_checked_at IS NULL").fetchone()[0] == 0

    again = merged.check_pull_request(db, installation_id=42, repo="acme/api", pr=7,
                                      merge_sha="merge1", token="tok", request=request)
    assert sum(again.values()) == 0 and len(request.calls) == 2, "judged once"


def test_a_file_gone_at_the_merge_and_a_refused_file_are_named_not_guessed(db):
    seqs = _seed(db, files=("src/a.py", "src/b.py"), published=(True, True))

    def request(method, path, *, token, **kw):
        if "src/b.py" in path:
            raise GitHubError("too large", status=403)
        if "?ref=merge1" in path:
            raise GitHubError("not found", status=404)
        return 200, _b64("l1\nl2\nl3\nl4\n")

    counts = merged.check_pull_request(db, installation_id=42, repo="acme/api", pr=7,
                                       merge_sha="merge1", token="tok", request=request)
    assert counts == {"changed": 0, "unchanged": 0, "file_gone": 1, "unreadable": 1}
    got = dict(db.execute("SELECT seq, at_merge FROM findings WHERE review_id = 'rv-1'").fetchall())
    assert got == {seqs[0]: "file_gone", seqs[1]: "unreadable"}


def test_a_rate_limit_propagates_so_the_worker_asks_again_later(db):
    _seed(db)

    def request(method, path, *, token, **kw):
        raise RateLimited("slow down", status=403, retry_after_s=30)

    with pytest.raises(RateLimited):
        merged.check_pull_request(db, installation_id=42, repo="acme/api", pr=7,
                                  merge_sha="merge1", token="tok", request=request)
    assert db.execute("SELECT count(*) FROM findings WHERE at_merge IS NOT NULL "
                      "AND review_id = 'rv-1'").fetchone()[0] == 0


def test_the_schema_refuses_a_fifth_verdict(db):
    seqs = _seed(db)
    import psycopg
    with pytest.raises(psycopg.errors.CheckViolation):
        records.record_at_merge(db, seqs[0], "maybe")


def test_the_worker_handler_reads_the_merge_commit_from_the_delivery(db, capsys):
    """`handler._check_merge` names the merge commit from the payload and judges; a
    delivery without one leaves the findings unjudged and says so."""
    import json
    from types import SimpleNamespace

    from diffox.service import handler
    from diffox.service.identity import ReviewTarget

    seqs = _seed(db)
    target = ReviewTarget(installation_id=42, repo="acme/api", pr=7, head_sha="head1")
    body = json.dumps({"action": "closed", "pull_request": {"number": 7, "merged": True,
                                                            "merge_commit_sha": "merge1"}}).encode()
    delivery = SimpleNamespace(delivery_id="d-merge", event="pull_request", body=body, kind="merge")
    request = _request_for({("src/a.py", "head1"): "l1\nl2\nl3\nl4\n",
                            ("src/a.py", "merge1"): "l1\nl2\nl3\nl4\n"})
    assert handler._check_merge(db, delivery, target, token="tok", request=request) is None
    assert "at merge: changed=0 unchanged=2" in capsys.readouterr().err
    assert db.execute("SELECT at_merge FROM findings WHERE seq = %s", (seqs[0],)).fetchone()[0] == "unchanged"

    bare = SimpleNamespace(delivery_id="d-bare", event="pull_request", kind="merge",
                           body=json.dumps({"action": "closed", "pull_request": {"number": 8, "merged": True}}).encode())
    handler._check_merge(db, bare, target, token="tok", request=request)
    assert "stay unjudged" in capsys.readouterr().err
