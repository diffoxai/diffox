"""The earlier findings of a pull request are judged ONCE, by a read that writes nothing."""
from __future__ import annotations

import json
import pathlib

import pytest

from diffox.comment import i18n
from diffox.service import addressed, merged
from diffox.service.github import RateLimited
from tests.service.test_a_rereview_resolves_what_changed import (  # noqa: F401 - `seeded` is a fixture
    _GitHub, _seed_earlier_review, seeded,
)

pytestmark = pytest.mark.usefixtures("_database_gate")

#: What a finding's inline comment says before a later round touches it.
_BODY = "body <!-- diffox:f=0123456789ab -->"

_FILES = {("a.py", "old"): ["x", "y", "z"], ("a.py", "new"): ["x", "Y2", "z"],
          ("b.py", "old"): ["k", "l"], ("b.py", "new"): ["k", "l"]}


def _judge(conn, gh, **kw):
    return addressed.judge(conn, installation_id=7, repo="acme/widgets", pr=12, head_sha="new", token="t",
                           request=gh, **kw)


def _by_comment(judged):
    return {f.comment_id: f for f in judged.findings}


def test_each_earlier_finding_is_classified_and_nothing_is_written(seeded):  # noqa: F811
    _seed_earlier_review(seeded, head="old", comment_ids=[("a.py", 2, 501), ("a.py", 2, 502), ("b.py", 1, 503)])
    gh = _GitHub(_FILES)
    judged = _judge(seeded, gh)
    got = _by_comment(judged)
    assert judged.complete
    assert (got[501].verdict, got[501].thread_id, got[501].resolved) == (merged.CHANGED, "T_open", False)
    assert (got[502].verdict, got[502].resolved) == (None, True), "resolved by a person: settled, not classified"
    assert (got[503].verdict, got[503].severity, got[503].published) == (merged.UNCHANGED, "error", True)
    assert [c for c in gh.calls if c[0] != "GET" and c[1] != "/graphql"] == [], "a read: nothing posted or edited"
    assert not any("resolveReviewThread" in (c[2] or {}).get("query", "") for c in gh.calls if c[1] == "/graphql")
    assert sum(1 for c in gh.calls if "/contents/" in c[1]) == 4, "two files at two heads, each read once"
    assert seeded.execute("SELECT count(*) FROM findings WHERE addressed_notice_at IS NOT NULL").fetchone()[0] == 0, "and no row was written"


def test_a_finding_this_round_found_again_is_not_classified(seeded):  # noqa: F811
    _seed_earlier_review(seeded, head="old", comment_ids=[("a.py", 2, 501), ("b.py", 1, 503)])
    gh = _GitHub(_FILES)
    got = _by_comment(_judge(seeded, gh, found={"fp0000000000"}))
    assert (got[501].refound, got[501].verdict) == (True, None)
    assert (got[503].refound, got[503].verdict) == (False, merged.UNCHANGED), "POSITIVE CONTROL"
    assert not any("a.py" in c[1] for c in gh.calls if "/contents/" in c[1]), "and its file is never read"


def test_a_finding_already_told_is_neither_judged_nor_open(seeded):  # noqa: F811
    rid = _seed_earlier_review(seeded, head="old", comment_ids=[("a.py", 2, 501), ("b.py", 1, 503)])
    seeded.execute("UPDATE findings SET addressed_notice_at = now() WHERE review_id = %s AND comment_id = 501",
                   (rid,))
    got = _by_comment(_judge(seeded, _GitHub(_FILES)))
    assert (got[501].told, got[501].verdict) == (True, None)
    assert got[503].told is False


def test_a_comment_with_no_thread_is_kept_and_named_as_such(seeded):  # noqa: F811
    _seed_earlier_review(seeded, head="old", comment_ids=[("a.py", 2, 777)])
    (only,) = _judge(seeded, _GitHub(_FILES)).findings
    assert (only.comment_id, only.thread_id, only.verdict) == (777, None, None)


