"""A newer review turns the summaries before it into one line.

Every round posted a summary and left the earlier ones standing: of 503 summaries on this
repository that a newer round followed, 2 had ever been edited, and one pull request opened on a
"5 blocking" three rounds after it stopped being true. What is folded must stay OURS to
every reader that asks — the duplicate guard, the outcome loop, the head stamp — so the
markers are asserted as well as the line.

🔴 THE FOLD USED TO CARRY THE WHOLE BODY, AND THAT WAS 44% OF EVERYTHING THE BOT WROTE.
Measured on this repository: 18 folded summaries, 120,536 of
272,917 bytes, on six pull requests. Nothing reads that body for anything load-bearing:
its one reader, the publish command's tick beside a published row, retired with the command
on 2026-09-23.
`superseded_body` had already made the argument itself for a body past GitHub's limit:
"the line is the part a reader needs and the copy is one click away in the comment's own
edit history". It applies at every size.
"""
from __future__ import annotations

import pytest

from diffox.comment import i18n
from diffox.comment.summary import (BODY_LIMIT, MARKER, PENDING_MARKER, SUPERSEDED_MARKER,
                                    head_sha_of, sha_marker, superseded_body, upgrade_marker,
                                    upgrade_of)
from diffox.service.comment import is_ours, is_pending, supersede_summaries
from diffox.service.identity import ReviewTarget
from tests.service.test_handler import (  # noqa: F401 - `seeded` is a fixture, found by name
    _USAGE, _review, seeded,
)

_OLD = "f76e9b30cd034d07cd95aa22598a96d18f0ac0f9"
_BOT = 99


def _summary(sha=_OLD, verdict="**5 blocking** in `cli.py` — worth a read before merging.", upgrade=None):
    return (f"{MARKER}{sha_marker(sha)}{upgrade_marker(upgrade)}\n> [!CAUTION]\n> {verdict}\n"
            "> **5 / 5** files read\n\n"
            "| where | what |\n|:--|:--|\n| 🔴&nbsp;`cli.py:1` | a finding |\n")


_NOW = "https://github.com/acme/widgets/pull/12#issuecomment-4242"


def test_the_line_keeps_every_marker_a_reader_of_OUR_comments_asks_for():
    folded = superseded_body(_summary(), lang="en", url=_NOW)

    assert folded.startswith(MARKER + sha_marker(_OLD) + SUPERSEDED_MARKER)
    # THE DUPLICATE GUARD STILL RECOGNISES IT, and still as a summary of the OLD head.
    assert is_ours(folded) and not is_pending(folded)
    assert head_sha_of(folded) == _OLD
    assert folded.count(MARKER) == 1 and folded.count(sha_marker(_OLD)) == 1
    # THE LINE A READER MEETS, and the way to the summary that replaced it.
    assert i18n.t("s.superseded", "en") in folded
    assert f'href="{_NOW}"' in folded


def test_the_old_BODY_is_gone_and_only_the_line_is_left():
    """The assertion this file used to make, inverted — and the part of it that was about
    WHAT a reader sees, not about the markers, which the test above still holds."""
    folded = superseded_body(_summary(), lang="en", url=_NOW)

    # POSITIVE CONTROL: the fixture really does carry the text this asserts is dropped, so
    # an `in`-miss below cannot be a fixture that never had it.
    assert "**5 blocking** in `cli.py`" in _summary()
    assert "| 🔴&nbsp;`cli.py:1` | a finding |" in _summary()

    assert "**5 blocking** in `cli.py`" not in folded
    assert "a finding" not in folded
    assert "<details>" not in folded and "[!CAUTION]" not in folded
    # ONE LINE OF TEXT UNDER THE MARKERS, whatever the body it replaced weighed.
    heavy = superseded_body(_summary() + "| x | y |\n" * 400, lang="en", url=_NOW)
    assert heavy == folded
    assert len(folded.splitlines()) == 2


