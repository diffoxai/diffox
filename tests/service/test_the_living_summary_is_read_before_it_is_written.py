"""The living summary is read before it is written into, and a placeholder is removed without a lie left behind.

D1 OF 2026-10-12 IS THE SUBJECT, AND THE ONE-REVIEW-BLOCK DESIGN REVERSES IT INSIDE `DIFFOX_ONE_BLOCK_REPOS` ONLY
(spec 2026-10-20: B1 puts the summary in a review block's body, R5 finds that block again from GitHub because no
column holds it). The functions here still read and write the summary ISSUE comment — for every repository outside the
switch and, inside it, for a pull request with no block yet (B1) — so each test keeps its assertion. How the BLOCK is read
before it is written into is `tests/service/test_the_living_block_is_found_from_github.py`, and what a round does to it
is `tests/service/test_one_block_on_the_page.py` and `tests/service/test_the_block_says_what_is_happening.py`.
"""
from __future__ import annotations

import pytest

from diffox.comment import summary
from diffox.service import comment
from diffox.service.github import GitHubError
from diffox.service.identity import ReviewTarget
from tests.service.test_comment import _report

BOT = 99
H1 = "1" * 40
H2 = "2" * 40


def _target(head=H2):
    return ReviewTarget(installation_id=7, repo="acme/widgets", pr=12, head_sha=head)


def _summary(head, upgrade=None, extra=""):
    return summary.MARKER + summary.sha_marker(head) + summary.upgrade_marker(upgrade) + extra + "\n### findings"


class Hub:
    """The few calls these functions make, over a dict of comments."""

    def __init__(self, comments):
        self.comments, self.calls, self.refuse = dict(comments), [], {}

    def __call__(self, method, path, *, token, body=None, **_kw):
        self.calls.append((method, path))
        if method == "POST":
            raise GitHubError("POST refused", status=502)
        comment_id = int(path.rsplit("/", 1)[1])
        if (method, comment_id) in self.refuse:
            raise GitHubError(f"{method} failed", status=self.refuse[(method, comment_id)])
        if comment_id not in self.comments:
            raise GitHubError(f"{method} failed (404)", status=404)
        if method == "GET":
            return 200, {"id": comment_id, "user": {"id": self.comments[comment_id][0]},
                         "body": self.comments[comment_id][1]}
        if method == "PATCH":
            self.comments[comment_id] = (self.comments[comment_id][0], body["body"])
            return 200, {"id": comment_id}
        if method == "DELETE":
            del self.comments[comment_id]
            return 204, {}
        raise AssertionError(f"unexpected {method}")


def _read(hub, comment_id=500, *, upgrade=None, bot_id=BOT, head=H2):
    return comment.living_summary(_target(head), comment_id, token="t", bot_id=bot_id, upgrade=upgrade,
                                  request=hub)


def test_an_earlier_rounds_summary_is_the_living_one():
    assert _read(Hub({500: (BOT, _summary(H1))})) == comment.Living(500, stand_down=False)


def test_a_comment_that_is_gone_is_not():
    assert _read(Hub({})) is None


def test_somebody_elses_comment_carrying_our_markers_is_not():
    assert _read(Hub({500: (4242, _summary(H1))})) is None


def test_an_unknown_identity_edits_nothing():
    hub = Hub({500: (BOT, _summary(H1))})
    assert _read(hub, bot_id=None) is None
    assert hub.calls == [], "and nothing is asked: there is no author to compare the answer with"


def test_a_folded_summary_a_placeholder_and_a_failure_note_are_not():
    folded = summary.superseded_body(_summary(H1), lang="en", url=None)
    pending = summary.pending_body(lang="en", sha=H1)
    for what, body in (("folded", folded), ("placeholder", pending), ("a note", "⚠️ not reviewed")):
        assert _read(Hub({500: (BOT, body)})) is None, what
    assert _read(Hub({500: (BOT, _summary(H1))})) is not None, "POSITIVE CONTROL"


def test_the_commits_own_review_stands_down_for_the_one_a_command_bought_of_it():
    hub = Hub({500: (BOT, _summary(H2, upgrade="ultra"))})
    assert _read(hub, upgrade=None) == comment.Living(500, stand_down=True)


def test_every_other_pairing_writes():
    ultra_of_this = Hub({500: (BOT, _summary(H2, upgrade="ultra"))})
    assert _read(ultra_of_this, upgrade="ultra") == comment.Living(500, stand_down=False), "its own retry"
    own_of_this = Hub({500: (BOT, _summary(H2))})
    assert _read(own_of_this, upgrade="ultra") == comment.Living(500, stand_down=False), "the command's stands"
    ultra_of_an_earlier = Hub({500: (BOT, _summary(H1, upgrade="ultra"))})
    assert _read(ultra_of_an_earlier, upgrade=None) == comment.Living(500, stand_down=False), "a later push"


