"""A refused review says why in the thread, once — not only in the Checks tab.

`d.capped` and `d.paused` were commit statuses and nothing else, which a reader sees only by
opening the Checks tab: the exact argument the placeholder was written on. Three other
review products say it in the thread; so does this — three questions (`failed_body`'s), never
"failed", and once per pull request per ending.

THE PAUSED NOTICE IS B6 OF THE ONE-REVIEW-BLOCK DESIGN (spec 2026-10-20): INSIDE `DIFFOX_ONE_BLOCK_REPOS`, with a block
(or, until there is one, a summary comment) on the page, "paused" is a banner over its body and the separate notice is
NOT posted. This file's `test_a_paused_pull_request_says_so_and_names_the_mention` is the other half and keeps its
assertion: a repository outside the switch, and one inside it with nothing to put a banner on, says it in the thread.
The banner, and the notice left as today when there is no block, are
`tests/service/test_the_block_says_what_is_happening.py::test_a_paused_push_puts_the_pause_banner_and_posts_no_notice`
and its neighbours. The cap and key notices are untouched by the switch ("Left out").
"""
from __future__ import annotations

import pytest

from diffox.comment import i18n, summary
from diffox.service import records
from diffox.service.comment import notice_marker, post_notice
from diffox.service.identity import ReviewTarget
from tests.service.test_handler import (  # noqa: F401 - `seeded` is a fixture, found by name
    _USAGE, _Settings, _completed, _review, seeded,
)

pytestmark = pytest.mark.usefixtures("_database_gate")

_TARGET = ReviewTarget(installation_id=7, repo="acme/widgets", pr=12, head_sha="abc")


# --- the body ---------------------------------------------------------------------------


def test_each_ending_answers_why_what_it_costs_and_what_next():
    capped = summary.notice_body("capped_day", lang="en", cap=3,
                                 settings_url="https://diffox.ai/console/i/7")
    assert "daily cap of 3 reviews" in capped and "not reviewed" in capped.lower()
    assert 'href="https://diffox.ai/console/i/7"' in capped
    week = summary.notice_body("capped_week", lang="en", cap=10)
    assert "weekly cap of 10" in week and "href=" not in week

    keyless = summary.notice_body("no_key", lang="en", mention="@diffoxai")
    assert "Anthropic key" in keyless and "@" not in keyless, "the key's card names no command"

    paused = summary.notice_body("paused", lang="en", reviewed=5, mention="@diffoxai")
    # THE COUNT IS THE REASON AND STANDS UNDER THE HEADING, not in it.
    assert "After 5 reviewed commits" in paused and "`@diffoxai review`" in paused
    assert "5" not in paused.splitlines()[0], paused
    for body in (capped, week, keyless, paused):
        assert body.startswith("### ⏸️ ") and "fail" not in body.lower(), body


#: What each ending needs to render, keyed by kind. A kind whose sentence changes with
#: the mention is listed twice, because the anonymous phrasing is a different string and
#: an untranslated one would ship to exactly the installations that cannot be named.
_ENDINGS = {
    "capped_day": ({"cap": 1},),
    "capped_week": ({"cap": 1},),
    "paused": ({"reviewed": 2, "mention": "@x"}, {"reviewed": 2}),
    "auto_off": ({"mention": "@x"}, {}),
    # A REVIEW HELD FOR THE ACCOUNT'S OWN KEY (step 6 of the own-key program): its bold line names the key card.
    "no_key": ({"settings_url": "https://diffox.ai/console/i/7?tab=settings&view=key"}, {}),
}


def test_the_list_of_endings_this_file_checks_is_the_WHOLE_ROSTER():
    """🔴 THE HAND-LISTED SET WENT STALE AND NOBODY HEARD. `auto_off` joined
    `NOTICE_KINDS` and never joined the loop below, so the one assertion standing between
    a half-filled table and a customer's pull request skipped an ending entirely — the
    same defect the comment's translation tests describe in their own words.

    Asserted against the roster rather than counted, because a list of the same LENGTH
    can still name a different set."""
    assert set(_ENDINGS) == set(summary.NOTICE_KINDS), {
        "unchecked": set(summary.NOTICE_KINDS) - set(_ENDINGS),
        "not an ending any more": set(_ENDINGS) - set(summary.NOTICE_KINDS)}