def test_a_line_with_no_url_names_no_link_rather_than_inventing_one():
    folded = superseded_body(_summary(), lang="en")

    assert "href=" not in folded
    assert i18n.t("s.superseded", "en") in folded


def test_a_body_past_GITHUBS_LIMIT_still_leaves_one_short_line():
    huge = _summary() + "x" * BODY_LIMIT
    folded = superseded_body(huge, lang="tr", url=_NOW)

    assert len(folded) <= BODY_LIMIT
    assert is_ours(folded) and head_sha_of(folded) == _OLD
    assert i18n.t("s.superseded", "tr") in folded
    assert "<details>" not in folded


class _GitHub:
    def __init__(self, rows):
        self.rows, self.calls = rows, []

    def __call__(self, method, path, *, token, body=None):
        self.calls.append((method, path, body))
        if method == "GET":
            return 200, {"items": self.rows}
        return 200, {}


def _row(cid, body, author=_BOT):
    return {"id": cid, "user": {"id": author}, "body": body}


def test_only_OUR_EARLIER_SUMMARIES_are_folded_and_nothing_else_on_the_page():
    target = ReviewTarget(installation_id=7, repo="acme/widgets", pr=12, head_sha="new")
    github = _GitHub([
        _row(1, _summary()),                                          # ours, earlier: folded
        _row(2, _summary(sha="new")),                                 # the one just posted
        _row(3, _summary(), author=12345),                            # markers pasted by a user
        _row(4, f"> [!NOTE]\n> reviewing…\n\n{PENDING_MARKER}"),      # a placeholder
        _row(5, superseded_body(_summary(), lang="en", url=_NOW)),   # already folded
        _row(6, "### ⏸ paused\n\n<!-- diffox:notice:paused -->"),     # a notice card
    ])

    folded = supersede_summaries(target, token="t", bot_id=_BOT, keep_id=2, lang="en",
                                 request=github)

    patches = [(path, body) for method, path, body in github.calls if method == "PATCH"]
    assert folded == 1
    # THE URL IS DERIVED FROM THE SAME `keep_id` THE SCAN SKIPS, not fetched: one resolved
    # value feeding both halves of the operation (`CLAUDE.md`). `keep_id=2` here and 4242 in
    # `_NOW`, so a url taken from anywhere but `keep_id` cannot pass.
    kept = "https://github.com/acme/widgets/pull/12#issuecomment-2"
    assert patches == [("/repos/acme/widgets/issues/comments/1",
                        {"body": superseded_body(_summary(), lang="en", url=kept)})]


#: A second commit, as a REAL sha: `sha_marker` refuses anything that is not hex, and a head the stamp would not
#: carry cannot be told from another by the rule under test.
_NEW = "0123456789abcdef0123456789abcdef01234567"


def _patched(github) -> dict:
    """`{comment id: its new body}` for every comment the fold rewrote."""
    return {int(path.rsplit("/", 1)[1]): body["body"]
            for method, path, body in github.calls if method == "PATCH"}


def _points_at(comment_id) -> str:
    return f'href="https://github.com/acme/widgets/pull/12#issuecomment-{comment_id}"'


def _at(sha=_NEW):
    return ReviewTarget(installation_id=7, repo="acme/widgets", pr=12, head_sha=sha)


def test_the_second_review_of_a_commit_folds_the_first_summary_of_that_commit():
    """The motivating case: the commit was reviewed, somebody asked for diffox ultra on it, and the
    page is left with ultra's summary standing and everything before it one line each."""
    github = _GitHub([
        _row(1, _summary()),                                   # an earlier commit's summary
        _row(2, _summary(sha=_NEW)),                           # this commit's own review
        _row(3, _summary(sha=_NEW, upgrade="ultra")),          # its second review, just posted
    ])
    assert supersede_summaries(_at(), token="t", bot_id=_BOT, keep_id=3, lang="en", upgrade="ultra",
                               request=github) == 2
    patched = _patched(github)
    assert sorted(patched) == [1, 2] and all(_points_at(3) in body for body in patched.values())