def test_a_refused_read_is_no_living_comment_rather_than_a_failed_review():
    hub = Hub({500: (BOT, _summary(H1))})
    hub.refuse[("GET", 500)] = 502
    assert _read(hub) is None


def test_a_read_that_stalls_is_no_living_comment_rather_than_a_failed_review(capsys):
    def stalls(method, path, *, token, body=None, **_kw):
        raise TimeoutError("The read operation timed out")

    assert comment.living_summary(_target(), 500, token="t", bot_id=BOT, request=stalls) is None
    assert "TimeoutError" in capsys.readouterr().err, "and the journal says what happened"


def test_an_answer_about_another_comment_is_not():
    class Other(Hub):
        def __call__(self, method, path, *, token, body=None, **_kw):
            status, row = super().__call__(method, path, token=token, body=body)
            return status, {**row, "id": 501}

    assert _read(Other({500: (BOT, _summary(H1))})) is None
    assert _read(Hub({500: (BOT, _summary(H1))})) is not None, "POSITIVE CONTROL"


def test_a_delete_github_refuses_raises_and_a_failed_connection_is_not_a_404():
    for status in (403, None):
        hub = Hub({900: (BOT, "placeholder")})
        hub.refuse[("DELETE", 900)] = status
        with pytest.raises(GitHubError):
            comment.delete_comment(_target(), 900, token="t", request=hub)
        assert 900 in hub.comments
    gone = Hub({})
    comment.delete_comment(_target(), 900, token="t", request=gone)      # a 404 is "already removed"


def test_a_placeholder_is_deleted_and_the_summary_stands_where_it_was():
    hub = Hub({500: (BOT, _summary(H2)), 900: (BOT, "placeholder")})
    assert comment.retire_placeholder(_target(), 900, 500, token="t", request=hub) == 500
    assert sorted(hub.comments) == [500]


def test_a_placeholder_already_gone_is_removed():
    hub = Hub({500: (BOT, _summary(H2))})
    assert comment.retire_placeholder(_target(), 900, 500, token="t", request=hub) == 500


def test_a_refused_delete_moves_the_summary_into_the_placeholder():
    hub = Hub({500: (BOT, _summary(H2)), 900: (BOT, "placeholder")})
    hub.refuse[("DELETE", 900)] = 403
    assert comment.retire_placeholder(_target(), 900, 500, token="t", request=hub) == 900
    assert hub.comments[900][1] == _summary(H2), "the placeholder says what the summary says, not `Reviewing…`"


def test_the_summary_is_never_deleted_as_its_own_placeholder():
    hub = Hub({500: (BOT, _summary(H2))})
    assert comment.retire_placeholder(_target(), 500, 500, token="t", request=hub) == 500
    assert 500 in hub.comments and hub.calls == [], "nothing is asked of GitHub, and the review is still there"


def test_when_nothing_can_be_done_the_summary_still_stands_in_the_living_comment(capsys):
    hub = Hub({500: (BOT, _summary(H2)), 900: (BOT, "placeholder")})
    hub.refuse[("DELETE", 900)] = 403
    hub.refuse[("PATCH", 900)] = 403
    assert comment.retire_placeholder(_target(), 900, 500, token="t", request=hub) == 500
    assert "900" in capsys.readouterr().err, "and the journal names the comment left behind"


def _post(hub, **kw):
    return comment.post_review(_target(), token="t", report=_report(), lang="en", request=hub, **kw)


def test_the_result_goes_into_the_comment_it_is_given():
    hub = Hub({500: (BOT, _summary(H1)), 900: (BOT, "placeholder")})
    assert _post(hub, edit_id=500, fallback_id=900) == 500
    assert summary.head_sha_of(hub.comments[500][1]) == H2 and hub.comments[900][1] == "placeholder"


def test_a_fallback_alone_is_written_into():
    hub = Hub({900: (BOT, "placeholder")})
    assert _post(hub, edit_id=None, fallback_id=900) == 900
    assert summary.head_sha_of(hub.comments[900][1]) == H2


def test_a_refused_write_falls_back_to_the_placeholder_before_a_new_comment():
    hub = Hub({500: (BOT, _summary(H1)), 900: (BOT, "placeholder")})
    hub.refuse[("PATCH", 500)] = 502
    assert _post(hub, edit_id=500, fallback_id=900) == 900
    assert summary.head_sha_of(hub.comments[900][1]) == H2
    assert summary.head_sha_of(hub.comments[500][1]) == H1, "and the living comment is as it was"
    assert not any(method == "POST" for method, _ in hub.calls), "no third comment"


def test_the_same_comment_named_twice_is_tried_once():
    hub = Hub({500: (BOT, _summary(H1))})
    hub.refuse[("PATCH", 500)] = 502
    try:
        _post(hub, edit_id=500, fallback_id=500)
    except Exception:  # noqa: BLE001 - the POST fallback is not what this test is about
        pass
    assert [call for call in hub.calls if call[0] == "PATCH"] == [("PATCH", "/repos/acme/widgets/issues/comments/500")]