def test_a_spent_budget_is_incomplete_not_a_shorter_list(seeded, capsys):  # noqa: F811
    """Three earlier findings: one resolved by a person (502) and two to classify. The clock is asked once for the
    deadline and once per finding that would be CLASSIFIED — never for the settled one — and after it runs out
    nothing more is read."""
    _seed_earlier_review(seeded, head="old", comment_ids=[
        ("a.py", 2, 501), ("a.py", 2, 502), ("b.py", 1, 503)])
    ticks = [0.0, 0.0, 999.0]                       # deadline; 501 in time; 503 past it. A fourth ask would raise.
    asked = iter(ticks)
    gh = _GitHub(_FILES)
    judged = _judge(seeded, gh, budget_s=addressed.EARLIER_BUDGET_S, clock=lambda: next(asked))
    got = _by_comment(judged)
    assert judged.complete is False
    assert len(judged.findings) == 3, "all three are still there: the list is not shortened"
    assert got[501].verdict == merged.CHANGED, "POSITIVE CONTROL: the one inside the budget was classified"
    assert (got[503].verdict, got[503].thread_id, got[503].resolved) == (None, "T_kept", False), \
        "the one past it is unclassified — not unchanged, not gone"
    assert not any("b.py" in c[1] for c in gh.calls if "/contents/" in c[1]), "and its file was never read"
    assert next(asked, "spent") == "spent", "the resolved finding never asked the clock: three ticks, all used"
    assert "budget" in capsys.readouterr().err


def test_no_earlier_finding_asks_github_nothing(seeded):  # noqa: F811
    gh = _GitHub(_FILES)
    assert _judge(seeded, gh) == addressed.Judged((), True)
    assert gh.calls == []


def test_settling_from_a_judged_list_reads_nothing_again(seeded):  # noqa: F811
    _seed_earlier_review(seeded, head="old", comment_ids=[("a.py", 2, 501), ("a.py", 2, 502), ("b.py", 1, 503)])
    gh = _GitHub(_FILES)
    gh.comments = {501: _BODY, 502: _BODY, 503: _BODY}
    judged = _judge(seeded, gh)
    before = len(gh.calls)
    counts = addressed.settle(seeded, installation_id=7, repo="acme/widgets", pr=12, head_sha="new", token="t",
                              lang="en", request=gh, judged=judged)
    assert (counts["changed"], counts["unchanged"], counts["skipped"]) == (1, 1, 1)
    later = gh.calls[before:]
    assert not any("/contents/" in c[1] for c in later), "the files were read once, by the judge"
    assert not any(c[1] == "/graphql" and "reviewThreads" in c[2]["query"] for c in later), "and the threads once"
    assert seeded.execute("SELECT count(*) FROM findings WHERE addressed_notice_at IS NOT NULL").fetchone()[0] == 1


def test_judging_with_no_budget_never_asks_the_clock(seeded):  # noqa: F811
    _seed_earlier_review(seeded, head="old", comment_ids=[("a.py", 2, 501), ("b.py", 1, 503)])

    def no_clock():
        raise AssertionError("an unbounded judge has no deadline to compare with")

    judged = _judge(seeded, _GitHub(_FILES), clock=no_clock)
    assert judged.complete and [f.verdict for f in judged.findings] == [merged.CHANGED, merged.UNCHANGED]


def test_settling_for_itself_takes_no_time_bound(seeded, monkeypatch):  # noqa: F811
    _seed_earlier_review(seeded, head="old", comment_ids=[("a.py", 2, 501), ("b.py", 1, 503)])
    asked, real = {}, addressed.judge

    def spy(conn, **kw):
        asked.update(kw)
        return real(conn, **kw)

    monkeypatch.setattr(addressed, "judge", spy)
    counts = addressed.settle(seeded, installation_id=7, repo="acme/widgets", pr=12, head_sha="new", token="t",
                              lang="en", request=_GitHub(_FILES))
    assert asked["head_sha"] == "new", "POSITIVE CONTROL: the settlement did judge for itself, through this name"
    assert asked.get("budget_s") is None, "and asked for no bound"
    assert (counts["changed"], counts["unchanged"], counts["truncated"]) == (1, 1, 0)