def test_every_language_says_every_ending_without_falling_back_to_english():
    """🔴 THIS CHECKED FOR TWO ENGLISH PHRASES AND WAS THEREFORE VACUOUS FOR HALF THE
    ROSTER. `"Not reviewed" not in body and "paused for this" not in body` names strings
    that appear in two endings and in NO other, so the rest passed it whatever they
    rendered: a card whose keys were deleted from `_TR` fell through to English and this
    test stayed green — a search over a BODY standing in for a claim about a STRING,
    which is the shape `CLAUDE.md` says nineteen tests here were broken by.

    LINE BY LINE AND NOT BODY-TO-BODY. A whole-body `!=` only catches a TOTAL fallback:
    a card whose title is translated and whose next line is not still differs from the
    English body, so one missing key would pass. Each rendered line is one string from
    the table, so comparing them pairwise is what actually asserts per-key translation.
    """
    for code in i18n.TABLES:
        for kind, every in _ENDINGS.items():
            for slots in every:
                body = summary.notice_body(kind, lang=code, **slots)
                assert body.strip(), (code, kind)
                if code == "en":
                    continue
                english = summary.notice_body(kind, lang="en", **slots)
                here = [ln for ln in body.splitlines() if ln.strip()]
                there = [ln for ln in english.splitlines() if ln.strip()]
                assert len(here) == len(there), (code, kind, here, there)
                for mine, theirs in zip(here, there):
                    assert mine != theirs, {"language": code, "kind": kind,
                                            "fell back to english": theirs}


def test_a_kind_this_surface_does_not_write_is_refused():
    with pytest.raises(ValueError):
        summary.notice_body("rate_limited", lang="en")


def test_a_missing_count_is_refused_and_never_printed_as_zero():
    """`int(cap or 0)` said "cap of 0 reviews" to a customer for a caller that supplied
    nothing."""
    with pytest.raises(ValueError):
        summary.notice_body("capped_day", lang="en")
    with pytest.raises(ValueError):
        summary.notice_body("paused", lang="en", mention="@x")
    assert "0 reviews" not in summary.notice_body("capped_day", lang="en", cap=3)


# --- once per pull request per kind --------------------------------------------------------


def test_a_notice_already_in_the_thread_is_not_posted_twice():
    calls = []

    def request(method, path, *, token=None, body=None):
        calls.append((method, path))
        if method == "GET":
            return 200, {"items": [{"id": 1, "body": f"old\n\n{notice_marker('paused')}"}]}
        return 201, {"id": 77}

    assert post_notice(_TARGET, token="t", kind="paused", body="x", request=request) == 1, \
        "the notice already there answers with ITS id: said is said"
    assert all(m == "GET" for m, _ in calls), calls


def test_a_new_kind_is_posted_with_its_marker_and_the_id_comes_back():
    calls = []

    def request(method, path, *, token=None, body=None):
        calls.append((method, path, body))
        if method == "GET":
            return 200, {"items": [{"id": 1, "body": f"old\n\n{notice_marker('paused')}"}]}
        return 201, {"id": 77}

    assert post_notice(_TARGET, token="t", kind="no_key", body="x", request=request) == 77
    posted = [c for c in calls if c[0] == "POST"]
    assert len(posted) == 1 and posted[0][2]["body"].endswith(notice_marker("no_key"))


def test_a_scan_that_ran_out_of_pages_posts_nothing_rather_than_repeating(capsys):
    """Three full pages and no marker seen: the marker may be on a fourth. "Could not
    tell" is not "not there", and the direction that posts is the one that floods."""
    calls = []

    def request(method, path, *, token=None, body=None):
        calls.append(method)
        if method == "GET":
            return 200, {"items": [{"id": i, "body": "chatter"} for i in range(100)]}
        return 201, {"id": 77}

    assert post_notice(_TARGET, token="t", kind="paused", body="x", request=request) is None
    assert "POST" not in calls and calls.count("GET") == 3
    assert "not posting rather than repeating" in capsys.readouterr().err