def test_a_first_review_that_lands_AFTER_the_second_folds_itself_under_it():
    """A COMMAND TYPED WHILE THE AUTOMATIC REVIEW OF THE SAME COMMIT IS STILL RUNNING. Usually the automatic one
    lands first and the test above is what happens. When it lands LAST, "fold everything but the comment I just
    posted" would fold the review a person asked and paid more for under the one it was replacing."""
    just_posted = _row(4, _summary(sha=_NEW))
    github = _GitHub([_row(3, _summary(sha=_NEW, upgrade="ultra")), just_posted])
    assert supersede_summaries(_at(), token="t", bot_id=_BOT, keep_id=4, lang="en", request=github) == 1
    patched = _patched(github)
    assert list(patched) == [4] and _points_at(3) in patched[4], "the one just posted folds, and points at ultra's"
    # POSITIVE CONTROL: the same page with comment 3 an ORDINARY summary of this commit is the old rule — 3 folds
    # and 4 stands — so what the assertions above see is the stamp, and not the order of the rows.
    control = _GitHub([_row(3, _summary(sha=_NEW)), just_posted])
    assert supersede_summaries(_at(), token="t", bot_id=_BOT, keep_id=4, lang="en", request=control) == 1
    assert list(_patched(control)) == [3]


def test_the_commands_summary_just_posted_stands_over_an_older_copy_of_itself():
    """TWO LIVE SUMMARIES OF THE COMMAND'S REVIEW OF ONE COMMIT — the state the duplicate check exists to prevent,
    and one a POST that landed without its answer can still leave. "The command's summary stands" must not mean
    "the first one of them on the page": the one just posted is the one the row names, and the older copy folds
    under it."""
    github = _GitHub([_row(3, _summary(sha=_NEW, upgrade="ultra")), _row(5, _summary(sha=_NEW, upgrade="ultra"))])
    assert supersede_summaries(_at(), token="t", bot_id=_BOT, keep_id=5, lang="en", upgrade="ultra",
                               request=github) == 1
    patched = _patched(github)
    assert list(patched) == [3] and _points_at(5) in patched[3], "the older copy folds, and points at the new one"


def test_of_two_copies_of_the_commands_summary_the_later_one_stands_when_the_commits_own_lands_last():
    """The same duplicated state, met by the commit's OWN review landing after both: it folds itself under the
    command's summary — the newer copy of it — and the older copy folds there too."""
    github = _GitHub([_row(3, _summary(sha=_NEW, upgrade="ultra")), _row(5, _summary(sha=_NEW, upgrade="ultra")),
                      _row(7, _summary(sha=_NEW))])
    assert supersede_summaries(_at(), token="t", bot_id=_BOT, keep_id=7, lang="en", request=github) == 2
    patched = _patched(github)
    assert sorted(patched) == [3, 7] and all(_points_at(5) in body for body in patched.values())


def test_the_newest_copy_stands_whatever_order_the_page_is_listed_in():
    """"THE NEWEST" IS THE HIGHEST ID, AND NOT THE LAST ROW OF THE LISTING. GitHub documents its listing as
    ascending by id, and "newest" read off the listing's order depends on that sentence; the id does not. The
    page here is listed newest first."""
    github = _GitHub([_row(7, _summary(sha=_NEW)), _row(5, _summary(sha=_NEW, upgrade="ultra")),
                      _row(3, _summary(sha=_NEW, upgrade="ultra"))])
    assert supersede_summaries(_at(), token="t", bot_id=_BOT, keep_id=7, lang="en", request=github) == 2
    patched = _patched(github)
    assert sorted(patched) == [3, 7] and all(_points_at(5) in body for body in patched.values()), patched