def test_settling_from_an_answer_that_is_not_whole_acts_on_what_it_has_and_says_so(seeded):  # noqa: F811
    _seed_earlier_review(seeded, head="old", comment_ids=[("a.py", 2, 501), ("a.py", 2, 502), ("b.py", 1, 503)])
    gh = _GitHub(_FILES)
    gh.comments = {501: _BODY, 502: _BODY, 503: _BODY}

    def one(comment_id, **over):
        base = dict(comment_id=comment_id, path="a.py", line=2, severity="error", fingerprint=None, published=True,
                    up=None, down=None, verdict=None, thread_id="T_open", resolved=False, told=False, refound=False)
        return addressed.Earlier(**{**base, **over})

    judged = addressed.Judged((one(501, verdict=merged.CHANGED), one(502, refound=True, thread_id="T_done"),
                               one(503, thread_id="T_kept")), False)
    counts = addressed.settle(seeded, installation_id=7, repo="acme/widgets", pr=12, head_sha="new", token="t",
                              lang="en", request=gh, judged=judged)
    assert (counts["changed"], counts["refound"], counts["truncated"]) == (1, 1, 1)
    assert counts["unchanged"] == 0, "an unclassified finding is not counted as unchanged"
    assert counts["noted"] == 1
    assert [c[1] for c in gh.calls if c[0] == "PATCH"] == ["/repos/acme/widgets/pulls/comments/501"], \
        "the one that was judged changed is still told; the others are left"
    assert gh.comments[501] == f"{_BODY}\n\n✅ {i18n.t('x.changed_since', 'en', sha='new')}\n\n{addressed.NOTE_MARKER}"
    assert (gh.comments[502], gh.comments[503]) == (_BODY, _BODY), "and every other comment is exactly as it was"
    assert not any(c[1].endswith("/replies") for c in gh.calls), "and nothing is replied"


# --- what a still-open finding is named by in the summary's table (`texts=True`) -----------------------------

#: The `third_round` quota.py:122 finding, in the form GitHub serves it (`earlier_finding_comments.json`): titled.
_TITLED = next(c["body"] for c in json.loads((pathlib.Path(__file__).parent / "earlier_finding_comments.json")
                                             .read_text(encoding="utf-8"))["third_round"] if c["id"] == 5210295109)


def _read_comments(gh):
    return [c[1] for c in gh.calls if "/pulls/comments/" in c[1]]


def test_the_text_is_read_for_a_finding_still_open_and_for_no_other(seeded):  # noqa: F811
    _seed_earlier_review(seeded, head="old", comment_ids=[("a.py", 2, 501), ("a.py", 2, 502), ("b.py", 1, 503)])
    gh = _GitHub(_FILES)
    gh.comments = {501: _TITLED, 502: _TITLED, 503: _TITLED}
    judged = _judge(seeded, gh, texts=True)
    got = _by_comment(judged)
    assert got[503].text == "`charged` kota sınır kontrolünü atlıyor", "open, on lines that stand: read"
    assert (got[501].text, got[502].text) == (None, None), "changed, and resolved: neither is a row, neither is read"
    assert _read_comments(gh) == ["/repos/acme/widgets/pulls/comments/503"] and judged.complete


def test_no_text_is_read_unless_asked(seeded):  # noqa: F811
    _seed_earlier_review(seeded, head="old", comment_ids=[("b.py", 1, 503)])
    gh = _GitHub(_FILES)
    gh.comments = {503: _TITLED}
    assert _by_comment(_judge(seeded, gh))[503].text is None and _read_comments(gh) == []
    assert _by_comment(_judge(seeded, gh, texts=True))[503].text, "POSITIVE CONTROL: asked, it is read"