def test_a_listing_with_NO_LIST_is_could_not_tell_and_posts_nothing(capsys):
    """🔴 `or []` READ IT AS AN EMPTY THREAD AND POSTED THE NOTICE AGAIN. The truncated
    scan already answers "could not tell" with `None` and no POST, because the direction
    that posts is the one that floods; a body with no list is the same state."""
    calls: list = []

    def broken(method, path, *, token=None, body=None):
        calls.append(method)
        return (201, {"id": 999}) if method == "POST" else (200, {})

    assert post_notice(_TARGET, token="t", kind="paused", body="b", request=broken) is None
    assert calls == ["GET"], calls
    assert "carried no list" in capsys.readouterr().err


def test_a_refused_call_propagates_from_post_notice_and_is_absorbed_by_say_why(capsys):
    """`None` used to mean both "already there" and "GitHub said no"; the cap-notice job
    settled `done` on the second. The refusal now leaves `post_notice`, and `_say_why`
    is where a settled delivery's caller absorbs it — a strict caller hears it."""
    from diffox.service import handler
    from diffox.service.github import GitHubError

    def request(*a, **k):
        raise GitHubError("GET failed (500)", status=500)

    with pytest.raises(GitHubError):
        post_notice(_TARGET, token="t", kind="paused", body="x", request=request)

    def refusing(target, *, token, kind, body):
        raise GitHubError("POST failed (500)", status=500)

    said = handler._say_why(refusing, _TARGET, token="t", kind="no_key", lang="en",
                            settings=_Settings(), mention="@diffox-ai")
    assert said is None
    assert "no no_key notice on acme/widgets#12" in capsys.readouterr().err
    with pytest.raises(GitHubError):
        handler._say_why(refusing, _TARGET, token="t", kind="no_key", lang="en",
                         settings=_Settings(), mention="@diffox-ai", strict=True)
    assert capsys.readouterr().err == "", "strict says nothing itself: the caller records it"


def test_a_strict_caller_with_no_thread_is_told_rather_than_handed_None():
    from diffox.service import handler
    from diffox.service.worker import WorkerError
    assert handler._say_why(None, _TARGET, token="t", kind="no_key", lang="en",
                            settings=_Settings()) is None
    with pytest.raises(WorkerError, match="no thread"):
        handler._say_why(None, _TARGET, token="t", kind="no_key", lang="en",
                         settings=_Settings(), strict=True)


# --- wired through the handler ---------------------------------------------------------------


def _collect():
    said = []

    def notice(target, *, token, kind, body):
        said.append((kind, body))
        return 1

    return said, notice


def test_a_capped_delivery_says_so_in_the_thread(seeded, tmp_path, monkeypatch):  # noqa: F811
    said, notice = _collect()
    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
            posted=lambda *a, **k: 1, settings=_Settings(daily_review_cap=0), notice=notice)
    assert [k for k, _ in said] == ["capped_day"], said
    assert "daily cap of 0" in said[0][1] and "/console/i/7" in said[0][1]


def test_a_paused_pull_request_says_so_and_names_the_mention(seeded, tmp_path, monkeypatch):  # noqa: F811
    for n in range(records.AUTO_PAUSE_AFTER_REVIEWED_COMMITS):
        _completed(seeded, head=f"sha-{n}")
    said, notice = _collect()
    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
            posted=lambda *a, **k: 1, notice=notice)
    assert [k for k, _ in said] == ["paused"], said
    assert f"After {records.AUTO_PAUSE_AFTER_REVIEWED_COMMITS} reviewed commits" in said[0][1]
    assert "`@diffox-ai review`" in said[0][1], "the driver's mention reaches the notice"


def test_a_missing_key_says_so_before_anything_is_cloned(seeded, tmp_path, monkeypatch):  # noqa: F811
    """An empty meter too, which once said `no_balance` here: what refuses is the missing key, whatever the balance."""
    with seeded.cursor() as cur:
        cur.execute("INSERT INTO installations (installation_id, account_login, status) VALUES (7, 'acme', 'allowed')")
        cur.execute("INSERT INTO balance_events (installation_id, amount_usd, kind) "
                    "VALUES (7, 1, 'credit'), (7, -1, 'review')")
    said, notice = _collect()
    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
            posted=lambda *a, **k: 1, notice=notice, keyed=False)
    assert [k for k, _ in said] == ["no_key"], said


def test_a_review_that_runs_says_nothing_of_the_kind(seeded, tmp_path, monkeypatch):  # noqa: F811
    said, notice = _collect()
    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
            posted=lambda *a, **k: 1, notice=notice)
    assert said == []