def test_which_review_the_comment_just_posted_is_comes_from_the_caller_and_not_from_the_listing():
    """THE CALLER RENDERED THAT SUMMARY, so it knows which review of the commit it is — the stamp it wrote came
    from the same value. Read back from the listing instead, a listing that does not show it yet (the PATCH
    that turned the placeholder into the summary not visible to the read that follows it; a page past
    `max_pages`) answered "not the command's", and an older live copy of the command's summary stood over
    the one just posted."""
    placeholder = f"> [!NOTE]\n> reviewing…\n\n{PENDING_MARKER}"
    github = _GitHub([_row(1, _summary(sha=_NEW)), _row(3, _summary(sha=_NEW, upgrade="ultra")),
                      _row(5, placeholder)])
    assert supersede_summaries(_at(), token="t", bot_id=_BOT, keep_id=5, lang="en", upgrade="ultra",
                               request=github) == 2
    patched = _patched(github)
    assert sorted(patched) == [1, 3] and all(_points_at(5) in body for body in patched.values()), patched


def test_a_later_commit_folds_both_reviews_of_the_one_before():
    """ONLY THE SAME COMMIT'S second review stands in the way: a push is a new review of a new commit, and
    everything before it — ultra's summary of the old one included — is history."""
    github = _GitHub([_row(1, _summary()), _row(2, _summary(upgrade="ultra")), _row(3, _summary(sha=_NEW))])
    assert supersede_summaries(_at(), token="t", bot_id=_BOT, keep_id=3, lang="en", request=github) == 2
    patched = _patched(github)
    assert sorted(patched) == [1, 2] and all(_points_at(3) in body for body in patched.values())
    assert upgrade_of(patched[2]) == "ultra", "and folded, it still says which review of its commit it was"


def test_an_UNKNOWN_bot_identity_folds_nothing_rather_than_guessing_whose_comment_it_is():
    target = ReviewTarget(installation_id=7, repo="acme/widgets", pr=12, head_sha="new")
    github = _GitHub([_row(1, _summary())])

    assert supersede_summaries(target, token="t", bot_id=None, keep_id=2, lang="en",
                               request=github) == 0
    assert github.calls == []


def test_the_handler_folds_AFTER_it_has_posted_and_names_the_comment_it_posted(
        seeded, tmp_path, monkeypatch):  # noqa: F811
    from diffox.service import handler
    monkeypatch.setattr(handler, "post_pending", lambda *a, **k: 7788)
    order: list = []

    def supersede(target, **kw):
        order.append(("fold", kw["keep_id"], target.pr))
        return 1

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
            posted=lambda *a, **k: order.append(("post",)) or 4242, supersede=supersede)
    assert order == [("post",), ("fold", 4242, 12)], order


def test_a_fold_that_raises_does_not_lose_the_posted_review(seeded, tmp_path,  # noqa: F811
                                                            monkeypatch, capsys):
    from diffox.service import handler
    monkeypatch.setattr(handler, "post_pending", lambda *a, **k: 7788)

    def boom(*a, **k):
        raise RuntimeError("listing exploded")

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                  posted=lambda *a, **k: 4242, supersede=boom)
    assert got == 4242
    assert "earlier summaries not folded" in capsys.readouterr().err


def test_a_listing_that_carries_NO_LIST_is_a_failure_and_not_an_empty_page():
    """`or []` would read it as a pull request with no earlier summary and fold nothing —
    the same answer as the truth, with no journal line. The handler journals a raise."""
    from diffox.service.github import GitHubError  # noqa: PLC0415

    target = ReviewTarget(installation_id=7, repo="acme/widgets", pr=12, head_sha="new")

    def broken(method, path, *, token, body=None):
        return 200, {}

    with pytest.raises(GitHubError):
        supersede_summaries(target, token="t", bot_id=_BOT, keep_id=2, lang="en",
                            request=broken)


pytestmark = pytest.mark.usefixtures("_database_gate")