def test_a_text_that_cannot_be_read_is_none_and_the_answer_stays_whole(seeded, capsys):  # noqa: F811
    _seed_earlier_review(seeded, head="old", comment_ids=[("b.py", 1, 503)])
    gh = _GitHub(_FILES)                                   # 503's comment is gone: GitHub answers 404
    judged = _judge(seeded, gh, texts=True)
    assert judged.complete and _by_comment(judged)[503].verdict == merged.UNCHANGED
    assert _by_comment(judged)[503].text is None
    assert "1 still-open earlier finding(s) listed without their text" in capsys.readouterr().err


def test_the_texts_spend_what_is_left_of_the_budget_and_never_a_classification(seeded, capsys):  # noqa: F811
    """The deadline, the two classifications in time, then the text read past it: every finding is classified and
    the answer is whole; only the title is missing, and the journal says so."""
    _seed_earlier_review(seeded, head="old", comment_ids=[("a.py", 2, 501), ("b.py", 1, 503)])
    gh = _GitHub(_FILES)
    gh.comments = {503: _TITLED}
    asked = iter([0.0, 0.0, 0.0, 999.0])
    judged = _judge(seeded, gh, texts=True, budget_s=addressed.EARLIER_BUDGET_S, clock=lambda: next(asked))
    got = _by_comment(judged)
    assert judged.complete and (got[501].verdict, got[503].verdict) == (merged.CHANGED, merged.UNCHANGED)
    assert got[503].text is None and _read_comments(gh) == []
    assert next(asked, "spent") == "spent"
    assert "listed without their text" in capsys.readouterr().err


def test_a_rate_limit_on_a_text_stops_the_reads_and_raises_nothing(seeded, capsys):  # noqa: F811
    _seed_earlier_review(seeded, head="old", comment_ids=[("b.py", 1, 503)])

    class _Limited(_GitHub):
        def __call__(self, method, path, *, token=None, body=None):
            if "/pulls/comments/" in path:
                self.calls.append((method, path, body))
                raise RateLimited("GET refused for rate reasons (429)", status=429, retry_after_s=60)
            return super().__call__(method, path, token=token, body=body)

    judged = _judge(seeded, _Limited(_FILES), texts=True)
    assert judged.complete and _by_comment(judged)[503].text is None
    assert "rate limited reading an earlier finding's text" in capsys.readouterr().err


# --- a finding somebody closed by hand (`closed=True`, the redrawn comment's) --------------------------------------
# 502's thread is resolved (`_THREADS`' "T_done") and nobody told it: `Earlier.closed_by_hand`. Its file is its own
# (`c.py`), so a read of it is a read FOR it and nothing else.

_CLOSED_FILES = {**_FILES, ("c.py", "old"): ["p", "q"], ("c.py", "new"): ["p", "Q2"]}


def _contents(gh, path):
    return [c[1].split("?ref=")[1] for c in gh.calls if f"/contents/{path}?ref=" in c[1]]


def test_a_finding_closed_by_hand_is_read_only_when_asked_and_after_every_open_one(seeded):  # noqa: F811
    _seed_earlier_review(seeded, head="old", comment_ids=[("c.py", 1, 502), ("b.py", 1, 503)])
    asked = _GitHub(_CLOSED_FILES)
    asked.comments = {502: _TITLED, 503: _TITLED}
    judged = _judge(seeded, asked, texts=True, keep_files=True, closed=True)
    got = _by_comment(judged)

    assert got[502].closed_by_hand and not got[503].closed_by_hand
    assert got[502].verdict is None, "still never classified: closed is not open"
    assert sorted(_contents(asked, "c.py")) == ["new", "old"], "both its files, for the fixed check"
    assert judged.files[("c.py", "old")] == ["p", "q"] and judged.files[("c.py", "new")] == ["p", "Q2"]
    assert got[502].text == "`charged` kota sınır kontrolünü atlıyor", "and its title, for the fold"
    assert _read_comments(asked) == ["/repos/acme/widgets/pulls/comments/503",
                                     "/repos/acme/widgets/pulls/comments/502"], "the open one's title first"
    files = [c[1] for c in asked.calls if "/contents/" in c[1]]
    assert max(i for i, p in enumerate(files) if "b.py" in p) < min(i for i, p in enumerate(files) if "c.py" in p), (
        "its files after every open finding is classified")
    assert judged.complete

    # POSITIVE CONTROL: not asked, it is skipped before any read, as every settled finding always was.
    plain = _GitHub(_CLOSED_FILES)
    plain.comments = {502: _TITLED, 503: _TITLED}
    got = _by_comment(_judge(seeded, plain, texts=True, keep_files=True))
    assert _contents(plain, "c.py") == [] and got[502].text is None
    assert _read_comments(plain) == ["/repos/acme/widgets/pulls/comments/503"]


def test_a_closed_finding_past_the_budget_is_not_read_and_the_answer_stays_whole(seeded, capsys):  # noqa: F811
    _seed_earlier_review(seeded, head="old", comment_ids=[("c.py", 1, 502), ("b.py", 1, 503)])
    gh = _GitHub(_CLOSED_FILES)
    gh.comments = {502: _TITLED, 503: _TITLED}
    # The budget's start and 503's classification are inside it; every later look at the clock is past it.
    ticks = iter([0.0, 0.0])
    judged = _judge(seeded, gh, texts=True, keep_files=True, closed=True, budget_s=addressed.EARLIER_BUDGET_S,
                    clock=lambda: next(ticks, addressed.EARLIER_BUDGET_S + 1.0))
    got = _by_comment(judged)
    assert got[503].verdict == merged.UNCHANGED, "POSITIVE CONTROL: the open finding was classified in time"
    assert _contents(gh, "c.py") == [] and got[502].text is None
    assert judged.complete, "a closed finding's read is a courtesy: what is OPEN is still whole"
    assert "1 earlier finding(s) closed by hand folded without their text" in capsys.readouterr().err


@pytest.mark.parametrize("told, refound, published, closed",
                         [(False, False, True, True), (True, False, True, False), (False, True, True, False),
                          (False, False, False, False)],
                         ids=["closed-by-hand", "told-by-us", "found-again", "never-shown"])
def test_closed_by_hand_is_a_resolved_thread_nobody_told(told, refound, published, closed):
    def earlier(resolved):
        return addressed.Earlier(1, "a.py", 1, "error", "f" * 12, published, 0, 0, None, "T", resolved, told, refound)
    assert earlier(True).closed_by_hand is closed
    assert earlier(False).closed_by_hand is False, "POSITIVE CONTROL: a thread nobody resolved is never closed"


def test_a_rate_limit_on_a_closed_findings_file_stops_those_reads_and_keeps_every_verdict(seeded, capsys):  # noqa: F811
    """`lines` re-raises a rate limit, and out of `judge` it cost the whole answer — the caller
    (`handler._earlier_findings`) draws no earlier finding at all — for a read that is only a courtesy."""
    _seed_earlier_review(seeded, head="old", comment_ids=[("c.py", 1, 502), ("b.py", 1, 503)])

    class _Limited(_GitHub):
        def __call__(self, method, path, *, token=None, body=None):
            if "/contents/c.py" in path:
                self.calls.append((method, path, body))
                raise RateLimited("GET refused for rate reasons (429)", status=429, retry_after_s=60)
            return super().__call__(method, path, token=token, body=body)

    gh = _Limited(_CLOSED_FILES)
    gh.comments = {502: _TITLED, 503: _TITLED}
    judged = _judge(seeded, gh, texts=True, keep_files=True, closed=True)
    got = _by_comment(judged)
    assert len(_contents(gh, "c.py")) == 1, "POSITIVE CONTROL: the closed finding's read was attempted and refused"
    assert judged.complete and got[503].verdict == merged.UNCHANGED and got[502].closed_by_hand
    assert ("c.py", "old") not in judged.files
    assert "rate limited reading a closed finding's files" in capsys.readouterr().err

